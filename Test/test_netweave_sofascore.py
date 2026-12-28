"""Regression coverage for the disabled-by-default optional SofaScore routing."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.github' / 'scripts'))
from preserve_sofascore import JS_FILES, OPTION, SERVICE, patch_js


class SofaScorePatchTest(unittest.TestCase):
    def test_replay_and_idempotence(self):
        for path in JS_FILES:
            with self.subTest(path=str(path)):
                current = (ROOT / path).read_text(encoding='utf-8')
                upstream = current.replace(OPTION, '', 1).replace(SERVICE, '', 1)
                self.assertNotEqual(current, upstream)
                self.assertEqual(patch_js(upstream, path), current)
                self.assertEqual(patch_js(current, path), current)

    def test_unknown_or_duplicate_group_rejected(self):
        path = JS_FILES[0]
        current = (ROOT / path).read_text(encoding='utf-8')
        for invalid in (
            current.replace(OPTION, OPTION + OPTION, 1),
            current.replace(SERVICE, SERVICE + SERVICE, 1),
            current.replace('SofaScore: false', 'SofaScore: true', 1),
            current.replace(OPTION, '').replace('  Steam: true,', '  Steam: false,'),
        ):
            with self.subTest(invalid=invalid[:15]):
                with self.assertRaises(RuntimeError):
                    patch_js(invalid, path)

    def test_legacy_lite_alias_matches(self):
        self.assertEqual(
            (ROOT / 'Script/Script.js').read_bytes(),
            (ROOT / 'Script/mihomoScriptLite.js').read_bytes(),
        )


if __name__ == '__main__':
    unittest.main()
