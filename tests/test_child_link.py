"""No Windows session or game needed. Exercise the actual local transport and lifecycle."""
import os
import sys
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import Mock,patch

from PySide6.QtCore import QObject
from PySide6.QtTest import QTest
from PySide6.QtNetwork import QLocalServer,QLocalSocket
from PySide6.QtWidgets import QApplication

import child_link as link
import child_control
from child_executor import Executor


def wait_for(check,ms):
    for _ in range(ms//10):
        if check():return True
        QTest.qWait(10)
    return check()


class TestLink(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.server=QLocalServer()
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.assertTrue(self.server.listen(link.pipe_name(uuid.uuid4().hex)))
        self.client=QLocalSocket()
        self.client.connectToServer(self.server.serverName())
        self.assertTrue(self.client.waitForConnected(500))
        self.server.waitForNewConnection(500)
        self.host=self.server.nextPendingConnection()
        self.assertIsNotNone(self.host)

    def tearDown(self):
        self.client.abort()
        self.host.abort()
        self.server.close()

    def test_windows_peer_and_records(self):
        if sys.platform=='win32':
            self.assertEqual(link.peer_pid(self.client,server=True),os.getpid())
            self.assertEqual(link.peer_pid(self.host,server=False),os.getpid())
        self.assertTrue(link.write(self.client,log='日常\n咖啡'))
        self.assertTrue(link.write(self.client,queue='排队 2'))
        frames=[]
        def received():
            frames.extend(link.packets(self.host))
            return len(frames)>=2
        self.assertTrue(wait_for(received,1000))
        self.assertEqual(frames,[{'log':'日常\n咖啡'},{'queue':'排队 2'}])
        self.assertFalse(link.write(self.client,log='X'*link.LIMIT))

    def test_task_only_and_volatile_choices(self):
        p=Mock()
        values=dict(cafe_claim=False,vine_claim=False)
        p.suite.plans.temporary.return_value=values
        p.daily_exit.isChecked.return_value=True
        for key in ('coffee','vine','advice','queue','resume','hotel','daily','trigger'):
            request=link.snapshot(p,key)
            self.assertEqual(request['daily_exit'],key=='daily')
            action=link.apply_request(p,request)
            p.suite.plans.restore_temporary.assert_called_with(values)
            self.assertTrue(callable(action))
        with self.assertRaises(ValueError):link.snapshot(p,'exec')
        with self.assertRaises(ValueError):link.apply_request(p,dict(request,temporary={}))
        with self.assertRaises(ValueError):link.pipe_name('../wrong')

    def test_only_the_matching_manager_command_can_forward_exit(self):
        host,guest=Mock(),Mock()
        host.suite.plans.temporary.return_value={'cafe_claim':False}
        for n,task in ((1,'daily'),(3,'hotel')):
            host.manager_close_task=task
            with patch.object(sys,'argv',['app.py','-t',str(n),'-e']):
                payload=link.snapshot(host,'command')
            self.assertNotIn('manager_close_task',link.snapshot(host,task))
            self.assertEqual(payload['manager_close_task'],task)
            self.assertTrue(link.write(self.client,start=payload))
            self.assertTrue(wait_for(lambda:self.host.bytesAvailable(),1000))
            received=next(iter(link.packets(self.host)))['start']
            link.apply_request(guest,received)()
            self.assertEqual(guest.manager_close_task,task)
            self.assertEqual(guest.suite.command.call_args.args[0].task,task)
            for args in (['-t',str(n)],['-t','5','-e'],['-t','4','-e'],['-t','1','--close-game','-e']):
                with self.assertRaises(ValueError):
                    link.apply_request(guest,dict(payload,args=args))
            with self.assertRaises(ValueError):
                link.apply_request(guest,dict(payload,manager_close_task='hotel' if n==1 else 'daily'))
            del payload['manager_close_task']
            link.apply_request(guest,payload)
            self.assertEqual(guest.manager_close_task,'')

    def test_guest_waits_for_exit_with_heartbeat_and_cancels_on_disconnect(self):
        panel=Mock()
        panel.suite.running=False
        panel.suite.busy.return_value=False
        panel.suite.command_result=''
        panel.child_mode=False
        panel.status.text.return_value='已退房并返回大世界'
        panel.queue_pill.isHidden.return_value=True
        panel.entering=panel.running=panel.brewing=False
        panel._child_game=None
        guest=Executor.__new__(Executor)
        guest.p=panel
        guest.ending=False
        guest.started=True
        guest.task='command'
        guest.socket=self.client
        guest.valid=Mock(return_value=True)
        guest.timer=Mock()
        guest.capture_sample=Mock(return_value={})
        guest.last=None
        with patch('managed_session.closing',return_value=True),patch('child_link.write') as send:
            guest.tick()
            self.assertFalse(guest.ending)
            self.assertEqual(send.call_args.kwargs['status'],panel.status.text())
            guest.valid.return_value=False
            send.return_value=False
            with patch('PySide6.QtCore.QCoreApplication.quit'):
                guest.tick()
            self.assertTrue(guest.ending)
            panel._manager_exit.stop.set.assert_called_once()

    def test_stop_while_login_and_late_callback(self):
        p=QObject()
        p.pages={}
        p.session=''
        p.daily=Mock()
        p.config_warning=''
        p.config_write_blocked=False
        p.suite=Mock(running=False,temporary_plan=False)
        p.suite.j.rotation=None
        p.suite.busy.return_value=False
        p.worker=Mock(probe=False)
        p.updates=Mock(installing=False)
        p.save_config=p.refresh_window=p.refresh_power=Mock()
        c=child_control.Control(p)
        c.status=Mock()
        with patch('child_desktop.ensure_connected') as connect:
            self.assertTrue(c.start('coffee'))
            previous=c.run
            c.stop()
            connect.call_args.args[1](2)
            c.on_launch(previous,321,'')
        self.assertFalse(c.active)
        self.assertIsNone(c.server)
        self.assertFalse(c.sent)

    def test_wrong_child_pid_never_dispatches(self):
        p=QObject()
        c=child_control.Control(p)
        c.pipe=self.host
        c.pid=123
        c.child=2
        c.sent=c.stopping=False
        c.finish=Mock()
        with patch('child_desktop.windows'),patch.object(link,'peer_pid',return_value=999):
            c.dispatch()
        c.finish.assert_called_once()
        self.assertFalse(c.sent)

    def test_cancellation_precedes_deferred_game_start(self):
        p=QObject()
        p.config_warning=''
        api=SimpleNamespace(current_session_id=lambda:2,session_state=lambda sid:'Active')
        guest=Executor(p,self.client,api)
        guest.timer.stop()
        self.client.disconnected.disconnect()
        guest.stop=Mock(side_effect=lambda:setattr(guest,'ending',True))
        guest.prepare=Mock(wraps=guest.prepare)
        with patch.object(link,'apply_request'),patch('child_game.ensure_game') as start:
            self.host.write(b'{"start":{"task":"coffee"}}\n{"stop":true}\n')
            self.host.flush()
            self.assertTrue(wait_for(lambda:guest.ending,1000))
            self.app.processEvents()
            guest.stop.assert_called_once()
            start.assert_not_called()

    def test_lost_heartbeat_stops_even_during_preparation(self):
        p=QObject()
        p.suite=Mock()
        guest=Executor(p,self.client,Mock())
        guest.timer.stop()
        self.client.disconnected.disconnect()
        guest.stop=Mock()
        guest.deadline=0
        guest.tick()
        guest.stop.assert_called_once()

    def test_actual_guest_counters_are_separate_from_zero_host_capture(self):
        from diagnostics import with_child_capture
        p=QObject()
        p.suite=Mock()
        p.daily=Mock()
        c=child_control.Control(p)
        p.child_control=c
        c.pipe=self.host
        c.pipe.readyRead.connect(c.read)
        c.sent=c.stopping=True
        c.run='current'
        c.task='daily'
        c.finish=Mock()
        sample=dict(frames=91,backend='WGC',window={'width':1920,'height':1080,'hwnd':999},
                    rejected={'black':2,'file':'private'},events=['private'],extra='private')
        self.assertTrue(link.write(self.client,done='stopped',capture=sample))
        self.assertTrue(wait_for(lambda:c.finish.called,1000))
        c.run=''
        host={'frames':0}
        result=with_child_capture(p,host)
        self.assertEqual(host,{'frames':0})
        self.assertFalse(result['child']['active'])
        self.assertEqual(result['child']['frames'],91)
        self.assertEqual(result['child']['task'],'daily')
        self.assertEqual(result['child']['window'],{'width':1920,'height':1080})
        self.assertNotIn('private',str(result))
        self.assertNotIn('hwnd',str(result))

    def test_capture_snapshot_is_optional_bounded_and_final_is_fresh(self):
        p=QObject()
        guest=Executor(p,self.client,Mock())
        guest.timer.stop()
        self.client.disconnected.disconnect()
        with patch('screen.CAPTURE_HEALTH.snapshot',side_effect=[
                dict(frames=10,events=['private'],backend='private',window={'dpi':True}),
                dict(frames=15),RuntimeError('private')]) as snapshot:
            sample=guest.capture_sample()
            self.assertEqual(sample['capture']['frames'],10)
            self.assertNotIn('private',str(sample))
            self.assertNotIn('dpi',str(sample))
            self.assertEqual(guest.capture_sample(),{})
            self.assertEqual(guest.capture_sample(final=True)['capture']['frames'],15)
            self.assertEqual(guest.capture_sample(final=True),{})
            self.assertEqual(snapshot.call_count,3)
        for invalid in [None,{},False,{'frames':-1},{'frames':'private'},{'frames':True}]:
            self.assertEqual(link.capture_counters(invalid),{})
