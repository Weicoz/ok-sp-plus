import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import monthly_ledger as ledger


class LedgerTests(unittest.TestCase):
    def test_refresh_and_invalid_receipts(self):
        uid='1000000001'
        before=datetime(2026,12,22,3,59,59).timestamp()
        after=datetime(2026,12,22,4).timestamp()
        with TemporaryDirectory() as d,patch.object(ledger,'ACCOUNTS',Path(d)):
            for invalid in ('','default','../x','123',None):
                ledger.mark(invalid,before)
                self.assertTrue(ledger.needs_check(invalid))
            self.assertFalse(list(Path(d).iterdir()))
            ledger.mark(uid,before)
            with patch.object(ledger.time,'time',return_value=before):
                self.assertFalse(ledger.needs_check(uid))
            with patch.object(ledger.time,'time',return_value=after):
                self.assertTrue(ledger.needs_check(uid))
            for content in ('{','[]','{"processed_at": "bad"}','{"processed_at": 1e300}'):
                (Path(d)/uid/'monthly.json').write_text(content,encoding='utf8')
                self.assertTrue(ledger.needs_check(uid))
            with patch.object(ledger,'atomic_write_text',side_effect=OSError):
                ledger.mark(uid,after)
            self.assertTrue(ledger.needs_check(uid))
