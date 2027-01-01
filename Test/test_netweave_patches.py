"""Regression checks for NetWeave's no-dependency upstream compatibility helpers."""
import re
import sys
import unittest
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.github' / 'scripts'))
from netweave_patch_helpers import (  # noqa: E402
    TW_PATTERN,
    ensure_full_script_tw,
    ensure_static_tw,
    parse_string_list_field,
    verify_tw_full_js,
    verify_tw_static,
    verify_googlefcm_provider,
    js_domain_provider_base,
    ensure_quic_rule,
    QUIC_RULE,
    ensure_fcm_preferred_exit_before_selected,
)
from preserve_upstream_compat import CHINA_DOH, DNS_OVERLAP_GUARD, patch_dns_policy_overlap, patch_js_dns, patch_static_dns
from preserve_upstream_compat import (
    remove_bilibili_pcdn_blocks,
    ensure_adblock_default_pass,
    patch_low_rate_token,
    patch_node_cleanup, NODE_CLEANUP_REPLACEMENTS, NODE_CLEANUP_HELPER,
    normalize_factory_layout, patch_aggregation_node_names,
    patch_concord_smart_group_name, SMART_GROUP_NAME_GUARD,
    SPLIT_DNS_OVERLAP_ANCHOR, SPLIT_DNS_OVERLAP_GUARD,
    UPSTREAM_LOW_RATE_FRAGMENT,
    NETWEAVE_LOW_RATE_FRAGMENT,
)
from preserve_downstream import ensure_static_fcm_ipv6_prefer, remove_crypto_js, remove_crypto_static


class NetWeavePatchTests(unittest.TestCase):
    def test_factory_layout_replay_preserves_known_semantics_and_rejects_changes(self):
        for filename in ('mihomoScript.js', 'concordScript.js'):
            path = ROOT / 'Script' / filename
            text = path.read_text(encoding='utf-8')
            source = re.sub(
                r"(?ms)^const functionalGroupConfigs = \[\n.*?^\];",
                "const functionalGroupConfigs = [\n"
                "  createFunctionalGroupConfig('Cloudflare', {\n"
                "    ruleSetName: 'cloudflare', ipRuleSetName: 'cloudflare', icon: 'Cloudflare',\n"
                "    defaultSelected: ['美国', '日本'], rules: ['DOMAIN,example.com,Cloudflare'],\n"
                "  }),\n];",
                text, count=1,
            )
            source = re.sub(
                r"(?ms)^const baseRuleProviders = \{\n.*?^\};",
                "const baseRuleProviders = {\n"
                "  private_ip: createIpRuleProvider('private'),\n"
                "  games_cn: createDomainRuleProvider('category-games@cn'),\n"
                "};",
                source, count=1,
            )
            patched = normalize_factory_layout(source, path)
            self.assertIn("name: 'Cloudflare',", patched)
            self.assertIn("defaultSelected: ['美国', '日本'],", patched)
            self.assertLess(patched.index("'DOMAIN,example.com,Cloudflare'"), patched.index("'RULE-SET,cloudflare,Cloudflare'"))
            self.assertIn("'RULE-SET,cloudflare_ip,Cloudflare'", patched)
            self.assertIn("path: './ruleset/category-games@cn.mrs'", patched)
            expected_bundle = "'path-in-bundle': 'geo/geoip/cloudflare.mrs'"
            self.assertEqual(expected_bundle in patched, filename.startswith('mihomo'))
            self.assertEqual(normalize_factory_layout(patched, path), patched)
            with self.assertRaises(ValueError):
                normalize_factory_layout(source.replace("icon: 'Cloudflare',", "icon: 'Cloudflare', newOption: true,"), path)
            with self.assertRaises(ValueError):
                normalize_factory_layout(source.replace('const finalRules = [...rules,', 'const finalRules = [...ipRules,', 1), path)

    def test_aggregation_name_protection_idempotent(self):
        for filename in ('mihomoScript.js', 'mihomoScriptLite.js'):
            path = ROOT / 'Script' / filename
            text = path.read_text(encoding='utf-8')
            self.assertIn('reservedPolicyNames(nodeGroupNameSuffix =', text)
            self.assertEqual(patch_aggregation_node_names(text, path), text)

    def test_crypto_removal_preserves_adjacent_groups_and_flags(self):
        js = (
            "const options = {\n  Crypto: false, // crypto\n  PayPal: false, // paypal\n};\n"
            "const groups = [\n  {\n    name: 'Crypto',\n    providers: { nested: true },\n  },\n"
            "  {\n    name: 'PayPal',\n  },\n  {\n    name: 'Patreon',\n  },\n  {\n    name: 'EHentai',\n  },\n];\n"
        )
        for flag in ('true', 'false'):
            patched = remove_crypto_js(js.replace('Crypto: false', f'Crypto: {flag}'))
            self.assertNotIn('Crypto', patched)
            self.assertIn('PayPal: false', patched)
            for name in ('PayPal', 'Patreon', 'EHentai'):
                self.assertIn(f"name: '{name}'", patched)
            self.assertEqual(remove_crypto_js(patched), patched)

        yaml = (
            "rule-providers:\n  cryptocurrency:\n    url: crypto\n"
            "  paypal:\n    url: paypal\n  patreon:\n    url: patreon\n"
            "proxy-groups:\n  - name: 'Crypto'\n    type: select\n\n"
            "  - name: 'PayPal'\n    type: select\n\n  - name: 'Patreon'\n    type: select\n"
            "rules:\n  - RULE-SET,cryptocurrency,Crypto\n  - RULE-SET,paypal,PayPal\n"
        )
        patched = remove_crypto_static(yaml)
        self.assertNotIn('cryptocurrency', patched)
        self.assertNotIn("'Crypto'", patched)
        for keep in ('  paypal:', "name: 'PayPal'", '  patreon:', "name: 'Patreon'", 'RULE-SET,paypal,PayPal'):
            self.assertIn(keep, patched)
        self.assertEqual(remove_crypto_static(patched), patched)

    def test_adblock_default_pass_replay(self):
        old = "['REJECT', 'REJECT-DROP', 'PASS']"
        new = "['PASS', 'REJECT', 'REJECT-DROP']"
        for path in [*(ROOT / 'Script').glob('*.js'), *(ROOT / 'Config').glob('*.yaml')]:
            with self.subTest(file=path.name):
                text = path.read_text(encoding='utf-8')
                self.assertIn(new, text)
                original = text.replace(new, old, 1)
                self.assertEqual(ensure_adblock_default_pass(original, path), text)
                self.assertEqual(ensure_adblock_default_pass(text, path), text)
                with self.assertRaises(RuntimeError):
                    ensure_adblock_default_pass(text.replace(new, "['PASS']", 1), path)

    def test_node_cleanup_replay_and_unknown_layout(self):
        for path in (ROOT / 'Script').glob('*.js'):
            current = path.read_text(encoding='utf-8')
            self.assertEqual(patch_node_cleanup(current, path), current)
            if 'const nodeGroupConfigs = [' in current:
                with self.assertRaises(RuntimeError):
                    patch_node_cleanup(current.replace('resolveCustomDialers(proxyGroups);', ''), path)
            else:
                upstream = current.replace(NODE_CLEANUP_HELPER + '\n', '', 1)
                for before, after in reversed(NODE_CLEANUP_REPLACEMENTS):
                    self.assertEqual(upstream.count(after), 1)
                    upstream = upstream.replace(after, before, 1)
                self.assertEqual(patch_node_cleanup(upstream, path), current)
                with self.assertRaises(RuntimeError):
                    patch_node_cleanup(upstream.replace('const uniqueNames = new Set();', 'const uniqueNames = new Map();'), path)

    def test_fresh_split_node_cleanup_replay(self):
        source = (ROOT / 'Test/fixtures/split-node-cleanup.txt').read_text()
        path = Path('Script/mihomoScript.js')
        patched = patch_node_cleanup(source, path)
        self.assertIn('const legacyWinners = new Map();', patched)
        self.assertIn('resolveCustomDialers(proxyGroups);', patched)
        self.assertEqual(patched.count('const proxies = [...mappedProxies, ...customProxies, ...directProxies];'), 1)
        self.assertEqual(patch_node_cleanup(patched, path), patched)
        renamed = source.replace('baseGroups', 'baseGroupConfigs').replace('directProxies', 'directProxyConfigs')
        # The synthetic fixture must contain declarations for the newer layout.
        renamed = 'const baseGroupConfigs = [\n];\nconst directProxyConfigs = [\n];\n' + renamed
        renamed_patched = patch_node_cleanup(renamed, path)
        self.assertIn('...directProxyConfigs.map', renamed_patched)
        self.assertIn('...baseGroupConfigs, ...functionalGroupConfigs', renamed_patched)
        self.assertNotIn('...directProxies', renamed_patched)
        self.assertEqual(patch_node_cleanup(renamed_patched, path), renamed_patched)
        with self.assertRaises(RuntimeError):
            patch_node_cleanup(source.replace('const uniqueNames = new Set();', 'const uniqueNames = new Map();'), path)

    def test_fresh_concord_cleanup_then_smart_guard_replay(self):
        for name in ('concordScript.js', 'concordScriptLite.js'):
            current = (ROOT / 'Script' / name).read_text(encoding='utf-8')
            if 'const nodeGroupConfigs = [' in current:
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / name
                    path.write_text(current, encoding='utf-8')
                    patch_concord_smart_group_name(path)
                    self.assertEqual(path.read_text(), current)
                    self.assertNotIn('function reserveSmartGroupName(', current)
                    self.assertIn('function reservedPolicyNames()', current)
                continue
            before = current.replace(NODE_CLEANUP_HELPER + '\n', '', 1)
            for old, new in reversed(NODE_CLEANUP_REPLACEMENTS):
                before = before.replace(new, old, 1)
            # Reconstruct original upstream shape with both downstream guards absent.
            self.assertIn(SMART_GROUP_NAME_GUARD, before)
            before = before.replace(SMART_GROUP_NAME_GUARD, '', 1).replace(
                '  reserveSmartGroupName(filteredProxies, customProxies, customProxyNames);\n', '', 1)
            self.assertNotIn('function reserveSmartGroupName(', before)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / name
                path.write_text(patch_node_cleanup(before, path), encoding='utf-8')
                patch_concord_smart_group_name(path)
                self.assertEqual(path.read_text(encoding='utf-8'), current)
                patch_concord_smart_group_name(path)
                self.assertEqual(path.read_text(encoding='utf-8'), current)

    def test_low_rate_token_replay_and_static_boundary(self):
        self.assertEqual(patch_low_rate_token(UPSTREAM_LOW_RATE_FRAGMENT), NETWEAVE_LOW_RATE_FRAGMENT)
        self.assertEqual(patch_low_rate_token(NETWEAVE_LOW_RATE_FRAGMENT), NETWEAVE_LOW_RATE_FRAGMENT)
        self.assertEqual(patch_low_rate_token('unrelated regex'), 'unrelated regex')
        js = f'  /{UPSTREAM_LOW_RATE_FRAGMENT}/i,\n'
        fixed_js = f'  /{NETWEAVE_LOW_RATE_FRAGMENT}/iu,\n'
        self.assertEqual(patch_low_rate_token(js), fixed_js)
        self.assertEqual(patch_low_rate_token(fixed_js), fixed_js)
        tightened = UPSTREAM_LOW_RATE_FRAGMENT.replace(r'0(?!\.)', r'0(?:\s|$)')
        revised = patch_low_rate_token(f'  /{tightened}/i,\n')
        self.assertIn('/iu,', revised)
        self.assertNotEqual(revised, f'  /{tightened}/i,\n')
        self.assertEqual(patch_low_rate_token(revised), revised)
        for path in sorted((ROOT / 'Config').glob('*Config*.yaml')):
            with self.subTest(file=path.name):
                text = path.read_text(encoding='utf-8')
                match = re.search(r"&low_filter\s*\{\s*filter:\s*'([^']+)'", text)
                self.assertIsNotNone(match, 'low_filter anchor missing')
                # Python's Unicode \d denotes the same Nd category.
                pattern = match.group(1).replace(r'\p{Nd}', r'\d')
                for name in ('日本 x0.3 长期', '日本 x0.50 长期', '日本 x0.05 长期', '日本 x0', '日本 x0.IPLC', '日本 x0 机场', '日本 0.49x', '日本 x0.3.IPLC', '日本 x0.3.', '日本 0.3.IPLC', '日本 0.3.', '日本,0.3x', '日本，0.3x', '日本．0.3x'):
                    self.assertIsNotNone(re.search(pattern, name), name)
                for name in ('日本 x0abc', '日本 x0香港', '日本 x0.51 长期', '日本 x0.51', '日本 x0.5.2', '日本 到期 0.3', '日本 剩余 0.3', '日本 x0.51.IPLC', '日本 0.5.2', '日本 x0.６', '日本 x0.5.２', '日本 x0.5٦', '日本 x0６', '日本 ６0.3x', '日本 x0．６', '日本 x0٫٦', '日本 1,0.3x', '日本 １，0.3x', '日本 1．0.3x'):
                    self.assertIsNone(re.search(pattern, name), name)

    def test_bilibili_pcdn_replay(self):
        keep = "  '+.example.com': ['0.0.0.0']\n  '+.edge.mountaintoys.cn': ['192.0.2.1']\n"
        for prefix, comma in (('//', ','), ('#', '')):
            source = keep + f'\n  {prefix} 屏蔽哔哩哔哩PCDN，解决访问视频卡顿问题\n'
            for host in ('mcdn.bilivideo.com', 'mcdn.bilivideo.cn', 'edge.mountaintoys.cn', 'h2.smtcdns.net'):
                source += f"  '+.{host}': ['0.0.0.0']{comma}\n"
            self.assertEqual(remove_bilibili_pcdn_blocks(source), keep)
            self.assertEqual(remove_bilibili_pcdn_blocks(keep), keep)

    def test_full_dns_policy_overlap_replay_is_idempotent(self):
        for name in ('mihomoScript.js', 'concordScript.js'):
            path = ROOT / 'Script' / name
            current = path.read_text(encoding='utf-8')
            guard = SPLIT_DNS_OVERLAP_GUARD if 'const functionalGroupConfigs = [' in current else DNS_OVERLAP_GUARD
            anchor = SPLIT_DNS_OVERLAP_ANCHOR if guard == SPLIT_DNS_OVERLAP_GUARD else ''
            if 'for (const group of functionalGroupConfigs)' in current:
                guard, anchor = guard.replace('svc.', 'group.'), anchor.replace('svc.', 'group.')
            source = current.replace(guard, anchor)
            patched = patch_dns_policy_overlap(source, path)
            self.assertIn(guard, patched)
            self.assertEqual(current, patched)
            self.assertEqual(patch_dns_policy_overlap(patched, path), patched)

    def test_dns_replay_supports_nested_and_flat_upstream_anchors(self):
        for name in ('mihomoConfig.yaml', 'mihomoConfigLite.yaml'):
            original = (ROOT / 'Config' / name).read_text(encoding='utf-8')
            # 源文件可能来自旧版嵌套 YAML，也可能已由同步流程合并为新版顶层 YAML。
            source = re.sub(r'(?m)^[ \t]*chinaDohDNS:.*\n', '', original, count=1)
            marker = '# 国内外 DNS 定义\n'
            start = source.index(marker) + len(marker)
            end = source.index('\ndns:\n', start)
            definitions = source[start:end]
            if definitions.lstrip('\n').startswith('dns_common:\n'):
                definitions = definitions.replace('dns_common:\n', '', 1)
                definitions = ''.join(
                    line[2:] if line.startswith('  ') else line
                    for line in definitions.splitlines(keepends=True)
                )
            flat = source[:start] + definitions + source[end:]
            nested_definitions = ''.join(
                '  ' + line if line.strip() else line
                for line in definitions.splitlines(keepends=True)
            )
            nested = source[:start] + 'dns_common:\n' + nested_definitions + source[end:]
            for layout, fixture in (('nested', nested), ('flat', flat)):
                with self.subTest(name=name, layout=layout):
                    path = Path('Config') / name
                    patched = patch_static_dns(fixture, path)
                    self.assertEqual(patch_static_dns(patched, path), patched)
                    self.assertIn('default-nameserver: *chinaDohDNS', patched)
                    self.assertIn('proxy-server-nameserver: *chinaDohDNS', patched)
                    indentation = '  ' if layout == 'nested' else ''
                    self.assertIn(indentation + 'defaultDNS:', patched)
                    self.assertIn(indentation + 'chinaDohDNS:', patched)

    def test_js_dns_replay_accepts_upstream_renamed_constants(self):
        for default, proxy, china in (
            ('defaultDNS', 'proxyServerDNS', 'chinaDNS'),
            ('defaultDns', 'proxyServerDns', 'chinaDns'),
        ):
            source = (
                f"const {default} = ['114.114.114.114'];\n"
                f"const {proxy} = ['114.114.114.114'];\n"
                f"const {china} = ['223.5.5.5#DIRECT'];\n"
                "/**\n * hosts 匹配优先级\n */\n"
                "const dns = {\n"
                f"  'default-nameserver': {default},\n"
                f"  'proxy-server-nameserver': {proxy},\n"
                "};\n"
            )
            result = patch_js_dns(source, Path('Script/Script.js'))
            self.assertNotIn('114.114.114.114', result)
            for url in CHINA_DOH:
                self.assertEqual(result.count(url), 3)
            self.assertEqual(patch_js_dns(result, Path('Script/Script.js')), result)

    def test_tw_and_fcm_replay_supports_flat_proxy_anchors(self):
        for name in ('mihomoConfig.yaml', 'mihomoConfigLite.yaml'):
            original = (ROOT / 'Config' / name).read_text(encoding='utf-8')
            flat = original
            for key in ('proxies_default', 'proxies_direct', 'proxies_reject', 'SG_filter', 'TW_filter'):
                flat = flat.replace('  ' + key + ':', key + ':', 1)
            flat = re.sub(r'(?m)^TW_filter:.*\n', '', flat, count=1)
            flat = re.sub(
                r"(?ms)^  - name: '台湾'\n.*?(?=^  - name: '低倍率节点'\n)",
                '',
                flat,
                count=1,
            )
            flat = flat.replace("'台湾',", '').replace('|' + TW_PATTERN, '')
            with self.subTest(name=name):
                path = Path('Config') / name
                restored = ensure_static_tw(flat, path)
                verify_tw_static(restored, path)
                self.assertIn('TW_filter: &TW_filter', restored)
                self.assertEqual(ensure_static_tw(restored, path), restored)

        full = (ROOT / 'Config' / 'mihomoConfig.yaml').read_text(encoding='utf-8')
        flat = full.replace('  proxies_direct:', 'proxies_direct:', 1)
        flat = flat.replace('  proxies_reject:', 'proxies_reject:', 1)
        path = Path('Config/mihomoConfig.yaml')
        patched = ensure_static_fcm_ipv6_prefer(flat, path)
        self.assertIn("default-selected: '🇨🇳 直连 | IPv6优先'", patched)
        self.assertEqual(ensure_static_fcm_ipv6_prefer(patched, path), patched)

    def test_fcm_preferred_exit_handles_upstream_selection_layouts(self):
        prefix = (
            "  for (const svc of serviceConfigs) {\n"
            "    functionalRules.push(...(svc.rules || []));\n"
            "  }\n"
        )
        suffix = (
            "    functionalGroups.push({ name: svc.name, proxies: groupProxies });\n"
            "  }\n"
            "  functionalGroups.push({\n"
            "    ...selectBaseOption,\n"
            "    name: '漏网之鱼',\n"
            "  });\n"
        )
        for collection in ('serviceConfigs', 'serviceGroupConfigs'):
            for declaration in ("    let groupProxies = [];\n", "    const groupProxies = [];\n"):
                for selected in (
                    "    const selected =\n      groupProxies.includes(svc.defaultSelected) ? svc.defaultSelected : undefined;\n",
                    "    const selected = groupProxies.includes(svc.defaultSelected) ? svc.defaultSelected : undefined;\n",
                ):
                    with self.subTest(declaration=declaration.strip(), selected=selected.strip()[:30]):
                        fixture = prefix + f"  for (const svc of {collection}) {{\n" + declaration + selected + suffix
                        result = ensure_fcm_preferred_exit_before_selected(
                            fixture, Path('Script/mihomoScript.js')
                        )
                        self.assertLess(
                            result.index("groupProxies.unshift(svc.preferredDirect)"),
                            result.index("    const selected ="),
                        )
                        self.assertEqual(
                            ensure_fcm_preferred_exit_before_selected(result, Path('Script/mihomoScript.js')),
                            result,
                        )

    def test_fcm_replay_accepts_current_functional_groups(self):
        source = (
            "  for (const group of functionalGroupConfigs) {\n"
            "    const functionalGroupProxyNames = [];\n"
            "    const defaultSelected = functionalGroupProxyNames.includes(group.defaultSelected) ? group.defaultSelected : undefined;\n"
            "  }\n"
            "  functionalGroups.push({\n"
            "    ...selectBaseOption,\n"
            "    name: '漏网之鱼',\n"
            "  });\n"
        )
        path = Path('Script/mihomoScript.js')
        patched = ensure_fcm_preferred_exit_before_selected(source, path)
        self.assertLess(patched.index('functionalGroupProxyNames.unshift(group.preferredDirect)'), patched.index('const defaultSelected ='))
        self.assertEqual(ensure_fcm_preferred_exit_before_selected(patched, path), patched)

    def test_fcm_replay_accepts_renamed_functional_group_proxies(self):
        source = (
            "  for (const svc of serviceGroupConfigs) {\n"
            "    const functionalGroupProxies = [];\n"
            "    const selected = functionalGroupProxies.includes(svc.defaultSelected) ? svc.defaultSelected : undefined;\n"
            "  }\n"
            "  functionalGroups.push({\n"
            "    ...selectBaseOption,\n"
            "    name: '漏网之鱼',\n"
            "  });\n"
        )
        path = Path('Script/mihomoScript.js')
        result = ensure_fcm_preferred_exit_before_selected(source, path)
        self.assertLess(
            result.index('functionalGroupProxies.unshift(svc.preferredDirect)'),
            result.index('const selected'),
        )
        self.assertEqual(ensure_fcm_preferred_exit_before_selected(result, path), result)

    def test_bt_group_order_is_stable_across_downstream_replays(self):
        from preserve_bt import patch_static_text

        bt_group = (
            "  - name: 'BT'\n"
            "    <<: [*group_common_select, *proxies_direct]\n"
            "    default-selected: '直连'\n"
            "    icon: 'https://fastly.jsdelivr.net/gh/anamaxlec/NetWeave@main/Icons/svg/BT.svg'\n\n"
        )
        for names in (
            ("Gemini", "OpenAI", "Anthropic", "GitHub", "Google"),
            ("Google",),
        ):
            with self.subTest(services=names):
                groups = ''.join(
                    f"  - name: '{name}'\n    type: select\n\n"
                    for name in names
                )
                fixture = (
                    "proxy-groups:\n"
                    + groups
                    + "rules:\n"
                    + "  # 广告拦截\n"
                    + "  - RULE-SET,geolocation-!cn,默认代理\n"
                )
                path = Path('Config/mihomoConfig.yaml')
                first = patch_static_text(fixture, path)
                self.assertLess(first.index("  - name: 'BT'\n"), first.index(f"  - name: '{names[0]}'\n"))
                self.assertEqual(patch_static_text(first, path), first)

                # Recreate the original bug: BT inserted right before Google,
                # after the dedicated groups have already been created.
                displaced = first.replace(bt_group, '', 1).replace(
                    "  - name: 'Google'\n",
                    bt_group + "  - name: 'Google'\n",
                    1,
                )
                corrected = patch_static_text(displaced, path)
                self.assertEqual(corrected, first)
                self.assertEqual(patch_static_text(corrected, path), corrected)

    def test_fresh_bt_static_insert_before_openai_priority_block(self):
        from preserve_bt import patch_static_text, BT_RULES
        from preserve_meta_routing import patch_full_static
        path = Path('Config/mihomoConfig.yaml')
        current = (ROOT / path).read_text(encoding='utf-8')
        rule_block = "  # BT / DHT 下载（默认直连；进程识别取决于内核环境）\n"
        rule_block += "".join(f"  - {rule}\n" for rule in BT_RULES) + "\n"
        self.assertIn(rule_block, current)
        fresh = current.replace(rule_block, '', 1)
        restored = patch_static_text(fresh, path)
        self.assertEqual(restored, current)
        self.assertEqual(patch_full_static(restored), restored)

    def test_js_domain_provider_base_accepts_both_known_upstream_names(self):
        path = Path('Script/Script.js')
        source = (ROOT / path).read_text(encoding='utf-8')
        for name in ('ruleProviderCommonDomain', 'domainRuleProviderBase'):
            with self.subTest(name=name):
                variant = re.sub(r'\b(?:ruleProviderCommonDomain|domainRuleProviderBase)\b', name, source)
                self.assertEqual(js_domain_provider_base(variant), name)
                verify_googlefcm_provider(variant, path)
                with self.assertRaises(RuntimeError):
                    verify_googlefcm_provider(variant.replace(f'...{name},', '...wrongBase,'), path)
        with self.assertRaises(RuntimeError):
            js_domain_provider_base('const newName = {\n};')

    def test_googlefcm_provider_accepts_upstream_cdn_changes(self):
        static = (ROOT / 'Config' / 'mihomoConfig.yaml').read_text(encoding='utf-8')
        js = (ROOT / 'Script' / 'Script.js').read_text(encoding='utf-8')
        original = 'https://fastly.jsdelivr.net/gh/appshubcc/bett-rules@meta'
        alternate = 'https://cdn.jsdmirror.com/gh/appshubcc/bett-rules@meta'
        verify_googlefcm_provider(static, Path('Config/mihomoConfig.yaml'))
        verify_googlefcm_provider(js, Path('Script/Script.js'))
        verify_googlefcm_provider(static.replace(original, alternate), Path('Config/mihomoConfig.yaml'))
        verify_googlefcm_provider(js.replace(original, alternate), Path('Script/Script.js'))

    def test_googlefcm_provider_rejects_mismatched_rule_file(self):
        static = (ROOT / 'Config' / 'mihomoConfig.yaml').read_text(encoding='utf-8')
        js = (ROOT / 'Script' / 'Script.js').read_text(encoding='utf-8')
        with self.assertRaises(RuntimeError):
            verify_googlefcm_provider(
                static.replace('geo/geosite/googlefcm.mrs', 'geo/geosite/youtube.mrs'),
                Path('Config/mihomoConfig.yaml'),
            )
        with self.assertRaises(RuntimeError):
            verify_googlefcm_provider(
                js.replace("path: './ruleset/googlefcm.mrs'", "path: './ruleset/youtube.mrs'"),
                Path('Script/Script.js'),
            )

    def test_quic_upstream_switches_to_cn_and_comments_rule(self):
        old_rule = "AND,((NETWORK,UDP),(DST-PORT,443),(NOT,((OR,((RULE-SET,geolocation-cn),(RULE-SET,cn_additional),(RULE-SET,cn_ip,no-resolve)))))),REJECT"
        upstream_rule = "AND,((NETWORK,UDP),(DST-PORT,443),(NOT,((OR,((RULE-SET,cn),(RULE-SET,cn_ip,no-resolve)))))),REJECT"

        for path in (Path('Config/mihomoConfig.yaml'), Path('Config/mihomoConfigLite.yaml')):
            for old_line in (f"  - {old_rule}\n", f"  # - {upstream_rule}\n", f"  - {QUIC_RULE}\n"):
                with self.subTest(path=path, original=old_line.strip()[:38]):
                    result = ensure_quic_rule("rules:\n" + old_line, path)
                    self.assertIn("  - " + QUIC_RULE + "\n", result)
                    self.assertNotIn('cn_additional', result)
                    self.assertEqual(result, ensure_quic_rule(result, path))

        for path in (Path('Script/mihomoScript.js'), Path('Script/Script.js')):
            for toggle in ('屏蔽国外QUIC', '屏蔽代理QUIC流量'):
                for rule in (old_rule, upstream_rule, QUIC_RULE):
                    with self.subTest(path=path, toggle=toggle, rule=rule[:38]):
                        source = f"  {toggle}: false,\n  '" + rule + "',\n"
                        result = ensure_quic_rule(source, path)
                        self.assertIn(f"{toggle}: true", result)
                        self.assertIn("'" + QUIC_RULE + "'", result)
                        self.assertNotIn('cn_additional', result)
                        self.assertEqual(result, ensure_quic_rule(result, path))

    def test_unknown_quic_semantics_fail_closed(self):
        unexpected = "  # - AND,((NETWORK,UDP),(DST-PORT,443),REJECT)\n"
        with self.assertRaises(RuntimeError):
            ensure_quic_rule(unexpected, Path('Config/mihomoConfig.yaml'))

    def test_only_fake_ip_entries_are_extracted(self):
        src = (
            "dns:\n  fake-ip-filter:\n"
            "    ['rule-set:private', 'mtalk.google.com']\n"
            "  newly-added-policy:\n    'example.org': 'malicious-entry'\n"
            "  proxy-server-nameserver: ['223.5.5.5']\n"
        )
        entries, start, end = parse_string_list_field(src, 'fake-ip-filter')
        self.assertEqual(entries, ['rule-set:private', 'mtalk.google.com'])
        self.assertEqual(src[start:end].strip().splitlines()[0], 'fake-ip-filter:')
        self.assertNotIn('malicious-entry', entries)
        self.assertTrue(src[end:].startswith('\n  newly-added-policy:'))

    def test_unknown_yaml_list_structure_fails_closed(self):
        with self.assertRaises(RuntimeError):
            parse_string_list_field("dns:\n  fake-ip-filter:\n    - 'mtalk.google.com'\n", 'fake-ip-filter')
        with self.assertRaises(RuntimeError):
            parse_string_list_field("dns:\n  fake-ip-filter: [['nested']]\n", 'fake-ip-filter')

    def test_tw_restored_after_full_script_upstream_removal(self):
        original = (ROOT / 'Script' / 'mihomoScript.js').read_text(encoding='utf-8')
        without_tw = re.sub(
            r"  \{\n    name: '台湾',\n.*?  \},\n",
            '',
            original,
            count=1,
            flags=re.S,
        )
        self.assertNotEqual(without_tw, original)
        restored = ensure_full_script_tw(without_tw, Path('Script/mihomoScript.js'))
        verify_tw_full_js(restored, Path('Script/mihomoScript.js'))
        self.assertEqual(ensure_full_script_tw(restored, Path('Script/mihomoScript.js')), restored)

    def test_unified_tw_restoration_preserves_group_types_and_order(self):
        path = Path('mihomoScript.js')
        fixture = (
            "const nodeGroupDefinitions = [\n"
            "  {\n    name: '香港',\n    type: 'region',\n  },\n"
            "  {\n    name: lowRateGroupName,\n    type: 'rate',\n  },\n"
            "  {\n    name: homeGroupName,\n    type: 'home',\n  },\n];\n"
        )
        restored = ensure_full_script_tw(fixture, path)
        verify_tw_full_js(restored, path)
        self.assertIn("name: '台湾',\n    type: 'region',", restored)
        self.assertLess(restored.index("name: '台湾'"), restored.index("name: lowRateGroupName"))
        self.assertEqual(restored, ensure_full_script_tw(restored, path))
        self.assertIn("name: homeGroupName,\n    type: 'home',", restored)
        with self.assertRaises(RuntimeError):
            ensure_full_script_tw(restored.replace("name: '台湾',\n    type: 'region',",
                                                   "name: '台湾',\n    type: 'rate',"), path)
        with self.assertRaises(RuntimeError):
            ensure_full_script_tw(fixture + "const regionDefinitions = [\n];\n", path)
        with self.assertRaises(RuntimeError):
            ensure_full_script_tw(fixture.replace('name: lowRateGroupName', 'name: anotherGroupName'), path)

    def test_legacy_tw_array_still_supported(self):
        fixture = "const regionDefinitions = [\n  {\n    name: '香港',\n  },\n];\n"
        path = Path('mihomoScript.js')
        restored = ensure_full_script_tw(fixture, path)
        verify_tw_full_js(restored, path)
        self.assertNotIn("type: 'region'", restored)
        self.assertEqual(restored, ensure_full_script_tw(restored, path))
        with self.assertRaises(RuntimeError):
            ensure_full_script_tw(fixture.replace('regionDefinitions', 'unknownDefinitions'), path)

    def test_tw_restored_if_static_upstream_drops_region(self):
        for name in ('mihomoConfig.yaml', 'mihomoConfigLite.yaml'):
            with self.subTest(name=name):
                original = (ROOT / 'Config' / name).read_text(encoding='utf-8')
                without_tw = re.sub(r'(?m)^  TW_filter:.*\n', '', original, count=1)
                without_tw = re.sub(
                    r"(?ms)^  - name: '台湾'\n.*?(?=  - name: '低倍率节点'\n)",
                    '',
                    without_tw,
                    count=1,
                )
                self.assertNotEqual(without_tw, original)
                without_tw = without_tw.replace("'台湾',", '')
                without_tw = without_tw.replace('|' + TW_PATTERN, '')
                restored = ensure_static_tw(without_tw, Path(name))
                verify_tw_static(restored, Path(name))
                self.assertEqual(ensure_static_tw(restored, Path(name)), restored)

    def test_legacy_tw_groups_are_deduplicated(self):
        for filename in ('mihomoConfig.yaml', 'mihomoConfigLite.yaml'):
            original = (ROOT / 'Config' / filename).read_text(encoding='utf-8')
            # Exercise the exact migration from a previous NetWeave build.
            legacy = (
                "  - name: '台湾省'\n"
                "    <<: [*group_common_select, *TW_filter]\n"
                "    include-all: true\n"
                "    proxies: ['台湾省-自动选择']\n"
                "    icon: 'https://example.com/Taiwan.svg'\n"
                "  - name: '台湾省-自动选择'\n"
                "    <<: [*group_common_auto, *TW_filter]\n"
            )
            fixture = original.replace("  - name: '低倍率节点'\n", legacy + "  - name: '低倍率节点'\n", 1)
            fixture = fixture.replace("'台湾',", "'台湾省', '台湾',", 1)
            result = ensure_static_tw(fixture, Path(filename))
            verify_tw_static(result, Path(filename))
            self.assertNotIn("  - name: '台湾省'\n", result)
            self.assertEqual(result, ensure_static_tw(result, Path(filename)))

        js = (ROOT / 'Script' / 'mihomoScript.js').read_text(encoding='utf-8')
        legacy_js = (
            "  {\n"
            "    name: '台湾省',\n"
            "    flag: '🇹🇼',\n"
            "    regex: /🇹🇼|台湾|taiwan/i,\n"
            "    icon: 'https://example.com/Taiwan.svg',\n"
            "  },\n"
        )
        fixture = js.replace("  {\n    name: '台湾',\n", legacy_js + "  {\n    name: '台湾',\n", 1)
        result = ensure_full_script_tw(fixture, Path('mihomoScript.js'))
        verify_tw_full_js(result, Path('mihomoScript.js'))
        self.assertEqual(result, ensure_full_script_tw(result, Path('mihomoScript.js')))



if __name__ == '__main__':
    unittest.main()
