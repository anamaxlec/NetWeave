'use strict';

const fs = require('fs');
const path = require('path');
const ICON_BASE = 'https://fastly.jsdelivr.net/gh/anamaxlec/NetWeave@main/Icons/svg/';
const specificIcons = {
  AI: 'AI.svg',
  BT: 'BT.svg',
  Gemini: 'Gemini.svg',
  Anthropic: 'Anthropic.svg',
  OpenAI: 'OpenAI.svg',
  Nintendo: 'Nintendo.svg',
  SofaScore: 'SofaScore.svg',
  Twitter: 'X.svg',
  德国: 'Germany.svg',
  低倍率节点: 'RateLow.svg',
  高倍率节点: 'RateHigh.svg',
};

function verifyGroupIcon(h, group, label) {
  h.assert(
    typeof group.icon === 'string' && group.icon.startsWith(ICON_BASE),
    `${label}｜${group.name} 缺少本仓库 SVG 图标`,
  );
  const filename = group.icon.slice(ICON_BASE.length);
  h.assert(/^[A-Za-z0-9_-]+\.svg$/.test(filename), `${label}｜${group.name} 图标路径异常`);
  h.assert(fs.existsSync(path.resolve(__dirname, '../../Icons/svg', filename)), `${label}｜${filename} 不存在`);
  const expected =
    specificIcons[group.name] ||
    (group.name.endsWith('-自动选择') ? 'Auto.svg' : group.name.endsWith('-智能选择') ? 'Smart.svg' : null);
  if (expected) h.assertEqual(filename, expected, `${label}｜${group.name} 图标错配`);
}

const groupByName = (groups, name) => groups.find((g) => g.name === name);
const proxyNames = (proxies) => proxies.map((p) => p.name);

// NetWeave overrides the upstream public bootstrap DNS with domestic DoH.
const chinaDohDNS = ['https://223.5.5.5/dns-query#DIRECT', 'https://1.12.12.12/dns-query#DIRECT'];

/** 临时修改 ruleOptionsEnable 的若干选项，执行完成后恢复，避免污染后续用例 */
function withOptions(api, patch, fn) {
  const saved = {};
  for (const key of Object.keys(patch)) {
    saved[key] = api.ruleOptionsEnable[key];
    api.ruleOptionsEnable[key] = patch[key];
  }
  try {
    return fn();
  } finally {
    for (const key of Object.keys(patch)) api.ruleOptionsEnable[key] = saved[key];
  }
}

/**
 * 校验一次 main() 输出的结构不变量：策略组成员引用闭合、default-selected 合法、
 * 规则与 DNS 引用的规则集/目标存在，以及 rule-provider 元信息与内核契约一致。
 *
 * @param {object} h 测试执行器（Harness 实例）
 * @param {object} api 已加载脚本导出的符号集合（用于判断内核契约差异）
 * @param {object} out main() 产出的覆写配置
 * @param {string} label 场景标签（用于失败提示）
 */
function verifyOutputInvariants(h, api, out, label) {
  const proxyNameList = out.proxies.map((proxy) => proxy.name);
  const groupNameList = out['proxy-groups'].map((group) => group.name);
  const builtinTargets = ['DIRECT', 'REJECT', 'REJECT-DROP', 'PASS'];
  const validTargets = new Set([...proxyNameList, ...groupNameList, ...builtinTargets]);

  h.assertEqual(new Set(proxyNameList).size, proxyNameList.length, `${label}｜节点名称不应重复`);
  h.assertEqual(new Set(groupNameList).size, groupNameList.length, `${label}｜策略组名称不应重复`);
  h.assert(!proxyNameList.some((name) => groupNameList.includes(name)), `${label}｜节点与组名称不得重复`);

  for (const group of out['proxy-groups']) {
    verifyGroupIcon(h, group, label);
    h.assert(Array.isArray(group.proxies), `${label}｜策略组「${group.name}」缺少 proxies 列表`);
    for (const member of group.proxies) {
      h.assert(member !== group.name, `${label}｜策略组「${group.name}」不得自引用`);
      h.assert(validTargets.has(member), `${label}｜策略组「${group.name}」引用了不存在的成员「${member}」`);
    }
    if ('default-selected' in group) {
      h.assert(
        group.proxies.includes(group['default-selected']),
        `${label}｜策略组「${group.name}」的 default-selected「${group['default-selected']}」不在成员列表中`,
      );
    }
  }

  const providerNames = new Set(Object.keys(out['rule-providers'] || {}));
  for (const rule of out.rules) {
    for (const match of rule.matchAll(/RULE-SET,([^,()]+)/g)) {
      h.assert(providerNames.has(match[1]), `${label}｜规则「${rule}」引用了不存在的规则集「${match[1]}」`);
    }
    const ruleBody = rule.endsWith(',no-resolve') ? rule.slice(0, -',no-resolve'.length) : rule;
    const target = ruleBody.slice(ruleBody.lastIndexOf(',') + 1);
    h.assert(validTargets.has(target), `${label}｜规则「${rule}」引用了不存在的目标「${target}」`);
  }

  const dns = out.dns || {};
  for (const entry of dns['fake-ip-filter'] || []) {
    if (!entry.startsWith('rule-set:')) continue;
    const providerName = entry.slice('rule-set:'.length);
    h.assert(providerNames.has(providerName), `${label}｜fake-ip-filter 引用了不存在的规则集「${providerName}」`);
  }
  for (const [policyKey, policyValue] of Object.entries(dns['nameserver-policy'] || {})) {
    if (policyKey.startsWith('rule-set:')) {
      const providerName = policyKey.slice('rule-set:'.length);
      h.assert(providerNames.has(providerName), `${label}｜nameserver-policy 引用了不存在的规则集「${providerName}」`);
    }
    for (const item of Array.isArray(policyValue) ? policyValue : [policyValue]) {
      if (typeof item !== 'string') continue;
      const hashIndex = item.indexOf('#');
      if (hashIndex === -1) continue;
      const target = item.slice(hashIndex + 1);
      h.assert(validTargets.has(target), `${label}｜nameserver-policy 条目「${item}」引用了不存在的目标「${target}」`);
    }
  }

  for (const [name, provider] of Object.entries(out['rule-providers'] || {})) {
    h.assert(
      typeof provider.url === 'string' && provider.url.endsWith('.mrs'),
      `${label}｜规则集「${name}」url 应以 .mrs 结尾`,
    );
    h.assert(
      typeof provider.path === 'string' && provider.path.startsWith('./ruleset/') && provider.path.endsWith('.mrs'),
      `${label}｜规则集「${name}」path 应为 ./ruleset/*.mrs`,
    );
    h.assert(
      provider.behavior === 'domain' || provider.behavior === 'ipcidr',
      `${label}｜规则集「${name}」behavior 应为 domain 或 ipcidr`,
    );

    if (api.Compatible_With_Bettbox && name === 'nintendo') {
      // Nintendo is an intentional external MetaCubeX provider, not a Bettbox bundle entry.
      h.assertEqual(
        provider.url,
        'https://fastly.jsdelivr.net/gh/MetaCubeX/meta-rules-dat@meta/geo/geosite/nintendo.mrs',
      );
      h.assert(!('path-in-bundle' in provider), label + ' Nintendo must not claim a missing bundle entry');
    } else if (api.Compatible_With_Bettbox) {
      const bundlePath = provider['path-in-bundle'];
      const behaviorDir = provider.behavior === 'domain' ? 'geosite' : 'geoip';
      h.assert(typeof bundlePath === 'string', `${label}｜规则集「${name}」缺少 path-in-bundle`);
      h.assert(
        bundlePath.startsWith(`geo/${behaviorDir}/`),
        `${label}｜规则集「${name}」path-in-bundle「${bundlePath}」与 behavior「${provider.behavior}」不匹配`,
      );
      h.assert(
        provider.url.endsWith(`/${bundlePath.slice('geo/'.length)}`),
        `${label}｜规则集「${name}」url「${provider.url}」与 path-in-bundle「${bundlePath}」不对应`,
      );
    } else {
      h.assert(!('path-in-bundle' in provider), `${label}｜规则集「${name}」不应包含 path-in-bundle`);
    }
  }
}

/**
 * 集成测试：直接调用 main() 对模拟订阅进行覆写并断言输出。
 * The upstream runner supplies a script descriptor with its file path and metadata.
 * Derive the full/lite variant from the script path for NetWeave-specific assertions.
 */
function runIntegrationTests(h, api, fx, loadScript, script) {
  const scriptFile = typeof script === 'string' ? script : script.file;
  const meta = { full: scriptFile.endsWith('/mihomoScript.js') };
  // NetWeave applies its downstream patches to the two mihomo variants only.
  const netweaveVariant = meta.full || scriptFile.endsWith('/Script.js') || scriptFile.endsWith('/mihomoScriptLite.js');
  const netweaveTest = (name, test) => {
    if (netweaveVariant) h.test(name, test);
  };
  h.test('AdBlock 默认 PASS，保留拦截选项及规则', () => {
    const out = api.main(fx.typicalSubscription());
    h.assertDeep(groupByName(out['proxy-groups'], 'AdBlock').proxies, ['PASS', 'REJECT', 'REJECT-DROP']);
    h.assert(out.rules.includes('RULE-SET,category-ads,AdBlock'));
    h.assert(out['rule-providers']['category-ads']);
    withOptions(api, { AdBlock: false }, () => {
      const disabled = api.main(fx.typicalSubscription());
      h.assert(!groupByName(disabled['proxy-groups'], 'AdBlock'));
      h.assert(!disabled.rules.includes('RULE-SET,category-ads,AdBlock'));
    });
  });
  if (meta.full || scriptFile.endsWith('/concordScript.js')) {
    h.test('OpenAI 与 Dot 先于广告拦截，关闭 OpenAI 时不残留专用路由', () => {
      const { rules } = api.main(fx.typicalSubscription());
      const ads = rules.indexOf('RULE-SET,category-ads,AdBlock');
      const openai = rules.indexOf('RULE-SET,openai,OpenAI');
      h.assert(openai >= 0 && openai < ads);
      for (const host of ['chatgpt.com', 'chatgpt.site', 'oaistatsig.com', 'dotmail.com']) {
        h.assert(rules.slice(0, openai).includes(`DOMAIN-SUFFIX,${host},OpenAI`), host);
      }
      for (const host of [
        'browser-intake-datadoghq.com',
        'rum.browser-intake-datadoghq.com',
        'o207216.ingest.sentry.io',
        'o207216.ingest.us.sentry.io',
        'o33249.ingest.sentry.io',
        'o33249.ingest.us.sentry.io',
        'openai.qualtrics.com',
      ]) {
        h.assert(rules.slice(0, openai).includes(`DOMAIN,${host},OpenAI`), host);
      }
      withOptions(api, { OpenAI: false }, () => {
        const disabled = api.main(fx.typicalSubscription()).rules;
        h.assert(!disabled.some((rule) => rule.endsWith(',OpenAI')));
        h.assert(disabled.includes('RULE-SET,category-ads,AdBlock'));
      });
    });
    h.test('OpenAI 与 Gemini 独立分流，通用 AI 位于服务规则之后', () => {
      const out = api.main(fx.typicalSubscription());
      const fallback = out.rules.indexOf('RULE-SET,ai,AI');
      const generalGoogle = out.rules.indexOf('RULE-SET,google,Google');
      h.assert(fallback > generalGoogle && generalGoogle >= 0);
      for (const [group, provider, host] of [
        ['Gemini', 'google_gemini', 'gemini.google.com'],
        ['OpenAI', 'openai', 'openai.com'],
      ]) {
        h.assert(groupByName(out['proxy-groups'], group));
        h.assert(out['rule-providers'][provider]);
        for (const rule of [`DOMAIN-SUFFIX,${host},${group}`, `RULE-SET,${provider},${group}`]) {
          const index = out.rules.indexOf(rule);
          h.assert(index >= 0 && index < generalGoogle, rule);
        }
      }
      for (const rule of ['RULE-SET,meta,Meta', 'RULE-SET,github,GitHub', 'RULE-SET,microsoft,Microsoft']) {
        const index = out.rules.indexOf(rule);
        h.assert(index >= 0 && index < fallback, rule);
      }
      h.assertEqual(out.rules.filter((rule) => rule.endsWith(',AI')).join(), 'RULE-SET,ai,AI');
    });
    h.test('Meta 全量分流：AI 域名与 Meta 规则集先于通用 AI', () => {
      const out = api.main(fx.typicalSubscription());
      h.assert(groupByName(out['proxy-groups'], 'Meta'));
      h.assert(out['rule-providers'].meta);
      const generic = out.rules.indexOf('RULE-SET,ai,AI');
      h.assert(generic >= 0);
      for (const host of [
        'meta.ai',
        'meta.com',
        'metaaiusercontent.com',
        'metaaivm.com',
        'llama.com',
        'muse.ai',
        'vibes.ai',
      ]) {
        const rule = `DOMAIN-SUFFIX,${host},Meta`;
        h.assert(out.rules.indexOf(rule) >= 0 && out.rules.indexOf(rule) < generic, rule);
        h.assertEqual(out.rules.filter((entry) => entry === rule).length, 1);
      }
      const provider = out.rules.indexOf('RULE-SET,meta,Meta');
      h.assert(provider >= 0 && provider < generic);
      h.assert(out.rules.includes('RULE-SET,facebook_ip,Meta'));
      withOptions(api, { Meta: false }, () => {
        const disabled = api.main(fx.typicalSubscription());
        h.assert(!groupByName(disabled['proxy-groups'], 'Meta'));
        h.assert(!disabled.rules.some((rule) => rule.endsWith(',Meta')));
      });
    });
  }
  h.test('SofaScore 分流：默认关闭，启用后独立路由且可选直连', () => {
    const domains = ['sofascore.com', 'sofascore.app', 'sofascore.ro', 'sofascore.com.tr'];
    const routes = domains.map((domain) => `DOMAIN-SUFFIX,${domain},SofaScore`);
    h.assertEqual(api.ruleOptionsEnable.SofaScore, false);
    if (api.Compatible_With_Bettbox) {
      h.assert(api.Compatible_With_Bettbox.policyGroupOptions.includes('SofaScore'));
      h.assertEqual(api.ruleOptionsEnable.SofaScore添加所有节点, false);
    }
    const disabled = api.main(fx.typicalSubscription());
    h.assert(!groupByName(disabled['proxy-groups'], 'SofaScore'));
    h.assert(!disabled.rules.some((rule) => rule.endsWith(',SofaScore')));
    const enabled = withOptions(api, { SofaScore: true }, () => api.main(fx.typicalSubscription()));
    const group = groupByName(enabled['proxy-groups'], 'SofaScore');
    h.assert(group);
    h.assertEqual(group.type, 'select');
    h.assertEqual(group.proxies[0], '默认代理');
    h.assert(group.proxies.includes('直连'));
    for (const route of routes) {
      h.assertEqual(enabled.rules.filter((rule) => rule === route).length, 1, route);
      h.assert(enabled.rules.indexOf(route) < enabled.rules.indexOf('RULE-SET,geolocation-!cn,默认代理'), route);
    }
    h.assertDeep(
      enabled.rules.filter((rule) => !routes.includes(rule)),
      disabled.rules,
    );
    h.assertDeep(enabled['rule-providers'], disabled['rule-providers']);
    h.assertDeep(enabled.dns, disabled.dns);
    verifyOutputInvariants(h, api, enabled, 'SofaScore 启用');
    const minimal = withOptions(api, { SofaScore: true, 极简国内外分流模式: true }, () =>
      api.main(fx.typicalSubscription()),
    );
    h.assert(!groupByName(minimal['proxy-groups'], 'SofaScore'));
    h.assert(!minimal.rules.some((rule) => rule.endsWith(',SofaScore')));
  });
  if (api.Compatible_With_Bettbox) {
    h.test('SofaScore 独立展开节点：只影响开启的分流组', () =>
      withOptions(api, { SofaScore: true, SofaScore添加所有节点: true, 分流组添加所有节点: false }, () => {
        const out = api.main(fx.minimalSubscription());
        h.assert(groupByName(out['proxy-groups'], 'SofaScore').proxies.includes('🇭🇰 香港 A'));
        h.assert(!groupByName(out['proxy-groups'], 'Google').proxies.includes('🇭🇰 香港 A'));
      }),
    );
  }
  // ---------------- 节点过滤与标准化 ----------------
  h.section('集成测试 · 节点过滤与标准化');
  h.test('节点过滤与标准化：剔除无效节点、保留有效节点并补国旗', () => {
    const out = api.main(fx.typicalSubscription());
    const n = proxyNames(out.proxies);
    for (const bad of ['DIRECT', 'REJECT', 'REMATCH', '官方网站', '剩余流量', '节点到期 2026-08-01']) {
      h.assert(!n.includes(bad), `不应包含节点 ${bad}`);
    }
    h.assert(n.includes('🇭🇰 HK 02 - 香港'));
    h.assert(n.includes('🇯🇵 JAPAN-02'));
    h.assert(n.includes('🇸🇬 SG 01 | 新加坡'));
  });
  h.test('dialer-proxy 引用修复：重命名同步 / 存活保留 / 被过滤移除', () => {
    const out = api.main(fx.typicalSubscription());
    // 指向被重命名节点 → 引用同步更新
    const renamed = out.proxies.find((x) => x.name === '🇯🇵 东京');
    h.assert(renamed, '节点 🇯🇵 东京 应存在');
    h.assertEqual(renamed['dialer-proxy'], '🇯🇵 日本大阪');
    // 指向存活未改名节点 → 引用保留
    const alive = out.proxies.find((x) => x.name === '🇭🇰 香港 04');
    h.assertEqual(alive['dialer-proxy'], '🇭🇰 香港 01 | 中转');
    // 指向被过滤节点 → 移除引用
    const filtered = out.proxies.find((x) => x.name === '测试节点A');
    h.assert(filtered, '节点 测试节点A 应存在');
    h.assert(!('dialer-proxy' in filtered), '应移除指向已过滤节点的引用');
  });
  h.test('标准化后重名节点去重，保留首个且地区组不重复', () => {
    const cfg = fx.minimalSubscription();
    // 与既有 '🇭🇰 香港 A' 归一化后同名的节点（'香港 A' → '🇭🇰 香港 A'）
    cfg.proxies.push({
      name: '香港 A',
      type: 'ss',
      server: 'dup.example.com',
      port: 443,
      cipher: 'aes-256-gcm',
      password: 'x',
    });
    const out = api.main(cfg);
    const n = proxyNames(out.proxies);
    h.assertEqual(n.filter((x) => x === '🇭🇰 香港 A').length, 1, '同名节点应只保留一个');
    h.assertEqual(out.proxies.find((p) => p.name === '🇭🇰 香港 A').server, 'a.example.com', '应保留首个出现的节点');
    const hkGroup = groupByName(out['proxy-groups'], '香港');
    h.assertEqual(hkGroup.proxies.filter((x) => x === '🇭🇰 香港 A').length, 1, '地区组内不应出现重复节点');
  });

  h.test('不可见字符清理后同名的不同订阅节点均保留且中转引用准确', () => {
    for (const reversed of [false, true]) {
      const cfg = fx.minimalSubscription();
      const raw = cfg.proxies[0];
      const colliding = [
        { ...raw, name: 'HK 99', server: 'visible.example.com' },
        { ...raw, name: 'H\u200BK 99', server: 'invisible.example.com' },
      ];
      if (reversed) colliding.reverse();
      cfg.proxies.push(
        ...colliding,
        { ...raw, name: 'HK relay 99', server: 'relay.example.com', 'dialer-proxy': 'H\u200BK 99' },
        { ...raw, name: 'HK relay 98', server: 'relay2.example.com', 'dialer-proxy': 'HK 99' },
      );
      const out = api.main(cfg);
      const visible = out.proxies.find((p) => p.server === 'visible.example.com');
      const invisible = out.proxies.find((p) => p.server === 'invisible.example.com');
      h.assert(visible && invisible, '清理后两个独立节点均应保留');
      h.assert(visible.name !== invisible.name, '节点名称必须唯一');
      h.assert(!invisible.name.includes('\u200B'), '不得保留不可见字符');
      h.assertEqual(out.proxies.find((p) => p.server === 'relay.example.com')['dialer-proxy'], invisible.name);
      h.assertEqual(out.proxies.find((p) => p.server === 'relay2.example.com')['dialer-proxy'], visible.name);
      const hk = groupByName(out['proxy-groups'], '香港');
      h.assert(hk.proxies.includes(visible.name) && hk.proxies.includes(invisible.name));
    }
  });
  h.test('清理后的节点名称不能与节点策略组同名或自引用', () => {
    const cfg = fx.minimalSubscription();
    const raw = cfg.proxies[0];
    cfg.proxies.push(
      { ...raw, name: '低\u200B倍率节点', server: 'group-collision.example.com' },
      { ...raw, name: 'HK relay 100', server: 'group-relay.example.com', 'dialer-proxy': '低\u200B倍率节点' },
    );
    const out = api.main(cfg);
    const proxy = out.proxies.find((p) => p.server === 'group-collision.example.com');
    const group = groupByName(out['proxy-groups'], '低倍率节点');
    h.assert(proxy && group && proxy.name !== group.name, '清理后节点与策略组名称必须分离');
    h.assert(group.proxies.includes(proxy.name) && !group.proxies.includes(group.name));
    h.assertEqual(out.proxies.find((p) => p.server === 'group-relay.example.com')['dialer-proxy'], proxy.name);
  });
  h.test('合成名称不应重新绑定已过滤的中转节点', () => {
    const cfg = fx.minimalSubscription();
    const raw = cfg.proxies[0];
    cfg.proxies.push(
      { ...raw, name: '链式落地', server: 'alias-self.example.com', 'dialer-proxy': '节点-链式落地' },
      { name: '节点-链式落地', type: 'direct' },
    );
    const out = withOptions(api, { 过滤非地区节点: false }, () => api.main(cfg));
    const proxy = out.proxies.find((p) => p.server === 'alias-self.example.com');
    h.assert(proxy, '订阅原始节点仍保留');
    h.assert(proxy.name !== '节点-链式落地', '不得复用已过滤节点的原名');
    h.assert(!('dialer-proxy' in proxy), '被过滤的中转目标应移除');
  });
  h.test('旧空格归一化去重与新增不可见字符清理的碰撞分开处理', () => {
    for (const reversed of [false, true]) {
      const cfg = fx.minimalSubscription();
      const raw = cfg.proxies[0];
      const entries = [
        { ...raw, name: 'H\u200BK 99', server: 'invisible-order.example.com' },
        { ...raw, name: 'HK 99', server: 'first-clean.example.com' },
        { ...raw, name: 'HK  99', server: 'second-clean.example.com' },
      ];
      if (reversed) entries.reverse();
      cfg.proxies.push(...entries, {
        ...raw,
        name: 'HK order relay',
        server: 'order-relay.example.com',
        'dialer-proxy': 'HK  99',
      });
      const out = api.main(cfg);
      const clean = out.proxies.filter((p) => /^(first|second)-clean\.example\.com$/.test(p.server));
      h.assertEqual(clean.length, 1, '两种旧空格形式仍只保留首个');
      h.assert(out.proxies.some((p) => p.server === 'invisible-order.example.com'));
      h.assertEqual(out.proxies.find((p) => p.server === 'order-relay.example.com')['dialer-proxy'], clean[0].name);
    }
  });
  h.test('原始节点匹配缓存不能被另一个节点标准化名称覆盖', () => {
    const cfg = fx.minimalSubscription();
    const raw = cfg.proxies[0];
    cfg.proxies.push(
      { ...raw, name: '原生🇭🇰\u200BIP', server: 'not-home.example.com' },
      { ...raw, name: '🇭🇰 原生IP', server: 'home-real.example.com' },
    );
    const out = api.main(cfg);
    const home = groupByName(out['proxy-groups'], '家宽节点');
    const first = out.proxies.find((p) => p.server === 'not-home.example.com');
    const second = out.proxies.find((p) => p.server === 'home-real.example.com');
    h.assert(first && second && home, '两节点以及家宽组应存在');
    h.assert(
      home.proxies.includes(second.name) && !home.proxies.includes(first.name),
      '原始家宽匹配不得被标准化名称覆盖',
    );
  });
  h.test('订阅重命名映射延续到自建节点中转，且不覆盖链式代理显式选项', () => {
    const customApi = loadScript(scriptFile, (code) =>
      code.replace(
        'const customProxyConfigs = [];',
        `const customProxyConfigs = [{ name: '自建引用', type: 'ss', server: 'custom-ref.example.com', port: 443, cipher: 'aes-256-gcm', password: 'x', 'dialer-proxy': '低\\u200B倍率节点' }];`,
      ),
    );
    const cfg = fx.minimalSubscription();
    const raw = cfg.proxies[0];
    cfg.proxies.push({ ...raw, name: '低\u200B倍率节点', server: 'custom-target.example.com' });
    const out = customApi.main(cfg);
    const target = out.proxies.find((p) => p.server === 'custom-target.example.com');
    const custom = out.proxies.find((p) => p.server === 'custom-ref.example.com');
    h.assert(target && custom);
    h.assertEqual(custom['dialer-proxy'], target.name);
    const chained = withOptions(customApi, { 链式代理: true }, () => customApi.main(cfg));
    h.assertEqual(chained.proxies.find((p) => p.server === 'custom-ref.example.com')['dialer-proxy'], '链式中转');
  });
  h.test('自建节点清理重名不与策略组冲突，自建中转同步最终名称', () => {
    const customApi = loadScript(scriptFile, (code) =>
      code.replace(
        'const customProxyConfigs = [];',
        `const customProxyConfigs = [
        { name: '低\\u200B倍率节点', type: 'ss', server: 'custom-collision.example.com', port: 443, cipher: 'aes-256-gcm', password: 'x' },
        { name: '自建中转测试', type: 'ss', server: 'custom-relay.example.com', port: 443, cipher: 'aes-256-gcm', password: 'x', 'dialer-proxy': '低\\u200B倍率节点' },
      ];`,
      ),
    );
    const out = customApi.main(fx.minimalSubscription());
    const proxy = out.proxies.find((p) => p.server === 'custom-collision.example.com');
    const group = groupByName(out['proxy-groups'], '低倍率节点');
    const relay = out.proxies.find((p) => p.server === 'custom-relay.example.com');
    h.assert(proxy && group && relay);
    h.assert(proxy.name !== group.name && !proxy.name.includes('\u200B'));
    h.assert(group.proxies.includes(proxy.name) && !group.proxies.includes(group.name));
    h.assertEqual(relay['dialer-proxy'], proxy.name);
    verifyOutputInvariants(h, api, out, '自建清理碰撞');
  });
  h.test('自建中转优先保留明确存在的普通策略组或内置出口', () => {
    const customApi = loadScript(scriptFile, (code) =>
      code.replace(
        'const customProxyConfigs = [];',
        `const customProxyConfigs = [
        { name: '自建选择测试', type: 'ss', server: 'custom-group.example.com', port: 443, cipher: 'aes-256-gcm', password: 'x', 'dialer-proxy': '香港' },
        { name: '自建直连选择', type: 'ss', server: 'custom-direct.example.com', port: 443, cipher: 'aes-256-gcm', password: 'x', 'dialer-proxy': 'DIRECT' },
      ];`,
      ),
    );
    const cfg = fx.minimalSubscription();
    const raw = cfg.proxies[0];
    cfg.proxies.push(
      { ...raw, name: '香港', server: 'group-alias.example.com' },
      { ...raw, name: 'DIRECT', server: 'direct-alias.example.com' },
    );
    const out = withOptions(customApi, { 过滤非地区节点: false }, () => customApi.main(cfg));
    h.assert(groupByName(out['proxy-groups'], '香港'));
    h.assertEqual(out.proxies.find((p) => p.server === 'custom-group.example.com')['dialer-proxy'], '香港');
    h.assertEqual(out.proxies.find((p) => p.server === 'custom-direct.example.com')['dialer-proxy'], 'DIRECT');
    const disabled = withOptions(customApi, { 香港: false, 过滤非地区节点: false }, () => customApi.main(cfg));
    h.assert(!groupByName(disabled['proxy-groups'], '香港'));
    h.assertEqual(
      disabled.proxies.find((p) => p.server === 'custom-group.example.com')['dialer-proxy'],
      disabled.proxies.find((p) => p.server === 'group-alias.example.com').name,
    );
  });
  h.test('自建中转不能指向包含自身的直属或嵌套策略组', () => {
    for (const relayName of ['自建节点', '默认代理']) {
      const customApi = loadScript(scriptFile, (code) =>
        code.replace(
          'const customProxyConfigs = [];',
          `const customProxyConfigs = [{ name: '自建独享测试', type: 'ss', server: 'self-group-custom.example.com', port: 443, cipher: 'aes-256-gcm', password: 'x', 'dialer-proxy': '${relayName}' }];`,
        ),
      );
      const cfg = fx.minimalSubscription();
      cfg.proxies.push({ ...cfg.proxies[0], name: relayName, server: 'distinct-relay.example.com' });
      const out = withOptions(customApi, { 过滤非地区节点: false }, () => customApi.main(cfg));
      const relay = out.proxies.find((p) => p.server === 'distinct-relay.example.com');
      const custom = out.proxies.find((p) => p.server === 'self-group-custom.example.com');
      h.assert(relay && custom);
      h.assertEqual(custom['dialer-proxy'], relay.name, '含自身成员的组不得替代真实中转节点');
      const namedGroups = new Map(out['proxy-groups'].map((group) => [group.name, group]));
      const todo = [relayName];
      const seen = new Set();
      let reachable = false;
      while (todo.length) {
        const name = todo.pop();
        if (name === custom.name) reachable = true;
        if (seen.has(name)) continue;
        seen.add(name);
        todo.push(...(namedGroups.get(name)?.proxies || []));
      }
      h.assert(reachable, '测试场景应实际包含自身成员（直接或嵌套）');
    }
  });
  h.test('自建中转同名策略组循环时明确报错而非删除中转', () => {
    const customApi = loadScript(scriptFile, (code) =>
      code.replace(
        'const customProxyConfigs = [];',
        `const customProxyConfigs = [{ name: '香港', type: 'ss', server: 'self-name.example.com', port: 443, cipher: 'aes-256-gcm', password: 'x', 'dialer-proxy': '香港' }];`,
      ),
    );
    const cfg = fx.minimalSubscription();
    cfg.proxies.push({ ...cfg.proxies[0], name: '香港备用', server: 'safe-relay.example.com' });
    h.assertThrows(() => customApi.main(cfg), /中转.*循环引用/);
  });
  h.test('自建中转改名后不得与另一个自建中转形成固定循环', () => {
    for (const reverse of [false, true]) {
      const nodes = [
        {
          name: '香港',
          type: 'ss',
          server: 'cycle-a.example.com',
          port: 443,
          cipher: 'aes-256-gcm',
          password: 'x',
          'dialer-proxy': '香港落地',
        },
        {
          name: '香港落地',
          type: 'ss',
          server: 'cycle-b.example.com',
          port: 443,
          cipher: 'aes-256-gcm',
          password: 'x',
          'dialer-proxy': '香港',
        },
      ];
      if (reverse) nodes.reverse();
      const customApi = loadScript(scriptFile, (code) =>
        code.replace('const customProxyConfigs = [];', `const customProxyConfigs = ${JSON.stringify(nodes)};`),
      );
      const cfg = fx.minimalSubscription();
      cfg.proxies.push({ ...cfg.proxies[0], name: '香港备用', server: 'safe-relay.example.com' });
      h.assertThrows(() => customApi.main(cfg), /中转.*循环引用/);
      nodes.find((p) => p.server === 'cycle-b.example.com')['dialer-proxy'] = '🇭🇰 香港备用';
      const safeApi = loadScript(scriptFile, (code) =>
        code.replace('const customProxyConfigs = [];', `const customProxyConfigs = ${JSON.stringify(nodes)};`),
      );
      const safe = safeApi.main(cfg);
      h.assertEqual(safe.proxies.find((p) => p.server === 'cycle-b.example.com')['dialer-proxy'], '🇭🇰 香港备用');
      h.assertEqual(
        safe.proxies.find((p) => p.server === 'cycle-a.example.com')['dialer-proxy'],
        safe.proxies.find((p) => p.server === 'cycle-b.example.com').name,
      );
    }
  });
  h.test('自建中转循环解除后仍保留安全策略组且与声明顺序无关', () => {
    for (const reverse of [false, true]) {
      const nodes = [
        {
          name: '香港 日本 落地 A',
          type: 'ss',
          server: 'order-a.example.com',
          port: 443,
          cipher: 'aes-256-gcm',
          password: 'x',
          'dialer-proxy': '香港',
        },
        {
          name: '香港 落地 B',
          type: 'ss',
          server: 'order-b.example.com',
          port: 443,
          cipher: 'aes-256-gcm',
          password: 'x',
          'dialer-proxy': '日本',
        },
      ];
      if (reverse) nodes.reverse();
      const customApi = loadScript(scriptFile, (code) =>
        code.replace('const customProxyConfigs = [];', `const customProxyConfigs = ${JSON.stringify(nodes)};`),
      );
      const cfg = fx.minimalSubscription();
      cfg.proxies.push(
        { ...cfg.proxies[0], name: '香港', server: 'order-hk.example.com' },
        { ...cfg.proxies[0], name: '日本', server: 'order-jp.example.com' },
      );
      const out = customApi.main(cfg);
      const a = out.proxies.find((p) => p.server === 'order-a.example.com');
      const b = out.proxies.find((p) => p.server === 'order-b.example.com');
      h.assert(groupByName(out['proxy-groups'], '香港').proxies.includes(a.name));
      h.assert(groupByName(out['proxy-groups'], '日本').proxies.includes(a.name));
      h.assert(!groupByName(out['proxy-groups'], '日本').proxies.includes(b.name));
      h.assertEqual(a['dialer-proxy'], out.proxies.find((p) => p.server === 'order-hk.example.com').name);
      h.assertEqual(b['dialer-proxy'], '日本');
    }
  });
  if (script.meta.smart) {
    h.test('Concord保留旧Smart同名订阅节点中转迁移', () => {
      const customApi = loadScript(scriptFile, (code) =>
        code.replace(
          'const customProxyConfigs = [];',
          `const customProxyConfigs = [{ name: '自建引用Smart', type: 'ss', server: 'smart-custom.example.com', port: 443, cipher: 'aes-256-gcm', password: 'x', 'dialer-proxy': '智能选择' }];`,
        ),
      );
      const cfg = fx.minimalSubscription();
      cfg.proxies.push({ ...cfg.proxies[0], name: '智能选择', server: 'smart-subscription.example.com' });
      const out = withOptions(customApi, { 过滤非地区节点: false, 智能选择: true }, () => customApi.main(cfg));
      h.assertEqual(
        out.proxies.find((p) => p.server === 'smart-custom.example.com')['dialer-proxy'],
        out.proxies.find((p) => p.server === 'smart-subscription.example.com').name,
      );
    });
  }
  h.test('节点名含零宽字符：输出前剥离，地区/过滤/dialer-proxy 均正常', () => {
    const zw = fx.withInvisibleChars;
    const out = api.main(fx.invisibleCharsSubscription());
    const n = proxyNames(out.proxies);

    // 1. 输出的节点名已不含不可见字符（只额外补国旗）
    h.assert(n.includes('🇭🇰 HK 01'), 'HK 01 应剥离不可见字符并补国旗');
    h.assert(n.includes('🇸🇬 SG 03'), 'SG 03 应剥离谚文填充符并补国旗');
    h.assert(!n.some((x) => /[\u200B\u3164\uFFA0]/.test(x)), '输出节点名不应残留零宽/不可见字符');
    h.assert(!n.some((x) => x.includes(zw('HK 01'))), '不得保留清洗前的旧名字');

    // 2. 匹配不受影响：地区识别、信息节点过滤、倍率判断均正常
    h.assert(!n.some((x) => x.includes('官网')), '信息节点应被过滤');
    h.assert(groupByName(out['proxy-groups'], '香港').proxies.includes('🇭🇰 HK 01'), '应归入香港地区组');
    h.assert(groupByName(out['proxy-groups'], '新加坡').proxies.includes('🇸🇬 SG 03'), '应归入新加坡地区组');

    // 3. dialer-proxy 引用同步为剥离后的名字
    const us = out.proxies.find((x) => x.name === '🇺🇸 US 04');
    h.assert(us, 'US 04 应存在');
    h.assertEqual(us['dialer-proxy'], '🇭🇰 HK 01', 'dialer-proxy 应同步为剥离后的名字');
  });

  // ---------------- 分流组规则顺序 ----------------
  h.section('集成测试 · 分流组规则顺序');
  h.test('附加规则排在对应规则集 RULE-SET 规则之前', () => {
    const out = api.main(fx.typicalSubscription());
    const aiExtra = out.rules.indexOf('DOMAIN,cdn.usefathom.com,AI');
    const aiRuleSet = out.rules.indexOf('RULE-SET,ai,AI');
    if (api.functionalGroupConfigs.some((group) => group.name === 'OpenAI')) {
      h.assert(aiExtra === -1 && aiRuleSet !== -1, '全量版保留 NetWeave 独立 AI 分流保护');
    } else {
      h.assert(aiExtra !== -1 && aiRuleSet !== -1, 'AI 附加规则与规则集规则应同时存在');
      h.assert(aiExtra < aiRuleSet, 'AI 附加规则应排在规则集规则之前');
    }

    const embyProcess = out.rules.indexOf('PROCESS-NAME,HillsLite.exe,Emby');
    const embyRuleSet = out.rules.indexOf('RULE-SET,emby,Emby');
    if (embyRuleSet !== -1) {
      h.assert(embyProcess !== -1 && embyProcess < embyRuleSet, 'Emby 进程规则应排在规则集规则之前');
    }
  });

  // ---------------- 分流组自定义规则集 ----------------
  h.section('集成测试 · 分流组自定义规则集');
  h.test('providers 追加额外规则集并在 rules 手写对应规则', () => {
    const customApi = loadScript(scriptFile, (code) =>
      code.replace(
        /^  \{\n    name: 'Google',\n[\s\S]*?^  \},/m,
        `createFunctionalGroupConfig('Google', {
          ruleSetName: 'google',
          ipRuleSetName: 'google',
          icon: 'Google',
          providers: { google_extra: createDomainRuleProvider('google-extra', 'google_extra') },
          rules: ['RULE-SET,google_extra,Google'],
        }),`,
      ),
    );
    if ('FCM' in customApi.ruleOptionsEnable) customApi.ruleOptionsEnable.FCM = false;
    const out = customApi.main(fx.typicalSubscription());
    const extraProvider = out['rule-providers'].google_extra;
    h.assert(extraProvider, '额外 provider 应输出到 rule-providers');
    h.assert(extraProvider.url.endsWith('/geosite/google-extra.mrs'), '额外 provider 应按规则集工厂生成 url');
    h.assertEqual(extraProvider.path, './ruleset/google_extra.mrs');
    h.assertEqual(extraProvider.behavior, 'domain');
    h.assertEqual(out['rule-providers'].google.path, './ruleset/google.mrs', '默认 provider 不应被改动');
    const extraRule = out.rules.indexOf('RULE-SET,google_extra,Google');
    const defaultRule = out.rules.indexOf('RULE-SET,google,Google');
    h.assert(extraRule !== -1 && defaultRule !== -1, '额外规则与默认规则应同时存在');
    h.assert(extraRule < defaultRule, '额外规则应排在默认规则之前');
    const policy = out.dns['nameserver-policy'];
    h.assertDeep(
      policy['rule-set:google_extra'],
      policy['rule-set:google'],
      '额外 domain provider 应写入该组的 nameserver-policy',
    );
  });

  if (api.functionalGroupConfigs.some((group) => group.name === 'Cloudflare')) {
    h.test('Cloudflare：保留新增 IP 规则集及独立分流', () => {
      withOptions(api, { Cloudflare: true }, () => {
        const out = api.main(fx.typicalSubscription());
        h.assert(out['rule-providers'].cloudflare_ip, 'Cloudflare IP provider 应存在');
        h.assertEqual(out['rule-providers'].cloudflare_ip.behavior, 'ipcidr');
        h.assert(
          out.rules.some((rule) => rule.startsWith('RULE-SET,cloudflare_ip,Cloudflare')),
          'Cloudflare IP 规则应存在',
        );
      });
      withOptions(api, { Cloudflare: false }, () => {
        const disabled = api.main(fx.typicalSubscription());
        h.assert(!disabled['rule-providers'].cloudflare_ip, '关闭后不应保留 Cloudflare IP provider');
        h.assert(!disabled.rules.some((rule) => rule.startsWith('RULE-SET,cloudflare_ip,Cloudflare')));
      });
    });
  }

  // ---------------- GLOBAL 策略组 ----------------
  h.section('集成测试 · GLOBAL 策略组');
  h.test('GLOBAL 聚合所有策略组', () => {
    const out = api.main(fx.typicalSubscription());
    const global = groupByName(out['proxy-groups'], 'GLOBAL');
    h.assert(global, '缺少 GLOBAL 组');
    for (const g of out['proxy-groups']) {
      if (g.name !== 'GLOBAL') {
        h.assert(global.proxies.includes(g.name), `GLOBAL 缺少策略组 ${g.name}`);
      }
    }
  });

  // ---------------- NetWeave downstream regressions ----------------
  h.section('集成测试 · NetWeave 下游保护');
  netweaveTest('BT 独立分组默认直连，DHT 域名和客户端 Peer 连接优先于国外流量兜底', () => {
    const out = api.main(fx.minimalSubscription());
    const bt = groupByName(out['proxy-groups'], 'BT');
    h.assert(bt, 'BT 分组必须存在');
    h.assertEqual(bt['default-selected'], '直连');
    h.assert(bt.proxies.includes('直连'), 'BT 必须有直连出口');
    for (const rule of [
      'DOMAIN,dht.transmissionbt.com,BT',
      'DOMAIN,router.bittorrent.com,BT',
      'DOMAIN,router.utorrent.com,BT',
      'DOMAIN,dht.libtorrent.org,BT',
      'PROCESS-NAME,Transmission,BT',
      'PROCESS-NAME,qbittorrent,BT',
      'PROCESS-NAME,qbittorrent.exe,BT',
      'PROCESS-NAME,qbittorrent-nox,BT',
      'PROCESS-NAME,org.proninyaroslav.libretorrent,BT',
    ]) {
      h.assert(out.rules.includes(rule), `BT 规则缺失: ${rule}`);
    }
    h.assert(
      out.rules.indexOf('DOMAIN,dht.transmissionbt.com,BT') < out.rules.indexOf('RULE-SET,geolocation-!cn,默认代理'),
      'BT 规则必须优先于国外流量兜底',
    );
    withOptions(api, { BT: false }, () => {
      const disabled = api.main(fx.minimalSubscription());
      h.assert(!groupByName(disabled['proxy-groups'], 'BT'), '禁用 BT 后不得残留分组');
      h.assert(!disabled.rules.some((rule) => rule.endsWith(',BT')), '禁用 BT 后不得残留规则');
    });
  });

  netweaveTest('FCM real-IP 保护在常规模式保留，极简模式无独立 FCM 分流', () => {
    const out = api.main(fx.typicalSubscription());
    h.assert(out['rule-providers'].googlefcm, 'googlefcm provider 必须存在');
    const filter = out.dns['fake-ip-filter'];
    h.assert(filter.includes('mtalk.google.com'), 'FCM hostname 必须保留真实 IP 保护');
    h.assert(filter.includes('rule-set:googlefcm'), 'FCM rule-set 必须保留真实 IP 保护');
    if (meta.full) {
      const fcm = groupByName(out['proxy-groups'], 'FCM');
      h.assert(fcm, '全量版必须生成 FCM 策略组');
      h.assertEqual(fcm['default-selected'], '🇨🇳 直连 | IPv6优先');
      h.assert(fcm.proxies.includes('🇨🇳 直连 | IPv6优先'), 'FCM 组必须实际包含 IPv6 优先出口');
      h.assertEqual(
        out.proxies.find((p) => p.name === '🇨🇳 直连 | IPv6优先')['ip-version'],
        'ipv6-prefer',
        'FCM 的 IPv6 优先 DIRECT 必须存在',
      );
      const fcmIndex = out.rules.indexOf('RULE-SET,googlefcm,FCM');
      const cnIndex = out.rules.indexOf('RULE-SET,geolocation-cn,直连');
      h.assert(fcmIndex !== -1 && cnIndex > fcmIndex, 'FCM 分流应先于 geolocation-cn 兜底');
    } else {
      h.assert(!groupByName(out['proxy-groups'], 'FCM'), '精简版不新增独立 FCM 组');
    }
  });
  h.test('全量版台湾地区节点保留独立分组', () => {
    if (!meta.full) return;
    const out = api.main(fx.typicalSubscription());
    const tw = groupByName(out['proxy-groups'], '台湾');
    h.assert(tw, 'TW 分组必须存在');
    h.assert(!groupByName(out['proxy-groups'], '台湾省'), '旧台湾省分组不应再次生成');
    h.assert(
      out['proxy-groups'].some((g) => g.name === '台湾-自动选择'),
      'TW 自动选择组必须存在',
    );
    h.assert(
      out.proxies.some((p) => p.name.includes('台湾')),
      '台湾节点应保留',
    );
  });

  h.test('B 站视频节点在广告拦截前直连', () => {
    const { rules } = api.main(fx.typicalSubscription());
    const ads = rules.indexOf('RULE-SET,category-ads,AdBlock');
    h.assert(ads >= 4, '缺少广告规则或前置白名单');
    h.assertDeep(rules.slice(ads - 4, ads), [
      'DOMAIN-SUFFIX,mcdn.bilivideo.com,DIRECT',
      'DOMAIN-SUFFIX,mcdn.bilivideo.cn,DIRECT',
      'DOMAIN-SUFFIX,edge.mountaintoys.cn,DIRECT',
      'DOMAIN-SUFFIX,h2.smtcdns.net,DIRECT',
    ]);
  });

  // ---------------- DNS 与 hosts ----------------
  h.section('集成测试 · DNS 与 hosts');
  netweaveTest('机场 DNS 优先：节点专属解析策略优先，未指定的节点回退机场 DNS，普通网站 DNS 不变', () =>
    withOptions(api, { 优先机场DNS: true }, () => {
      const cfg = fx.minimalSubscription();
      cfg.dns = {
        nameserver: ['https://airport-default.example/dns-query#DIRECT'],
        'proxy-server-nameserver': ['https://airport-entry.example/dns-query#DIRECT'],
        'nameserver-policy': {
          'b.example.com': 'https://airport-b.example/dns-query#DIRECT',
          'unrelated.example': 'https://unrelated.example/dns-query',
        },
        'proxy-server-nameserver-policy': {
          'a.example.com': ['https://airport-a.example/dns-query#DIRECT'],
        },
      };
      const baseline = withOptions(api, { 优先机场DNS: false }, () => api.main(JSON.parse(JSON.stringify(cfg))));
      const out = api.main(cfg);
      const policy = out.dns['proxy-server-nameserver-policy'];
      h.assertDeep(policy['a.example.com'], ['https://airport-a.example/dns-query#DIRECT']);
      h.assertEqual(policy['b.example.com'], 'https://airport-b.example/dns-query#DIRECT');
      h.assertDeep(policy['c.example.com'], ['https://airport-entry.example/dns-query#DIRECT']);
      h.assert(!('unrelated.example' in policy), '不得将无关域名的 DNS 策略复制进节点解析');
      h.assertDeep(out.dns.nameserver, baseline.dns.nameserver);
      h.assertDeep(out.dns['nameserver-policy'], baseline.dns['nameserver-policy']);
      h.assertDeep(out.dns['default-nameserver'], baseline.dns['default-nameserver']);
      h.assertDeep(out.dns['default-nameserver'], [
        'https://223.5.5.5/dns-query#DIRECT',
        'https://1.12.12.12/dns-query#DIRECT',
      ]);
    }),
  );

  netweaveTest('机场 DNS 优先：缺少专用节点 DNS 时使用原始 nameserver，完全无订阅 DNS 时保持默认', () =>
    withOptions(api, { 优先机场DNS: true }, () => {
      const cfg = fx.minimalSubscription();
      cfg.dns = { nameserver: ['https://private-airport.example/dns-query#DIRECT'] };
      const out = api.main(cfg);
      h.assertDeep(out.dns['proxy-server-nameserver-policy']['a.example.com'], [
        'https://private-airport.example/dns-query#DIRECT',
      ]);
      const empty = api.main(fx.minimalSubscription());
      h.assert(!empty.dns['proxy-server-nameserver-policy'], '没有机场 DNS 时应继续使用原有 DoH');
    }),
  );

  netweaveTest('机场 DNS 优先：遵循上游 hosts 改写规则，开关只扩大作用范围', () => {
    const cfg = fx.minimalSubscription();
    cfg.hosts = { 'a.example.com': ['203.0.113.16'] };
    cfg.dns = { nameserver: ['https://private-airport.example/dns-query#DIRECT'] };

    // 上游新行为：节点专用 DNS 缺失时，即使开关关闭也会优先使用 hosts。
    const standard = api.main(cfg);
    h.assertEqual(standard.proxies.find((p) => p.name === '🇭🇰 香港 A').server, '203.0.113.16');

    // 专用节点 DNS 明确存在且不触发上游 hosts 改写时，默认仍保留原始域名。
    const explicitDns = fx.minimalSubscription();
    explicitDns.hosts = cfg.hosts;
    explicitDns.dns = {
      ...cfg.dns,
      'proxy-server-nameserver': ['https://private-airport.example/dns-query#DIRECT'],
    };
    const baseline = api.main(explicitDns);
    h.assertEqual(baseline.proxies.find((p) => p.name === '🇭🇰 香港 A').server, 'a.example.com');

    withOptions(api, { 优先机场DNS: true }, () => {
      const out = api.main(explicitDns);
      h.assertEqual(out.proxies.find((p) => p.name === '🇭🇰 香港 A').server, '203.0.113.16');
      h.assert(!('a.example.com' in (out.dns['proxy-server-nameserver-policy'] || {})));
    });
  });

  netweaveTest('默认与代理服务器 DNS 使用各自的固定公共 DNS；无专属策略时私有 DNS 合并写入节点域名 policy', () => {
    const cfg = fx.typicalSubscription();
    // 移除 listen 触发条件与节点专属 DNS 策略，验证私有 DNS 经 policy 生效
    delete cfg.dns.listen;
    delete cfg.dns['proxy-server-nameserver-policy'];
    cfg.dns['nameserver'] = ['8.8.8.8', 'https://private.example-dns.com/dns-query#proxy'];
    cfg.dns['proxy-server-nameserver'] = ['223.5.5.5', 'https://private-proxy.example-dns.com/dns-query#proxy'];
    const out = api.main(cfg);
    h.assertEqual(out.dns.enable, true);
    h.assertEqual(out.dns['enhanced-mode'], 'fake-ip');
    // 默认 DNS 与代理服务器 DNS 分别使用固定列表，不再承载私有 DNS
    h.assertDeep(out.dns['default-nameserver'], chinaDohDNS);
    h.assertDeep(out.dns['proxy-server-nameserver'], chinaDohDNS);
    // 相同 DNS 的节点域名按后缀压缩为一条规则；两个来源的私有 DNS 合并去重、剥离 # 后缀
    const policy = out.dns['proxy-server-nameserver-policy'];
    h.assertDeep(policy['.example.com'], [
      'https://private.example-dns.com/dns-query',
      'https://private-proxy.example-dns.com/dns-query',
    ]);
    h.assert(!('hk1.example.com' in policy), '压缩后不应保留冗余的精确子域规则');
    // 公共 DNS 不进入 policy；私有 DNS 不应含 # 后缀
    const policyText = JSON.stringify(policy);
    h.assert(!policyText.includes('8.8.8.8'), 'nameserver 公共 DNS 应被过滤');
    h.assert(!policyText.includes('223.5.5.5'), 'proxy-server-nameserver 公共 DNS 应被过滤');
    h.assert(!policyText.includes('#'), '私有 DNS 不应含 # 后缀');
  });
  h.test('私有 DNS 后缀处理：非 direct 剥离、direct/直连 规范化为 #DIRECT', () => {
    // 只用 nameserver 提供私有 DNS；删除专用解析器，避免夹带 fixture 的外部 DNS。
    const cfg = fx.typicalSubscription();
    delete cfg.dns['proxy-server-nameserver'];
    delete cfg.dns['proxy-server-nameserver-policy'];
    cfg.dns['nameserver'] = [
      'https://private.example-dns.com/dns-query#direct',
      'https://private.example-dns.com/dns-query#direct&ecs=2.2.2.2',
      'https://private-proxy.example-dns.com/dns-query#PROXY',
    ];
    const out = api.main(cfg);
    const policy = out.dns['proxy-server-nameserver-policy'];
    // 未改写的多个 example.com 节点共享 DNS，策略应压缩为后缀规则
    const privateDns = policy['.example.com'];
    h.assert(privateDns.includes('https://private.example-dns.com/dns-query#DIRECT'), '应规范化 #direct 后缀');
    h.assertEqual(
      privateDns.filter((dns) => dns === 'https://private.example-dns.com/dns-query#DIRECT').length,
      1,
      '规范化后的重复 DNS 应去重',
    );
    h.assert(
      privateDns.includes('https://private-proxy.example-dns.com/dns-query'),
      '非 direct 后缀（#PROXY）应被剥离',
    );
    // hk1.example.com 被 hosts 映射为 IP（10.0.0.1），IP 类型的 server 不进入 policy
    h.assert(!('hk1.example.com' in policy), '映射为 IP 的节点域名不应进入 policy');
  });
  h.test('节点域名对应 nameserver-policy 与 proxy-server-nameserver-policy 被保留', () => {
    const cfg = fx.typicalSubscription();
    // 补充 nameserver-policy 来源，验证其与 proxy-server-nameserver-policy 合并后一起保留
    cfg.dns['nameserver-policy'] = {
      'jp1.example.com': 'https://private-ns.example-dns.com/dns-query#PROXY',
      'unrelated-ns.com': 'https://foo-ns.com/dns-query',
    };
    const out = api.main(cfg);
    // 存在节点专属 DNS 策略时优先保留（# 后缀被剥离），不生成私有 DNS 兜底；
    // hk1.example.com 被 hosts 映射为 IP（10.0.0.1）后不再匹配节点域名 → 被排除
    h.assertDeep(out.dns['proxy-server-nameserver-policy'], {
      // 来自 proxy-server-nameserver-policy（hk1.example.com 映射为 IP 被排除）
      '+.example.com': ['https://other-dns.com/dns-query'],
      // 来自 nameserver-policy（#PROXY 后缀被剥离）
      'jp1.example.com': 'https://private-ns.example-dns.com/dns-query',
    });
  });
  h.test('仅匹配部分节点域名时不压缩策略，避免后缀规则扩大匹配范围', () => {
    const cfg = fx.minimalSubscription();
    cfg.dns = {
      'proxy-server-nameserver-policy': {
        'b.example.com': ['https://private.example-dns.com/dns-query'],
        'a.example.com': ['https://private.example-dns.com/dns-query'],
      },
    };
    const out = api.main(cfg);
    h.assertDeep(out.dns['proxy-server-nameserver-policy'], {
      'b.example.com': ['https://private.example-dns.com/dns-query'],
      'a.example.com': ['https://private.example-dns.com/dns-query'],
    });
  });
  h.test('策略域名与节点域名完整一致时按忽略顺序的集合比较后压缩', () => {
    const cfg = fx.minimalSubscription();
    cfg.dns = {
      'proxy-server-nameserver-policy': {
        'd.example.com': ['https://private.example-dns.com/dns-query'],
        'c.example.com': ['https://private.example-dns.com/dns-query'],
        'b.example.com': ['https://private.example-dns.com/dns-query'],
        'a.example.com': ['https://private.example-dns.com/dns-query'],
      },
    };
    const out = api.main(cfg);
    h.assertDeep(out.dns['proxy-server-nameserver-policy'], {
      '.example.com': ['https://private.example-dns.com/dns-query'],
    });
  });
  h.test('节点 hosts 映射改写为 server，不再复制 hosts', () => {
    const out = api.main(fx.typicalSubscription());
    const p = out.proxies.find((x) => x.name === '🇭🇰 香港 01 | 中转');
    h.assertEqual(p.server, '10.0.0.1', 'hosts 映射的节点 server 应被改写');
    h.assert(!('hk1.example.com' in out.hosts), '映射后的节点 hosts 不应复制到新配置');
    h.assert(!('www.unrelated.com' in out.hosts), '无关 hosts 应被过滤');
  });
  h.test('fake-ip-filter 保留匹配条目并过滤无关条目', () => {
    // 节点域名（精确/后缀/通配）保留，无关条目与 rule-set 被过滤，默认条目置于头部
    const out = api.main(fx.typicalSubscription());
    const f = out.dns['fake-ip-filter'];
    h.assert(f.includes('+.example.com'), '后缀匹配的节点域名应保留');
    h.assert(f.includes('*.example.com'), '通配匹配的节点域名应保留');
    // hk1.example.com 被 hosts 映射为 IP（10.0.0.1），IP 类型的 server 被排除
    h.assert(!f.includes('hk1.example.com'), '映射为 IP 的节点域名应被排除');
    h.assert(!f.includes('www.unrelated.com'), '无关条目应被过滤');
    h.assert(!f.includes('rule-set:unrelated'), 'rule-set 条目应被过滤');
    // hosts 映射目标域名场景：保留目标域名对应的条目
    const f2 = api.main(fx.hostsMappedSubscription()).dns['fake-ip-filter'];
    h.assert(f2.includes('+.example-apt.com'), '节点 hosts 映射目标域名对应的条目应保留');
    h.assert(!f2.includes('+.unrelated-filter.com'), '与节点无关的条目应被过滤');
  });
  h.test('hosts 改写触发条件不满足时跳过改写', () => {
    const find = (cfg) => api.main(cfg).proxies.find((x) => x.name === '🇭🇰 香港 01 | 中转');
    // proxy-server-nameserver 长度不为 1（含多个 DNS，其中一个包含 listen 端口）→ 不触发
    let cfg = fx.typicalSubscription();
    cfg.dns['proxy-server-nameserver'] = ['8.8.8.8', '198.18.0.1:53'];
    h.assertEqual(find(cfg).server, 'hk1.example.com', 'proxy-server-nameserver 长度不为 1 时不应改写');
    // 长度为 1 但不含 listen 端口（:端口）→ 不触发
    cfg = fx.typicalSubscription();
    cfg.dns['proxy-server-nameserver'] = ['8.8.8.8'];
    h.assertEqual(find(cfg).server, 'hk1.example.com', '未命中触发条件时不应改写');
    // 新写法：proxy-server-nameserver 不含 127.0.0.1 → 不触发
    cfg = fx.typicalSubscription();
    cfg.dns.listen = '0.0.0.0:7874';
    cfg.dns['proxy-server-nameserver'] = ['udp://1.2.3.4:7874'];
    h.assertEqual(find(cfg).server, 'hk1.example.com', 'proxy-server-nameserver 不含 127.0.0.1 时不应改写');
    // 新写法：listen 不含 0.0.0.0 → 不触发
    cfg = fx.typicalSubscription();
    cfg.dns['proxy-server-nameserver'] = ['udp://127.0.0.1:7874'];
    h.assertEqual(find(cfg).server, 'hk1.example.com', 'listen 不含 0.0.0.0 时不应改写');
    // listen 缺失或为空字符串 → 不触发，且空串不当作私有 DNS 保留
    for (const listen of [undefined, '']) {
      cfg = fx.typicalSubscription();
      if (listen === undefined) delete cfg.dns.listen;
      else cfg.dns.listen = listen;
      const out = api.main(cfg);
      h.assertEqual(find(cfg).server, 'hk1.example.com', 'listen 缺失/为空时不应改写');
      // 空串不会被当作私有 DNS 写入 policy
      h.assert(
        Object.values(out.dns['proxy-server-nameserver-policy']).every((v) => v !== ''),
        '不应将空串当作私有 DNS 保留',
      );
    }
  });
  h.test('proxy-server-nameserver 不存在或为空时触发 hosts 改写', () => {
    const find = (cfg) => api.main(cfg).proxies.find((x) => x.name === '🇭🇰 香港 01 | 中转');
    // 缺失 / 空数组 / 空串（listen 仍在）→ 无订阅 DNS 可用，直接按 hosts 改写节点域名
    for (const value of [undefined, [], '']) {
      const cfg = fx.typicalSubscription();
      if (value === undefined) delete cfg.dns['proxy-server-nameserver'];
      else cfg.dns['proxy-server-nameserver'] = value;
      h.assertEqual(
        find(cfg).server,
        '10.0.0.1',
        `proxy-server-nameserver 为空（${String(value)}）时应触发 hosts 改写`,
      );
    }
    // 字符串写法等价于单元素数组（归一化后同样参与条件判断与私有 DNS 提取）
    const stringCfg = fx.typicalSubscription();
    stringCfg.dns['proxy-server-nameserver'] = '198.18.0.1:53';
    h.assertEqual(find(stringCfg).server, '10.0.0.1', 'proxy-server-nameserver 为字符串时应触发 hosts 改写');
    // 触发后不再把空的 proxy-server-nameserver 写入节点域名 policy
    const outCfg = fx.typicalSubscription();
    outCfg.dns['proxy-server-nameserver'] = [];
    const policy = api.main(outCfg).dns['proxy-server-nameserver-policy'] || {};
    h.assert(
      Object.values(policy).every((v) => (Array.isArray(v) ? v : [v]).every((d) => String(d).trim() !== '')),
      '不应把空值写入节点域名 policy',
    );
  });
  netweaveTest('新写法 proxy-server-nameserver 含 127.0.0.1 且 listen 含 0.0.0.0 时触发 hosts 改写', () => {
    const cfg = fx.typicalSubscription();
    // 新写法：listen 为 0.0.0.0:7874，proxy-server-nameserver 为 udp://127.0.0.1:7874，
    // 通配监听匹配同端口的回环 DNS，允许使用 hosts 改写。
    cfg.dns.listen = '0.0.0.0:7874';
    cfg.dns['proxy-server-nameserver'] = ['udp://127.0.0.1:7874'];
    const out = api.main(cfg);
    const p = out.proxies.find((x) => x.name === '🇭🇰 香港 01 | 中转');
    h.assertEqual(p.server, '10.0.0.1', '含 127.0.0.1 与 0.0.0.0 时应触发 hosts 改写');
    // 不同端口不是同一监听，不应触发 hosts 改写。
    cfg.dns['proxy-server-nameserver'] = ['udp://127.0.0.1:5353'];
    const out2 = api.main(cfg);
    const p2 = out2.proxies.find((x) => x.name === '🇭🇰 香港 01 | 中转');
    h.assertEqual(p2.server, 'hk1.example.com', '端口不同时不应触发 hosts 改写');
    cfg.dns['proxy-server-nameserver'] = ['udp://127.0.0.1:7874'];
    // 无节点专属 DNS 策略时，私有 DNS 经 policy 生效：
    // listen 对应的本地监听 DNS 在提取时被置空，nameserver 中的私有 DNS 保留
    delete cfg.dns['proxy-server-nameserver-policy'];
    const out3 = api.main(cfg);
    const privateDNS = out3.dns['proxy-server-nameserver-policy']['.example.com'];
    h.assert(!privateDNS.some((d) => d.includes('udp://127.0.0.1')), 'listen 对应的本地 DNS 不应被误留为私有 DNS');
    h.assert(privateDNS.includes('https://private.example-dns.com/dns-query'), 'nameserver 中的私有 DNS 仍应保留');
    h.assertDeep(out3.dns['default-nameserver'], chinaDohDNS);
    h.assertDeep(out3.dns['proxy-server-nameserver'], chinaDohDNS);
  });
  netweaveTest('无 dns/hosts 输入时生成默认配置', () => {
    const cfg = fx.typicalSubscription();
    delete cfg.dns;
    delete cfg.hosts;
    const out = api.main(cfg);
    h.assertEqual(out.dns.enable, true);
    // 默认与代理服务器 DNS 使用各自的固定公共 DNS；无私有 DNS 时不生成 policy
    h.assertDeep(out.dns['default-nameserver'], chinaDohDNS);
    h.assertDeep(out.dns['proxy-server-nameserver'], chinaDohDNS);
    h.assert(!('proxy-server-nameserver-policy' in out.dns), '无私有 DNS 时不应生成 policy');
    h.assertDeep(out.hosts['doh.pub'], ['1.12.12.12', '120.53.53.53']);
    // 默认 hosts 仍生成（不再包含已移除的 dns.alidns.com/dns.google 等条目）
    h.assertDeep(out.hosts['services.googleapis.cn'], 'services.googleapis.com');
  });

  // ---------------- 分流组 DNS 策略 ----------------
  h.section('集成测试 · 分流组 DNS 策略');
  // 各分流组的域名规则集 → nameserver-policy 键名与对应分流策略组
  const splitGroupDomainProviders = [
    ['youtube', 'YouTube'],
    ['google_gemini', 'Gemini'],
    ['openai', 'OpenAI'],
    ['anthropic', 'Anthropic'],
    ['google', 'Google'],
    ['ai', 'AI'],
    ['github', 'GitHub'],
    ['telegram', 'Telegram'],
    ['tiktok', 'TikTok'],
    ['twitter', 'Twitter'],
    ['reddit', 'Reddit'],
    ['meta', 'Meta'],
    ['line', 'Line'],
    ['netflix', 'Netflix'],
    ['cryptocurrency', 'Crypto'],
    ['paypal', 'PayPal'],
    ['patreon', 'Patreon'],
  ];
  // 包含直连节点的分流组（加回“直连”成员）同样不写入 nameserver-policy
  const protectsDirectDnsOverlap = scriptFile.endsWith('/mihomoScript.js') || scriptFile.endsWith('/concordScript.js');
  const directGroupDomainProviders = [
    ['googlefcm', 'FCM'],
    ['microsoft', 'Microsoft'],
    ['apple', 'Apple'],
    ['steam', 'Steam'],
    ['emby', 'Emby'],
    ['pikpak', 'PikPak'],
    ['spotify', 'Spotify'],
    ['ehentai', 'EHentai'],
  ];
  h.test('已启用分流组的域名规则集按 foreignDns#分组 写入 nameserver-policy，且位于 cn 之前', () => {
    const out = api.main(fx.typicalSubscription());
    const policy = out.dns['nameserver-policy'];
    const keys = Object.keys(policy);
    const cnIndex = keys.indexOf('rule-set:cn');
    h.assert(cnIndex !== -1, '应保留 rule-set:cn');

    for (const [providerName, groupName] of splitGroupDomainProviders) {
      // 精简版只包含部分分流组：规则集不存在时跳过
      if (!(providerName in out['rule-providers'])) continue;

      const key = `rule-set:${providerName}`;
      if (
        protectsDirectDnsOverlap &&
        ((groupName === 'Google' && api.ruleOptionsEnable.FCM) ||
          (groupName === 'AI' && api.ruleOptionsEnable.Microsoft))
      ) {
        h.assert(!(key in policy), `${key} 不应覆盖优先直连组的域名`);
        continue;
      }
      h.assertDeep(
        policy[key],
        [`1.1.1.1#${groupName}`, `https://dns.google/dns-query#${groupName}`],
        `${key} 应使用对应分流组代理解析`,
      );
      h.assert(keys.indexOf(key) < cnIndex, `${key} 应位于 rule-set:cn 之前`);
    }

    for (const [providerName, groupName] of directGroupDomainProviders) {
      if (!(providerName in out['rule-providers'])) continue;
      h.assert(
        !(`rule-set:${providerName}` in policy),
        `包含直连节点的分流组（${groupName}）不应写入 nameserver-policy`,
      );
    }

    if (netweaveVariant) {
      h.assertDeep(policy['rule-set:cn'], chinaDohDNS, '保留国内 DoH 策略');
      h.assertDeep(policy['rule-set:geolocation-cn'], chinaDohDNS, '保留国内域名兜底 DoH 策略');
      h.assert(keys.indexOf('rule-set:geolocation-cn') > cnIndex, '国内域名兜底应位于 cn 后');
      for (const [specific, fallback] of [
        ['google_gemini', 'google'],
        ['openai', 'ai'],
        ['anthropic', 'ai'],
        ['meta', 'ai'],
      ]) {
        if (`rule-set:${specific}` in policy && `rule-set:${fallback}` in policy) {
          h.assert(
            keys.indexOf(`rule-set:${specific}`) < keys.indexOf(`rule-set:${fallback}`),
            `${specific} 应优先于 ${fallback}`,
          );
        }
      }
    }
    if (!protectsDirectDnsOverlap || !api.ruleOptionsEnable.FCM)
      h.assert('rule-set:google' in policy, '应写入 Google 域名规则集策略');
    h.assert(!('rule-set:google_ip' in policy), 'IP 规则集不应写入 nameserver-policy');
    h.assert(!('rule-set:category-ads' in policy), '拒绝类分流组（AdBlock）不应写入 nameserver-policy');
  });
  if (protectsDirectDnsOverlap) {
    h.test('FCM/Microsoft 与 Google/AI 域名重叠时保留原 DNS 兜底，关闭前置组后恢复新策略', () => {
      const cases = [
        ['mtalk.google.com', 'FCM', 'googlefcm', 'Google', 'google'],
        ['copilot.microsoft.com', 'Microsoft', 'microsoft', 'AI', 'ai'],
      ];
      // 以已知重叠域名构建最小规则集成员 fixture，不依赖网络或实时下载。
      const resolver = (policy, memberships) => {
        for (const [key, value] of Object.entries(policy)) {
          if (key.startsWith('rule-set:') && memberships.includes(key.slice(9))) return value;
        }
        return policy['*'];
      };
      for (const [domain, directGroup, directProvider, broadGroup, broadProvider] of cases) {
        withOptions(api, { [directGroup]: true, [broadGroup]: true }, () => {
          const out = api.main(fx.typicalSubscription());
          const policy = out.dns['nameserver-policy'];
          const earlier = out.rules.indexOf(`RULE-SET,${directProvider},${directGroup}`);
          const later = out.rules.indexOf(`RULE-SET,${broadProvider},${broadGroup}`);
          h.assert(earlier >= 0 && later > earlier, `${domain}: 前置组优先`);
          h.assertDeep(resolver(policy, [directProvider, broadProvider]), 'system', `${domain}: 不应依赖后置代理`);
          h.assertDeep(
            resolver(policy, [directProvider, broadProvider, 'cn']),
            policy['rule-set:cn'],
            `${domain}: 保留国内兜底`,
          );
        });
        withOptions(api, { [directGroup]: false, [broadGroup]: true }, () => {
          const out = api.main(fx.typicalSubscription());
          h.assertDeep(
            resolver(out.dns['nameserver-policy'], [broadProvider]),
            [`1.1.1.1#${broadGroup}`, `https://dns.google/dns-query#${broadGroup}`],
            `${domain}: 前置组关闭后恢复新策略`,
          );
        });
      }
    });
  }
  h.test('分流组自定义开关关闭时不写入对应 DNS 策略', () =>
    withOptions(api, { Google: false }, () => {
      const out = api.main(fx.typicalSubscription());
      const policy = out.dns['nameserver-policy'];
      h.assert(!('rule-set:google' in policy), '关闭 Google 分流组后不应写入对应规则集策略');
      h.assert(!('google' in out['rule-providers']), '关闭 Google 分流组后不应生成对应规则集');
      h.assertDeep(
        policy['rule-set:cn'],
        netweaveVariant ? chinaDohDNS : ['223.5.5.5#DIRECT', '119.29.29.29#DIRECT'],
        'cn 策略应保持不变',
      );
      if (netweaveVariant) h.assertDeep(policy['rule-set:geolocation-cn'], chinaDohDNS, '保留国内域名兜底策略');
    }),
  );
  h.test('极简国内外分流模式不写入分流组 DNS 策略', () =>
    withOptions(api, { 极简国内外分流模式: true }, () => {
      const out = api.main(fx.typicalSubscription());
      const policy = out.dns['nameserver-policy'];
      const expectedKeys = ['*', 'rule-set:private', 'rule-set:cn'];
      if (netweaveVariant) {
        expectedKeys.push('rule-set:geolocation-cn');
        h.assertDeep(policy['rule-set:cn'], chinaDohDNS);
        h.assertDeep(policy['rule-set:geolocation-cn'], chinaDohDNS);
      }
      h.assertDeep(Object.keys(policy), expectedKeys);
    }),
  );

  // ---------------- 配置选项切换 ----------------
  h.section('集成测试 · 配置选项切换');
  h.test('极简国内外分流模式仅保留基础策略组且 MATCH 走默认代理', () =>
    withOptions(api, { 极简国内外分流模式: true }, () => {
      const out = api.main(fx.typicalSubscription());
      const groups = out['proxy-groups'];
      const expectedNames = script.meta.smart
        ? ['GLOBAL', '默认代理', '智能选择', '直连']
        : ['GLOBAL', '默认代理', '自动选择', '直连'];
      h.assertDeep(
        groups.map((g) => g.name),
        expectedNames,
        `极简国内外分流模式策略组应仅保留 ${expectedNames.join('、')}`,
      );
      h.assert(!out.dns['fake-ip-filter'].includes('rule-set:googlefcm'), '不应注入 FCM fake-IP 规则');
      h.assert(!out.rules.some((rule) => /,(Google|AI|Telegram|Steam|AdBlock)$/.test(rule)), '不应生成分流规则');
    }),
  );
  // Concord 版极简模式额外生成隐藏的智能选择组，包含全部节点并嵌套进默认代理与 GLOBAL
  if (script.meta.smart) {
    h.test('极简国内外分流模式生成隐藏的智能选择组（含全部节点）', () =>
      withOptions(api, { 极简国内外分流模式: true }, () => {
        const out = api.main(fx.minimalSubscription());
        const groups = out['proxy-groups'];
        const smart = groupByName(groups, '智能选择');
        h.assert(smart, '应生成智能选择组');
        h.assertEqual(smart.type, 'smart', '智能选择组类型应为 smart');
        h.assertEqual(smart.hidden, true, '智能选择组应隐藏');
        h.assertEqual(smart.url, 'https://captive.apple.com', '智能选择组探测 URL 应与其他组一致');
        h.assertEqual(smart.interval, 600, '智能选择组 interval 应为 600');
        h.assertEqual(smart.timeout, 5000, '智能选择组 timeout 应为 5000');
        h.assertEqual(smart['max-failed-times'], 3, '智能选择组 max-failed-times 应为 3');
        h.assertEqual(smart['empty-fallback'], 'REJECT', '智能选择组 empty-fallback 应为 REJECT');
        h.assertEqual(smart.tolerance, 30, '智能选择组 tolerance 应为 30');
        h.assertEqual(smart.lazy, true, '智能选择组 lazy 应为 true');
        h.assertEqual(smart['exclude-type'], 'direct', '智能选择组应排除 direct');
        h.assertEqual(
          smart.icon,
          'https://fastly.jsdelivr.net/gh/anamaxlec/NetWeave@main/Icons/svg/Smart.svg',
          '智能选择组图标应为 Smart.svg',
        );
        h.assertDeep(
          smart.proxies,
          ['🇭🇰 香港 A', '🇯🇵 日本 B', '🇺🇸 美国 C', '🇯🇵 日本 2x 高倍率'],
          '智能选择组成员应为全部节点',
        );

        const defaultProxies = groupByName(groups, '默认代理').proxies;
        h.assert(defaultProxies.includes('智能选择'), '默认代理应包含智能选择组');
        h.assertEqual(defaultProxies[defaultProxies.length - 1], '智能选择', '默认代理末尾应为智能选择组');
        h.assert(!defaultProxies.includes('自动选择'), '默认代理不应包含自动选择组');
        const globalProxies = groupByName(groups, 'GLOBAL').proxies;
        h.assert(globalProxies.includes('智能选择'), 'GLOBAL 应包含智能选择组');
        h.assert(!globalProxies.includes('自动选择'), 'GLOBAL 不应包含自动选择组');
      }),
    );
    h.test('极简国内外分流模式关闭智能选择 → 不生成智能选择组', () =>
      withOptions(api, { 极简国内外分流模式: true, 智能选择: false }, () => {
        const out = api.main(fx.minimalSubscription());
        const groups = out['proxy-groups'];
        h.assertDeep(
          groups.map((g) => g.name),
          ['GLOBAL', '默认代理', '直连'],
          '关闭智能选择后应保留 GLOBAL、默认代理与直连',
        );
        h.assert(!groupByName(groups, '默认代理').proxies.includes('智能选择'), '默认代理不应包含智能选择组');
        h.assert(!groupByName(groups, 'GLOBAL').proxies.includes('智能选择'), 'GLOBAL 不应包含智能选择组');
      }),
    );
  }
  h.test('过滤高倍率节点=true → 移除高倍率节点及组', () =>
    withOptions(api, { 过滤高倍率节点: true }, () => {
      const out = api.main(fx.minimalSubscription());
      h.assert(!proxyNames(out.proxies).includes('日本 2x 高倍率'), '高倍率节点应被过滤');
      h.assert(!groupByName(out['proxy-groups'], '高倍率节点'), '不应生成高倍率组');
      h.assert(groupByName(out['proxy-groups'], '日本'), '日本组仍应存在');
    }),
  );
  h.test('过滤低倍率节点=true → 移除低倍率节点及组', () =>
    withOptions(api, { 过滤低倍率节点: true }, () => {
      const out = api.main(fx.typicalSubscription());
      h.assert(
        !proxyNames(out.proxies).some((name) => name.includes('0.3x') || name.includes('0.5倍')),
        '低倍率节点应被过滤',
      );
      h.assert(!groupByName(out['proxy-groups'], '低倍率节点'), '不应生成低倍率组');
      h.assert(groupByName(out['proxy-groups'], '日本'), '日本组仍应存在');
    }),
  );
  h.test('显式低倍率长期节点正确分组和过滤，超过 0.5 不误判', () => {
    const fixture = () => {
      const cfg = fx.minimalSubscription();
      cfg.proxies.push(
        { ...cfg.proxies[0], name: '🇯🇵 日本 x0.3 长期' },
        { ...cfg.proxies[0], name: '🇯🇵 日本 x0.51 长期' },
        { ...cfg.proxies[0], name: '🇯🇵 日本 x0.3.IPLC' },
        { ...cfg.proxies[0], name: '🇯🇵 日本 x0.5.2' },
        { ...cfg.proxies[0], name: '🇯🇵 日本 x0.６' },
        { ...cfg.proxies[0], name: '🇯🇵 日本 x0.5.２' },
        { ...cfg.proxies[0], name: '🇯🇵 日本,0.3x' },
        { ...cfg.proxies[0], name: '🇯🇵 日本，0.3x' },
        { ...cfg.proxies[0], name: '🇯🇵 日本 1,0.3x' },
      );
      return cfg;
    };
    const out = api.main(fixture());
    const low = groupByName(out['proxy-groups'], '低倍率节点');
    h.assert(low && low.proxies.includes('🇯🇵 日本 x0.3 长期'), '显式低倍率长期节点应入低倍率组');
    h.assert(!low.proxies.includes('🇯🇵 日本 x0.51 长期'), '超过 0.5 不应入低倍率组');
    h.assert(low.proxies.includes('🇯🇵 日本 x0.3.IPLC'), '点分隔标签不应阻断低倍率组');
    h.assert(!low.proxies.includes('🇯🇵 日本 x0.5.2'), '多段数字不应误入低倍率组');
    h.assert(!low.proxies.includes('🇯🇵 日本 x0.６'), '全角数字不应误入低倍率组');
    h.assert(!low.proxies.includes('🇯🇵 日本 x0.5.２'), '全角多段数字不应误入低倍率组');
    h.assert(low.proxies.includes('🇯🇵 日本,0.3x'), '英文逗号分隔低倍率节点应入组');
    h.assert(low.proxies.includes('🇯🇵 日本，0.3x'), '中文逗号分隔低倍率节点应入组');
    h.assert(!low.proxies.includes('🇯🇵 日本 1,0.3x'), '数字逗号连续不应误判');
    withOptions(api, { 过滤低倍率节点: true }, () => {
      const filtered = proxyNames(api.main(fixture()).proxies);
      h.assert(!filtered.includes('🇯🇵 日本 x0.3 长期'), '应过滤显式低倍率节点');
      h.assert(filtered.includes('🇯🇵 日本 x0.51 长期'), '应保留非低倍率节点');
      h.assert(!filtered.includes('🇯🇵 日本 x0.3.IPLC'), '应过滤点分隔标签低倍率节点');
      h.assert(filtered.includes('🇯🇵 日本 x0.5.2'), '应保留多段数字节点');
      h.assert(filtered.includes('🇯🇵 日本 x0.６'), '应保留全角数字节点');
      h.assert(filtered.includes('🇯🇵 日本 x0.5.２'), '应保留全角多段数字节点');
      h.assert(!filtered.includes('🇯🇵 日本,0.3x'), '应过滤英文逗号分隔低倍率节点');
      h.assert(!filtered.includes('🇯🇵 日本，0.3x'), '应过滤中文逗号分隔低倍率节点');
      h.assert(filtered.includes('🇯🇵 日本 1,0.3x'), '应保留数字逗号连续节点');
    });
  });
  h.test('低倍率节点=false → 不生成低倍率组，高倍率组照常生成', () =>
    withOptions(api, { 低倍率节点: false }, () => {
      const out = api.main(fx.typicalSubscription());
      h.assert(!groupByName(out['proxy-groups'], '低倍率节点'), '不应生成低倍率组');
      h.assert(groupByName(out['proxy-groups'], '高倍率节点'), '高倍率组应照常生成');
      h.assert(
        proxyNames(out.proxies).some((n) => n.includes('0.3x')),
        '低倍率节点仍应保留',
      );
      h.assert(
        proxyNames(out.proxies).some((n) => n.includes('2x 速率')),
        '高倍率节点仍应保留',
      );
      h.assert(
        groupByName(out['proxy-groups'], '香港').proxies.some((n) => n.includes('0.5倍')),
        '低倍率节点应按地区归类',
      );
      h.assert(
        groupByName(out['proxy-groups'], '日本').proxies.some((n) => n.includes('0.3x')),
        '低倍率节点应按地区归类',
      );
    }),
  );
  h.test('高倍率节点=false → 不生成高倍率组，低倍率组照常生成', () =>
    withOptions(api, { 高倍率节点: false }, () => {
      const out = api.main(fx.typicalSubscription());
      h.assert(!groupByName(out['proxy-groups'], '高倍率节点'), '不应生成高倍率组');
      h.assert(groupByName(out['proxy-groups'], '低倍率节点'), '低倍率组应照常生成');
      h.assert(
        proxyNames(out.proxies).some((n) => n.includes('2x 速率')),
        '高倍率节点仍应保留',
      );
      h.assert(
        groupByName(out['proxy-groups'], '香港').proxies.some((n) => n.includes('2x 速率')),
        '高倍率节点应按地区归类',
      );
      h.assert(
        groupByName(out['proxy-groups'], '美国').proxies.some((n) => n.includes('US*3')),
        '高倍率节点应按地区归类',
      );
    }),
  );
  if (!script.meta.smart) {
    h.test('生成节点自动选择组=false → 无自动选择组', () =>
      withOptions(api, { 生成节点自动选择组: false }, () => {
        const out = api.main(fx.minimalSubscription());
        h.assert(!out['proxy-groups'].some((g) => g.name.endsWith('-自动选择')), '不应有自动选择组');
        h.assert(groupByName(out['proxy-groups'], '香港'), '香港组仍应存在');
      }),
    );
    h.test('生成节点自动选择组=true → 自动选择组排在地区组之后', () => {
      const out = api.main(fx.minimalSubscription());
      const names = out['proxy-groups'].map((g) => g.name);
      const idx = names.indexOf('香港');
      h.assert(idx >= 0, '应生成香港组');
      h.assert(names.indexOf('香港-自动选择') > idx, '自动选择组应排在地区组之后');
      h.assert(!names.slice(0, idx).includes('香港-自动选择'), '自动选择组不应排在地区组之前');
      h.assert(groupByName(out['proxy-groups'], '香港').proxies.includes('香港-自动选择'), '地区组应包含自动选择组');
    });
  }
  // Concord 版地区组额外嵌套 Smart 组（type: smart），按脚本能力决定是否注册用例
  if (script.meta.smart) {
    h.test('生成节点智能选择组=true → Smart 紧跟地区组并作为默认出口', () => {
      const out = api.main(fx.minimalSubscription());
      const groups = out['proxy-groups'];
      const names = groups.map((g) => g.name);
      const idx = names.indexOf('香港');
      h.assert(idx >= 0, '应生成香港组');
      h.assertEqual(names[idx + 1], '香港-智能选择', 'Smart 组应紧跟地区组');
      h.assertEqual(groupByName(groups, '香港').proxies[0], '香港-智能选择', '地区组应默认选中 Smart 组');
      h.assert(!names.includes('香港-自动选择'), '不应生成节点自动选择组');

      const smart = groupByName(groups, '香港-智能选择');
      h.assert(smart, '应生成香港-智能选择组');
      h.assertEqual(smart.type, 'smart', 'Smart 组类型应为 smart');
      h.assertEqual(smart.url, 'https://captive.apple.com', 'Smart 组探测 URL 应与其他组一致');
      h.assertEqual(smart.interval, 600, 'Smart 组 interval 应为 600');
      h.assertEqual(smart.timeout, 5000, 'Smart 组 timeout 应为 5000');
      h.assertEqual(smart['max-failed-times'], 3, 'Smart 组 max-failed-times 应为 3');
      h.assertEqual(smart['empty-fallback'], 'REJECT', 'Smart 组 empty-fallback 应为 REJECT');
      h.assertEqual(smart.tolerance, 30, 'Smart 组 tolerance 应为 30');
      h.assertEqual(smart.lazy, true, 'Smart 组 lazy 应为 true');
      h.assertEqual(smart['exclude-type'], 'direct', 'Smart 组应排除 direct');
      h.assert(!smart['policy-priority'], 'Smart 组不应注入非空 policy-priority');
      h.assertEqual(smart.hidden, true, 'Smart 组应隐藏');
      h.assertEqual(
        smart.icon,
        'https://fastly.jsdelivr.net/gh/anamaxlec/NetWeave@main/Icons/svg/Smart.svg',
        '智能选择组图标应为 Smart.svg',
      );
      h.assertDeep(smart.proxies, ['🇭🇰 香港 A'], 'Smart 组成员应只含对应地区节点');

      for (const name of ['日本', '美国', '高倍率节点']) {
        const base = groupByName(groups, name);
        h.assert(base.proxies.includes(`${name}-智能选择`), `${name} 应嵌套 ${name}-智能选择组`);
        h.assertEqual(groupByName(groups, `${name}-智能选择`).type, 'smart', `${name}-智能选择应为 smart 类型`);
      }
      const smartNames = groups.filter((g) => g.name.endsWith('-智能选择')).map((g) => g.name);
      h.assert(smartNames.length > 0, '应生成 Smart 地区组');
      for (const smartName of smartNames) {
        const baseName = smartName.slice(0, -'-智能选择'.length);
        h.assert(groupByName(groups, baseName).proxies.includes(smartName), `${baseName} 应嵌套 ${smartName}`);
      }
    });
    h.test('生成节点智能选择组=false → 不生成 Smart 组且地区组不含 Smart', () =>
      withOptions(api, { 生成节点智能选择组: false }, () => {
        const out = api.main(fx.minimalSubscription());
        h.assert(!out['proxy-groups'].some((g) => g.name.endsWith('-智能选择')), '不应生成 Smart 组');
        h.assert(
          !groupByName(out['proxy-groups'], '香港').proxies.some((name) => name.endsWith('-智能选择')),
          '地区组不应包含 Smart 组',
        );
        h.assert(groupByName(out['proxy-groups'], '香港'), '香港地区组仍应存在');
        h.assert(!groupByName(out['proxy-groups'], '香港-自动选择'), '不应生成自动选择组');
        h.assertEqual(groupByName(out['proxy-groups'], '香港').proxies[0], '🇭🇰 香港 A', '地区组应直接以节点开头');
      }),
    );
    h.test('Concord 不生成自动选择策略组或残留引用', () => {
      for (const options of [{}, { 智能选择: false }, { 生成节点智能选择组: false }, { 极简国内外分流模式: true }]) {
        withOptions(api, options, () => {
          const out = api.main(fx.minimalSubscription());
          const isAuto = (name) => name === '自动选择' || name.endsWith('-自动选择');
          h.assert(!out['proxy-groups'].some((g) => isAuto(g.name)), '不应生成基础/地区自动选择组');
          h.assert(!out['proxy-groups'].some((g) => (g.proxies || []).some(isAuto)), '不应残留自动选择组引用');
        });
      }
    });
    h.test('隐藏节点手动选择组=true → 地区组与嵌套的 Smart 组均为 hidden', () =>
      withOptions(api, { 隐藏节点手动选择组: true }, () => {
        const out = api.main(fx.minimalSubscription());
        h.assertEqual(groupByName(out['proxy-groups'], '香港').hidden, true, '地区手动选择组应隐藏');
        h.assertEqual(groupByName(out['proxy-groups'], '香港-智能选择').hidden, true, 'Smart 组应隐藏');
        h.assert(!groupByName(out['proxy-groups'], '香港-自动选择'), '不应生成自动选择组');
      }),
    );
  }
  h.test('隐藏节点手动选择组=true → 地区组 hidden', () =>
    withOptions(api, { 隐藏节点手动选择组: true }, () => {
      const out = api.main(fx.minimalSubscription());
      h.assertEqual(groupByName(out['proxy-groups'], '香港').hidden, true);
    }),
  );
  // Bettbox 等客户端支持把配置名称作为 main 的第二个参数传入；仅 mihomo 版声明 Bettbox 契约
  if (api.Compatible_With_Bettbox) {
    h.test('合并订阅时区分节点组：默认关闭，传入配置名称也不改名', () => {
      h.assertEqual(api.ruleOptionsEnable.合并订阅时区分节点组, false, '配置名称后缀开关应默认关闭');
      const out = api.main(fx.typicalSubscription(), '测试机场');
      h.assert(groupByName(out['proxy-groups'], '香港'), '默认关闭时节点组名称应保持不变');
      h.assert(!out['proxy-groups'].some((g) => g.name.includes('测试')), '默认关闭时不应附加配置名称');
    });
    h.test('合并订阅时区分节点组=true → 节点组及关联引用统一追加“-配置名称”', () =>
      withOptions(api, { 合并订阅时区分节点组: true }, () => {
        const out = api.main(fx.typicalSubscription(), '测试机场');
        const groups = out['proxy-groups'];
        const names = groups.map((g) => g.name);
        for (const base of ['香港', '日本', '美国', '新加坡', '台湾', '低倍率节点', '高倍率节点']) {
          h.assert(names.includes(`${base}-测试机场`), `${base} 组应追加“-测试机场”后缀`);
          h.assert(!names.includes(base), `不应保留未加后缀的 ${base} 组`);
        }
        h.assert(names.includes('香港-测试机场-自动选择'), '自动选择组应基于重命名后的节点组生成');
        for (const groupName of ['默认代理', '漏网之鱼', 'GLOBAL']) {
          const groupProxies = groupByName(groups, groupName).proxies;
          h.assert(groupProxies.includes('香港-测试机场'), `${groupName} 应引用重命名后的香港组`);
          h.assert(!groupProxies.includes('香港'), `${groupName} 不应引用未重命名的香港组`);
        }
        h.assertEqual(groupByName(groups, 'AI')['default-selected'], '美国-测试机场', '默认选中应指向重命名后的地区组');
        h.assert(names.includes('默认代理') && names.includes('直连'), '基础策略组与分流策略组不应追加配置名称');
        h.assert(groupByName(groups, '香港-测试机场').proxies.includes('🇭🇰 香港 01 | 中转'), '组内节点成员不应改名');
        verifyOutputInvariants(h, api, out, '配置名称后缀');
      }),
    );
    h.test('合并订阅时区分节点组=true → 不传或传入无效配置名称时保持原名', () =>
      withOptions(api, { 合并订阅时区分节点组: true }, () => {
        const outWithoutArg = api.main(fx.minimalSubscription());
        h.assert(groupByName(outWithoutArg['proxy-groups'], '香港'), '未传入第二参数时应保持原组名');
        h.assert(!outWithoutArg['proxy-groups'].some((g) => g.name.endsWith('-')), '未传入第二参数时不应追加空后缀');
        for (const profileName of [undefined, null, '', '   ', 123]) {
          const out = api.main(fx.minimalSubscription(), profileName);
          h.assert(groupByName(out['proxy-groups'], '香港'), `配置名称 ${String(profileName)} 时应保持原组名`);
          h.assert(
            !out['proxy-groups'].some((g) => g.name.endsWith('-')),
            `配置名称 ${String(profileName)} 时不应追加空后缀`,
          );
        }
      }),
    );
    h.test('合并订阅时区分节点组=true → 使用完整配置名称并去除首尾空白', () =>
      withOptions(api, { 合并订阅时区分节点组: true }, () => {
        const ascii = api.main(fx.minimalSubscription(), '  MyAirport  ');
        h.assert(groupByName(ascii['proxy-groups'], '香港-MyAirport'), '应使用去除首尾空白后的完整配置名称');
        const singleChar = api.main(fx.minimalSubscription(), 'A');
        h.assert(groupByName(singleChar['proxy-groups'], '香港-A'), '单字符配置名称应完整保留');
        const emoji = api.main(fx.minimalSubscription(), '😀测试');
        h.assert(groupByName(emoji['proxy-groups'], '香港-😀测试'), '应完整保留 Unicode 配置名称');
      }),
    );
    h.test('合并订阅时区分节点组=true → “其他节点”组同样追加后缀并同步引用', () =>
      withOptions(api, { 合并订阅时区分节点组: true }, () => {
        const out = api.main(fx.homeBroadbandSubscription(), '机场甲');
        const other = groupByName(out['proxy-groups'], '其他节点-机场甲');
        h.assert(other, '其他节点组应追加完整配置名称后缀');
        h.assert(!groupByName(out['proxy-groups'], '其他节点'), '不应保留未加后缀的其他节点组');
        h.assert(
          groupByName(out['proxy-groups'], '漏网之鱼').proxies.includes('其他节点-机场甲'),
          '漏网之鱼应引用重命名后的其他节点组',
        );
      }),
    );
    h.test(
      '合并订阅时区分节点组=true → 新版 Bettbox 非合并订阅（BettboxContext.isAggregation=false）不追加后缀',
      () => {
        const nonAggregationApi = loadScript(
          scriptFile,
          (code) => `const BettboxContext = { isAggregation: false, members: [] };\n${code}`,
        );
        withOptions(nonAggregationApi, { 合并订阅时区分节点组: true }, () => {
          const out = nonAggregationApi.main(fx.minimalSubscription(), '测试机场');
          h.assert(groupByName(out['proxy-groups'], '香港'), '非合并订阅时应保持原节点组名称');
          h.assert(!out['proxy-groups'].some((g) => g.name.includes('测试机场')), '非合并订阅时不应追加配置名称后缀');
        });
      },
    );
    h.test('合并订阅时区分节点组=true → 新版 Bettbox 合并订阅（BettboxContext.isAggregation=true）正常追加后缀', () => {
      const aggregationApi = loadScript(
        scriptFile,
        (code) =>
          `const BettboxContext = { isAggregation: true, members: [{ id: 'p1', name: '测试机场', prefix: '' }] };\n${code}`,
      );
      withOptions(aggregationApi, { 合并订阅时区分节点组: true }, () => {
        const out = aggregationApi.main(fx.minimalSubscription(), '测试机场');
        h.assert(groupByName(out['proxy-groups'], '香港-测试机场'), '合并订阅时应追加配置名称后缀');
        h.assert(
          groupByName(out['proxy-groups'], '香港-测试机场').proxies.includes('香港-测试机场-自动选择'),
          '自动选择组名应同步追加后缀',
        );
      });
    });
    h.test('合并订阅时区分节点组=true → 极简国内外分流模式不生成节点组，不受影响', () =>
      withOptions(api, { 合并订阅时区分节点组: true, 极简国内外分流模式: true }, () => {
        const out = api.main(fx.minimalSubscription(), '测试机场');
        h.assert(!out['proxy-groups'].some((g) => g.name.includes('测试')), '极简模式不应出现配置名称后缀');
      }),
    );

    h.test('合并订阅节点组名称冲突：保留节点、明确中转引用、无循环', () => {
      const customApi = loadScript(scriptFile, (code) =>
        code.replace(
          'const customProxyConfigs = [];',
          `const customProxyConfigs = [
          {name:'其他节点-测试机场',type:'ss',server:'custom.example.com',port:443,cipher:'aes-128-gcm',password:'test'}
        ];`,
        ),
      );
      withOptions(customApi, { 合并订阅时区分节点组: true, 过滤非地区节点: false }, () => {
        const config = fx.minimalSubscription();
        config.proxies.push({ ...config.proxies[0], name: '低倍率节点-测试机场', server: 'low.example.com' });
        config.proxies.push({
          ...config.proxies[0],
          name: '日本-测试中转',
          server: 'relay.example.com',
          'dialer-proxy': '低倍率节点-测试机场',
        });

        const out = customApi.main(config, '测试机场');
        const proxies = out.proxies;
        h.assert(groupByName(out['proxy-groups'], '低倍率节点-测试机场'), '低倍率组应保留');
        h.assert(groupByName(out['proxy-groups'], '其他节点-测试机场'), '其他节点组应保留');
        h.assert(
          proxies.some((p) => p.server === 'low.example.com' && p.name !== '低倍率节点-测试机场'),
          '订阅节点必须安全改名',
        );
        h.assert(
          proxies.some((p) => p.server === 'custom.example.com' && p.name !== '其他节点-测试机场'),
          '自建节点必须安全改名',
        );
        const relay = proxies.find((p) => p.server === 'relay.example.com');
        const low = proxies.find((p) => p.server === 'low.example.com');
        h.assertEqual(relay['dialer-proxy'], low.name, '订阅中转必须指向改名后的实际节点');
        verifyOutputInvariants(h, customApi, out, '合并订阅策略组冲突');
      });
    });
  }
  h.test('关闭地区后分流组的默认选中按候选顺序回退', () => {
    const aiOf = (out) => groupByName(out['proxy-groups'], 'AI');
    h.assertEqual(aiOf(api.main(fx.typicalSubscription()))['default-selected'], '美国', '默认选中美国');
    withOptions(api, { 美国: false }, () => {
      const out = api.main(fx.typicalSubscription());
      h.assertEqual(aiOf(out)['default-selected'], '台湾', '美国关闭后应回退到台湾');
    });
    withOptions(api, { 美国: false, 台湾: false }, () => {
      const out = api.main(fx.typicalSubscription());
      h.assertEqual(aiOf(out)['default-selected'], '新加坡', '美国、台湾关闭后应回退到新加坡');
    });
    withOptions(api, { 美国: false, 台湾: false, 新加坡: false }, () => {
      const out = api.main(fx.typicalSubscription());
      h.assertEqual(aiOf(out)['default-selected'], '日本', '美国、台湾、新加坡关闭后应回退到日本');
    });
    withOptions(api, { 美国: false, 台湾: false, 新加坡: false, 日本: false }, () => {
      const out = api.main(fx.typicalSubscription());
      h.assert(!('default-selected' in aiOf(out)), '候选地区全部关闭后不应再写默认选中');
    });
  });
  // 新增地区组与默认关闭分流组仅全量版脚本包含
  if (script.meta.regions.includes('英国')) {
    h.test('英国/法国/德国/加拿大/澳大利亚/俄罗斯/印度/马来西亚地区组：默认关闭，开启后按节点生成', () => {
      const regions = [
        ['英国', '🇬🇧 英国 01', 'uk.example.com'],
        ['法国', '🇫🇷 法国 01', 'fr.example.com'],
        ['德国', '🇩🇪 德国 01', 'de.example.com'],
        ['加拿大', '🇨🇦 加拿大 01', 'ca.example.com'],
        ['澳大利亚', '🇦🇺 澳大利亚 01', 'au.example.com'],
        ['俄罗斯', '🇷🇺 俄罗斯 01', 'ru.example.com'],
        ['印度', '🇮🇳 印度 01', 'in.example.com'],
        ['马来西亚', '🇲🇾 马来西亚 01', 'my.example.com'],
      ];
      const build = () => {
        const cfg = fx.minimalSubscription();
        for (const [, name, server] of regions) {
          cfg.proxies.push({
            name,
            type: 'ss',
            server,
            port: 443,
            cipher: 'aes-256-gcm',
            password: 'x',
          });
        }
        return api.main(cfg);
      };
      let out = build();
      for (const [groupName, nodeName] of regions) {
        h.assert(!groupByName(out['proxy-groups'], groupName), `默认不应生成${groupName}组`);
        h.assert(
          groupByName(out['proxy-groups'], '其他节点').proxies.includes(nodeName),
          `关闭的${groupName}节点应归入其他节点`,
        );
      }
      withOptions(api, Object.fromEntries(regions.map(([groupName]) => [groupName, true])), () => {
        out = build();
        for (const [groupName, nodeName] of regions) {
          h.assert(
            groupByName(out['proxy-groups'], groupName).proxies.includes(nodeName),
            `开启后应生成${groupName}组并包含对应节点`,
          );
          verifyGroupIcon(h, groupByName(out['proxy-groups'], groupName), '新增地区组');
        }
      });
    });
    h.test('全量版 Emby 进程规则只在分流启用时存在', () => {
      const processRules = [
        'PROCESS-NAME,com.mountains.hills,Emby',
        'PROCESS-NAME,com.hush.yamby,Emby',
        'PROCESS-NAME,HillsPlayer.exe,Emby',
      ];
      const out = api.main(fx.minimalSubscription());
      for (const rule of processRules) h.assert(out.rules.includes(rule), `缺少 ${rule}`);
      withOptions(api, { Emby: false }, () => {
        const disabled = api.main(fx.minimalSubscription());
        for (const rule of processRules) h.assert(!disabled.rules.includes(rule), `关闭后残留 ${rule}`);
      });
    });
    h.test('全量版默认关闭分流组：开关与配置块位于默认启用组之后、AdBlock 之前', () => {
      const disabledGroups = [
        ['Cloudflare', 'cloudflare', 'Cloudflare'],
        ['Reddit', 'reddit', 'Reddit'],
        ['Line', 'line', 'Line'],
        ['PikPak', 'pikpak', 'PikPak'],
        ...(scriptFile.endsWith('/mihomoScript.js') ? [] : [['Crypto', 'cryptocurrency', 'Crypto']]),
        ['PayPal', 'paypal', 'PayPal'],
        ['EHentai', 'ehentai', 'EHentai'],
        ['Patreon', 'patreon', 'Patreon'],
      ];
      const keys = Object.keys(api.ruleOptionsEnable);
      if (scriptFile.endsWith('/mihomoScript.js')) h.assert(!keys.includes('Crypto'), 'Mihomo 不保留 Crypto 空开关');
      const configNames = api.functionalGroupConfigs.map((group) => group.name);
      for (const [groupName] of disabledGroups) {
        h.assertEqual(api.ruleOptionsEnable[groupName], false, `${groupName} 应默认关闭`);
        h.assert(keys.indexOf(groupName) > keys.indexOf('Spotify'), `${groupName} 开关应排在默认启用组之后`);
        h.assert(keys.indexOf(groupName) < keys.indexOf('AdBlock'), `${groupName} 开关应排在 AdBlock 之前`);
      }
      h.assertDeep(
        configNames.filter((name) => name === 'AdBlock' || disabledGroups.some(([groupName]) => groupName === name)),
        [...disabledGroups.map(([groupName]) => groupName), 'AdBlock'],
        '默认关闭组保持上游相对顺序，位于 AdBlock 之前',
      );

      const out = api.main(fx.minimalSubscription());
      for (const [groupName, providerName, targetName] of disabledGroups) {
        h.assert(!groupByName(out['proxy-groups'], groupName), `默认不应生成 ${groupName} 组`);
        h.assert(!(providerName in out['rule-providers']), `默认不应加载 ${providerName} 规则集`);
        h.assert(!out.rules.includes(`RULE-SET,${providerName},${targetName}`), `默认不应生成 ${groupName} 规则`);
        h.assert(!(`rule-set:${providerName}` in out.dns['nameserver-policy']), `默认不应写入 ${groupName} DNS 策略`);
      }
      withOptions(api, Object.fromEntries(disabledGroups.map(([groupName]) => [groupName, true])), () => {
        const enabledOut = api.main(fx.minimalSubscription());
        for (const [groupName, providerName, targetName] of disabledGroups) {
          h.assert(groupByName(enabledOut['proxy-groups'], groupName), `开启后应生成 ${groupName} 组`);
          h.assert(providerName in enabledOut['rule-providers'], `开启后应加载 ${providerName} 规则集`);
          h.assert(
            enabledOut.rules.includes(`RULE-SET,${providerName},${targetName}`),
            `开启后应生成 ${groupName} 规则`,
          );
          // PikPak、EHentai 为直连分流组，不写入 nameserver-policy
          if (groupName === 'PikPak' || groupName === 'EHentai') continue;
          h.assert(
            `rule-set:${providerName}` in enabledOut.dns['nameserver-policy'],
            `开启后应写入 ${groupName} DNS 策略`,
          );
        }
      });
    });
  }
  h.test('分流组添加所有节点=true → 分流组含全部节点', () =>
    withOptions(api, { 分流组添加所有节点: true }, () => {
      const out = api.main(fx.minimalSubscription());
      h.assert(groupByName(out['proxy-groups'], 'AI').proxies.includes('🇭🇰 香港 A'), 'AI 组应含全部节点');
    }),
  );
  netweaveTest('独立展开节点：默认关闭，基础组和广告组不重复注册', () => {
    h.assertEqual(api.ruleOptionsEnable.AI添加所有节点, false);
    h.assertEqual(api.ruleOptionsEnable.Google添加所有节点, false);
    h.assertEqual(api.ruleOptionsEnable.Nintendo添加所有节点, false);
    h.assertEqual(api.ruleOptionsEnable.手动选择添加所有节点, undefined);
    h.assertEqual(api.ruleOptionsEnable.AdBlock添加所有节点, undefined);
    for (const group of api.nodeGroupConfigs) {
      h.assertEqual(api.ruleOptionsEnable[`${group.name}添加所有节点`], undefined);
      h.assertEqual(typeof api.ruleOptionsEnable[group.name], 'boolean');
    }
    if (meta.full) h.assertEqual(api.ruleOptionsEnable.OpenAI添加所有节点, false);
  });
  netweaveTest('独立展开节点：只影响指定分流组，保留合并订阅节点前缀', () =>
    withOptions(api, { 分流组添加所有节点: false, AI添加所有节点: true, Google添加所有节点: false }, () => {
      const cfg = fx.minimalSubscription();
      cfg.proxies[0].name = '机场A 香港 A';
      const out = api.main(cfg);
      const groups = out['proxy-groups'];
      const node = out.proxies.find((p) => p.name.includes('机场A 香港 A')).name;
      h.assert(groupByName(groups, 'AI').proxies.includes(node));
      h.assert(!groupByName(groups, 'Google').proxies.includes(node));
      h.assert(!groupByName(groups, 'Nintendo').proxies.includes(node));
      h.assert(groupByName(groups, 'AI').proxies.includes('默认代理'));
      h.assertDeep(groupByName(groups, 'AdBlock').proxies, ['PASS', 'REJECT', 'REJECT-DROP']);
    }),
  );
  netweaveTest('独立展开节点：全局开关仍覆盖所有普通分流组，关闭的组不会生成', () =>
    withOptions(api, { 分流组添加所有节点: true, AI添加所有节点: false, Google: false }, () => {
      const out = api.main(fx.minimalSubscription());
      const groups = out['proxy-groups'];
      h.assert(groupByName(groups, 'AI').proxies.includes('🇭🇰 香港 A'));
      h.assert(groupByName(groups, 'Nintendo').proxies.includes('🇭🇰 香港 A'));
      h.assert(!groupByName(groups, 'Google'));
    }),
  );
  netweaveTest('屏蔽国外QUIC 开关：启用时保护国内 IPv4/IPv6 流量，禁用时不拦截 UDP/443', () => {
    const enabled = api.main(fx.minimalSubscription());
    h.assert(enabled['rule-providers'].cn, 'cn 规则集应存在');
    h.assert(enabled['rule-providers']['geolocation-cn'], 'geolocation-cn 规则集应存在');
    const quicRule = enabled.rules.find((r) => r.includes('DST-PORT,443') && r.includes('REJECT'));
    h.assert(quicRule, '默认应启用国外 QUIC 拦截');
    h.assert(quicRule.includes('RULE-SET,geolocation-cn'), 'QUIC 应保护国内 geolocation-cn 流量');
    h.assert(quicRule.includes('RULE-SET,cn'), 'QUIC 应采用新的 cn 规则集');
    h.assert(quicRule.includes('RULE-SET,cn_ip,no-resolve'), 'QUIC 应放行国内 IP');
    h.assert(!quicRule.includes('cn_additional'), '不应引用上游已删除的 cn_additional provider');
    withOptions(api, { 屏蔽代理QUIC流量: false }, () => {
      const out = api.main(fx.minimalSubscription());
      h.assert(!out.rules.some((r) => r.includes('DST-PORT,443') && r.includes('REJECT')), '关闭时不应有 QUIC 拦截');
      h.assert(out['rule-providers'].cn, '关闭拦截不应删除 DNS 所用 cn provider');
    });
  });
  h.test('关闭 AI 分流组 → 移除组/规则/规则集', () =>
    withOptions(api, { AI: false }, () => {
      const out = api.main(fx.minimalSubscription());
      h.assert(!groupByName(out['proxy-groups'], 'AI'), 'AI 组应被移除');
      h.assert(!out.rules.includes('RULE-SET,ai,AI'), 'AI 规则应被移除');
      h.assert(!out['rule-providers'].ai, 'ai 规则集应被移除');
    }),
  );
  h.test('关闭手动选择基础组 → 默认代理不含手动选择', () =>
    withOptions(api, { 手动选择: false }, () => {
      const out = api.main(fx.minimalSubscription());
      h.assert(!groupByName(out['proxy-groups'], '手动选择'), '手动选择组应被移除');
      h.assert(!groupByName(out['proxy-groups'], '默认代理').proxies.includes('手动选择'), '默认代理不应含手动选择');
    }),
  );
  // Concord 版正常模式同样提供隐藏的智能选择基础组
  if (script.meta.smart) {
    h.test('正常模式生成隐藏的智能选择基础组（含全部节点）', () => {
      const out = api.main(fx.minimalSubscription());
      const groups = out['proxy-groups'];
      const names = groups.map((g) => g.name);
      const smart = groupByName(groups, '智能选择');
      h.assert(smart, '应生成智能选择组');
      h.assertEqual(smart.type, 'smart', '智能选择组类型应为 smart');
      h.assertEqual(smart.hidden, true, '智能选择组应隐藏');
      h.assertEqual(smart.url, 'https://captive.apple.com', '智能选择组探测 URL 应与其他组一致');
      h.assertEqual(smart.interval, 600, '智能选择组 interval 应为 600');
      h.assertEqual(smart.tolerance, 30, '智能选择组 tolerance 应为 30');
      h.assertEqual(smart.lazy, true, '智能选择组 lazy 应为 true');
      h.assertEqual(smart['exclude-type'], 'direct', '智能选择组应排除 direct');
      h.assertEqual(
        smart.icon,
        'https://fastly.jsdelivr.net/gh/anamaxlec/NetWeave@main/Icons/svg/Smart.svg',
        '智能选择组图标应为 Smart.svg',
      );
      h.assertDeep(
        smart.proxies,
        ['🇭🇰 香港 A', '🇯🇵 日本 B', '🇺🇸 美国 C', '🇯🇵 日本 2x 高倍率'],
        '智能选择组成员应为全部节点',
      );
      h.assert(!groupByName(groups, '自动选择'), '不应生成自动选择组');
      h.assertEqual(names.indexOf('智能选择'), names.indexOf('手动选择') + 1, '智能选择组应紧跟在手动选择组之后');

      const defaultProxies = groupByName(groups, '默认代理').proxies;
      h.assert(defaultProxies.includes('智能选择'), '默认代理应包含智能选择组');
      h.assertEqual(
        defaultProxies.indexOf('智能选择'),
        defaultProxies.indexOf('手动选择') + 1,
        '默认代理中智能选择组应紧跟在手动选择组之后',
      );
      h.assert(groupByName(groups, 'GLOBAL').proxies.includes('智能选择'), 'GLOBAL 应包含智能选择组');
      h.assert(groupByName(groups, 'AI').proxies.includes('智能选择'), '分流组应包含智能选择组');
    });
    h.test('关闭智能选择基础组 → 移除智能选择组及其引用', () =>
      withOptions(api, { 智能选择: false }, () => {
        const out = api.main(fx.minimalSubscription());
        const groups = out['proxy-groups'];
        h.assert(!groupByName(groups, '智能选择'), '智能选择组应被移除');
        h.assert(!groupByName(groups, '默认代理').proxies.includes('智能选择'), '默认代理不应含智能选择');
        h.assert(!groupByName(groups, 'GLOBAL').proxies.includes('智能选择'), 'GLOBAL 不应含智能选择');
        h.assert(!groupByName(groups, 'AI').proxies.includes('智能选择'), '分流组不应含智能选择');
        h.assert(groupByName(groups, '手动选择'), '手动选择组仍应存在');
        h.assert(!groupByName(groups, '自动选择'), '不应生成自动选择组');
      }),
    );
  }
  h.test('过滤非地区节点=false → 保留信息节点', () =>
    withOptions(api, { 过滤非地区节点: false }, () => {
      const out = api.main(fx.minimalSubscription());
      h.assert(proxyNames(out.proxies).includes('官网公告'), '信息节点应被保留');
    }),
  );

  // ---------------- 家宽节点 ----------------
  h.section('集成测试 · 家宽节点');
  h.test('节点策略组开关顺序：地区开关之后紧跟倍率与家宽节点开关', () => {
    const keys = Object.keys(api.ruleOptionsEnable);
    const idx = (name) => keys.indexOf(name);
    h.assert(idx('香港') > idx('AdBlock'), '地区开关应排在分流开关之后');
    const strategyGroupKeys = [...script.meta.regions, '低倍率节点', '高倍率节点', '家宽节点'];
    for (const name of strategyGroupKeys) {
      h.assert(idx(name) >= 0, `${name} 开关应存在`);
      h.assert(idx(name) < idx('极简国内外分流模式'), `${name} 应排在非分流开关之前`);
    }
    h.assert(idx('低倍率节点') > idx(script.meta.regions.at(-1)), '低倍率节点开关应排在地区开关之后');
    h.assert(idx('高倍率节点') > idx('低倍率节点'), '高倍率节点开关应排在低倍率节点之后');
    h.assert(idx('家宽节点') > idx('高倍率节点'), '家宽节点开关应排在高倍率节点之后');
    h.assert(!keys.includes('生成高低倍率组'), '旧的高低倍率合并开关应已移除');
  });
  // Bettbox 图形化界面的注册顺序：仅仍声明 Compatible_With_Bettbox 的脚本（mihomo 版）适用
  if (api.Compatible_With_Bettbox) {
    h.test('Bettbox 第一页注册：节点策略组开关排在分流组之后', () => {
      const opts = api.Compatible_With_Bettbox.policyGroupOptions;
      const regions = script.meta.regions;
      for (const region of regions) {
        h.assert(opts.includes(region), `${region} 应注册到 Bettbox 第一页`);
      }
      h.assert(!opts.includes('其他节点'), '其他节点不应注册开关');
      const firstRegion = Math.min(...regions.map((name) => opts.indexOf(name)));
      h.assert(firstRegion > opts.indexOf('AdBlock'), '地区组应排在分流组之后');
      const groupSwitches = ['低倍率节点', '高倍率节点', '家宽节点'];
      const lastRegion = Math.max(...regions.map((name) => opts.indexOf(name)));
      for (const name of groupSwitches) {
        h.assert(opts.includes(name), `${name} 应注册到 Bettbox 第一页`);
        h.assert(opts.indexOf(name) > lastRegion, `${name} 应排在地区开关之后`);
      }
    });
  }
  h.test('家宽节点归类：生成家宽节点组，地区家宽节点仍归地区组', () => {
    const out = api.main(fx.homeBroadbandSubscription());
    const g = groupByName(out['proxy-groups'], '家宽节点');
    h.assert(g, '应生成家宽节点组');
    h.assertEqual(g.type, 'select', '家宽节点组应为 select 类型');
    h.assert(g.proxies.includes('🇭🇰 香港 家宽 01'), '地区家宽节点应入家宽组');
    h.assert(g.proxies.includes('家宽专线 03'), '无地区关键词的家宽节点应入家宽组');
    h.assert(groupByName(out['proxy-groups'], '香港').proxies.includes('🇭🇰 香港 家宽 01'), '地区家宽节点仍归地区组');
    h.assert(groupByName(out['proxy-groups'], '新加坡').proxies.includes('🇸🇬 新加坡 06'), '非家宽节点正常归地区组');
    h.assert(
      groupByName(out['proxy-groups'], '其他节点').proxies.includes('家宽专线 03'),
      '无地区关键词的家宽节点仍入其他节点组（与倍率组行为一致）',
    );
    h.assert(groupByName(out['proxy-groups'], '默认代理').proxies.includes('家宽节点'), '默认代理应含家宽节点组');
  });
  h.test('家宽节点=false → 不生成家宽节点组，节点仍按地区/其他归类', () =>
    withOptions(api, { 家宽节点: false }, () => {
      const out = api.main(fx.homeBroadbandSubscription());
      h.assert(!groupByName(out['proxy-groups'], '家宽节点'), '不应生成家宽节点组');
      h.assert(!groupByName(out['proxy-groups'], '家宽节点-自动选择'), '不应生成家宽自动选择组');
      h.assert(groupByName(out['proxy-groups'], '香港').proxies.includes('🇭🇰 香港 家宽 01'), '地区家宽节点仍归地区组');
      h.assert(
        groupByName(out['proxy-groups'], '其他节点').proxies.includes('家宽专线 03'),
        '无地区关键词的家宽节点仍入其他节点组',
      );
      h.assert(!groupByName(out['proxy-groups'], '默认代理').proxies.includes('家宽节点'), '默认代理不应含家宽节点组');
      h.assert(proxyNames(out.proxies).includes('🇭🇰 香港 家宽 01'), '家宽节点本身仍应保留');
    }),
  );

  // ---------------- 代理 IP 版本优先 ----------------
  h.section('集成测试 · 代理IP版本优先');
  const nonDirectProxies = (out) => out.proxies.filter((p) => p.type !== 'direct');
  h.test('代理IPV4优先=true → 订阅节点统一为 ipv4-prefer，自定义/直连节点不受影响', () => {
    // 注入带 ip-version 的自定义节点，验证其不参与改写
    const customApi = loadScript(scriptFile, (code) =>
      code.replace(
        /const (customizeProxies|customProxyConfigs) = \[\];/,
        `const $1 = [{
          name: '自建独享', type: 'ss', server: 'custom2.example.com', port: 443,
          cipher: 'aes-256-gcm', password: 'x', 'ip-version': 'ipv6-prefer',
        }];`,
      ),
    );
    withOptions(customApi, { 代理IPV4优先: true, 代理IPV6优先: false }, () => {
      const out = customApi.main(fx.typicalSubscription());
      const subs = nonDirectProxies(out);
      h.assert(subs.length > 1, '前置：应存在订阅节点');
      for (const p of subs) {
        if (p.name === '自建独享') {
          h.assertEqual(p['ip-version'], 'ipv6-prefer', '自定义节点不应被改写');
        } else {
          h.assertEqual(p['ip-version'], 'ipv4-prefer', `订阅节点 ${p.name} 应为 ipv4-prefer`);
        }
      }
      h.assertEqual(
        out.proxies.find((p) => p.name === '🇨🇳 直连 | IPv6优先')['ip-version'],
        'ipv6-prefer',
        '直连节点不应被改写',
      );
    });
  });
  h.test('代理IPV6优先=true → 订阅节点统一为 ipv6-prefer', () =>
    withOptions(api, { 代理IPV4优先: false, 代理IPV6优先: true }, () => {
      const out = api.main(fx.typicalSubscription());
      for (const p of nonDirectProxies(out)) {
        h.assertEqual(p['ip-version'], 'ipv6-prefer', `订阅节点 ${p.name} 应为 ipv6-prefer`);
      }
    }),
  );
  h.test('两开关默认(false) → 订阅节点 ip-version 保持原样（不新增、不覆盖）', () => {
    const cfg = fx.minimalSubscription();
    cfg.proxies[1]['ip-version'] = 'ipv6-prefer'; // 日本 B 自带 ip-version
    const out = api.main(cfg);
    for (const p of nonDirectProxies(out)) {
      if (p.name === '🇯🇵 日本 B') {
        h.assertEqual(p['ip-version'], 'ipv6-prefer', '已有 ip-version 应保持原样');
      } else {
        h.assert(!('ip-version' in p), `订阅节点 ${p.name} 不应被新增 ip-version`);
      }
    }
  });
  h.test('两开关同时开启 → 保持不变：开关保持开启、不应用任何偏好', () =>
    withOptions(api, { 代理IPV4优先: true, 代理IPV6优先: true }, () => {
      const out = api.main(fx.typicalSubscription());
      // 同时开启时开关保持不变（不被自动关闭）
      h.assertEqual(api.ruleOptionsEnable.代理IPV4优先, true, 'IPv4 应保持不变');
      h.assertEqual(api.ruleOptionsEnable.代理IPV6优先, true, 'IPv6 应保持不变');
      // 不应用任何 IP 版本偏好：订阅节点保持原样（不新增 ip-version）
      for (const p of nonDirectProxies(out)) {
        h.assert(!('ip-version' in p), `订阅节点 ${p.name} 不应被新增 ip-version`);
      }
    }),
  );

  // ---------------- 自定义节点 ----------------
  h.section('集成测试 · 自定义节点');
  h.test('配置自定义节点 → 自建节点组/重名前缀/不参与 hosts 改写', () => {
    // 重新加载脚本并注入自定义节点（与订阅节点“香港 01 | 中转”标准化后重名）
    const customApi = loadScript(scriptFile, (code) =>
      code.replace(
        /const (customizeProxies|customProxyConfigs) = \[\];/,
        `const $1 = [
          { name: '香港 01 | 中转', type: 'ss', server: 'custom1.example.com', port: 443, cipher: 'aes-256-gcm', password: 'x' },
          { name: '自建独享', type: 'vmess', server: 'custom2.example.com', port: 443, uuid: 'x', alterId: 0 },
        ];`,
      ),
    );
    const cfg = fx.typicalSubscription();
    // 为自定义节点域名添加 hosts 映射，验证自定义节点不参与 hosts 改写
    cfg.hosts['custom1.example.com'] = '9.9.9.9';
    const out = customApi.main(cfg);
    const n = proxyNames(out.proxies);

    // 标准化后与订阅节点重名 → 添加“自建-”前缀（国旗在前且无多余空格）；未重名 → 保持原名
    h.assert(n.includes('🇭🇰 自建-香港 01 | 中转'), '与订阅节点重名的自定义节点应加自建- 前缀');
    h.assert(n.includes('自建独享'), '未重名的自定义节点保持原名');
    h.assertEqual(n.filter((x) => x === '🇭🇰 香港 01 | 中转').length, 1, '订阅节点仍应唯一保留');

    // 自定义节点不参与 hosts 改写（server 保持原域名）
    const cp = out.proxies.find((x) => x.name === '🇭🇰 自建-香港 01 | 中转');
    h.assertEqual(cp.server, 'custom1.example.com', '自定义节点不应被 hosts 改写');

    // 自建节点策略组
    const g = groupByName(out['proxy-groups'], '自建节点');
    h.assert(g, '应生成自建节点组');
    h.assertEqual(g.type, 'select');
    h.assert(g.proxies.includes('🇭🇰 自建-香港 01 | 中转'), '自建节点组应含重名自定义节点');
    h.assert(g.proxies.includes('自建独享'), '自建节点组应含未重名自定义节点');

    // 默认代理 / GLOBAL 应含自建节点组
    h.assert(groupByName(out['proxy-groups'], '默认代理').proxies.includes('自建节点'), '默认代理应含自建节点组');
    h.assert(groupByName(out['proxy-groups'], 'GLOBAL').proxies.includes('自建节点'), 'GLOBAL 应含自建节点组');

    // 手动选择（includeAll 基础组）应含自定义节点
    h.assert(
      groupByName(out['proxy-groups'], '手动选择').proxies.includes('🇭🇰 自建-香港 01 | 中转'),
      '手动选择应含自定义节点',
    );

    // 自定义节点域名不应进入 fake-ip-filter（不参与 DNS 域名处理）
    h.assert(!out.dns['fake-ip-filter'].includes('custom1.example.com'), '自定义节点域名不应进入 fake-ip-filter');
  });

  if (script.meta.smart) {
    h.test('智能选择基础组与自定义节点重名时保留节点且同步成员/引用', () => {
      const customApi = loadScript(scriptFile, (code) =>
        code.replace(
          'const customProxyConfigs = [];',
          `const customProxyConfigs = [
            { name: '智能选择', type: 'socks5', server: 'custom-smart.example.com', port: 1080 },
            { name: '引用节点', type: 'socks5', server: 'relay-smart.example.com', port: 1080, 'dialer-proxy': '智能选择' },
          ];`,
        ),
      );
      for (const minimal of [false, true]) {
        withOptions(customApi, { 极简国内外分流模式: minimal, 智能选择: true }, () => {
          const out = customApi.main(fx.minimalSubscription());
          const smart = groupByName(out['proxy-groups'], '智能选择');
          const proxy = out.proxies.find((p) => p.server === 'custom-smart.example.com');
          h.assertEqual(proxy.name, '节点-智能选择');
          h.assertEqual(out.proxies.find((p) => p.server === 'relay-smart.example.com')['dialer-proxy'], proxy.name);
          h.assert(smart.proxies.includes(proxy.name));
          h.assert(!smart.proxies.includes(smart.name));
          h.assert(groupByName(out['proxy-groups'], '自建节点').proxies.includes(proxy.name));
          h.assert(!out.proxies.some((p) => p.name === smart.name));
        });
      }
      withOptions(customApi, { 智能选择: false }, () => {
        const out = customApi.main(fx.minimalSubscription());
        h.assert(!groupByName(out['proxy-groups'], '智能选择'));
        h.assertEqual(out.proxies.find((p) => p.server === 'custom-smart.example.com').name, '智能选择');
      });
    });
    h.test('智能选择基础组与订阅节点重名时避开已占用的改名并修复 dialer-proxy', () => {
      for (const minimal of [false, true]) {
        withOptions(api, { 极简国内外分流模式: minimal, 智能选择: true, 过滤非地区节点: false }, () => {
          const cfg = fx.minimalSubscription();
          const original = cfg.proxies[0];
          cfg.proxies.push(
            { ...original, name: '智能选择', server: 'subscription-smart.example.com' },
            { ...original, name: '节点-智能选择', server: 'existing-smart.example.com' },
            { ...original, name: '引用节点', server: 'reference-smart.example.com', 'dialer-proxy': '智能选择' },
          );
          const out = api.main(cfg);
          const smart = groupByName(out['proxy-groups'], '智能选择');
          const proxy = out.proxies.find((p) => p.server === 'subscription-smart.example.com');
          h.assertEqual(proxy.name, '节点-节点-智能选择');
          h.assertEqual(out.proxies.find((p) => p.server === 'existing-smart.example.com').name, '节点-智能选择');
          h.assertEqual(
            out.proxies.find((p) => p.server === 'reference-smart.example.com')['dialer-proxy'],
            proxy.name,
          );
          h.assert(smart.proxies.includes(proxy.name));
          h.assert(!smart.proxies.includes(smart.name));
          h.assert(!out.proxies.some((p) => p.name === smart.name));
        });
      }
    });
  }

  // ---------------- 异常场景 ----------------
  h.section('集成测试 · 异常场景');
  h.test('无有效节点（空列表 / 全部可过滤）→ 抛错', () => {
    h.assertThrows(() => api.main(fx.emptySubscription()), /未找到任何代理节点/);
    h.assertThrows(() => api.main(fx.allFilteredSubscription()), /未找到任何代理节点/);
  });
  const chainCustomInjection = `const customProxyConfigs = [
    { name: '香港 01 | 中转', type: 'ss', server: 'custom1.example.com', port: 443, cipher: 'aes-256-gcm', password: 'x', 'dialer-proxy': '旧中转' },
    { name: '自建独享', type: 'vmess', server: 'custom2.example.com', port: 443, uuid: 'x', alterId: 0 },
    { name: '自建-日本-01', type: 'trojan', server: 'custom3.example.com', port: 443, password: 'x' },
  ];`;

  // ---------------- 输出结构不变量 ----------------
  h.section('集成测试 · 输出结构不变量');

  h.test('非数组 proxies 与空订阅行为一致', () => {
    for (const proxies of [[], undefined, null, {}, 'invalid', 42]) {
      h.assertThrows(() => api.main({ proxies }), /未找到任何代理节点/);
    }
  });

  h.test('局域网默认关闭，名称冲突仍安全分配，空名称节点过滤', () => {
    const cfg = fx.typicalSubscription();
    const raw = cfg.proxies[0];
    cfg.proxies.push({ ...raw, name: 'GLOBAL', server: 'global-conflict.example.com' });
    cfg.proxies.push({ ...raw, name: 'DIRECT', server: 'direct-conflict.example.com' });
    cfg.proxies.push({ ...raw, name: '   ', server: 'invalid.example.com' });
    cfg.proxies.push({ ...raw, name: null, server: 'invalid-null.example.com' });
    const out = api.main(cfg);
    h.assertEqual(out['allow-lan'], false);
    h.assert(out.proxies.find((p) => p.server === 'global-conflict.example.com').name !== 'GLOBAL');
    h.assert(out.proxies.find((p) => p.server === 'direct-conflict.example.com').name !== 'DIRECT');
    h.assert(!out.proxies.some((p) => p.server?.startsWith('invalid')));
    verifyOutputInvariants(h, api, out, '名称保护');
    h.assertThrows(() => api.main({ proxies: [{ ...raw, name: null }] }), /未找到任何代理节点/);
  });

  h.test('静态配置契约：名称唯一、布尔开关齐全且符合 Bettbox 契约', () => {
    for (const [name, value] of Object.entries(api.ruleOptionsEnable)) {
      h.assertEqual(typeof value, 'boolean', `ruleOptionsEnable.${name} 应为布尔值`);
    }

    const serviceConfigs = [...api.baseGroupConfigs, ...api.functionalGroupConfigs, ...api.nodeGroupConfigs];
    const serviceNames = serviceConfigs.map((svc) => svc.name);
    for (const svc of serviceConfigs) verifyGroupIcon(h, svc, '静态组定义');
    h.assertEqual(new Set(serviceNames).size, serviceNames.length, 'serviceConfigs 名称不应重复');
    for (const svc of serviceConfigs) {
      h.assertEqual(typeof api.ruleOptionsEnable[svc.name], 'boolean', `serviceConfigs「${svc.name}」缺少布尔开关`);
    }
    for (const nodeGroupDef of api.nodeGroupConfigs) {
      h.assertEqual(
        typeof api.ruleOptionsEnable[nodeGroupDef.name],
        'boolean',
        `nodeGroupDefinitions「${nodeGroupDef.name}」缺少布尔开关`,
      );
    }
    for (const baseGroup of api.baseGroupConfigs) {
      h.assert(serviceNames.includes(baseGroup.name), `基础策略组「${baseGroup.name}」应包含在 serviceConfigs 中`);
    }

    if (!api.Compatible_With_Bettbox) h.assertEqual(api.serviceConfigs, null);
    if (api.Compatible_With_Bettbox) {
      h.assertDeep(
        api.serviceConfigs.map((svc) => svc.name),
        serviceNames,
      );
      h.assertEqual(api.Compatible_With_Bettbox.ruleOptionsEnable, true, 'Bettbox 契约应声明 ruleOptionsEnable');
      h.assertDeep(
        api.Compatible_With_Bettbox.policyGroupOptions,
        serviceNames,
        'policyGroupOptions 应与 serviceConfigs 名称及顺序一致',
      );
    }
  });

  h.test('输出引用完整性：策略组成员、default-selected、规则与 DNS 引用均可解析', () => {
    const outputs = [['默认配置', api.main(fx.typicalSubscription())]];
    outputs.push([
      '极简国内外分流模式',
      withOptions(api, { 极简国内外分流模式: true }, () => api.main(fx.typicalSubscription())),
    ]);
    outputs.push([
      '分流组添加所有节点 + 隐藏手动选择组',
      withOptions(api, { 分流组添加所有节点: true, 隐藏节点手动选择组: true }, () =>
        api.main(fx.typicalSubscription()),
      ),
    ]);

    const chainApi = loadScript(scriptFile, (code) =>
      code.replace('const customProxyConfigs = [];', chainCustomInjection),
    );
    outputs.push([
      '链式代理',
      withOptions(chainApi, { 链式代理: true }, () => chainApi.main(fx.typicalSubscription())),
    ]);

    outputs.push([
      '所有可选分流和地区组',
      withOptions(
        api,
        Object.fromEntries(
          [...api.baseGroupConfigs, ...api.functionalGroupConfigs, ...api.nodeGroupConfigs].map((g) => [g.name, true]),
        ),
        () => {
          const cfg = fx.typicalSubscription();
          for (const [index, name] of [
            '🇰🇷 韩国',
            '🇬🇧 英国',
            '🇫🇷 法国',
            '🇨🇦 加拿大',
            '🇦🇺 澳大利亚',
            '🇷🇺 俄罗斯',
            '🇮🇳 印度',
            '🇲🇾 马来西亚',
          ].entries()) {
            cfg.proxies.push({
              name: name + ' icon test',
              type: 'ss',
              server: `icon-${index}.example.com`,
              port: 443,
              cipher: 'aes-256-gcm',
              password: 'x',
            });
          }
          const out = api.main(cfg);
          for (const g of [...api.baseGroupConfigs, ...api.functionalGroupConfigs]) {
            h.assert(groupByName(out['proxy-groups'], g.name), `启用后缺少分组 ${g.name}`);
          }
          return out;
        },
      ),
    ]);

    for (const [label, out] of outputs) verifyOutputInvariants(h, api, out, label);
  });
}

module.exports = { runIntegrationTests };
