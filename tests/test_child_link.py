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
