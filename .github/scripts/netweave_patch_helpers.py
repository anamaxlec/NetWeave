"""Small, dependency-free and fail-closed NetWeave semantic patch helpers."""

import ast
import re

TW_REGION = '台湾'
TW_PATTERN = '🇹🇼|台湾|台北|高雄|(?<![A-Za-z])TWN?(?![A-Za-z])|taiwan'
TW_DIRECT_ICON = 'https://fastly.jsdelivr.net/gh/anamaxlec/NetWeave@main/Icons/svg/Taiwan.svg'


def parse_string_list_field(text, key):
    """Read only a bracket-style YAML string sequence; never consume later fields.

    Returns the literal entries, field-start offset and offset after closing ']'.
    Unknown layouts fail rather than silently corrupting an unrelated DNS option.
    """
    matches = list(re.finditer(r'(?m)^  ' + re.escape(key) + r':[ \t]*', text))
    if len(matches) != 1:
        raise RuntimeError(f'{key}: expected exactly one DNS field, found {len(matches)}')
    label_start = matches[0].start()
    cursor = matches[0].end()
    while cursor < len(text) and text[cursor].isspace():
        cursor += 1
    if cursor == len(text) or text[cursor] != '[':
        raise RuntimeError(f'{key}: unsupported YAML sequence layout (expected [..])')

    start = cursor
    quoted = None
    depth = 0
    end = None
    while cursor < len(text):
        ch = text[cursor]
        if quoted:
            if ch == '\\' and quoted == '"':
                cursor += 2
                continue
            if ch == quoted:
                if quoted == "'" and cursor + 1 < len(text) and text[cursor + 1] == "'":
                    cursor += 2
                    continue
                quoted = None
        elif ch in ("'", '"'):
            quoted = ch
        elif ch == '[':
            depth += 1
            if depth > 1:
                raise RuntimeError(f'{key}: nested YAML sequences are unsupported')
        elif ch == ']':
            depth -= 1
            if depth == 0:
                end = cursor + 1
                break
        cursor += 1
    if end is None or quoted:
        raise RuntimeError(f'{key}: unterminated YAML sequence')
    trailing = text[end:text.find('\n', end) if '\n' in text[end:] else len(text)]
    if trailing.strip() and not trailing.lstrip().startswith('#'):
        raise RuntimeError(f'{key}: unexpected content after sequence')
    try:
        entries = ast.literal_eval(text[start:end])
    except (SyntaxError, ValueError) as exc:
        raise RuntimeError(f'{key}: non-literal string sequence') from exc
    if not isinstance(entries, list) or any(not isinstance(item, str) for item in entries):
        raise RuntimeError(f'{key}: all sequence items must be literal strings')
    return entries, label_start, end


def _find_region_marker(text, marker, start=0):
    """Find exact line-level anchors in either flat or nested upstream YAML."""
    match = re.search(r'(?m)^[ \t]*' + re.escape(marker.lstrip()), text[start:])
    return start + match.start() if match else -1


def _insert_region_into_group(text, start_marker, end_marker, label):
    start = _find_region_marker(text, start_marker)
    end = _find_region_marker(text, end_marker, start + 1) if start != -1 else -1
    if start == -1 or end == -1:
        raise RuntimeError(f'{label}: group boundaries missing')
    block = text[start:end]
    if "'台湾'" in block:
        return text
    if "'新加坡'," not in block:
        raise RuntimeError(f'{label}: cannot find Singapore anchor')
    block = block.replace("'新加坡',", "'新加坡', '台湾',", 1)
    return text[:start] + block + text[end:]


def _remove_legacy_tw(text, path):
    for name in ('台湾省', '台湾省-自动选择'):
        marker = f"  - name: '{name}'\n"
        if text.count(marker) > 1:
            raise RuntimeError(f'{path}: duplicate legacy group {name}')
        if marker in text:
            pos = text.index(marker)
            following = re.search(r"(?m)^  - name: '[^']+'\n", text[pos + len(marker):])
            if not following:
                raise RuntimeError(f'{path}: missing group boundary for {name}')
            stop = pos + len(marker) + following.start()
            text = text[:pos] + text[stop:]
    return text.replace("'台湾省',", '').replace("'台湾省-自动选择',", '')


def ensure_static_tw(text, path):
    """Keep TW filter, memberships and both static groups even if upstream deletes them."""
    text = _remove_legacy_tw(text, path)
    if not re.search(r'(?m)^[ \t]*TW_filter:', text):
        m = re.search(r'(?m)^(?P<indent>[ \t]*)SG_filter:.*\n', text)
        if not m:
            raise RuntimeError(f'{path}: SG_filter anchor missing for TW restoration')
        text = (
            text[:m.end()]
            + f"{m.group('indent')}TW_filter: &TW_filter {{ filter: '(?i)({TW_PATTERN})' }}\n"
            + text[m.end():]
        )

    exclude = re.search(r"(?m)^(?P<indent>\s*)exclude-filter: '(?P<pattern>[^'\n]+)'(?P<suffix>,?)$", text)
    if not exclude:
        raise RuntimeError(f'{path}: exclude-filter structure not recognized')
    value = exclude.group('pattern')
    if 'taiwan' not in value:
        if not value.endswith(')'):
            raise RuntimeError(f'{path}: exclude-filter is not a parenthesized regex')
        value = value[:-1] + '|' + TW_PATTERN + ')'
        text = text[:exclude.start('pattern')] + value + text[exclude.end('pattern'):]

    for start, end, label in [
        ('  proxies_default:', '  proxies_direct:', 'proxies_default'),
        ('  proxies_direct:', '  proxies_reject:', 'proxies_direct'),
        ("  - name: '默认代理'\n", "  - name: '手动选择'\n", '默认代理'),
    ]:
        text = _insert_region_into_group(text, start, end, f'{path}: {label}')

    select = "  - name: '台湾'\n"
    auto = "  - name: '台湾-自动选择'\n"
    if (select not in text or auto not in text):
        if select in text or auto in text:
            raise RuntimeError(f'{path}: partial TW group; refusing to guess')
        anchor = "  - name: '低倍率节点'\n"
        if anchor not in text:
            raise RuntimeError(f'{path}: rate group anchor missing for TW restoration')
        group = (
            "  - name: '台湾'\n"
            "    <<: [*group_common_select, *TW_filter]\n"
            "    include-all: true\n"
            "    proxies: ['台湾-自动选择']\n"
            f"    icon: '{TW_DIRECT_ICON}'\n"
            "  - name: '台湾-自动选择'\n"
            "    <<: [*group_common_auto, *TW_filter]\n\n"
        )
        text = text.replace(anchor, group + anchor, 1)
    return text


def _full_script_region_bounds(text, path):
    """Recognize the legacy region array or the unified node-group array."""
    markers = list(re.finditer(r'(?m)^const (regionDefinitions|nodeGroupDefinitions|nodeGroupConfigs) = \[\s*$', text))
    if len(markers) != 1:
        raise RuntimeError(f'{path}: expected exactly one known region definition array')
    start = markers[0].start()
    end = text.find('\n];', start)
    if end == -1:
        raise RuntimeError(f'{path}: region definition array closing boundary missing')
    return start, end, markers[0].group(1) != 'regionDefinitions'


def ensure_full_script_tw(text, path):
    if path.name != 'mihomoScript.js':
        return text
    start, end, unified = _full_script_region_bounds(text, path)
    block = text[start:end]
    block, legacy_count = re.subn(
        r"(?ms)^  \{\n    name: '台湾省',\n.*?^  \},\n",
        '',
        block,
    )
    if legacy_count > 1:
        raise RuntimeError(f'{path}: duplicate legacy TW regions')
    existing = list(re.finditer(r"(?ms)^  \{\n    name: '台湾',\n.*?^  \},", block))
    if len(existing) > 1:
        raise RuntimeError(f'{path}: duplicate TW regions')
    if existing:
        if unified and "type: 'region'," not in existing[0].group():
            raise RuntimeError(f'{path}: TW node group is not a region')
        return text[:start] + block + text[end:]
    region = (
        "  {\n"
        "    name: '台湾',\n"
        + ("    type: 'region',\n" if unified else "")
        + "    flag: '🇹🇼',\n"
        "    regex: /" + TW_PATTERN + "/i,\n"
        "    icon: " + chr(96) + '$' + "{iconBaseUrl}Taiwan.svg" + chr(96) + ",\n"
        "  },\n"
    )
    if unified:
        anchor = "  {\n    name: lowRateGroupName,\n    type: 'rate',"
        if block.count(anchor) != 1:
            raise RuntimeError(f'{path}: unified rate group anchor missing or ambiguous')
        block = block.replace(anchor, region + anchor, 1)
    else:
        block += '\n' + region
    return text[:start] + block + text[end:]



def verify_tw_static(text, path):
    if any(label in text for label in ("  - name: '台湾省'\n", "  - name: '台湾省-自动选择'\n", "'台湾省',")):
        raise RuntimeError(f'{path}: legacy TW group remains')
    if text.count("  - name: '台湾'\n") != 1 or text.count("  - name: '台湾-自动选择'\n") != 1:
        raise RuntimeError(f'{path}: expected exactly one TW group pair')
    if not re.search(r'(?m)^[ \t]*TW_filter:', text):
        raise RuntimeError(f'{path}: TW protection missing TW_filter')
    for value in ("  - name: '台湾'\n", "  - name: '台湾-自动选择'\n"):
        if value not in text:
            raise RuntimeError(f'{path}: TW protection missing {value}')
    for start, end in [
        ('  proxies_default:', '  proxies_direct:'),
        ('  proxies_direct:', '  proxies_reject:'),
        ("  - name: '默认代理'\n", "  - name: '手动选择'\n"),
    ]:
        a = _find_region_marker(text, start)
        b = _find_region_marker(text, end, a + 1) if a != -1 else -1
        if a == -1 or b == -1 or "'台湾'" not in text[a:b]:
            raise RuntimeError(f'{path}: TW missing from an upstream shared group')


def verify_tw_full_js(text, path):
    if "name: '台湾省'" in text:
        raise RuntimeError(f'{path}: legacy TW region remains')
    start, end, unified = _full_script_region_bounds(text, path)
    matches = list(re.finditer(r"(?ms)^  \{\n    name: '台湾',\n.*?^  \},", text[start:end]))
    if len(matches) != 1 or (unified and "type: 'region'," not in matches[0].group()):
        raise RuntimeError(f'{path}: TW region missing or invalid in full script')


def js_domain_provider_base(text):
    """Recognize both known upstream names, and reject unknown or ambiguous layouts."""
    declarations = re.findall(
        r"(?m)^const (ruleProviderCommonDomain|domainRuleProviderBase) = \{[ \t]*$",
        text,
    )
    if len(declarations) != 1:
        raise RuntimeError('expected exactly one known JS domain rule provider base')
    return declarations[0]


def verify_googlefcm_provider(text, path):
    """Check the always-available domain provider without pinning a CDN hostname.

    The source may be an upstream mirror URL or the script's ruleSetBaseUrl.
    The provider itself, its rule behavior and its bundle path must remain intact.
    """
    if path.suffix == '.yaml':
        found = re.search(
            r"(?ms)^  googlefcm:\n(?P<body>.*?)(?=^  [a-zA-Z0-9_-]+:\n|\Z)",
            text,
        )
        if not found:
            raise RuntimeError(f'{path}: googlefcm provider missing')
        block = found.group('body')
        required = ("<<: *rule_providers_domain", "path: './ruleset/googlefcm.mrs'",
                    "path-in-bundle: 'geo/geosite/googlefcm.mrs'")
        url = re.search(r"(?m)^    url: '(https?://[^']+)'\s*$", block)
        valid_url = url is not None and url.group(1).endswith('/geo/geosite/googlefcm.mrs')
    else:
        start = text.find('const baseRuleProviders = {')
        end = text.find('// 策略组公共配置', start)
        if start == -1 or end == -1:
            raise RuntimeError(f'{path}: baseRuleProviders boundaries missing')
        found = re.search(
            r"(?ms)^  googlefcm: \{\n(?P<body>.*?)^  \},\n",
            text[start:end],
        )
        if not found:
            raise RuntimeError(f'{path}: base googlefcm provider missing')
        block = found.group('body')
        required = (f"...{js_domain_provider_base(text)},", "path: './ruleset/googlefcm.mrs'",
                    "'path-in-bundle': 'geo/geosite/googlefcm.mrs'")
        url = re.search(r"(?m)^    url: (?:'([^']+)'|`([^`]+)`),\s*$", block)
        value = next((v for v in url.groups() if v), '') if url else ''
        valid_url = (
            value.startswith('https://') and value.endswith('/geo/geosite/googlefcm.mrs')
        ) or value == '$' + '{ruleSetBaseUrl}geosite/googlefcm.mrs'

    if not valid_url or not all(field in block for field in required):
        raise RuntimeError(f'{path}: googlefcm provider has unexpected URL, behavior or bundle path')


# Keep the familiar NetWeave QUIC policy while accepting upstream rule-set migrations.
# The two current country-domain providers are "cn" and "geolocation-cn".
QUIC_RULE = "AND,((NETWORK,UDP),(DST-PORT,443),(NOT,((OR,((RULE-SET,geolocation-cn),(RULE-SET,cn),(RULE-SET,cn_ip,no-resolve)))))),REJECT"
KNOWN_UPSTREAM_QUIC_RULES = {
    QUIC_RULE,
    "AND,((NETWORK,UDP),(DST-PORT,443),(NOT,((OR,((RULE-SET,cn),(RULE-SET,cn_ip,no-resolve)))))),REJECT",
    "AND,((NETWORK,UDP),(DST-PORT,443),(NOT,((OR,((RULE-SET,geolocation-cn),(RULE-SET,cn_additional),(RULE-SET,cn_ip,no-resolve)))))),REJECT",
    "AND,((NETWORK,UDP),(DST-PORT,443),(NOT,((OR,((RULE-SET,cn_additional),(RULE-SET,cn_ip,no-resolve)))))),REJECT",
}


def ensure_quic_rule(text, path):
    """Normalize exactly one known QUIC rule, including commented upstream YAML.

    Prefer explicit failure for unknown QUIC semantics over silently replacing
    a new upstream policy with a stale, possibly invalid rule-set reference.
    """
    lines = text.splitlines(keepends=True)
    candidates = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if "AND,((NETWORK,UDP),(DST-PORT,443)" not in stripped:
            continue
        if path.suffix == ".yaml":
            raw = stripped.removeprefix("#").strip().removeprefix("-").strip()
        else:
            raw = stripped.rstrip(",").strip("'").strip('"')
        candidates.append((index, raw))

    if len(candidates) != 1:
        raise RuntimeError(f'{path}: expected one QUIC rule, got {len(candidates)}')
    index, upstream_rule = candidates[0]
    if upstream_rule not in KNOWN_UPSTREAM_QUIC_RULES:
        raise RuntimeError(f'{path}: upstream QUIC policy changed unexpectedly')

    if path.suffix == ".yaml":
        lines[index] = "  - " + QUIC_RULE + "\n"
        text = ''.join(lines)
        text = text.replace(
            "# 禁用国外 QUIC 流量（默认不启用，如果想启用请删除前面的#号注释）",
            "# 禁用国外 QUIC 流量（NetWeave 默认启用；国内域名与 IP 放行）",
        )
        return text

    lines[index] = "  '" + QUIC_RULE + "',\n"
    text = ''.join(lines)
    toggle_pattern = re.compile(r"(?m)^  (屏蔽国外QUIC|屏蔽代理QUIC流量): (true|false),")
    toggles = list(toggle_pattern.finditer(text))
    if len(toggles) != 1:
        raise RuntimeError(f'{path}: expected exactly one recognized QUIC toggle, got {len(toggles)}')
    name = toggles[0].group(1)
    return text.replace(f"  {name}: false,", f"  {name}: true,", 1)



def ensure_fcm_preferred_exit_before_selected(text, path):
    """Insert an optional FCM exit before default-selection validation.

    Upstream has used both a multiline and a one-line "const selected = ..."
    declaration. Never fall back to inserting after that calculation.
    """
    loop_end = text.find("  functionalGroups.push({\n    ...selectBaseOption,\n    name: '漏网之鱼'")
    if loop_end == -1:
        raise RuntimeError(f'{path}: service group construction loop not found')
    # New upstream layouts split service groups from configurable region groups.
    # The nearest recognized loop before the catch-all builds the service groups.
    loop_start = max(
        text.rfind(f'  for (const {variable} of {name}) {{', 0, loop_end)
        for variable in ('svc', 'group') for name in ('serviceConfigs', 'serviceGroupConfigs', 'functionalGroupConfigs')
    )
    if loop_start == -1:
        raise RuntimeError(f'{path}: service group construction loop not found')
    loop = text[loop_start:loop_end]
    variable = 'group' if loop.startswith('  for (const group of ') else 'svc'
    names = re.findall(r'(?m)^    (?:let|const) (groupProxies|functionalGroupProxies|functionalGroupProxyNames) =', loop)
    if len(names) != 1:
        raise RuntimeError(f'{path}: expected one service proxy list declaration')
    proxies = names[0]
    preferred_block = (
        f"    if ({variable}.preferredDirect && !{proxies}.includes({variable}.preferredDirect)) {{\n"
        f"      {proxies}.unshift({variable}.preferredDirect);\n"
        "    }\n\n"
    )
    if loop.count(preferred_block) > 1:
        raise RuntimeError(f'{path}: repeated preferredDirect insertion')
    loop = loop.replace(preferred_block, '', 1)

    marker = '    const defaultSelected =' if '    const defaultSelected =' in loop else '    const selected ='
    if loop.count(marker) != 1:
        raise RuntimeError(f'{path}: selected calculation missing or ambiguous')
    selected_pos = loop.index(marker)
    if not re.search(rf'(?m)^    (?:let|const) {proxies} =', loop[:selected_pos]):
        raise RuntimeError(f'{path}: groupProxies must be built before selection')

    loop = loop[:selected_pos] + preferred_block + loop[selected_pos:]
    return text[:loop_start] + loop + text[loop_end:]
