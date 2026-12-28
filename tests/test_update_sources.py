"""Offline tests of manual Mirror selection. No personal config or network."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs

import update_sources as sources
from update_sources import pu


class ProgressTest(unittest.TestCase):
    def test_speed_stalls_and_starts_fresh_on_retry(self):
        now = 0
        meter = sources.DownloadProgress(lambda: now)
        self.assertEqual(meter.snapshot(), ('connecting', 0, 0, None))
        meter.begin(3_000_000_000)
        meter.received(500_000)
        now = .25
        self.assertEqual(meter.snapshot(), ('downloading', 500_000, 3_000_000_000, 2_000_000))
        now = 2.25
        self.assertEqual(meter.snapshot()[-1], 0)
        meter.begin()
        self.assertEqual(meter.snapshot(), ('downloading', 0, 0, None))
        meter.received(128)
        now += .5
        self.assertEqual(meter.snapshot()[-1], 256)
        meter.verifying()
        self.assertEqual(meter.snapshot(), ('verifying', 128, 0, None))

    def test_real_pyappify_download_only_counts_payload_and_keeps_hash_check(self):
        data = b'a' * (pu.CHUNK + 23)
        digest = hashlib.sha256(data).hexdigest()
        for length, valid in ((len(data), True), (0, True), (len(data), False)):
            with self.subTest(length=length, valid=valid), tempfile.TemporaryDirectory() as tmp:
                meter = sources.DownloadProgress()
                meta, body = io.BytesIO(b'{}'), io.BytesIO(data)
                body.headers = {'Content-Length': str(length)} if length else {}
                target = Path(tmp, 'update.zip')
                cancel = threading.Event()
                def fetch(*args):
                    self.assertEqual(pu._get_json('metadata', 1), {})
                    self.assertEqual(meter.snapshot()[0], 'connecting')
                    return pu._download('payload', str(target), digest if valid else '0'*64,
                                        1, cancel, pu.get_logger())
                with patch.object(pu, '_open', side_effect=[meta, body]) as original, \
                     patch.object(sources, '_download', fetch), \
                     patch.object(sources.update_proxy, 'load', side_effect=AssertionError):
                    if valid:
                        sources.download('v1', 1, cancel, 'mirrorchyan', progress=meter)
                        self.assertEqual(target.read_bytes(), data)
                    else:
                        with self.assertRaises(pu.PackageUpdateError):
                            sources.download('v1', 1, cancel, 'mirrorchyan', progress=meter)
                        self.assertFalse(target.exists())
                        self.assertFalse(target.with_suffix('.zip.part').exists())
                    self.assertIs(pu._open, original)
                    self.assertEqual(original.call_count, 2)
                self.assertTrue(meta.closed and body.closed)
                self.assertEqual(meter.snapshot(), ('verifying', len(data), length, None))

    def test_parallel_ranges_count_only_missing_bytes_and_restore_on_failure(self):
        meter = sources.DownloadProgress()
        cancel = threading.Event()
        ranges = pu.package_range
        original = ranges.RemoteFile
        def stream(remote, start, end):
            response = io.BytesIO(b'x'*(end-start))
            response.headers = {'Content-Range': f'bytes {start}-{end-1}/1000'}
            response.status = 206
            return response
        def plan(*args, **kwargs):
            remote = ranges.RemoteFile('unused', 1000, 1, 'test', cancel)
            other = ranges.RemoteFile('unused', 1000, 1, 'test', threading.Event())
            try:
                other.prefetch([(0, 30)])
                self.assertEqual(meter.snapshot()[1:3], (0, 0))
                remote.prefetch([(960, 1000)])
                self.assertEqual(meter.snapshot()[1:3], (40, 0))
                remote.prefetch([(0, 20), (60, 70), (200, 220), (965, 990)], ranges.WORKERS)
                self.assertEqual(meter.snapshot(), ('verifying', 90, 90, None))
                raise InterruptedError
            finally:
                remote.close()
                other.close()
        with patch.object(original, '_open', stream), patch.object(pu, 'update_to_version', plan), \
             patch.object(sources, 'selected', return_value=''), \
             patch.object(sources.update_proxy, 'load', return_value=('default', '')), \
             self.assertRaises(InterruptedError):
            sources.download('v1', 1, cancel, progress=meter)
        self.assertIs(ranges.RemoteFile, original)
        self.assertFalse(sources._download_lock.locked())


class Sources(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(pu,'find_app_dir',return_value=tmp))
        self.enterContext(patch.dict('os.environ',{pu.CDK_ENV:'',pu.SOURCE_ENV:''}))
        self.enterContext(patch.object(sources.pyappify,'is_package_install',return_value=True))
        self.open = self.enterContext(patch.object(pu,'_open'))
        self.auto = self.enterContext(patch.object(pu,'update_to_version'))
        self.cancel = threading.Event()
        self.meta = dict(version='v0.2.10', app='ok-sp', profile='Standard', platform='win32',
                         format=1, index_name='update.json',
                         update={'sources':[dict(type='mirrorchyan',rid='ok-sp'),
                                             dict(type='github',repo='Els00Qan/ok-sp')]})
        Path(tmp,pu.PACKAGE_FILE).write_text(json.dumps(self.meta),encoding='utf8')
        pu.set_update_source('mirrorchyan')

    def reply(self,code=0,**data):
        self.open.return_value = io.BytesIO(json.dumps(
            dict(code=code,msg='do not display credentials',data=data)).encode())

    def download(self,source=None):
        return sources.download('v0.2.11',5,self.cancel,source)

    def test_no_secret_needed_for_check_but_cannot_download_without_key(self):
        self.reply(version_name='v0.2.11')
        self.assertEqual(sources.versions(False,5,self.cancel)[0]['version'],'v0.2.11')
        query=parse_qs(urlsplit(self.open.call_args.args[0]).query,keep_blank_values=True)
        self.assertEqual(query['cdk'],[''])
        self.assertNotIn('os',query)
        self.assertNotIn('arch',query)
        with self.assertRaisesRegex(sources.MirrorUnavailable,'尚未填写'):
            self.download()
        self.open.assert_called_once()
        self.auto.assert_not_called()

    def test_bad_key_or_network_does_not_switch_or_expose_credentials(self):
        pu.set_mirrorchyan_cdk('dummy')
        for code in (7001,7002,7003,7004,7005,8001,8009):
            self.reply(code)
            with self.assertRaisesRegex(sources.MirrorUnavailable,str(code)) as caught:
                self.download()
            self.assertNotIn('credentials',str(caught.exception))
        self.open.side_effect=TimeoutError('cdk=dummy')
        with self.assertRaises(sources.MirrorUnavailable) as caught:
            self.download()
        self.assertNotIn('dummy',str(caught.exception))
        self.auto.assert_not_called()
        self.assertEqual(self.open.call_count,8)

    def test_mirror_only_for_exact_version_valid_https_and_sha256(self):
        pu.set_mirrorchyan_cdk('dummy')
        data=dict(version_name='v0.2.11',url='https://example.invalid/file',sha256='a'*64)
        with patch.object(sources,'stage_full') as stage:
            for change in [dict(version_name='v0.2.12'),dict(url=None),dict(sha256=''),
                           dict(url='http://example.invalid/file'),dict(update_type='incremental')]:
                self.reply(**dict(data,**change))
                with self.assertRaises(sources.MirrorUnavailable):
                    self.download()
            stage.assert_not_called()
            self.reply(**data)
            self.download()
            stage.assert_called_once()
        self.auto.assert_not_called()

    def test_github_once_never_sends_key_or_changes_source(self):
        pu.set_mirrorchyan_cdk('dummy')
        index=dict(self.meta,version='v0.2.11',full=dict(file='test.zip',sha256='a'*64))
        with patch.object(pu,'_get_json',return_value=index),patch.object(sources,'stage_full') as stage:
            self.download('github')
            self.assertEqual(urlsplit(stage.call_args.args[4]).hostname,'github.com')
        self.assertEqual(sources.selected(),'mirrorchyan')
        self.open.assert_not_called()
        self.auto.assert_not_called()

    def test_auto_preserves_pyappify_fallback(self):
        pu.set_update_source('')
        self.download()
        self.auto.assert_called_once_with('v0.2.11',timeout=5,exit_event=self.cancel,start=False)

    def test_cancellation_before_request(self):
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            self.download()
        self.open.assert_not_called()
