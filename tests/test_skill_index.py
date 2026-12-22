"""Check the shipped matching references without a network or wiki snapshot."""
from collections import defaultdict
import json
from pathlib import Path
import unittest

import numpy as np


ASSETS = Path(__file__).resolve().parents[1] / 'assets'


def read(name):
    return json.loads((ASSETS / name).read_bytes())


class SkillIndex(unittest.TestCase):
    def test_roster_and_notes(self):
        index = read('silver_skills.json')
        roster = read('silver_index.json')['roles']
        notes = read('silver_skill_notes.json')
        self.assertEqual(index['roles'].keys(), roster.keys())
        ids = set()
        for rid, role in index['roles'].items():
            self.assertEqual(roster[rid]['name'], role['name'])
            self.assertGreater(role['ultimate_max'], 0)
            self.assertEqual([s['slot'] for s in role['skills']],
                             ['普攻', '技能', '绝技', '奇袭技', '被动手法'])
            for skill in role['skills']:
                sid = skill['id']
                self.assertNotIn(sid, ids)
                ids.add(sid)
                self.assertTrue(skill['name'] and notes[sid].strip())
        self.assertEqual(ids, notes.keys())

    def test_shared_and_missing_icons(self):
        index = read('silver_skills.json')
        groups = defaultdict(list)
        for role in index['roles'].values():
            for skill in role['skills']:
                if not skill['icon']:
                    self.assertIsNone(skill['mask'])
                    continue
                groups[skill['mask']].append(skill['id'])
        self.assertEqual(index['shared_masks'], {k: v for k, v in groups.items() if len(v) > 1})
        with np.load(ASSETS / 'silver_skill_icons.npz', allow_pickle=False) as masks:
            self.assertEqual(set(masks.files), groups.keys())
            shapes = set()
            for key in masks.files:
                mask = masks[key]
                self.assertEqual(mask.shape, (64, 64))
                self.assertEqual(mask.dtype, np.uint8)
                self.assertLess(mask.min(), mask.max())
                shapes.add(mask.tobytes())
            self.assertEqual(len(shapes), len(groups))
