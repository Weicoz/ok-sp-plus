"""OK-Manager task discovery, display names and command-line compatibility."""
import argparse
from pathlib import Path
import re
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / 'src', ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from config import config
from task_plan import Journal, TASKS, command, task_key


ENTRIES = [
    ('src.daily', 'Daily', 'daily', '每日任务', 'Daily Tasks', '每日任務'),
    ('src.coffee', 'Coffee', 'coffee', '咖啡工坊', 'Coffee Workshop', '咖啡工坊'),
    ('src.hotel', 'Hotel', 'hotel', '希尔伯特旅馆', 'Hilbert Hotel', '希爾伯特旅館'),
    ('src.vine', 'Vine', 'vine', '红藤秘弈', 'Crimson Vine', '紅藤秘弈'),
    ('src.automation_ui', 'Suite', 'queue', '已保存的任务队列', 'Saved Task Queue', '已儲存的任務佇列'),
]


def manager_task_name(module, cls, language='zh_CN', root=ROOT):
    """Mirror OkScriptTaskNames.Attach source lookup and ok.po translation."""
    source = None
    for directory in (root, *root.parents):
        candidate = directory / (module.replace('.', '/') + '.py')
        if candidate.is_file():
            source = candidate.read_text(encoding='utf-8')
            break
    if source is None:
        return cls
    block = re.search(
        r'^class\s+' + re.escape(cls) + r'\b.*?(?=^class\s|\Z)',
        source,
        re.MULTILINE | re.DOTALL,
    )
    if not block:
        return cls
    name = re.search(r"self\.name\s*=\s*(['\"])(.*?)\1", block.group(0))
    if not name:
        return cls
    source_name = name.group(2)
    if language == 'zh_CN':
        return source_name
    po_path = root / 'i18n' / language / 'LC_MESSAGES' / 'ok.po'
    if not po_path.is_file():
        return source_name
    return po_entries(po_path).get(source_name, source_name)


def po_entries(path):
    entries = {}
    msgid = ''
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if line.startswith('msgid "') and line.endswith('"'):
            msgid = line[7:-1]
        elif line.startswith('msgstr "') and line.endswith('"') and msgid:
            entries[msgid] = line[8:-1]
            msgid = ''
    return entries


class ManagerNames(unittest.TestCase):
    def test_config_uses_full_module_paths_in_original_order(self):
        self.assertEqual(
            [tuple(entry) for entry in config['onetime_tasks']],
            [(module, cls) for module, cls, *_ in ENTRIES],
        )
        for module, cls, *_ in ENTRIES:
            path = ROOT.joinpath(*module.split('.')).with_suffix('.py')
            self.assertTrue(path.is_file(), path)
            source = path.read_text(encoding='utf-8')
            self.assertIsNotNone(
                re.search(r'^class\s+' + re.escape(cls) + r'\b', source, re.MULTILINE),
                cls,
            )

    def test_simplified_chinese_uses_class_source_names(self):
        for module, cls, _key, zh_cn, *_ in ENTRIES:
            with self.subTest(module=module):
                self.assertEqual(manager_task_name(module, cls, 'zh_CN'), zh_cn)

    def test_po_catalogs_translate_display_names(self):
        for language, index in (('en_US', 4), ('zh_TW', 5)):
            po_path = ROOT / 'i18n' / language / 'LC_MESSAGES' / 'ok.po'
            with self.subTest(language=language):
                self.assertTrue(po_path.is_file(), po_path)
                entries = po_entries(po_path)
                self.assertEqual(
                    entries,
                    {entry[3]: entry[index] for entry in ENTRIES},
                )
                for entry in ENTRIES:
                    module, cls, zh_cn, expected = entry[0], entry[1], entry[3], entry[index]
                    with self.subTest(module=module):
                        self.assertEqual(
                            manager_task_name(module, cls, language),
                            expected,
                        )

    def test_cli_aliases_map_to_canonical_keys_without_package_prefix(self):
        self.assertEqual(
            TASKS,
            {
                'daily': '每日任务',
                'coffee': '咖啡工坊',
                'hotel': '希尔伯特旅馆',
                'vine': '红藤秘弈',
            },
        )
        for index, (module, cls, key, zh_cn, *_rest) in enumerate(ENTRIES, 1):
            aliases = (str(index), key, cls, cls + 'Task', zh_cn)
            for alias in aliases:
                with self.subTest(alias=alias):
                    self.assertEqual(task_key(alias), key)
                    self.assertFalse(task_key(alias).startswith('src.'))
            args = command(['-t', str(index), '-e'])
            self.assertEqual(args.task, key)
            self.assertTrue(args.exit)
        self.assertEqual(command(['--daily']).task, 'daily')
        self.assertEqual(command(['--coffee']).task, 'coffee')
        self.assertEqual(command(['--task', 'DailyTask', '--exit']).task, 'daily')
        self.assertEqual(command(['--task', '已保存的任务队列']).task, 'queue')
        with self.assertRaises(ValueError):
            command(['-t', '6', '-e'])
        with self.assertRaises(argparse.ArgumentTypeError):
            task_key('src.unknown')

    def test_canonical_keys_keep_queue_and_ledger_records_valid(self):
        with tempfile.TemporaryDirectory() as folder:
            for _module, cls, key, *_ in ENTRIES:
                with self.subTest(key=key):
                    j = Journal(Path(folder) / key)
                    self.assertFalse(j.blocked)
                    if key == 'queue':
                        continue
                    j.begin(key)
                    self.assertEqual(j.dispatch(), key)
                    j.advance()
                    restored = Journal(Path(folder) / key)
                    self.assertFalse(restored.blocked)
                    self.assertFalse(restored.pending or restored.active)


if __name__ == '__main__':
    unittest.main()
