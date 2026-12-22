"""Operation journal/replay format tests."""
import json
import tempfile
import unittest
from pathlib import Path

from replay import Journal, load_jsonl, summarize, to_jsonl


class ReplayJournal(unittest.TestCase):
    def test_ring_sequence_and_roundtrip(self):
        j=Journal(limit=2)
        j.add('state',label='等待剧情控件')
        j.add('input',move='click',result='unknown')
        j.add('error',message='bad D:\\Users\\Alice\\file')
        rows=j.snapshot()
        self.assertEqual([r['seq'] for r in rows],[2,3])
        self.assertEqual(j.summary()['kinds'],{'input':1,'error':1})
        text=to_jsonl(rows)
        self.assertNotIn('Alice',text)
        loaded=load_jsonl(text)
        self.assertEqual(loaded[:1],rows[:1])
        self.assertEqual(loaded[1]['message'],'bad <path>')
        self.assertEqual(summarize(rows)['unknown_inputs'],1)
        with tempfile.TemporaryDirectory() as base:
            path=Path(base)/'operations.jsonl'
            path.write_text(text,encoding='utf8')
            self.assertEqual(load_jsonl(path),loaded)

    def test_rejects_bad_sequence_or_json(self):
        with self.assertRaises(ValueError):
            load_jsonl('{"seq":2,"kind":"state"}\n{"seq":2,"kind":"state"}')
        with self.assertRaises(ValueError):
            load_jsonl('not json')
        with self.assertRaises(ValueError):
            load_jsonl('{"seq":1}')


if __name__=='__main__':
    unittest.main()
