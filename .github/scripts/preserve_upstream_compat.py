from pathlib import Path
import re
import ast
import json
import hashlib

STATIC_FILES = [
    Path('Config/mihomoConfig.yaml'),
    Path('Config/mihomoConfigLite.yaml'),
]
JS_FILES = [
    Path('Script/Script.js'),
    Path('Script/mihomoScript.js'),
]

CHINA_DOH = [
    'https://223.5.5.5/dns-query#DIRECT',
    'https://1.12.12.12/dns-query#DIRECT',
]


def dns_array_block(name, indent=''):
    return (
        f'{indent}{name}:\n'
        f'{indent}  &{name} [\n'
        + ''.join(f"{indent}    '{item}',\n" for item in CHINA_DOH)
        + f'{indent}  ]\n'
    )


def ensure_static_upstream_dns_values(text, path):
    # MyClash 现在将这些锚点放在 YAML 顶层；旧版则嵌套在 dns_common 下。
    # 依据两个定义的实际缩进重建，保留两种布局以及后面的 dns 块。
    default_match = re.search(r'(?m)^(?P<indent>[ \t]*)defaultDNS:.*$', text)
    proxy_match = re.search(r'(?m)^(?P<indent>[ \t]*)proxyServerDNS:.*$', text)
    if (
        default_match is None
        or proxy_match is None
        or proxy_match.start() <= default_match.start()
        or default_match.group('indent') != proxy_match.group('indent')
    ):
        raise RuntimeError(f'{path}: upstream defaultDNS/proxyServerDNS block not found')

    start = default_match.start()
    dns_section = text.find('\ndns:\n', proxy_match.end())
    if dns_section == -1:
        raise RuntimeError(f'{path}: dns section not found after DNS anchors')

    indent = default_match.group('indent')
    replacement = dns_array_block('defaultDNS', indent) + dns_array_block('proxyServerDNS', indent)
    return text[:start] + replacement + text[dns_section:]


def ensure_static_china_doh(text, path):
    if '&chinaDohDNS' in text:
        return text

    line = "  chinaDohDNS: &chinaDohDNS [" + ", ".join(f"'{item}'" for item in CHINA_DOH) + "]\n"

    if 'dns_common:\n' in text:
        marker = '\ndns:\n'
        idx = text.find(marker)
        if idx == -1:
            raise RuntimeError(f'{path}: dns section not found after dns_common')
        return text[:idx] + line + text[idx:]

    marker = '\ndns:\n'
    idx = text.find(marker)
    if idx == -1:
        raise RuntimeError(f'{path}: dns section not found')
    return text[:idx] + '\n' + line.lstrip() + text[idx:]


def patch_static_dns(text, path):
    text = ensure_static_upstream_dns_values(text, path)
    text = ensure_static_china_doh(text, path)

    default_ns = re.compile(r"(?m)^(\s*)default-nameserver:\s*\*(?:defaultDNS|chinaDNS|chinaDohDNS)\s*$")
    if not default_ns.search(text):
        raise RuntimeError(f'{path}: supported default-nameserver layout not found')
    text = default_ns.sub(r"\1default-nameserver: *chinaDohDNS", text, count=1)

    proxy_ns = re.compile(r"(?m)^(\s*)proxy-server-nameserver:\s*\*(?:proxyServerDNS|chinaDNS|chinaDohDNS)\s*$")
    if not proxy_ns.search(text):
        raise RuntimeError(f'{path}: supported proxy-server-nameserver layout not found')
    text = proxy_ns.sub(r"\1proxy-server-nameserver: *chinaDohDNS", text, count=1)

    # preserve_downstream.py 的静态 fake-ip patch 以 proxy-server-nameserver
    # 作为 fake-ip-filter 的结束锚点；将上游的新字段顺序规范为安全顺序。
    new_order = (
        '  default-nameserver: *chinaDohDNS\n'
        '  proxy-server-nameserver: *chinaDohDNS\n'
    )
    safe_order = (
        '  proxy-server-nameserver: *chinaDohDNS\n'
        '  default-nameserver: *chinaDohDNS\n'
    )
    text = text.replace(new_order, safe_order, 1)

    return text


def patch_static_tun(text, path):
    # Bettbox 已支持 mips；TUN stack 直接跟随上游，不再强制回退为 system。
    return text

def replace_js_array_constant(text, name, path):
    marker = f'const {name} = ['
    start = text.find(marker)
    if start == -1:
        raise RuntimeError(f'{path}: {name} constant not found')
    end = text.find('];', start)
    if end == -1:
        raise RuntimeError(f'{path}: {name} constant closing marker not found')

    block = (
        f'const {name} = [\n'
        + ''.join(f"  '{item}',\n" for item in CHINA_DOH)
        + '];'
    )
    return text[:start] + block + text[end + 2:]


def ensure_js_upstream_dns_values(text, path):
    for legacy, current in (('defaultDNS', 'defaultDns'), ('proxyServerDNS', 'proxyServerDns')):
        name = current if f'const {current} = [' in text else legacy
        text = replace_js_array_constant(text, name, path)
    return text


def ensure_js_china_doh(text, path):
    if 'const chinaDohDNS = [' in text:
        return text

    marker = '/**\n * hosts 匹配优先级'
    idx = text.find(marker)
    if idx == -1:
        raise RuntimeError(f'{path}: DNS constants insertion marker not found')

    block = (
        'const chinaDohDNS = [\n'
        + ''.join(f"  '{item}',\n" for item in CHINA_DOH)
        + '];\n\n'
    )
    return text[:idx] + block + text[idx:]


def patch_js_dns(text, path):
    text = ensure_js_upstream_dns_values(text, path)
    text = ensure_js_china_doh(text, path)

    default_ns = re.compile(
        r"(?m)^(\s*)'default-nameserver':\s*(?:defaultDNS|defaultDns|chinaDNS|chinaDns|chinaDohDNS),\s*$"
    )
    if not default_ns.search(text):
        raise RuntimeError(f'{path}: supported default-nameserver layout not found')
    text = default_ns.sub(r"\1'default-nameserver': chinaDohDNS,", text, count=1)

    proxy_ns = re.compile(
        r"(?m)^(\s*)'proxy-server-nameserver':\s*(?:proxyServerDNS|proxyServerDns|chinaDNS|chinaDns|chinaDohDNS),\s*$"
    )
    if not proxy_ns.search(text):
        raise RuntimeError(f'{path}: supported proxy-server-nameserver layout not found')
    text = proxy_ns.sub(r"\1'proxy-server-nameserver': chinaDohDNS,", text, count=1)

    return text


def normalize_js_fake_ip_filter(text, path):
    marker = "'fake-ip-filter': ["
    pos = text.find(marker)
    if pos == -1:
        raise RuntimeError(f'{path}: fake-ip-filter not found before downstream patch')

    line_start = text.rfind('\n', 0, pos) + 1
    line_end = text.find('\n', pos)
    if line_end == -1:
        line_end = len(text)

    # Lite 上游会把整个数组压成单行；主 patch 按条目行处理，所以先展开成和全量版一致的格式。
    line = text[line_start:line_end]
    open_bracket = line.find('[')
    close_bracket = line.rfind(']')
    if open_bracket != -1 and close_bracket > open_bracket:
        indent = line[: len(line) - len(line.lstrip())]
        prop = line[:open_bracket].rstrip()
        inner = line[open_bracket + 1 : close_bracket]
        entries = [item.strip() for item in inner.split(',') if item.strip()]
        if not any(item == '...proxyFakeIpFilter' for item in entries):
            if 'const proxyFakeIpFilter =' not in text:
                raise RuntimeError(f'{path}: proxyFakeIpFilter variable and spread are both missing')
            entries.append('...proxyFakeIpFilter')

        rebuilt = (
            f'{prop} [\n'
            + ''.join(f'{indent}  {entry},\n' for entry in entries)
            + f'{indent}],'
        )
        return text[:line_start] + rebuilt + text[line_end:]

    # 多行布局只需确认 spread 存在；若上游删除但变量仍存在，则补到数组结尾。
    spread_pos = text.find('...proxyFakeIpFilter,', pos)
    if spread_pos != -1:
        return text

    if 'const proxyFakeIpFilter =' not in text:
        raise RuntimeError(f'{path}: proxyFakeIpFilter variable and spread are both missing')

    close = text.find('\n    ],', pos)
    if close == -1:
        raise RuntimeError(f'{path}: fake-ip-filter closing bracket not found')
    return text[:close] + '\n      ...proxyFakeIpFilter,' + text[close:]


def patch_js_tun(text, path):
    # Bettbox 已支持 mips；TUN stack 直接跟随上游，不再强制回退为 system。
    return text

def patch_static(path):
    text = path.read_text(encoding='utf-8')
    text = patch_static_dns(text, path)
    text = patch_static_tun(text, path)
    path.write_text(text, encoding='utf-8')


def patch_js(path):
    text = path.read_text(encoding='utf-8')
    text = patch_js_dns(text, path)
    text = normalize_js_fake_ip_filter(text, path)
    text = patch_js_tun(text, path)
    path.write_text(text, encoding='utf-8')



SMART_GROUP_NAME_GUARD = '''/**
 * 保留与新增智能选择组同名的节点，避免 Concord 拒绝配置，并同步节点引用。
 *
 * @param {object[]} filteredProxies 订阅节点
 * @param {object[]} customProxies 自定义节点
 * @param {string[]} customProxyNames 自定义节点名称列表（亦为自建组成员）
 */
function reserveSmartGroupName(filteredProxies, customProxies, customProxyNames) {
  if (!ruleOptionsEnable.智能选择) return;
  const reservedName = '智能选择';
  const usedNames = new Set([...filteredProxies, ...customProxies, ...directProxies].map((proxy) => proxy.name));
  if (!usedNames.has(reservedName)) return;

  let replacement = `节点-${reservedName}`;
  while (usedNames.has(replacement)) replacement = `节点-${replacement}`;
  for (const proxies of [filteredProxies, customProxies]) {
    for (let index = 0; index < proxies.length; index++) {
      const proxy = proxies[index];
      if (proxy.name === reservedName || proxy['dialer-proxy'] === reservedName) {
        proxies[index] = {
          ...proxy,
          ...(proxy.name === reservedName && { name: replacement }),
          ...(proxy['dialer-proxy'] === reservedName && { 'dialer-proxy': replacement }),
        };
      }
    }
  }
  const customIndex = customProxyNames.indexOf(reservedName);
  if (customIndex !== -1) customProxyNames[customIndex] = replacement;
}

'''


def patch_concord_smart_group_name(path):
    text = path.read_text(encoding='utf-8')
    marker = '// --- 主入口 ---'
    call = '  reserveSmartGroupName(filteredProxies, customProxies, customProxyNames);'
    legacy_anchor = '  const { customProxies, customProxyNames, customNodeGroup } = buildCustomGroup(filteredProxies);'
    patched_anchor = next(after for before, after in NODE_CLEANUP_REPLACEMENTS if legacy_anchor in before)
    anchors = [anchor for anchor in (legacy_anchor, patched_anchor) if text.count(anchor) == 1]
    if 'const nodeGroupConfigs = [' in text:
        return
    if text.count('function reserveSmartGroupName(') == 0:
        if text.count(marker) != 1 or len(anchors) != 1 or call in text:
            raise RuntimeError(f'{path}: unsupported Concord smart group name guard layout')
        text = text.replace(marker, SMART_GROUP_NAME_GUARD + marker, 1)
        anchor = anchors[0]
        text = text.replace(anchor, anchor + '\n' + call, 1)
    if text.count('function reserveSmartGroupName(') != 1 or text.count(call) != 1:
        raise RuntimeError(f'{path}: Concord smart group name guard incomplete')
    path.write_text(text, encoding='utf-8')


# 广义 Google / AI 域名集与优先直连服务的确切交集由运行时下载的规则集决定。
# 保守地不生成对应广义 DNS 策略，保留原有 system / cn 兜底；避免覆盖直连服务。
DNS_OVERLAP_GUARD = """    // NetWeave: FCM / Microsoft 优先于 Google / AI；避免 DNS 被后续广义规则集接管。
    if ((svc.name === 'Google' && ruleOptionsEnable.FCM) || (svc.name === 'AI' && ruleOptionsEnable.Microsoft)) {
      continue;
    }
"""


SPLIT_DNS_OVERLAP_ANCHOR = '    if (!svc.reject && !svc.direct && svc.providers) {'
SPLIT_DNS_OVERLAP_GUARD = """    if (
      !svc.reject &&
      !svc.direct &&
      svc.providers &&
      !(svc.name === 'Google' && ruleOptionsEnable.FCM) &&
      !(svc.name === 'AI' && ruleOptionsEnable.Microsoft)
    ) {"""


def patch_dns_policy_overlap(text, path):
    if 'const functionalGroupConfigs = [' in text:
        anchor, guard = SPLIT_DNS_OVERLAP_ANCHOR, SPLIT_DNS_OVERLAP_GUARD
        if 'for (const group of functionalGroupConfigs)' in text:
            anchor, guard = anchor.replace('svc.', 'group.'), guard.replace('svc.', 'group.')
        if text.count(anchor) + text.count(guard) != 1:
            raise RuntimeError(f'{path}: unsupported functional DNS policy layout')
        return text.replace(anchor, guard, 1)
    start = text.find('function buildRuleSetDnsPolicy() {')
    if start == -1:
        raise RuntimeError(f'{path}: upstream DNS policy builder not found')
    end = text.find('\n  return ruleSetDnsPolicy;', start)
    if end == -1:
        raise RuntimeError(f'{path}: unsupported DNS policy builder layout')
    block = text[start:end]
    anchor = '    if (svc.reject || svc.direct || !ruleOptionsEnable[svc.name] || !svc.providers) continue;\n'
    if block.count(anchor) != 1:
        raise RuntimeError(f'{path}: unsupported DNS policy group selection')
    if block.count(DNS_OVERLAP_GUARD) == 0:
        if '// NetWeave: FCM / Microsoft' in block:
            raise RuntimeError(f'{path}: modified DNS overlap guard')
        block = block.replace(anchor, anchor + DNS_OVERLAP_GUARD, 1)
    if block.count(DNS_OVERLAP_GUARD) != 1:
        raise RuntimeError(f'{path}: duplicate DNS overlap guard')
    return text[:start] + block + text[end:]


def remove_bilibili_pcdn_blocks(text):
    # 上游的 PCDN 屏蔽会让播放器的主备地址同时失效。只删除指定的黑洞映射。
    return re.sub(
        r"""(?m)^(?:\n?[ \t]*(?://|#) 屏蔽哔哩哔哩PCDN[^\n]*|"""
        r"""[ \t]*['"]\+\.(?:mcdn\.bilivideo\.(?:com|cn)|edge\.mountaintoys\.cn|h2\.smtcdns\.net)"""
        r"""['"]:[ \t]*\[['"]0\.0\.0\.0['"]\],?)[ \t]*\n""",
        '', text,
    )


def ensure_bilibili_direct(text, path):
    # category-ads 也收录了这些视频节点，必须先于广告规则匹配。
    domains = ('mcdn.bilivideo.com', 'mcdn.bilivideo.cn', 'edge.mountaintoys.cn', 'h2.smtcdns.net')
    rules = [f'DOMAIN-SUFFIX,{domain},DIRECT' for domain in domains]
    ads = 'RULE-SET,category-ads,AdBlock'
    if ads not in text:
        return text
    if path.suffix == '.js':
        anchor = f"rules: ['{ads}'],"
        block = 'rules: [\n' + ''.join(f"      '{rule}',\n" for rule in [*rules, ads]) + '    ],'
    else:
        anchor = f'  - {ads}\n'
        block = ''.join(f'  - {rule}\n' for rule in [*rules, ads])
    if block in text:
        return text
    if text.count(anchor) != 1 or any(rule in text for rule in rules):
        raise RuntimeError(f'{path}: unexpected AdBlock rules, check Bilibili exceptions')
    return text.replace(anchor, block, 1)


# Upstream's 2026-12-24 fix stopped matching x0.6, but it also lost
# valid explicit x0.3 rates whenever a node name contained 期 or 剩.
# Match ASCII rates as complete numeric tokens, treating any Unicode decimal
# digit (including after punctuation) as a numeric continuation. Preserve the
# notice guard for bare decimals.
UPSTREAM_LOW_RATE_FRAGMENT = r'(?<![\d.])0(\.[0-5]|[*×✕✖⨯⨉x倍]))|(?:[*×✕✖⨯⨉x]0(?!\.))'
NETWEAVE_LOW_RATE_FRAGMENT = r'(?<![\p{Nd}.])(?<!\p{Nd}[．٫,，])0(\.(?:[0-4][0-9]*|50*)(?!\p{Nd}|[.．٫,，]\p{Nd})|[*×✕✖⨯⨉x倍]))|(?:[*×✕✖⨯⨉x]0(?:\.(?:[0-4][0-9]*|50*))?(?!\p{Nd}|[.．٫,，]\p{Nd}))'


def patch_low_rate_token(text):
    # Only replay against the known upstream fragment; leave later upstream
    # revisions intact so a genuinely different expression can be reviewed.
    tightened = UPSTREAM_LOW_RATE_FRAGMENT.replace(r'0(?!\.)', r'0(?:\s|$)')
    tightened_local = NETWEAVE_LOW_RATE_FRAGMENT.replace(
        r'0(?:\.(?:[0-4][0-9]*|50*))?(?!\p{Nd}|[.．٫,，]\p{Nd})',
        r'0(?:\.(?:[0-4][0-9]*|50*)(?!\p{Nd}|[.．٫,，]\p{Nd})|(?=$|\s|[.．٫,，](?!\p{Nd})))',
    )
    text = text.replace(tightened, tightened_local)
    text = text.replace(UPSTREAM_LOW_RATE_FRAGMENT, NETWEAVE_LOW_RATE_FRAGMENT)
    # Property escapes need Unicode mode in JS; the YAML filters use their
    # regex engine's native Unicode category syntax.
    return ''.join(
        line.replace('/i,', '/iu,') if (NETWEAVE_LOW_RATE_FRAGMENT in line or tightened_local in line) and line.lstrip().startswith('/') else line
        for line in text.splitlines(keepends=True)
    )


# A distinct raw name can now collapse when upstream strips invisible characters.
# Keep legacy first-wins dedup for other normalization collisions; allocate safe
# unique names for the new collisions and reserve the generated group namespace.
NODE_CLEANUP_OLD = '''  const renameMap = new Map();
  const normalizedProxies = [];
  const uniqueNames = new Set();

  for (const rawProxy of filteredRawProxies) {
    const normalized = normalizeProxyName(rawProxy);
    if (normalized.name !== rawProxy.name) {
      renameMap.set(rawProxy.name, normalized.name);
    }
    if (!uniqueNames.has(normalized.name)) {
      uniqueNames.add(normalized.name);
      normalizedProxies.push(normalized);
    }
  }
'''
NODE_CLEANUP_NEW = '''  const normalizedProxies = [];
  const uniqueNames = new Set();
  const legacyWinners = new Map();
  const reserved = reservedPolicyNames();
  const originalNames = new Set(originalProxies.map((proxy) => proxy.name));
  const unavailableAliases = new Set([...originalNames, ...customProxyConfigs.map((proxy) => proxy.name)]);
  const candidates = filteredRawProxies.map((rawProxy) => {
    const matches = getMatchedNodeGroups(rawProxy.name);
    return {
      rawProxy,
      matches,
      legacyName: normalizeProxyName(rawProxy, false, matches).name,
      normalized: normalizeProxyName(rawProxy, true, matches),
    };
  });
  const naturalNames = new Set(candidates.map(({ normalized }) => normalized.name));

  for (const { rawProxy, normalized, legacyName, matches } of candidates) {
    if (legacyWinners.has(legacyName)) {
      renameMap.set(rawProxy.name, legacyWinners.get(legacyName));
      continue;
    }
    const canonical = normalized.name;
    let name = canonical;
    if (reserved.has(name) || uniqueNames.has(name)) {
      do {
        name = `节点-${name}`;
      } while (reserved.has(name) || uniqueNames.has(name) || naturalNames.has(name) || unavailableAliases.has(name));
    }
    legacyWinners.set(legacyName, name);
    renameMap.set(rawProxy.name, name);
    uniqueNames.add(name);
    nodeGroupMatchCache.set(name, matches);
    normalizedProxies.push(name === canonical ? normalized : { ...normalized, name });
  }
'''
NODE_CLEANUP_HELPER = '''// NetWeave：节点名与当前配置的策略组、内置出口共用名称空间。
function reservedPolicyNames() {
  const names = new Set([
    'GLOBAL',
    '默认代理',
    '直连',
    'DIRECT',
    'REJECT',
    'REJECT-DROP',
    'PASS',
    '自建节点',
    '链式落地',
    '链式中转',
    ...directProxies.map((proxy) => proxy.name),
    ...serviceConfigs.filter((svc) => ruleOptionsEnable[svc.name]).map((svc) => svc.name),
  ]);
  if (!ruleOptionsEnable.极简国内外分流模式) {
    names.add('漏网之鱼');
    for (const name of [
      ...nodeGroupDefinitions.filter(({ name }) => ruleOptionsEnable[name]).map(({ name }) => name),
      '其他节点',
    ]) {
      names.add(name);
      names.add(`${name}-自动选择`);
      names.add(`${name}-智能选择`);
    }
  }
  return names;
}
'''
NODE_CLEANUP_REPLACEMENTS = [
    ('function normalizeProxyName(proxy) {', 'function normalizeProxyName(proxy, stripInvisible = true, originalMatches = null) {'),
    ('  const strippedName = toMatchableName(originalName);', '  const strippedName = stripInvisible ? toMatchableName(originalName) : originalName;'),
    ('  const matchedNodeGroups = getMatchedNodeGroups(originalName);', '  const matchedNodeGroups = originalMatches ?? getMatchedNodeGroups(originalName);'),
    ('  if (normalizedName !== originalName) {', '  if (originalMatches === null && normalizedName !== originalName) {'),
    ('function filterAndNormalizeProxies(config) {', 'function filterAndNormalizeProxies(config, renameMap = new Map()) {'),
    (NODE_CLEANUP_OLD, NODE_CLEANUP_NEW),
    ('  const filteredProxies = normalizedProxies.map((proxy) => fixDialerProxy(proxy, renameMap, normalizedProxyNames));', '''  const filteredProxies = normalizedProxies.map((proxy) => {
    const target = proxy['dialer-proxy'];
    const assigned = renameMap.get(target) ?? target;
    if (target && (assigned === proxy.name || (originalNames.has(target) && !renameMap.has(target)))) {
      const copy = { ...proxy };
      delete copy['dialer-proxy'];
      return copy;
    }
    return fixDialerProxy(proxy, renameMap, normalizedProxyNames);
  });'''),
    ('function buildCustomGroup(filteredProxies, customProxyList = customProxyConfigs) {', 'function buildCustomGroup(filteredProxies, customProxyList = customProxyConfigs, subscriptionRenames = new Map()) {'),
    ('''  const usedNames = new Set(filteredProxies.map((p) => p.name));
  const customPrefix = '自建-';
  const customProxies = [];

  for (const proxy of customProxyList) {
    const normalized = normalizeProxyName(proxy);
    let name = normalized.name;
    while (usedNames.has(name)) {
      name = normalizeProxyName({ name: `${customPrefix}${name}` }).name.replace(`${customPrefix} `, customPrefix);
    }
    usedNames.add(name);

    let customProxy = name === normalized.name ? normalized : { ...normalized, name };
    if (chainEnabled && customProxy['dialer-proxy'] !== dialerProxyName) {
      customProxy = { ...customProxy, 'dialer-proxy': dialerProxyName };
    }
    customProxies.push(customProxy);
  }
''', '''  const usedNames = new Set(filteredProxies.map((p) => p.name));
  const reserved = reservedPolicyNames();
  const customPrefix = '自建-';
  const customProxies = [];
  const customRenames = new Map();
  const candidates = customProxyList.map((proxy) => {
    const matches = nodeGroupDefinitions.filter((definition) => definition.regex.test(toMatchableName(proxy.name)));
    return { proxy, matches, normalized: normalizeProxyName(proxy, true, matches) };
  });
  const naturalNames = new Set(candidates.flatMap(({ proxy, normalized }) => [proxy.name, normalized.name]));

  for (const { proxy, normalized, matches } of candidates) {
    let name = normalized.name;
    if (usedNames.has(name) || reserved.has(name)) {
      const prefix = name === '智能选择' ? '节点-' : customPrefix;
      do {
        name = normalizeProxyName({ name: `${prefix}${name}` }, true, matches).name.replace(`${prefix} `, prefix);
      } while (usedNames.has(name) || reserved.has(name) || naturalNames.has(name));
    }
    usedNames.add(name);
    nodeGroupMatchCache.set(name, matches);
    if (!customRenames.has(proxy.name)) customRenames.set(proxy.name, name);

    let customProxy = name === normalized.name ? normalized : { ...normalized, name };
    if (chainEnabled && customProxy['dialer-proxy'] !== dialerProxyName) {
      customProxy = { ...customProxy, 'dialer-proxy': dialerProxyName };
    }
    customProxies.push(customProxy);
  }

  const resolveCustomDialers = (emittedGroups) => {
    if (chainEnabled) return;
    const policyTargets = new Set([
      'DIRECT',
      'REJECT',
      'REJECT-DROP',
      'PASS',
      ...directProxies.map(({ name }) => name),
      ...emittedGroups.map(({ name }) => name),
    ]);
    const groupsByName = new Map(emittedGroups.map((group) => [group.name, group]));
    // Plan all name resolutions before validating them. A relay can reach
    // this proxy through another proxy's dialer, not just group membership.
    const plannedDialers = new Map(
      [...filteredProxies, ...directProxies, ...customProxies].map((p) => [p.name, p['dialer-proxy']]),
    );
    const ambiguousGroups = [];
    const affected = [];
    for (const proxy of customProxies) {
      const target = proxy['dialer-proxy'];
      const assigned = subscriptionRenames.get(target) ?? customRenames.get(target);
      if (assigned === undefined) continue;
      affected.push({ proxy, target });
      // Preserve explicit group/built-in targets. Historical Concord Smart
      // collisions follow the renamed subscription/custom node.
      if (policyTargets.has(target) && target !== '智能选择') {
        if (groupsByName.has(target)) ambiguousGroups.push({ proxy, target, assigned });
      } else {
        plannedDialers.set(proxy.name, assigned);
      }
    }
    const reachesProxy = (target, proxyName, followDialers = true) => {
      const pending = [target];
      const visited = new Set();
      while (pending.length) {
        const name = pending.pop();
        if (name === proxyName) return true;
        if (visited.has(name)) continue;
        visited.add(name);
        pending.push(...(groupsByName.get(name)?.proxies || []));
        const dialer = plannedDialers.get(name);
        if (followDialers && dialer) pending.push(dialer);
      }
      return false;
    };
    // Direct group membership cannot be repaired by changing another
    // proxy's dialer. Resolve those cases first, then use a stable name order.
    ambiguousGroups.sort((a, b) => {
      const aDirect = reachesProxy(a.target, a.proxy.name, false);
      const bDirect = reachesProxy(b.target, b.proxy.name, false);
      if (aDirect !== bDirect) return aDirect ? -1 : 1;
      return a.proxy.name < b.proxy.name ? -1 : a.proxy.name > b.proxy.name ? 1 : 0;
    });
    // Only choose a distinct alias when it cannot lead back through any
    // planned dialer.
    for (let changed = true; changed;) {
      changed = false;
      for (const { proxy, target, assigned } of ambiguousGroups) {
        if (plannedDialers.get(proxy.name) !== target || assigned === target || assigned === proxy.name) continue;
        if (reachesProxy(target, proxy.name) && !reachesProxy(assigned, proxy.name)) {
          plannedDialers.set(proxy.name, assigned);
          changed = true;
        }
      }
    }
    // Restore every original group that is now safe in the settled graph.
    // Restoration is monotonic: each rewritten proxy is restored at most once.
    for (let changed = true; changed;) {
      changed = false;
      for (const { proxy, target } of ambiguousGroups) {
        if (plannedDialers.get(proxy.name) === target || reachesProxy(target, proxy.name)) continue;
        plannedDialers.set(proxy.name, target);
        changed = true;
      }
    }
    for (const { proxy, target } of affected) {
      const resolved = plannedDialers.get(proxy.name);
      if (reachesProxy(resolved, proxy.name)) {
        throw new Error(`自建节点「${proxy.name}」的中转「${target}」存在循环引用，请明确指定无循环的中转节点或策略组`);
      }
    }
    for (let index = 0; index < customProxies.length; index++) {
      const proxy = customProxies[index];
      const resolved = plannedDialers.get(proxy.name);
      if (resolved !== proxy['dialer-proxy']) {
        customProxies[index] = { ...proxy, 'dialer-proxy': resolved };
      }
    }
  };
'''),
    ('''  const filteredProxies = filterAndNormalizeProxies(config);

  const { customProxies, customProxyNames, customNodeGroup } = buildCustomGroup(filteredProxies);''', '''  const subscriptionRenames = new Map();
  const filteredProxies = filterAndNormalizeProxies(config, subscriptionRenames);

  const { customProxies, customProxyNames, customNodeGroup, resolveCustomDialers } = buildCustomGroup(
    filteredProxies,
    customProxyConfigs,
    subscriptionRenames,
  );'''),
    ('    return { customProxies: [], customProxyNames: [], customNodeGroup: null };', '    return { customProxies: [], customProxyNames: [], customNodeGroup: null, resolveCustomDialers: () => {} };'),
    ('''    customProxies,
    customProxyNames,
    customNodeGroup,
  };''', '''    customProxies,
    customProxyNames,
    customNodeGroup,
    resolveCustomDialers,
  };'''),
    ('''  newConfig['proxies'] = [...mappedProxies, ...customProxies, ...directProxies];
  newConfig['proxy-groups'] = [''', "  newConfig['proxy-groups'] = ["),
    ("  newConfig['rule-providers'] = finalRuleProviders;", '''  resolveCustomDialers(newConfig['proxy-groups']);
  newConfig['proxies'] = [...mappedProxies, ...customProxies, ...directProxies];
  newConfig['rule-providers'] = finalRuleProviders;'''),
]


def patch_split_node_cleanup(text, path):
    def unique(before, after):
        nonlocal text
        if text.count(after) == 1 and before not in text.replace(after, '', 1):
            return
        if text.count(before) != 1:
            raise RuntimeError(f'{path}: new node cleanup anchor missing or ambiguous: {before[:80]}')
        text = text.replace(before, after, 1)

    direct = 'directProxyConfigs' if 'const directProxyConfigs = [' in text else 'directProxies'
    base = 'baseGroupConfigs' if 'const baseGroupConfigs = [' in text else 'baseGroups'
    suffixed = "function reservedPolicyNames(nodeGroupNameSuffix = '')" in text
    if 'function reservedPolicyNames()' in text or suffixed:
        markers = (
            "function reservedPolicyNames(nodeGroupNameSuffix = '')" if suffixed else 'function reservedPolicyNames()',
            'function filterAndNormalizeProxies(' if suffixed else 'function filterAndNormalizeProxies(config, renameMap = new Map())',
            'const candidates = filteredCandidates;',
            'const legacyWinners = new Map();',
            'const resolveCustomDialers = (emittedGroups) => {',
            'resolveCustomDialers(proxyGroups);',
            f'const proxies = [...mappedProxies, ...customProxies, ...{direct}];',
        )
        if any(text.count(marker) != 1 for marker in markers):
            raise RuntimeError(f'{path}: incomplete split node cleanup')
        return text
    helper = NODE_CLEANUP_HELPER.replace(
        '...serviceConfigs.filter((svc) => ruleOptionsEnable[svc.name]).map((svc) => svc.name)',
        '...[...baseGroups, ...functionalGroupConfigs].filter((svc) => ruleOptionsEnable[svc.name]).map((svc) => svc.name)',
    ).replace('nodeGroupDefinitions', 'nodeGroupConfigs').replace('directProxies', direct).replace('baseGroups', base)
    unique('function normalizeProxyName(proxy) {', 'function normalizeProxyName(proxy, stripInvisible = true, originalMatches = null) {')
    unique('  const strippedName = toMatchableName(originalName);', '  const strippedName = stripInvisible ? toMatchableName(originalName) : originalName;')
    unique('  const matchedNodeGroups = getMatchedNodeGroups(strippedName);', '  const matchedNodeGroups = originalMatches ?? getMatchedNodeGroups(toMatchableName(originalName));')
    unique('  if (normalizedName !== originalName) {', '  if (originalMatches === null && normalizedName !== originalName) {')
    anchor = 'function filterAndNormalizeProxies(config) {'
    if text.count(anchor) != 1:
        raise RuntimeError(f'{path}: new filter function anchor missing')
    idx = text.rfind('/**', 0, text.index(anchor))
    text = text[:idx] + helper + '\n' + text[idx:]
    unique(anchor, 'function filterAndNormalizeProxies(config, renameMap = new Map()) {')
    unique('    normalizedCandidates.push({ rawName: proxy.name, proxy: normalizeProxyName(proxy) });', '''    const matches = nodeGroupConfigs.filter((definition) => definition.regex.test(toMatchableName(proxy.name)));
    normalizedCandidates.push({
      rawProxy: proxy,
      matches,
      legacyName: normalizeProxyName(proxy, false, matches).name,
      normalized: normalizeProxyName(proxy, true, matches),
    });''')
    unique('  const filteredCandidates = normalizedCandidates.filter(({ proxy }) => {\n    const matchedNodeGroups = getMatchedNodeGroups(proxy.name);','  const filteredCandidates = normalizedCandidates.filter(({ normalized: proxy, matches: matchedNodeGroups }) => {')
    anchor = '  const renameMap = new Map();'
    if text.count(anchor) != 1 or text.count('  const uniqueNames = new Set();') != 1:
        raise RuntimeError(f'{path}: unsupported split name allocation layout')
    old_start = text.index(anchor, text.index('function filterAndNormalizeProxies('))
    old_end = text.index('  const normalizedProxyNames = new Set', old_start)
    block = NODE_CLEANUP_NEW
    a, b = block.index('  const candidates = filteredRawProxies.map('), block.index('  const naturalNames')
    block = block[:a] + '  const candidates = filteredCandidates;\n' + block[b:]
    block = block.replace('originalProxies.map((proxy) => proxy.name)', 'originalProxies.map((proxy) => proxy?.name)').replace('customProxyConfigs.map((proxy) => proxy.name)', 'customProxyConfigs.map((proxy) => proxy?.name)')
    text = text[:old_start] + block + '\n' + text[old_end:]
    before, after = NODE_CLEANUP_REPLACEMENTS[6]
    unique(before, after)
    before, after = NODE_CLEANUP_REPLACEMENTS[7]
    unique(before, after)
    old_start = text.index('  const usedNames = new Set', text.index('function buildCustomGroup('))
    old_end = text.index('  const customProxyNames = customProxies.map', old_start)
    body = NODE_CLEANUP_REPLACEMENTS[8][1].replace('nodeGroupDefinitions','nodeGroupConfigs').replace('directProxies', direct)
    body = body.replace('customProxyList.map((proxy) => {', '''customProxyList.map((proxy, index) => {
    if (typeof proxy?.name !== 'string' || !proxy.name.trim()) {
      throw new Error(`自定义节点配置无效：第 ${index + 1} 个节点缺少有效的 name`);
    }''')
    # Previously approved behavior: explicit custom relays are preserved; now
    # reject missing targets (rather than silently connecting directly).
    body=body.replace('      if (assigned === undefined) continue;', '''      if (assigned === undefined) {
        if (target && !policyTargets.has(target) && !plannedDialers.has(target)) {
          throw new Error(`自建节点「${proxy.name}」的中转「${target}」不存在，请明确指定有效的中转节点或策略组`);
        }
        if (target) affected.push({ proxy, target });
        continue;
      }''')
    text = text[:old_start] + body + '\n' + text[old_end:]
    for before, after in NODE_CLEANUP_REPLACEMENTS[9:12]:
        unique(before, after)
    before = f'  const proxies = [...mappedProxies, ...customProxies, ...{direct}];\n  const proxyGroups = ['
    if text.count(before) != 1:
        raise RuntimeError(f'{path}: proxies before group anchor missing')
    text = text.replace(before, '  const proxyGroups = [', 1)
    unique('  validateUniqueNames(proxies, proxyGroups);',f'  resolveCustomDialers(proxyGroups);\n  const proxies = [...mappedProxies, ...customProxies, ...{direct}];\n  validateUniqueNames(proxies, proxyGroups);')
    return text

def patch_node_cleanup(text, path):
    if "const nodeGroupConfigs = [" in text:
        return patch_split_node_cleanup(text, path)
    if 'const nodeGroupDefinitions = [' not in text:
        if 'function reservedPolicyNames()' in text:
            raise RuntimeError(f'{path}: node cleanup layout changed')
        return text
    if 'const strippedName = toMatchableName(originalName);' not in text and 'function reservedPolicyNames()' not in text:
        raise RuntimeError(f'{path}: unsupported node cleanup normalization')
    for before, after in NODE_CLEANUP_REPLACEMENTS:
        # Contraction replacement: old anchor includes the shorter new anchor.
        if after in before and before != after and before in text:
            if text.count(before) != 1:
                raise RuntimeError(f'{path}: duplicate old node cleanup anchor: {before[:70]}')
            text = text.replace(before, after, 1)
            continue
        if text.count(after) == 1 and before not in text:
            continue
        # Some original strings are substrings of the new replacement, so a
        # unique complete new anchor is sufficient only if it is unchanged.
        if text.count(after) == 1:
            remainder = text.replace(after, '', 1)
            if before not in remainder:
                continue
        if text.count(before) != 1 or after in text:
            raise RuntimeError(f'{path}: node cleanup anchor missing or ambiguous: {before[:70]}')
        text = text.replace(before, after, 1)
    marker = 'function filterAndNormalizeProxies(config, renameMap = new Map()) {'
    if NODE_CLEANUP_HELPER not in text:
        if text.count(marker) != 1 or 'function reservedPolicyNames()' in text:
            raise RuntimeError(f'{path}: node cleanup helper anchor missing or ambiguous')
        position = text.index(marker)
        comment_start = text.rfind('/**', 0, position)
        if comment_start == -1 or not text[comment_start:position].rstrip().endswith('*/'):
            raise RuntimeError(f'{path}: node cleanup documentation anchor missing')
        text = text[:comment_start] + NODE_CLEANUP_HELPER + '\n' + text[comment_start:]
    if text.count(NODE_CLEANUP_HELPER) != 1:
        raise RuntimeError(f'{path}: duplicate node cleanup helper')
    return text


def ensure_adblock_default_pass(text, path):
    """Keep the AdBlock selector and its manual reject choices, with PASS first."""
    if 'RULE-SET,category-ads,AdBlock' not in text:
        return text
    old = "['REJECT', 'REJECT-DROP', 'PASS']"
    new = "['PASS', 'REJECT', 'REJECT-DROP']"
    if path.suffix == '.js':
        prefix = '? '
        old, new = prefix + old, prefix + new
    else:
        prefix = 'proxies_reject: &proxies_reject { proxies: '
        old, new = prefix + old + ' }', prefix + new + ' }'
    if text.count(old) + text.count(new) != 1:
        raise RuntimeError(f'{path}: unexpected AdBlock selector layout')
    return text.replace(old, new, 1)


def literal(value):
    if isinstance(value, str):
        return "'" + json.dumps(value, ensure_ascii=False)[1:-1].replace("'", "\\'") + "'"
    if isinstance(value, list):
        return '[' + ', '.join(literal(x) for x in value) + ']'
    if isinstance(value, bool):
        return str(value).lower()
    raise ValueError('unsupported factory literal')

def key(value):
    return value if re.fullmatch(r'[A-Za-z_$][A-Za-z0-9_$]*', value) else literal(value)

def provider(name, remote, ip, indent, bundle):
    if not all(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_@!.-]+', value) for value in (name, remote)):
        raise ValueError('unsupported factory provider path')
    base = 'ipCidrRuleProviderBase' if ip else 'domainRuleProviderBase'
    directory = 'geoip' if ip else 'geosite'
    return (
        f"{indent}{key(name)}: {{\n"
        f"{indent}  ...{base},\n"
        f"{indent}  url: `${{ruleSetBaseUrl}}{directory}/{remote}.mrs`,\n"
        f"{indent}  path: './ruleset/{name}.mrs',\n"
        + (f"{indent}  'path-in-bundle': 'geo/{directory}/{remote}.mrs',\n" if bundle else '')
        + f"{indent}}},\n"
    )

def normalize_factory_layout(text, path):
    """Normalize upstream's declarative factory calls for existing literal-block patches.

    Only the exact known static call grammar is recognized. The factory functions
    themselves remain intact; unknown options/layouts fail closed rather than being lost.
    """
    marker = 'const functionalGroupConfigs = [\n'
    if marker not in text:
        return text
    start = text.index(marker) + len(marker)
    end = text.index('\n];', start) + 1
    groups = text[start:end]
    if '  createFunctionalGroupConfig(' not in groups:
        return text
    bundle = 'concord' not in path.name.lower()
    # If upstream changes the implementation rather than merely its declared
    # options, the materialized literals may no longer be equivalent. Fail
    # closed until the new helper semantics have been audited.
    factories = (
        ('const createDomainRuleProvider = ', '\n});',
         '76d8856e44a9bd208b9142447d6ac5c89fd3eccc9f0bf58b71e9d14156bcf0d5' if bundle else
         '3cac68ee8b1b94964a1ead31aea1821e5cf07a17fc9fff9190aac85958a74150'),
        ('const createIpRuleProvider = ', '\n});',
         '1c608c43eead580953ec4d8d278b7a434c85f65bee2593b034d3bfbec71505d7' if bundle else
         '04774dd5160bea61d3b45b3c68a0ef5da4a6792bd8cdb4b67e20a78615eb86d7'),
        ('function createFunctionalGroupConfig(name, options) {', '\n}',
         'daad1048429e7952cf8f75225768d8d11c99a7afcfe4dc4883e434e276763bf8'),
    )
    for factory, terminator, expected in factories:
        first = text.index(factory)
        last = text.index(terminator, first) + len(terminator)
        if hashlib.sha256(text[first:last].encode()).hexdigest() != expected:
            raise ValueError(f'{path}: upstream factory semantics changed: {factory}')
    allowed = {'icon','ruleSetName','remoteFile','ipRuleSetName','ipRemoteFile','direct','reject','priority','defaultSelected','rules','ipRules'}
    pattern = re.compile(r"(?ms)^  createFunctionalGroupConfig\('(?P<name>[^']+)', \{(?P<body>.*?)\}\),\n")
    def convert(m):
        name = m['name']
        body = m['body']
        # Quote static property keys and translate only boolean tokens outside strings.
        tokens = re.compile(r"'(?:\\.|[^'\\])*'|\b[A-Za-z_$][A-Za-z0-9_$]*\b")
        def token(match):
            word = match[0]
            if word.startswith("'"):
                return word
            if re.match(r'\s*:', body[match.end():]):
                return repr(word)
            if word in ('true','false'):
                return word.title()
            raise ValueError(f'{path}: unknown factory token {word}')
        options = ast.literal_eval('{' + tokens.sub(token, body) + '}')
        if set(options) - allowed or not isinstance(options.get('icon'), str):
            raise ValueError(f'{path}: unsupported factory options {set(options) - allowed}')
        for field in ('icon', 'ruleSetName', 'remoteFile', 'ipRuleSetName', 'ipRemoteFile'):
            if field in options and (not isinstance(options[field], str) or not re.fullmatch(r'[A-Za-z0-9_@!.-]+', options[field])):
                raise ValueError(f'{path}: unsupported factory file name: {field}')
        for field in ('direct', 'reject', 'priority'):
            if field in options and not isinstance(options[field], bool):
                raise ValueError(f'{path}: unsupported factory boolean: {field}')
        for field in ('rules', 'ipRules'):
            if field in options and (not isinstance(options[field], list) or not all(isinstance(rule, str) for rule in options[field])):
                raise ValueError(f'{path}: unsupported factory rule list: {field}')
        if 'defaultSelected' in options:
            choice = options['defaultSelected']
            if not isinstance(choice, str) and not (isinstance(choice, list) and all(isinstance(item, str) for item in choice)):
                raise ValueError(f'{path}: unsupported factory default selection')
        domain = options.get('ruleSetName')
        ip = options.get('ipRuleSetName')
        routes = list(options.get('rules', []))
        ip_routes = list(options.get('ipRules', []))
        out = f"  {{\n    name: {literal(name)},\n    baseOption: selectBaseOption,\n"
        for flag in ('direct','reject','priority'):
            if options.get(flag):
                out += f'    {flag}: true,\n'
        if 'defaultSelected' in options:
            out += f"    defaultSelected: {literal(options['defaultSelected'])},\n"
        out += "    providers: {\n"
        if domain:
            out += provider(domain, options.get('remoteFile', domain), False, '      ', bundle)
            routes.append(f'RULE-SET,{domain},{name}')
        if ip:
            out += provider(ip + '_ip', options.get('ipRemoteFile', ip), True, '      ', bundle)
            ip_routes.append(f'RULE-SET,{ip}_ip,{name}')
        out += "    },\n" + f"    icon: `${{iconBaseUrl}}{options['icon']}.svg`,\n"
        for field, values in (('rules',routes),('ipRules',ip_routes)):
            if field == 'ipRules' and not values:
                continue
            if len(values) <= 1:
                out += f"    {field}: {literal(values)},\n"
            else:
                out += f"    {field}: [\n" + ''.join(f"      {literal(v)},\n" for v in values) + "    ],\n"
        return out + "  },\n"
    updated = pattern.sub(convert, groups)
    if 'createFunctionalGroupConfig(' in updated:
        raise ValueError(f'{path}: unrecognized functional group factory layout')
    text = text[:start] + updated + text[end:]
    start = text.index('const baseRuleProviders = {\n')
    end = text.index('\n};', start)
    base = text[start:end]
    base = re.sub(r"(?m)^  (?P<name>'[^']+'|[A-Za-z_$][A-Za-z0-9_$]*): create(?P<kind>Domain|Ip)RuleProvider\('(?P<remote>[^']+)'(?:, '(?P<cache>[^']+)')?\),$",
        lambda m: provider(m['cache'] or (m['remote'] + '_ip' if m['kind']=='Ip' else m['remote']), m['remote'], m['kind']=='Ip','  ',bundle).replace(
            '  ' + key(m['cache'] or (m['remote'] + '_ip' if m['kind']=='Ip' else m['remote'])) + ':', '  ' + m['name'] + ':', 1).rstrip('\n'),
        base)
    if re.search(r'create(?:Domain|Ip)RuleProvider\(', base):
        raise ValueError(f'{path}: unrecognized base provider factory layout')
    return text[:start] + base + text[end:]



def patch_aggregation_node_names(text, path):
    # New Bettbox node-group names depend on the profile suffix. Reserve those
    # names before either subscription or custom node normalization.
    if 'function getNodeGroupNameSuffix(profileName)' not in text:
        return text
    if "function reservedPolicyNames(nodeGroupNameSuffix = '')" in text:
        for marker in ("const nodeGroupNameSuffix = getNodeGroupNameSuffix(profileName);",
                       "const reserved = reservedPolicyNames(nodeGroupNameSuffix);"):
            if text.count(marker) != (1 if 'getNodeGroupNameSuffix' in marker else 2):
                raise RuntimeError(f'{path}: incomplete aggregation name protection')
        return text
    def replace(before, after, count=1):
        nonlocal text
        if text.count(before) != count:
            raise RuntimeError(f'{path}: aggregation name protection anchor missing: {before[:80]}')
        text = text.replace(before, after)
    replace('function reservedPolicyNames() {', "function reservedPolicyNames(nodeGroupNameSuffix = '') {")
    replace('      names.add(`${name}-智能选择`);', '''      names.add(`${name}-智能选择`);
      if (nodeGroupNameSuffix) {
        const suffixedName = `${name}${nodeGroupNameSuffix}`;
        names.add(suffixedName);
        names.add(`${suffixedName}-自动选择`);
        names.add(`${suffixedName}-智能选择`);
      }''')
    replace('function filterAndNormalizeProxies(config, renameMap = new Map()) {',
            "function filterAndNormalizeProxies(config, renameMap = new Map(), nodeGroupNameSuffix = '') {")
    replace('function buildCustomGroup(filteredProxies, customProxyList = customProxyConfigs, subscriptionRenames = new Map()) {',
            "function buildCustomGroup(filteredProxies, customProxyList = customProxyConfigs, subscriptionRenames = new Map(), nodeGroupNameSuffix = '') {")
    replace('const reserved = reservedPolicyNames();', 'const reserved = reservedPolicyNames(nodeGroupNameSuffix);', count=2)
    replace('  const nodeGroupNameSuffix = getNodeGroupNameSuffix(profileName);\n\n', '')
    replace('  const subscriptionRenames = new Map();\n  const filteredProxies = filterAndNormalizeProxies(config, subscriptionRenames);',
            '  const nodeGroupNameSuffix = getNodeGroupNameSuffix(profileName);\n  const subscriptionRenames = new Map();\n  const filteredProxies = filterAndNormalizeProxies(config, subscriptionRenames, nodeGroupNameSuffix);')
    replace('    subscriptionRenames,\n  );', '    subscriptionRenames,\n    nodeGroupNameSuffix,\n  );')
    return text


def main():
    for path in [*Path('Script').glob('*.js'), *Path('Config').glob('*.yaml')]:
        source = path.read_text(encoding='utf-8')
        prepared = normalize_factory_layout(source, path) if path.suffix == '.js' else source
        updated = patch_low_rate_token(ensure_bilibili_direct(remove_bilibili_pcdn_blocks(prepared), path))
        updated = ensure_adblock_default_pass(updated, path)
        if path.suffix == '.js':
            updated = patch_aggregation_node_names(patch_node_cleanup(updated, path), path)
        if updated != source:
            path.write_text(updated, encoding='utf-8')

    for file in STATIC_FILES:
        patch_static(file)
    for file in JS_FILES:
        patch_js(file)
    for path in (Path('Script/concordScript.js'), Path('Script/concordScriptLite.js')):
        patch_concord_smart_group_name(path)
    for path in (Path('Script/mihomoScript.js'), Path('Script/concordScript.js')):
        path.write_text(patch_dns_policy_overlap(path.read_text(encoding='utf-8'), path), encoding='utf-8')

    for file in STATIC_FILES:
        text = file.read_text(encoding='utf-8')
        if 'default-nameserver: *chinaDohDNS' not in text:
            raise RuntimeError(f'{file}: encrypted default DNS policy not preserved')
        if 'proxy-server-nameserver: *chinaDohDNS' not in text:
            raise RuntimeError(f'{file}: encrypted proxy-server DNS policy not preserved')
        if '&defaultDNS' not in text or '&proxyServerDNS' not in text:
            raise RuntimeError(f'{file}: upstream DNS compatibility anchors missing')

    for file in JS_FILES:
        text = file.read_text(encoding='utf-8')
        if "'default-nameserver': chinaDohDNS," not in text:
            raise RuntimeError(f'{file}: encrypted default DNS policy not preserved')
        if "'proxy-server-nameserver': chinaDohDNS," not in text:
            raise RuntimeError(f'{file}: encrypted proxy-server DNS policy not preserved')
        for legacy, current in (('defaultDNS', 'defaultDns'), ('proxyServerDNS', 'proxyServerDns')):
            name = current if f'const {current} = [' in text else legacy
            start = text.find(f'const {name} = [')
            end = text.find('];', start)
            if start == -1 or end == -1 or not all(item in text[start:end] for item in CHINA_DOH):
                raise RuntimeError(f'{file}: {name} does not mirror NetWeave encrypted DNS values')
        fake_ip_pos = text.find("'fake-ip-filter': [")
        spread_pos = text.find('...proxyFakeIpFilter,', fake_ip_pos)
        if fake_ip_pos == -1 or spread_pos == -1:
            raise RuntimeError(f'{file}: proxyFakeIpFilter spread is unavailable before downstream patch')

    full_script = Path('Script/mihomoScript.js').read_text(encoding='utf-8')
    static_full = Path('Config/mihomoConfig.yaml').read_text(encoding='utf-8')
    unit_tests = Path('Test/suites/unit.js').read_text(encoding='utf-8')
    if 'TW_filter:' in static_full and "台湾 01 → 台湾省" in unit_tests and "name: '台湾省'" not in full_script:
        raise RuntimeError('Script/mihomoScript.js: upstream still expects 台湾省 but full script does not define it')

    print('Upstream DNS, fake-ip layout and transitional region compatibility verified')


if __name__ == '__main__':
    main()
