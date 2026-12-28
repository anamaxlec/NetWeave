"""Regression tests for replaying the per-service node expansion patch."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / '.github' / 'scripts' / 'preserve_service_nodes.py'
spec = importlib.util.spec_from_file_location('service_nodes_patch', PATCH)
service_nodes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service_nodes)


class ServiceNodesPatchTest(unittest.TestCase):
    def test_replay_and_idempotence(self):
        for path in service_nodes.JS_FILES:
            with self.subTest(path=str(path)):
                original = (ROOT / path).read_text(encoding='utf-8')
                self.assertEqual(service_nodes.patch_js(original, path), original)
                upstream = original.replace('\n\n' + service_nodes.registration(original), '', 1)
                old_line, new_line, old_member, new_member = service_nodes.expansion_anchors(original)
                upstream = upstream.replace(new_line, old_line, 1).replace(new_member, old_member, 1)
                self.assertNotEqual(upstream, original)
                self.assertEqual(service_nodes.patch_js(upstream, path), original)

    def test_upstream_renamed_service_proxy_list(self):
        path = service_nodes.JS_FILES[0]
        source = (
            service_nodes.ANCHOR + '\n'
            "    const functionalGroupProxies = svc.includeAll\n"
            "            ...(addAllNodesToServiceGroupsEnabled ? allProxyNames : []),\n"
        )
        result = service_nodes.patch_js(source, path)
        self.assertIn("const functionalGroupProxies = svc.includeAll", result)
        self.assertIn("...(addAllNodes ? allProxyNames : []),", result)
        self.assertEqual(service_nodes.patch_js(result, path), result)

    def test_duplicate_registration_rejected(self):
        path = service_nodes.JS_FILES[0]
        original = (ROOT / path).read_text(encoding='utf-8')
        register = service_nodes.registration(original)
        duplicate = original.replace(register, register + '\n' + register, 1)
        with self.assertRaises(RuntimeError):
            service_nodes.patch_js(duplicate, path)


if __name__ == '__main__':
    unittest.main()
