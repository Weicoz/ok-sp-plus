"""Diagnostic archive: complete log, redaction, and no screenshots by default."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from diagnostics import build_diagnostics, log_tail, redact, redact_text


class DiagnosticArchive(unittest.TestCase):
    def setUp(self):
        base=tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root=Path(base.name)
        self.logs=self.root/'runtime'
        self.logs.mkdir()
        (self.logs/'assistant.log').write_text(
            '2026-12-18 ok:app path D:\\Users\\Alice\\ok-sp\n2026-12-18 board ready\n',
            encoding='utf8')
        self.dest=self.root/'OK-SP-diagnostics.zip'
        self.cfg={'theme':'dark','launcher_path':'D:\\Games\\Silver Palace\\Launcher.exe',
                  'token':'topsecret','daily_name':'实战锻炼',
                  'nested':{'account':'alice-account','retries':2}}
        self.state={'status':'后台运行 · WGC · D:\\Users\\Alice\\preview / 1280 × 720',
                    'running':True,'worker':{'live':True,'preparing':False}}
        self.events=['12:00:00 打开 D:\\Users\\Alice\\file.txt','12:00:01 完成']
        self.health={'session':2,'backend':'WGC','failures':{'WGC':1}}
        self.replay=[{'seq':1,'kind':'state','label':'走 D:\\Users\\Alice\\map'},
                     {'seq':2,'kind':'input','result':'unknown','move':'click'}]

    def build(self):
        return build_diagnostics(self.dest,logs_dir=self.logs,cfg=self.cfg,events=self.events,
                                 state=self.state,health=self.health,replay=self.replay,
                                 version='0.2.5')

    def test_archive_has_log_state_health_and_redacted_config(self):
        path=self.build()
        self.assertEqual(path,self.dest)
        with zipfile.ZipFile(path) as archive:
            names=set(archive.namelist())
            self.assertEqual(names,{'assistant.log','ui-events.txt','config-redacted.json',
                                    'capture-health.json','environment.json','operation-events.jsonl',
                                    'manifest.json','README.txt'})
            self.assertFalse(any('frame' in n or n.endswith('.png') for n in names))
            manifest=json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'],'0.2.5')
            self.assertEqual(manifest['capture']['backend'],'WGC')
            self.assertIn('<path>',manifest['state']['status'])
            self.assertNotIn('Alice',manifest['state']['status'])
            cfg=json.loads(archive.read('config-redacted.json'))
            self.assertEqual(cfg['launcher_path'],'<redacted>')
            self.assertEqual(cfg['token'],'<redacted>')
            self.assertEqual(cfg['nested']['account'],'<redacted>')
            self.assertEqual(cfg['nested']['retries'],2)
            self.assertEqual(cfg['daily_name'],'实战锻炼')
            text=archive.read('assistant.log').decode('utf8')
            self.assertIn('<path>',text)
            self.assertNotIn('Alice',text)
            self.assertIn('board ready',text)
            events=archive.read('ui-events.txt').decode('utf8').splitlines()
            self.assertEqual(events,['12:00:00 打开 <path>','12:00:01 完成'])
            self.assertIn('No screenshots',archive.read('README.txt').decode('utf8'))
            replay=[json.loads(line) for line in archive.read('operation-events.jsonl').decode('utf8').splitlines()]
            self.assertEqual(replay[0]['seq'],1)
            self.assertEqual(replay[0]['label'],'走 <path>')
            self.assertEqual(manifest['replay']['records'],2)
            self.assertEqual(manifest['replay']['unknown_inputs'],1)

    def test_log_tail_marks_truncation(self):
        path=self.root/'big.log'
        path.write_text('HEAD-'+('x'*200)+'-END',encoding='utf8')
        text=log_tail(path,limit=20)
        self.assertTrue(text.startswith('[... earlier log lines omitted ...]'))
        self.assertTrue(text.endswith('-END'))
        self.assertNotIn('HEAD',text)

    def test_redaction_handles_unc_and_windows_paths(self):
        text=redact_text(r'path \\?\D:\ok\working\x and C:\Users\Bob\file.txt')
        self.assertNotIn('Bob',text)
        self.assertNotIn('D:\\ok',text)
        self.assertEqual(redact({'launcher_path':'x','theme':'dark'})['launcher_path'],'<redacted>')


if __name__=='__main__':
    unittest.main()
