from dataclasses import asdict,replace
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock,patch

import account_switch
from account_vision import read_uid
import monthly_ledger as ledger
from server_profile import ServerProfile,from_settings,DEFAULT
from training_goals import TrainingGoals


class ProfileTests(TestCase):
    def test_local_defaults_and_global_legacy_path(self):
        self.assertEqual(from_settings({}),DEFAULT)
        saved=from_settings({'launcher_path':'D:/Game/SilverPalaceLauncherGlobal.exe'})
        self.assertTrue(saved.international)
        self.assertEqual(DEFAULT.game_day(datetime(2026,12,22,3,59).timestamp()).day,21)
        self.assertTrue(DEFAULT.rotation_allowed)

    def test_validation_and_round_trip(self):
        profile=ServerProfile('global','Europe',-300,270,6,'1000000001')
        self.assertEqual(from_settings({'server_profile':asdict(profile)}),profile)
        for bad in [dict(channel='bad'),dict(server='../temp'),dict(server='CON.'),
                    dict(offset=841),dict(reset=1440),dict(weekday=-1),dict(uid='1/2'),
                    dict(uid='１２３４５６７８９０'),dict(reset=True),dict(extra=1)]:
            with self.assertRaises(ValueError):from_settings({'server_profile':bad})

    def test_timezone_and_weekly_reset_boundaries(self):
        # Local Monday 04:30 at UTC+05:30 is Sunday 23:00 UTC.
        stamp=datetime(2026,12,20,23,tzinfo=timezone.utc).timestamp()
        profile=ServerProfile('global','test',330,270,0)
        self.assertEqual(profile.game_day(stamp-1).isoformat(),'2026-12-20')
        self.assertEqual(profile.game_day(stamp).isoformat(),'2026-12-21')
        self.assertEqual(profile.week_start(stamp-1),'2026-12-14')
        self.assertEqual(profile.week_start(stamp),'2026-12-21')
        self.assertEqual(replace(profile,weekday=6).week_start(stamp),'2026-12-20')
        self.assertEqual(replace(profile,offset=-300).game_day(stamp).isoformat(),'2026-12-20')
        with patch('server_profile.time.time',return_value=stamp):
            self.assertEqual(TrainingGoals(None,None,server=profile).quota_week,'2026-12-21')

    def test_monthly_and_workspaces_isolate_servers_and_users(self):
        base=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(ledger,'ACCOUNTS',base/'accounts'))
        stamp=datetime(2026,12,20,23,tzinfo=timezone.utc).timestamp()
        uid='1000000001'
        a=ServerProfile('global','Asia',330,270)
        b=replace(a,server='EU')
        self.assertEqual(DEFAULT.workspace(base),base)
        self.assertEqual(len({p.workspace(base) for p in (DEFAULT,a,b,replace(b,uid=uid))}),4)
        ledger.mark(uid,stamp-1,a)
        ledger.mark(uid,stamp-1)
        self.assertTrue((base/'accounts'/uid/'monthly.json').is_file())
        with patch.object(ledger.time,'time',return_value=stamp-1):
            self.assertFalse(ledger.needs_check(uid,a))
            self.assertTrue(ledger.needs_check(uid,b))
            self.assertTrue(ledger.needs_check('1000000002',a))
        with patch.object(ledger.time,'time',return_value=stamp):
            self.assertTrue(ledger.needs_check(uid,a))

    def test_nonstandard_uid_length_must_be_explicit(self):
        uid='123456789012'
        reader=Mock()
        reader.words.return_value=[('UID:'+uid,64,706)]
        self.assertFalse(read_uid(None,reader))
        self.assertEqual(read_uid(None,reader,digits=12),uid)
        self.assertFalse(DEFAULT.accepts(uid))
        self.assertTrue(ServerProfile('global',uid=uid).accepts(uid))

    def test_no_phone_rotation_for_global_or_pinned(self):
        for profile in (ServerProfile('global'),ServerProfile(uid='1000000001')):
            route=Mock()
            with self.assertRaisesRegex(RuntimeError,'轮换'):
                account_switch.switch(route,'138****1234','1000000001',allow_switch=True,profile=profile)
            self.assertFalse(route.mock_calls)
