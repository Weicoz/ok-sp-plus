"""Offline tests of manual Mirror selection. No personal config or network."""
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
