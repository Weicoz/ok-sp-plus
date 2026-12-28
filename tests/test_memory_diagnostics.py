"""Process-only resource diagnostics, driven entirely by a fake clock and local frames."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import weakref
import zipfile

import numpy as np

import diagnostics as diag


class Samples(unittest.TestCase):
    def setUp(self):
        self.history=diag.MemoryHistory()
        self.enterContext(patch.object(diag,'memory_samples',self.history))
        self.t=100.
        self.enterContext(patch.object(diag,'monotonic',side_effect=lambda:self.t))
        self.read=self.enterContext(patch.object(diag,'process_resources',return_value={'rss_mib':2.0}))

    def rows(self):
        return self.history.snapshot()['samples']

    def test_throttle_and_post_stop_measurements_with_no_thread(self):
        span=diag.MemorySpan('worker')
        with patch('threading.Thread.start',side_effect=AssertionError('sampling must not spawn threads')):
            span.begin(cfg={'hotel':True})
            for _ in range(5000):span.frame()
            self.assertEqual(self.read.call_count,2)
            for delta in (10,69,70,74):
                self.t=100.+delta
                span.frame()
            span.close()
            for _ in range(100):
                span.close()
                self.history.idle()
            self.assertEqual(self.read.call_count,5)
            for delta in (4.9,5,5.1,11,30,180):
                self.t=174.+delta
                self.history.idle()
        rows=self.rows()
        self.assertEqual([r['stage'] for r in rows],
                         ['start','first','warm','loop','stop','after_stop','after_stop'])
        self.assertEqual(rows[-1]['frames'],5004)
        self.assertEqual([r['idle_s'] for r in rows[-2:]],[5,30])
        self.assertEqual({r['task'] for r in rows},{'hotel'})

    def test_overlap_and_new_capture_cancel_old_recovery(self):
        worker=diag.MemorySpan('worker')
        cap=diag.MemorySpan('capture')
        worker.begin()
        cap.begin(backend='WGC')
        cap.close()
        self.t+=30
        self.history.idle()
        worker.close()
        self.t+=4
        cap.begin()
        self.t+=50
        self.assertFalse(any(r['stage']=='after_stop' for r in self.rows()))
        cap.close()
        self.t+=40
        self.assertEqual(self.rows()[-1]['idle_s'],40)
        self.assertEqual(self.rows()[-1]['session'],3)

    def test_bounded_rows_and_no_user_names_or_pixels_in_export(self):
        cap=diag.MemorySpan('capture')
        a=np.zeros((50,100),np.uint8)
        ref=weakref.ref(a)
        with patch.object(diag,'current_thread',return_value=SimpleNamespace(name='SecretName')):
            for _ in range(150):
                cap.begin(backend='SecretWindowTitle')
                cap.frame(thumb=a)
                cap.close()
        a=None
        self.assertIsNone(ref())
        self.t+=31
        with tempfile.TemporaryDirectory() as d:
            path=diag.build_diagnostics(Path(d)/'diagnostics.zip',logs_dir=d,cfg={})
            with zipfile.ZipFile(path) as archive:
                memory=json.loads(archive.read('manifest.json'))['memory']
        self.assertNotIn('Secret',json.dumps(memory))
        self.assertEqual(len(memory['samples']),memory['limit'])
        self.assertEqual(memory['active'],0)
        self.assertEqual(memory['samples'][-1]['stage'],'after_stop')
        self.assertEqual(memory['samples'][-3]['thumbnail_kib'],4)

    def test_worker_quota_pair_released_before_waiting_for_restart(self):
        import worker as w
        refs=[]
        class Camera:
            def close(self):pass
            def grab(self,h):
                frame=np.full((1080,1920,3),17,np.uint8)
                refs.append(weakref.ref(frame))
                return frame
        ctrl=w.Worker()
        ctrl.probe='weekly_quota'
        idle=[]
        def wait(seconds):
            if seconds==.09:
                idle.extend(ref() is None for ref in refs)
                ctrl.exit.set()
            return ctrl.exit.is_set()
        with (patch('worker.Capture',Camera),patch('worker.is_game',new=lambda *a,**k:(1,2,3)),
              patch('worker.locate',new=lambda:1),patch('worker.read_only',new=lambda h:True),
              patch('worker.w') as win,patch('worker.Vision',new=object),
              patch('daily_vision.weekly_snapshot',new=lambda *a:1),patch.object(ctrl.exit,'wait',new=wait)):
            win.IsIconic.return_value=False
            ctrl.loop()
        self.assertEqual(idle,[True,True])
        self.assertEqual([r['stage'] for r in self.rows()],['start','first','stop'])
        self.assertTrue(all(r['task']=='probe' for r in self.rows()))

    def test_capture_reconnect_makes_bounded_independent_segments(self):
        import screen
        frame=np.full((80,120,3),20,np.uint8)
        class Backend:
            def __init__(self,_):pass
            def close(self):pass
            def get_frame_for_probe(self,timeout):return frame
        cam=screen.Capture(validator=lambda h:True,health=screen.CaptureHealth(),sticky_fallback=True)
        cam.backends=(('WGC',Backend),)
        with (patch('screen.wgc_supported',return_value=True),
              patch('screen.w.GetClientRect',return_value=(0,0,120,80)),
              patch('screen.win32process.GetWindowThreadProcessId',return_value=(1,123)),
              patch('screen.u.GetDpiForWindow',return_value=120),
              patch.object(diag,'current_thread',return_value=SimpleNamespace(name='Coffee'))):
            for _ in range(2):
                np.testing.assert_array_equal(cam.grab(12),frame)
                cam.close()
        self.assertEqual([r['stage'] for r in self.rows()],['start','first','stop']*2)
        self.assertEqual({r['task'] for r in self.rows()},{'vine'})
        self.assertEqual({r['session'] for r in self.rows()},{1,2})


class PortableCounters(unittest.TestCase):
    def test_partial_counters_and_no_expensive_memory_walk(self):
        class Process:
            def memory_info(self):return SimpleNamespace(rss=12*1024*1024)
            def num_handles(self):raise PermissionError()
            def num_fds(self):return 13
        with patch.dict(sys.modules,{'psutil':SimpleNamespace(Process=Process)}):
            values=diag.process_resources()
        self.assertEqual(values['fds'],13)
        self.assertEqual(values['rss_mib'],12)
        self.assertNotIn('handles',values)
        self.assertNotIn('commit_mib',values)

    def test_windows_commit_is_independent_of_rss(self):
        class Process:
            def memory_info(self):return SimpleNamespace(rss=192*1024*1024,private=652*1024*1024)
            def num_handles(self):return 217
        with patch.dict(sys.modules,{'psutil':SimpleNamespace(Process=Process)}):
            values=diag.process_resources()
        self.assertEqual((values['rss_mib'],values['commit_mib'],values['handles']),(192,652,217))

    def test_missing_psutil_does_not_interrupt_capture(self):
        with patch.dict(sys.modules,{'psutil':None}):
            values=diag.process_resources()
        self.assertEqual(set(values),{'python_threads'})
