"""Meta routing access points stay split ahead of generic AI on upstream replay."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.github' / 'scripts'))
from preserve_meta_routing import (
    DEDICATED_AI, META_ROUTES, patch_full_script, patch_full_static, patch_script, patch_static, service_routes,
)


class MetaRoutingTests(unittest.TestCase):
    def test_full_profiles_have_one_meta_route_each_and_replay_is_idempotent(self):
        paths = (
            ('Script/mihomoScript.js', patch_full_script, "'RULE-SET,ai,AI'"),
            ('Script/concordScript.js', patch_full_script, "'RULE-SET,ai,AI'"),
            ('Config/mihomoConfig.yaml', patch_full_static, '  - RULE-SET,ai,AI'),
            ('Config/concordConfig.yaml', patch_full_static, '  - RULE-SET,ai,AI'),
        )
        for path, patch, generic in paths:
            with self.subTest(path=path):
                current = (ROOT / path).read_text(encoding='utf-8')
                self.assertEqual(patch(current), current)
                for route in META_ROUTES + sum((service_routes(s) for s in DEDICATED_AI), ()):
                    self.assertEqual(current.count(route), 1)
                    self.assertLess(current.index(route), current.index(generic))

    def test_concord_dedicated_mrs_urls_are_restored(self):
        current = (ROOT / 'Script/concordScript.js').read_text(encoding='utf-8')
        for service in DEDICATED_AI:
            url = chr(96) + "${ruleSetBaseUrl}geosite/" + service[2] + ".mrs" + chr(96)
            self.assertIn(url, current)
            old = current.replace(url, url.replace('.mrs', ''), 1)
            self.assertNotEqual(old, current)
            self.assertEqual(patch_full_script(old), current)

    def test_upstream_layout_replays_without_removing_other_meta_rules(self):
        script = (
            "const serviceConfigs = [\n"
            "  {\n    name: 'AI',\n    rules: ['RULE-SET,ai,AI'],\n  },\n"
            "  {\n    name: 'Meta',\n"
            "    rules: ['RULE-SET,meta,Meta', 'DOMAIN,extra.example,Meta'],\n"
            "    ipRules: ['RULE-SET,facebook_ip,Meta'],\n  },\n];\n"
        )
        config = '\nrules:\n  - RULE-SET,ai,AI\n  - RULE-SET,meta,Meta\n  - RULE-SET,facebook_ip,Meta\n'
        for source, patch in ((script, patch_script), (config, patch_static)):
            out = patch(source)
            self.assertEqual(out, patch(out))
            self.assertIn('RULE-SET,facebook_ip,Meta', out)
            self.assertLess(out.index('RULE-SET,meta,Meta'), out.index('RULE-SET,ai,AI'))
        self.assertIn('DOMAIN,extra.example,Meta', patch_script(script))
