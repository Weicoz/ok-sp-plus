"""Error recovery waits five seconds and continues; explicit stops do not."""
import threading
import unittest
from unittest import TestCase
from unittest.mock import patch

import resilience
from replay import Journal


class PauseDiagnostics(TestCase):
    def setUp(self):
        self.enterContext(patch('resilience._PAUSES',Journal(120)))

    def test_pause_interleaved_two_tasks_recheck_and_interruption(self):
        a,b=resilience.PauseBackoff(),resilience.PauseBackoff()
        with patch('resilience.perf_counter_ns',side_effect=[0,50_000,3010_000_000,3050_000_000]):
            a.next('route',task='hotel')
            with self.assertRaisesRegex(RuntimeError,'F8'):
                b.next(('UID 1234567890',3),task='vine')
                with b.waiting():
                    a.recheck()
                    raise RuntimeError('F8')
        b.recheck()
        rows=resilience.pause_events()
        self.assertEqual([r['phase'] for r in rows],['paused','paused','recheck','interrupted'])
        self.assertEqual([r['step'] for r in rows],['route','observation','route','observation'])
        self.assertEqual([r['elapsed_ms'] for r in rows],[0,0,3010,3049])
        self.assertEqual([r['pause_id'] for r in rows[:2]],[r['pause_id'] for r in rows[2:]])
        self.assertNotIn('1234567890',str(rows))

    def test_no_orphan_after_rollover_or_unknown_source(self):
        a,b=resilience.PauseBackoff(),resilience.PauseBackoff()
        a.next('route',task='hotel')
        for _ in range(60):
            b.next('route',task='worker')
            b.recheck()
        a.interrupt()
        a.next('route',task='sensitive uid')
        a.recheck()
        rows=resilience.pause_events()
        self.assertEqual(len(rows),118)
        self.assertEqual({r['task'] for r in rows},{'worker'})
        self.assertEqual(rows[0]['phase'],'paused')
        self.assertEqual(rows[-1]['delay_ms'],8000)

    def test_stopped_during_wait_never_records_recheck(self):
        def task():raise RuntimeError('no frame')
        with patch('resilience.wait_for_retry',return_value=False),patch('resilience.logging.warning'):
            with self.assertRaises(RuntimeError):
                resilience.run_with_retry(task,stop=threading.Event(),recover_stalls=True)
        self.assertEqual([r['phase'] for r in resilience.pause_events()],['paused','interrupted'])


class RetryPolicy(TestCase):
    def test_ordinary_errors_retry_after_five_seconds(self):
        calls=[]; notes=[]; waits=[]
        class Stop:
            def is_set(self):return False
            def wait(self,seconds):
                waits.append(seconds); return False
        def task():
            calls.append(1)
            if len(calls)<3:raise RuntimeError('画面暂时没有刷新')
            return 'done'
        with patch('resilience.logging.exception'):
            result=resilience.run_with_retry(task,stop=Stop(),label='助手',
                                             notify=notes.append,
                                             on_retry=lambda:notes.append('继续'))
        self.assertEqual(result,'done')
        self.assertEqual(len(calls),3)
        self.assertEqual(waits,[5.0,5.0])
        self.assertTrue(any('5 秒后自动继续' in text for text in notes))
        self.assertEqual(notes[-1],'继续')

    def test_explicit_stop_is_not_retried(self):
        from spcoffee import coffee_bot as core
        calls=[]
        def task():
            calls.append(1); raise core.AbortRequested('已停止红藤秘弈')
        with self.assertRaises(core.AbortRequested):
            resilience.run_with_retry(task,stop=threading.Event())
        self.assertEqual(calls,[1])
        self.assertFalse(resilience.should_retry(core.AbortRequested('事务已停止')))
        self.assertTrue(resilience.should_retry(
            core.AbortRequested('后台点击暂停 · 选牌状态变化',final=False)))

    def test_stop_intent_is_structured_not_message_text(self):
        from spcoffee import coffee_bot as core
        final=[
            core.AbortRequested('检测到手动输入，已停止事务'),
            core.AbortRequested('本次事务超时，已停止'),
            core.AbortRequested('游戏窗口已关闭或更换，已停止事务'),
            core.AbortRequested('已停止红藤秘弈'),
        ]
        transient=[
            core.AbortRequested('游戏画面布局变化，准备重新连接事务',final=False),
            core.AbortRequested('焦点变化，暂停事务',final=False),
            core.AbortRequested('游戏已最小化，已暂停事务',final=False),
            core.AbortRequested('后台点击暂停 · 选牌状态变化',final=False),
        ]
        for exc in final:self.assertFalse(resilience.should_retry(exc),str(exc))
        for exc in transient:self.assertTrue(resilience.should_retry(exc),str(exc))
        # Ordinary runtime errors containing stop-like words must remain retryable.
        self.assertTrue(resilience.should_retry(RuntimeError('点击已取消，F8 已停止')))

    def test_consecutive_failures_pause_after_five_attempts(self):
        calls=[]; waits=[]; notes=[]
        class Stop:
            def is_set(self):return False
            def wait(self,seconds):waits.append(seconds); return False
        def task():
            calls.append(1)
            raise RuntimeError('游戏权限较高，请用管理员快捷方式重开助手')
        with patch('resilience.logging.exception'), self.assertLogs(level='ERROR') as logs:
            with self.assertRaises(resilience.RetryExhausted) as ctx:
                resilience.run_with_retry(task,stop=Stop(),label='事务',notify=notes.append)
        self.assertEqual(len(calls),5)
        self.assertEqual(waits,[5.0]*4)
        self.assertIn('连续重试 5 次仍失败',str(ctx.exception))
        self.assertEqual(notes[-1],resilience.retry_message(
            RuntimeError('游戏权限较高，请用管理员快捷方式重开助手'),'事务'))
        self.assertTrue(any('请用管理员快捷方式重开助手' in line and 'test_resilience.py' in line
                            for line in logs.output))

    def test_failure_reason_and_site_are_logged(self):
        def fail_here():
            raise RuntimeError('权限不足')
        try:
            fail_here()
        except Exception as exc:
            msg=resilience.retry_exhausted_message('事务',5,exc)
            self.assertIn('权限不足',msg)
            self.assertIn('fail_here',msg)
            self.assertIn('test_resilience.py',msg)
            self.assertTrue(resilience.is_retry_exhausted_message(msg))
            self.assertFalse(resilience.is_retry_exhausted_message('事务已停止'))

    def test_stop_event_cancels_the_wait(self):
        stop=threading.Event(); calls=[]
        def task():
            calls.append(1); stop.set(); raise RuntimeError('boom')
        with self.assertRaises(RuntimeError):
            resilience.run_with_retry(task,stop=stop)
        self.assertEqual(calls,[1])

    def test_stop_during_wait_stops_retry(self):
        class Stop:
            def __init__(self):self.set=False
            def is_set(self):return self.set
            def wait(self,seconds):self.set=True; return True
        stop=Stop(); calls=[]
        def task():
            calls.append(1); raise RuntimeError('boom')
        with self.assertRaises(RuntimeError):
            resilience.run_with_retry(task,stop=stop)
        self.assertEqual(calls,[1])


class EntryRetry(TestCase):
    def test_entry_run_retries_the_task_then_finishes(self):
        from entry import Entry
        class Flaky(Entry):
            def __init__(self):
                super().__init__(); self.calls=0
            def loop(self,path,folder):
                self.calls+=1
                if self.calls==1:raise RuntimeError('临时识别失败')
                return 'OK'
        task=Flaky(); finished=[]; progress=[]; waits=[]
        task.finished.connect(finished.append)
        task.progress.connect(progress.append)
        with patch('entry.pythoncom.CoInitialize'),patch('entry.pythoncom.CoUninitialize'), \
             patch('entry.resilience.wait_for_retry',
                   side_effect=lambda stop,delay:(waits.append(delay) or True)):
            task.run('',None)
        self.assertEqual(task.calls,2)
        self.assertEqual(waits,[3.0])
        self.assertEqual(finished,['OK'])
        self.assertTrue(any('3 秒后自动继续' in text for text in progress))

    def test_entry_recovers_after_seven_stalls_with_reason_and_site(self):
        from entry import Entry
        class AlwaysFail(Entry):
            def __init__(self):
                super().__init__(); self.calls=0
            def loop(self,path,folder):
                self.calls+=1
                if self.calls==8:return '已恢复'
                raise RuntimeError('临时识别失败')
        task=AlwaysFail(); finished=[]; progress=[]
        task.progress.connect(progress.append)
        task.finished.connect(finished.append)
        with patch('entry.pythoncom.CoInitialize'),patch('entry.pythoncom.CoUninitialize'), \
             patch('entry.resilience.wait_for_retry',return_value=True), \
             patch('entry.resilience.logging.exception'),patch('entry.resilience.logging.error'):
            task.run('',None)
        self.assertEqual(task.calls,8)
        self.assertEqual(finished,['已恢复'])
        retries=[msg for msg in progress if '后自动继续' in msg]
        self.assertEqual(len(retries),7)
        self.assertIn('8 秒后自动继续',retries[-1])
        self.assertIn('临时识别失败',retries[-1])
        self.assertIn('test_resilience.py',retries[-1])


class CoffeeRetry(TestCase):
    def test_coffee_rechecks_after_five_consecutive_failures_until_cancelled(self):
        from coffee import Coffee
        task=Coffee(); events=[]; finished=[]
        task.event.connect(events.append); task.finished.connect(finished.append)
        waits=[]
        def cancel(stop,delay):
            waits.append(delay)
            if len(waits)>=7:stop.set()
            return not stop.is_set()
        with patch('coffee.pythoncom.CoInitializeEx'),patch('coffee.pythoncom.CoUninitialize'), \
             patch('coffee.locate',side_effect=RuntimeError('请先还原游戏窗口')), \
             patch('coffee.resilience.wait_for_retry',side_effect=cancel), \
             patch('coffee.logging.exception'):
            task.run(True,None)
        self.assertEqual(waits,[3.,5.,8.,8.,8.,8.,8.])
        self.assertTrue(any('3 秒后自动继续' in text for text in events))
        self.assertFalse(any('已暂停' in text for text in events))
        self.assertEqual(finished,['事务已停止'])


if __name__=='__main__':unittest.main()
