"""Regression: every group uses the existing local SVG and survives sync."""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.github' / 'scripts'))
from preserve_icons import ICON_BASE, JS_PATHS, STATIC_PATHS, UPSTREAM_ICON_BASE, patch_js, patch_static

class GroupIconTests(unittest.TestCase):
    def test_current_scripts_replay_and_legacy_url_migration(self):
        for path in JS_PATHS:
            with self.subTest(path=str(path)):
                current = (ROOT / path).read_text()
                legacy = current.replace(ICON_BASE, UPSTREAM_ICON_BASE)
                legacy = legacy.replace('icon: `${iconBaseUrl}BT.svg`,\n    ', '')
                self.assertEqual(patch_js(current, path), current)
                self.assertEqual(patch_js(legacy, path), current)

    def test_static_replay_and_explicit_group_icons(self):
        for path in STATIC_PATHS:
            with self.subTest(path=str(path)):
                current = (ROOT / path).read_text()
                self.assertEqual(patch_static(current, path), current)
                body = current.split('proxy-groups:\n', 1)[1].split('\nrules:\n', 1)[0]
                blocks = re.split(r"(?m)^  - name: '([^']+)'\n", body)[1:]
                self.assertTrue(blocks)
                for name, block in zip(blocks[::2], blocks[1::2]):
                    icons = re.findall(r"(?m)^    icon: '([^']+)'", block)
                    self.assertEqual(len(icons), 1, (path, name))
                    self.assertTrue(icons[0].startswith(ICON_BASE), (path, name))
                    self.assertTrue((ROOT / 'Icons/svg' / icons[0].removeprefix(ICON_BASE)).is_file(), (path, name))
                legacy = current.replace(ICON_BASE, UPSTREAM_ICON_BASE).replace(UPSTREAM_ICON_BASE + 'AI.svg', UPSTREAM_ICON_BASE + 'OpenAI.svg')
                self.assertEqual(patch_static(legacy, path), current)

if __name__ == '__main__':
    unittest.main()
