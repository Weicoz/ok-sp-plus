"""Offline tests for notification classification, storage, privacy and page."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from notifications import (DEDUPE_SECONDS, DEFAULTS, FILE, KINDS, MAX_RECORDS,
                           RATE_SECONDS, Notifications, redact)


class Classify(TestCase):
    def test_success_end_texts(self):
        for text in (
            '日常结束 · 共领奖 3 次 · 历练 2 次',
            '已进入大世界 · 任务完成',
            '已退房并返回大世界',
            '已完成 2 局 · 未领取奖励，消耗 0 点空闲行程',
            '已核对 2 局 · 消耗 40 · 共 20,000 银币',
            '已达到开局次数 · 已开局 3 次 · 通关 2 次 · 消耗 15 点空闲行程',
            '没有后续已解锁角色 · 已开局 1 次 · 通关 1 次 · 消耗 5 点空闲行程',
            '已用完体力预算 · 已开局 2 次 · 通关 1 次 · 消耗 10 点空闲行程',
            '空闲行程剩余 3 点，不足 5 点，已暂停 · 已开局 1 次 · 通关 1 次 · 消耗 5 点空闲行程',
        ):
            with self.subTest(text=text):
                self.assertEqual(Notifications.classify(text),'success')

    def test_failure_end_texts(self):
        for text in (
            '任务连续重试 5 次仍失败，已暂停 · 未确认「跳过并退出」 [entry.py:1 run]',
            '事务连续重试 5 次仍失败，已暂停 · 请手动查看结算 [affairs.py:9 run]',
            '咖啡营业失败，已保留结算页，未领取奖励',
            '已结束 1 局，其中营业失败 1 局 · 未领取奖励，消耗 0 点空闲行程',
            '等待进入游戏超时 · 已停止',
            '游戏权限较高，请用管理员快捷方式重开助手',
            '未确认「跳过并退出」，保留当前奖励，未开局',
            '请先打开游戏，或勾选启动游戏',
            '重启后再次出现更新提示，已停止重复重启',
            '事务停止 · 游戏窗口已关闭或更换，已停止事务',
        ):
            with self.subTest(text=text):
                self.assertEqual(Notifications.classify(text),'failure')

    def test_manual_end_texts(self):
        for text in (
            '需要手动登录 · 请完成账号或验证操作，正在持续识别',
            '请手动点击「一键登录」 · 正在持续识别，登录后自动继续',
            '需要手动确认协议、验证或异常提示，已停止',
            '月卡自动处理已关闭，需要手动领取或继续，任务已停止',
            '需要手动继续 · 奖励提示仍在，已停止重复点击',
            '希尔伯特旅馆已到退房页，任务结束，请手动结算',
            '宝箱挡住退房门，请手动退房',
        ):
            with self.subTest(text=text):
                self.assertEqual(Notifications.classify(text),'manual')

    def test_manual_stops_and_non_end_texts_are_silent(self):
        for text in (
            '已停止进入游戏',
            '日常已停止 · 共领奖 0 次 · 历练 0 次',
            '已停止咖啡工坊',
            '事务已停止',
            '已停止红藤秘弈',
            '事务停止 · 事务已停止',
            '事务停止 · 已停止咖啡工坊',
            '希尔伯特旅馆已停止 · 点击运行任务可再次接手',
            '已启动 · 等待游戏画面',
            '正在识别登录、月卡或日常任务进度 · 未确认页面时不会点击',
            '日常暂停 · 请切回游戏窗口',
            '已暂停  ·  不发送按键',
            '',
            None,
        ):
            with self.subTest(text=text):
                self.assertEqual(Notifications.classify(text),'')


class Storage(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)

    def test_defaults_and_atomic_persistence(self):
        n=Notifications(None,self.folder)
        self.assertEqual(n.path,self.folder/FILE)
        self.assertEqual(n.settings,DEFAULTS)
        self.assertEqual(n.records,[])
        with patch('notifications.time.time',return_value=1000.0):
            self.assertTrue(n.publish('success','每日任务','日常结束 · 共领奖 1 次'))
        self.assertFalse((self.folder/(FILE+'.tmp')).exists())
        saved=json.loads((self.folder/FILE).read_text(encoding='utf8'))
        self.assertEqual(saved['settings'],DEFAULTS)
        self.assertEqual(len(saved['records']),1)
        self.assertEqual(saved['records'][0]['kind'],'success')
        self.assertEqual(saved['records'][0]['title'],'每日任务')
        self.assertEqual(saved['records'][0]['text'],'日常结束 · 共领奖 1 次')
        self.assertEqual(saved['records'][0]['count'],1)
        reloaded=Notifications(None,self.folder)
        self.assertEqual(reloaded.settings,DEFAULTS)
        self.assertEqual(reloaded.records[0]['text'],'日常结束 · 共领奖 1 次')

    def test_duplicate_merges_and_rate_limits_same_category(self):
        n=Notifications(None,self.folder)
        with patch('notifications.time.time',return_value=1000.0):
            self.assertTrue(n.publish('failure','任务失败','等待进入游戏超时 · 已停止'))
            self.assertFalse(n.publish('failure','任务失败','等待进入游戏超时 · 已停止'))
        self.assertEqual(len(n.records),1)
        self.assertEqual(n.records[0]['count'],2)
        with patch('notifications.time.time',return_value=1000.0+RATE_SECONDS-1):
            self.assertFalse(n.publish('failure','另一个失败','未确认「跳过并退出」，保留当前奖励，未开局'))
        self.assertEqual(len(n.records),1)
        with patch('notifications.time.time',return_value=1000.0+RATE_SECONDS):
            self.assertTrue(n.publish('failure','另一个失败','未确认「跳过并退出」，保留当前奖励，未开局'))
        self.assertEqual(len(n.records),2)
        with patch('notifications.time.time',return_value=1000.0+RATE_SECONDS*2):
            self.assertTrue(n.publish('success','每日任务','日常结束 · 共领奖 1 次'))
            self.assertTrue(n.publish('manual','需要登录','需要手动登录 · 请完成账号或验证操作，正在持续识别'))
        self.assertEqual(len(n.records),4)

    def test_duplicate_after_window_creates_new_record(self):
        n=Notifications(None,self.folder)
        with patch('notifications.time.time',return_value=1000.0):
            self.assertTrue(n.publish('success','每日任务','日常结束 · 共领奖 1 次'))
        with patch('notifications.time.time',return_value=1000.0+DEDUPE_SECONDS+1):
            self.assertTrue(n.publish('success','每日任务','日常结束 · 共领奖 1 次'))
        self.assertEqual(len(n.records),2)
        self.assertEqual([r['count'] for r in n.records],[1,1])

    def test_switches_disable_and_persist(self):
        n=Notifications(None,self.folder)
        with patch('notifications.time.time',return_value=1000.0):
            self.assertTrue(n.set_enabled('failure',False))
            self.assertFalse(n.publish('failure','任务失败','等待进入游戏超时 · 已停止'))
            self.assertEqual(n.records,[])
            self.assertTrue(n.publish('success','每日任务','日常结束 · 共领奖 1 次'))
        reloaded=Notifications(None,self.folder)
        self.assertFalse(reloaded.settings['failure'])
        self.assertTrue(reloaded.settings['success'])
        self.assertTrue(reloaded.settings['manual'])
        self.assertEqual(len(reloaded.records),1)
        self.assertFalse(reloaded.set_enabled('unknown',True))
        self.assertFalse(reloaded.publish('unknown','标题','内容'))
        self.assertFalse(reloaded.publish('failure','任务失败',''))

    def test_privacy_is_filtered_in_memory_disk_and_page(self):
        n=Notifications(None,self.folder)
        with patch('notifications.time.time',return_value=1000.0):
            self.assertTrue(n.publish(
                'manual','账号：player_123',
                '联系 user@example.com 或 13800138000，账号：secret_acc，密码: pass123，UID: 998877'))
        self.assertEqual(n.records[0]['title'],'账号：***')
        text=n.records[0]['text']
        for secret in ('player_123','user@example.com','13800138000','secret_acc','pass123','998877'):
            self.assertNotIn(secret,text)
        self.assertIn('***',text)
        self.assertNotIn('user@example.com',(self.folder/FILE).read_text(encoding='utf8'))
        self.assertEqual(redact('普通提示'),'普通提示')
        self.assertEqual(redact('账号：abc'),'账号：***')

    def test_corrupt_and_invalid_file_falls_back_without_overwriting(self):
        path=self.folder/FILE
        path.write_text('{broken',encoding='utf8')
        n=Notifications(None,self.folder)
        self.assertEqual(n.settings,DEFAULTS)
        self.assertEqual(n.records,[])
        self.assertEqual(path.read_text(encoding='utf8'),'{broken')
        path.write_text(json.dumps({
            'settings':{'success':False,'failure':'bad','manual':True},
            'records':[
                {'kind':'success','title':'账号：abc','text':'日常结束','stamp':1,'count':2},
                {'kind':'bad','title':'x','text':'y'},
                'bad',
            ],
        },ensure_ascii=False),encoding='utf8')
        n=Notifications(None,self.folder)
        self.assertEqual(n.settings,{'success':False,'failure':True,'manual':True})
        self.assertEqual(len(n.records),1)
        self.assertEqual(n.records[0]['title'],'账号：***')
        self.assertEqual(n.records[0]['count'],2)

    def test_write_failure_keeps_previous_state(self):
        n=Notifications(None,self.folder)
        with patch('notifications.time.time',return_value=1000.0):
            self.assertTrue(n.publish('success','每日任务','日常结束 · 共领奖 1 次'))
        before=list(n.records)
        with patch('notifications.atomic_write_text',side_effect=OSError('disk')):
            with patch('notifications.time.time',return_value=2000.0):
                self.assertFalse(n.publish('failure','任务失败','等待进入游戏超时 · 已停止'))
            self.assertFalse(n.set_enabled('manual',False))
        self.assertEqual(n.records,before)
        self.assertTrue(n.settings['manual'])

    def test_recent_records_are_capped(self):
        n=Notifications(None,self.folder)
        for index in range(MAX_RECORDS+5):
            with patch('notifications.time.time',return_value=1000.0+index*(RATE_SECONDS+1)):
                self.assertTrue(n.publish(
                    KINDS[index%3],f'标题 {index}',f'内容 {index}'))
        self.assertEqual(len(n.records),MAX_RECORDS)
        self.assertEqual(n.records[-1]['title'],f'标题 {MAX_RECORDS+4}')
        self.assertEqual(n.records[0]['title'],'标题 5')


class Page(TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_page_has_switches_recent_records_and_syncs(self):
        from PySide6.QtWidgets import QLabel,QWidget
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            n=Notifications(None,folder)
            with patch('notifications.time.time',return_value=1000.0):
                n.publish('success','每日任务','日常结束 · 共领奖 1 次')
            page=n.page
            self.assertIsInstance(page,QWidget)
            self.assertEqual(set(n.toggles),set(KINDS))
            self.assertTrue(all(w.isChecked() for w in n.toggles.values()))
            labels=[w.text() for w in page.findChildren(QLabel)]
            self.assertIn('通知',labels)
            self.assertIn('每日任务',labels)
            self.assertIn('日常结束 · 共领奖 1 次',labels)
            self.assertTrue(n.set_enabled('success',False))
            self.qt.processEvents()
            self.assertFalse(n.toggles['success'].isChecked())
            saved=json.loads((folder/FILE).read_text(encoding='utf8'))
            self.assertFalse(saved['settings']['success'])
            with patch('notifications.atomic_write_text',side_effect=OSError('disk')):
                self.assertFalse(n.set_enabled('success',True))
            self.assertFalse(n.settings['success'])
            self.assertIn('通知开关',n.status_label.text())
