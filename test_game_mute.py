"""Unit tests for PID-scoped background game muting (no real audio devices)."""
import ctypes
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import game_mute


class FakeSession:
    def __init__(self,backend,state):
        self.backend=backend
        self.state=state
        self.pid=state.pid
        self.key=state.key
        self.released=False

    @property
    def muted(self):
        if self.released:raise AssertionError('released session used')
        if self.state.fail_next_get:
            self.state.fail_next_get=False
            raise RuntimeError('get failed')
        return self.state.muted

    def set_mute(self,mute):
        if self.released:raise AssertionError('released session used')
        mute=bool(mute)
        self.backend.set_calls.append((self.state.key,mute))
        if self.state.fail_next_set:
            self.state.fail_next_set=False
            raise RuntimeError('set failed')
        if self.state.fail_set:raise RuntimeError('set failed')
        self.state.muted=mute

    def release(self):
        if self.released:raise AssertionError('double release')
        self.released=True


class FakeBackend:
    def __init__(self):
        self.states=[]
        self.created=[]
        self.set_calls=[]
        self.fail_sessions=False
        self.closed=0

    def add(self,pid,key,muted=False):
        state=SimpleNamespace(pid=pid,key=key,muted=muted,fail_next_set=False,
                              fail_set=False,fail_next_get=False)
        self.states.append(state)
        return state

    def sessions(self,pid):
        if self.fail_sessions:raise RuntimeError('enum failed')
        result=[]
        for state in self.states:
            if state.pid==pid:
                proxy=FakeSession(self,state)
                result.append(proxy)
                self.created.append(proxy)
        return result

    def close(self):
        self.closed+=1


class GameMuteBehavior(unittest.TestCase):
    def assert_released(self,backend):
        self.assertTrue(all(proxy.released for proxy in backend.created))

    def test_switch_outputs_and_retry_only_owned_instance(self):
        backend=FakeBackend()
        speaker=backend.add(100,'speaker')
        gm=game_mute.GameMute(backend)
        gm.tick(100,True)
        backend.states.remove(speaker)
        headset=backend.add(100,'headset')
        original=backend.add(100,'original',muted=True)
        gm.tick(100,True)
        self.assertTrue(headset.muted)
        speaker.fail_next_set=True
        gm.tick(100,False)
        self.assertTrue(speaker.muted)
        self.assertFalse(headset.muted)
        gm.tick(100,False)
        backend.states.append(speaker)
        gm.tick(100,False)
        self.assertFalse(speaker.muted)
        self.assertTrue(original.muted)
        self.assert_released(backend)

    def test_rebind_before_failed_restore_retries(self):
        backend=FakeBackend()
        game=backend.add(100,'game')
        unrelated=backend.add(200,'game',muted=True)
        gm=game_mute.GameMute(backend)
        gm.tick(100,True)
        game.fail_next_get=True
        gm.tick(100,False)
        gm.tick(100,True)
        self.assertTrue(game.muted)
        gm.close()
        self.assertFalse(game.muted)
        self.assertTrue(unrelated.muted)
        self.assertEqual(backend.set_calls,[('game',True),('game',False)])
        self.assert_released(backend)

    def test_mutes_only_target_pid_and_restores_on_mute_false(self):
        backend=FakeBackend()
        a=backend.add(100,'game-a')
        b=backend.add(100,'game-b')
        other=backend.add(200,'other')
        gm=game_mute.GameMute(backend)
        gm.tick(100,True)
        self.assertTrue(a.muted and b.muted)
        self.assertFalse(other.muted)
        self.assertEqual(backend.set_calls,[('game-a',True),('game-b',True)])
        gm.tick(100,True)
        self.assertEqual(backend.set_calls,[('game-a',True),('game-b',True)])
        gm.tick(100,False)
        self.assertFalse(a.muted or b.muted or other.muted)
        self.assertEqual(backend.set_calls,
                         [('game-a',True),('game-b',True),('game-a',False),('game-b',False)])
        gm.tick(100,False)
        self.assert_released(backend)
        self.assertEqual(backend.set_calls[-2:],[('game-a',False),('game-b',False)])
        gm.close()
        self.assertEqual(backend.closed,1)

    def test_original_mute_is_kept_and_not_adopted(self):
        backend=FakeBackend()
        already=backend.add(100,'already',muted=True)
        free=backend.add(100,'free')
        gm=game_mute.GameMute(backend)
        gm.tick(100,True)
        self.assertTrue(already.muted)
        self.assertTrue(free.muted)
        self.assertEqual(backend.set_calls,[('free',True)])
        already.muted=False
        gm.tick(100,True)
        self.assertFalse(already.muted)
        self.assertEqual([call for call in backend.set_calls if call[0]=='already'],[])
        gm.tick(0,True)
        self.assertFalse(already.muted)
        self.assertFalse(free.muted)
        self.assertEqual([call for call in backend.set_calls if call[0]=='already'],[])
        self.assert_released(backend)

    def test_user_unmute_is_not_overridden(self):
        backend=FakeBackend()
        a=backend.add(100,'a')
        b=backend.add(100,'b')
        gm=game_mute.GameMute(backend)
        gm.tick(100,True)
        a.muted=False
        gm.tick(100,True)
        gm.tick(100,True)
        self.assertFalse(a.muted)
        self.assertTrue(b.muted)
        self.assertEqual([call for call in backend.set_calls if call[0]=='a'],[('a',True)])
        gm.tick(100,False)
        self.assertFalse(a.muted or b.muted)
        self.assertEqual([call for call in backend.set_calls if call[0]=='a'],[('a',True)])
        self.assert_released(backend)

    def test_pid_change_restores_previous_target(self):
        backend=FakeBackend()
        a=backend.add(100,'a')
        b=backend.add(200,'b')
        gm=game_mute.GameMute(backend)
        gm.tick(100,True)
        gm.tick(200,True)
        self.assertFalse(a.muted)
        self.assertTrue(b.muted)
        self.assertEqual(backend.set_calls,[('a',True),('a',False),('b',True)])
        gm.close()
        self.assertFalse(b.muted)
        self.assertEqual(backend.closed,1)
        self.assert_released(backend)

    def test_invalid_pid_restores_and_close_is_idempotent(self):
        backend=FakeBackend()
        a=backend.add(100,'a')
        gm=game_mute.GameMute(backend)
        gm.tick(100,True)
        gm.tick(-1,True)
        self.assertFalse(a.muted)
        gm.tick(100,True)
        gm.tick('bad',True)
        self.assertFalse(a.muted)
        gm.tick(100.1,True)
        self.assertFalse(a.muted)
        gm.close()
        gm.close()
        gm.tick(100,True)
        self.assertEqual(backend.closed,1)
        self.assert_released(backend)

    def test_errors_do_not_escape_or_leak_sessions(self):
        backend=FakeBackend()
        bad=backend.add(100,'bad')
        bad.fail_set=True
        good=backend.add(100,'good')
        gm=game_mute.GameMute(backend)
        with self.assertLogs(level='DEBUG') as logs:
            gm.tick(100,True)
        self.assertFalse(bad.muted)
        self.assertTrue(good.muted)
        self.assertEqual(backend.set_calls,[('bad',True),('good',True)])
        self.assertTrue(all(proxy.released for proxy in backend.created if proxy.key=='bad'))
        backend.fail_sessions=True
        gm.tick(100,True)
        self.assertTrue(good.muted)
        backend.fail_sessions=False
        good.fail_next_set=True
        gm.close()
        self.assertFalse(good.muted)
        self.assertEqual(backend.closed,1)
        self.assert_released(backend)
        self.assertTrue(any('静音' in line or '恢复' in line for line in logs.output))

    def test_get_error_on_tracked_session_keeps_restore_path(self):
        backend=FakeBackend()
        a=backend.add(100,'a')
        gm=game_mute.GameMute(backend)
        gm.tick(100,True)
        a.fail_next_get=True
        with self.assertLogs(level='DEBUG'):
            gm.tick(100,True)
        self.assertTrue(a.muted)
        gm.tick(100,False)
        self.assertFalse(a.muted)
        self.assert_released(backend)


class CoreAudioVtable(unittest.TestCase):
    def test_one_disconnected_device_or_session_does_not_block_others(self):
        backend=game_mute._CoreAudio()
        def collect(handle,index,pid,result):
            if index==0:raise OSError("session disconnected")
            result.append((handle,index,pid))
        with patch.object(game_mute.os,'name','nt'),patch.object(game_mute,'_release'), \
             patch.object(backend,'_ensure'),patch.object(backend,'_create_enumerator',return_value=1), \
             patch.object(backend,'_endpoints',return_value=2),patch.object(backend,'_count',return_value=2), \
             patch.object(backend,'_item',side_effect=[OSError("unplugged"),3]), \
             patch.object(backend,'_manager',return_value=4),patch.object(backend,'_session_enum',return_value=5), \
             patch.object(backend,'_collect',collect):
            self.assertEqual(backend.sessions(42),[(5,1,42)])

    def test_shared_process_session_with_matching_pid_is_not_muted(self):
        backend=game_mute._CoreAudio()
        def invoke(ptr,index,restype,types,args):
            if index==4:
                args[1]._obj.value=101
                return 0
            self.assertEqual(index,14)
            args[0]._obj.value=42
            return 0x0889000D
        result=[]
        with patch.object(game_mute,'_release'),patch.object(game_mute,'_com_call',invoke), \
             patch.object(game_mute,'_query_interface',return_value=10) as query:
            backend._collect(1,0,42,result)
        self.assertFalse(result)
        query.assert_called_once()

    def test_session_uses_volume_slots_and_releases_once(self):
        state={'muted':False,'calls':[],'released':0}
        def set_mute(_this,mute,_event):
            state['muted']=bool(mute)
            state['calls'].append(bool(mute))
            return 0
        def get_mute(_this,out):
            out[0]=state['muted']
            return 0
        def release(_this):
            state['released']+=1
            return 0
        callbacks=[
            game_mute._FUNCTYPE(game_mute.HRESULT,ctypes.c_void_p,game_mute.BOOL,ctypes.c_void_p)(set_mute),
            game_mute._FUNCTYPE(game_mute.HRESULT,ctypes.c_void_p,ctypes.POINTER(game_mute.BOOL))(get_mute),
            game_mute._FUNCTYPE(ctypes.c_ulong,ctypes.c_void_p)(release),
        ]
        slots=(ctypes.c_void_p*7)()
        slots[5]=ctypes.cast(callbacks[0],ctypes.c_void_p).value
        slots[6]=ctypes.cast(callbacks[1],ctypes.c_void_p).value
        slots[2]=ctypes.cast(callbacks[2],ctypes.c_void_p).value
        class Obj(ctypes.Structure):
            _fields_=[('vtbl',ctypes.c_void_p)]
        obj=Obj(ctypes.addressof(slots))
        session=game_mute._Session(7,'key',ctypes.addressof(obj))
        self.assertEqual(session.pid,7)
        self.assertFalse(session.muted)
        session.set_mute(True)
        self.assertTrue(session.muted)
        self.assertEqual(state['calls'],[True])
        session.release()
        session.release()
        self.assertEqual(state['released'],1)
        self.assertEqual(obj.vtbl,ctypes.addressof(slots))


if __name__=='__main__':unittest.main()
