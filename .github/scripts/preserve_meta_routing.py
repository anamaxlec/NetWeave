"""Keep full-profile Meta rules ahead of generic AI after upstream sync."""
from pathlib import Path
import re

# The Meta provider follows the upstream service inventory. Keep AI roots
# explicit so bundled/provider snapshots without the newest domains still work.
# ai.meta.com and api.meta.ai are covered by meta.com and meta.ai respectively.
META_AI_DOMAINS = (
    'meta.ai',
    'meta.com',
    'metaaiusercontent.com',
    'metaaivm.com',
    'llama.com',
    'muse.ai',
    'vibes.ai',
)
META_RULE = 'RULE-SET,meta,Meta'
META_ROUTES = tuple(f'DOMAIN-SUFFIX,{host},Meta' for host in META_AI_DOMAINS) + (META_RULE,)


def patch_script(text):
    blocks = re.compile(r"(?ms)^  \{\n    name: '(?P<name>Meta|AI)',\n.*?^  \},\n")
    matches = list(blocks.finditer(text))
    if len(matches) != 2 or {m['name'] for m in matches} != {'AI', 'Meta'}:
        raise ValueError('expected exactly one Meta and one AI service block')
    meta = next(m for m in matches if m['name'] == 'Meta')
    block = meta[0]
    rules = re.compile(r"(?ms)^    rules: \[(?P<body>.*?)\],\n")
    found = rules.search(block)
    if not found or f"'{META_RULE}'" not in found['body']:
        raise ValueError('Meta domain rule missing')
    body = found['body']
    # Retain any other upstream Meta-specific rules in their original order.
    for route in META_ROUTES:
        body = re.sub(rf"'{re.escape(route)}'\s*,?\s*", '', body)
    remaining = body.strip()
    entries = ''.join(f"      '{route}',\n" for route in META_ROUTES)
    if remaining:
        entries += '      ' + remaining + '\n'
    block = block[:found.start()] + f'    rules: [\n{entries}    ],\n' + block[found.end():]
    text = text[:meta.start()] + text[meta.end():]
    anchor = "  {\n    name: 'Google',\n"
    if anchor not in text:
        anchor = "  {\n    name: 'AI',\n"
    return text.replace(anchor, block + anchor, 1)


def patch_static(text):
    start = text.index('\nrules:\n')
    header, section = text[:start], text[start:]
    marker = '  - RULE-SET,ai,AI\n'
    if section.count(marker) != 1 or section.count(f'  - {META_RULE}\n') != 1:
        raise ValueError('expected exactly one Meta and one AI domain rule')
    for route in META_ROUTES:
        section = section.replace(f'  - {route}\n', '')
    anchor = '  - RULE-SET,google,Google\n'
    if anchor not in section:
        anchor = marker
    return header + section.replace(anchor, ''.join(f'  - {route}\n' for route in META_ROUTES) + anchor, 1)


# Use the same providers as the mihomo full profile. Explicit rules cover
# primary endpoints even when a client's bundled rule sets are older.
DEDICATED_AI = (
    (
        'Gemini', 'google_gemini', 'google-gemini', 'Gemini.svg',
        (
            ('DOMAIN-SUFFIX', 'gemini.google.com'),
            ('DOMAIN-SUFFIX', 'gemini.google'),
            ('DOMAIN-SUFFIX', 'aistudio.google.com'),
            ('DOMAIN-SUFFIX', 'ai.studio'),
            ('DOMAIN-SUFFIX', 'ai.google.dev'),
            ('DOMAIN-SUFFIX', 'generativelanguage.googleapis.com'),
            ('DOMAIN-SUFFIX', 'notebooklm.google'),
            ('DOMAIN-SUFFIX', 'notebooklm.google.com'),
            ('DOMAIN', 'geminiweb-pa.clients.google.com'),
            ('DOMAIN', 'geminiweb-pa.clients6.google.com'),
            ('DOMAIN', 'alkalimakersuite-pa.clients.google.com'),
            ('DOMAIN', 'alkalimakersuite-pa.clients6.google.com'),
        ),
    ),
    (
        'OpenAI', 'openai', 'openai', 'OpenAI.svg',
        tuple(('DOMAIN-SUFFIX', host) for host in (
            'openai.com', 'chatgpt.com', 'chat.com', 'sora.com',
            'oaistatic.com', 'oaiusercontent.com', 'chatgpt.site', 'oaistatsig.com', 'dotmail.com',
        )) + tuple(('DOMAIN', host) for host in (
            'browser-intake-datadoghq.com', 'rum.browser-intake-datadoghq.com',
            'o207216.ingest.sentry.io', 'o207216.ingest.us.sentry.io',
            'o33249.ingest.sentry.io', 'o33249.ingest.us.sentry.io',
            'openai.qualtrics.com',
        )),
    ),
)
SHARED_SUPPORT_RULES = (
    'DOMAIN,cdn.usefathom.com,AI',
    'DOMAIN-SUFFIX,intercom.io,AI',
    'DOMAIN-SUFFIX,intercomcdn.com,AI',
)


def service_routes(service):
    name, key, _, _, endpoints = service
    return tuple(f'{kind},{host},{name}' for kind, host in endpoints) + (f'RULE-SET,{key},{name}',)


def append_script_routes(block, routes):
    rules = re.compile(r"(?ms)^    rules: \[(?P<body>.*?)\],\n")
    found = rules.search(block)
    if not found:
        raise ValueError('missing dedicated service rules')
    body = found['body']
    for route in routes:
        body = re.sub(rf"'{re.escape(route)}'\s*,?\s*", '', body)
    entries = ''.join(f"      '{route}',\n" for route in routes)
    if body.strip():
        entries += '      ' + body.strip() + '\n'
    return block[:found.start()] + f'    rules: [\n{entries}    ],\n' + block[found.end():]


def dedicated_script_block(service):
    name, key, filename, icon, _ = service
    return (
        f"  {{\n    name: '{name}',\n"
        "    baseOption: selectBaseOption,\n"
        "    defaultSelected: '美国',\n"
        "    providers: {\n"
        f"      {key}: {{\n"
        "        ...domainRuleProviderBase,\n"
        "        url: " + chr(96) + "${ruleSetBaseUrl}geosite/" + filename + ".mrs" + chr(96) + ",\n"
        f"        path: './ruleset/{key}.mrs',\n"
        "      },\n"
        "    },\n"
        "    icon: " + chr(96) + "${iconBaseUrl}" + icon + chr(96) + ",\n"
        f"    rules: ['RULE-SET,{key},{name}'],\n"
        "  },\n"
    )


def patch_full_script(text):
    start = text.index('const functionalGroupConfigs = [\n' if 'const functionalGroupConfigs = [' in text else 'const serviceConfigs = [\n')
    end = text.index('\n];', start) + 1
    section = text[start:end]
    google = "  {\n    name: 'Google',\n"
    if section.count(google) != 1:
        raise ValueError('expected exactly one Google service')
    for service in DEDICATED_AI:
        name = service[0]
        pattern = re.compile(rf"(?ms)^  \{{\n    name: '{name}',\n.*?^  \}},\n")
        matches = list(pattern.finditer(section))
        if len(matches) > 1:
            raise ValueError(f'duplicate {name} service')
        if not matches:
            # Concord full originally ships without these standalone groups.
            section = section.replace(google, dedicated_script_block(service) + google, 1)
            text = text[:start].replace('  Google: true,', f'  {name}: true,\n  Google: true,', 1) + text[start:]
            start = text.index('const functionalGroupConfigs = [\n' if 'const functionalGroupConfigs = [' in text else 'const serviceConfigs = [\n')
            end = text.index('\n];', start) + 1
        block = append_script_routes(pattern.search(section)[0], service_routes(service))
        # Existing Concord groups from older NetWeave builds omit the .mrs suffix.
        # Normalize only our exact known provider URLs, not upstream unrelated sources.
        legacy_url = chr(96) + "${ruleSetBaseUrl}geosite/" + service[2] + chr(96)
        current_url = legacy_url[:-1] + ".mrs" + chr(96)
        block = block.replace(legacy_url, current_url)
        if name == 'OpenAI' and '    priority: true,' not in block:
            block = block.replace("    name: 'OpenAI',\n", "    name: 'OpenAI',\n    priority: true,\n", 1)
        section = pattern.sub(lambda _: block, section, count=1)
    ai = re.compile(r"(?ms)^  \{\n    name: 'AI',\n.*?^  \},\n")
    match = ai.search(section)
    if not match:
        raise ValueError('missing fallback AI service')
    fallback = match[0]
    for route in SHARED_SUPPORT_RULES:
        fallback = re.sub(rf"(?m)^      '{re.escape(route)}',\n", '', fallback)
    fallback = fallback.replace("    rules: [\n      'RULE-SET,ai,AI',\n    ],", "    rules: ['RULE-SET,ai,AI'],")
    section = section[:match.start()] + section[match.end():] + fallback
    return patch_script(text[:start] + section + text[end:])


def patch_full_static(text):
    for service in DEDICATED_AI:
        name, key, filename, icon, _ = service
        if f'\n  {key}:\n' not in text:
            match = re.search(r"(?m)^    url: '([^']+/geosite/google\.mrs)'$", text)
            if not match:
                raise ValueError('missing static Google provider URL')
            url = match[1].removesuffix('google.mrs') + filename + '.mrs'
            group_match = re.search(r"(?m)^  - name: 'Google'\n(?P<anchors>    <<:.*\n)", text)
            if not group_match:
                raise ValueError('missing static Google group')
            text = text.replace('\n  google:\n', (
                f"\n  {key}:\n    <<: *rule_providers_domain\n"
                f"    url: '{url}'\n    path: './ruleset/{key}.mrs'\n\n  google:\n"
            ), 1)
            text = text.replace("  - name: 'Google'\n", (
                f"  - name: '{name}'\n"
                "    default-selected: '美国'\n" + group_match['anchors']
                + f"    icon: 'https://fastly.jsdelivr.net/gh/anamaxlec/NetWeave@main/Icons/svg/{icon}'\n\n"
                + "  - name: 'Google'\n"
            ), 1)
        anchor = '  - RULE-SET,google,Google\n'
        provider = f'  - RULE-SET,{key},{name}\n'
        if text.count(anchor) != 1 or text.count(provider) > 1:
            raise ValueError(f'invalid {name}/Google rule order')
        # Add explicit rules at the precise position of the existing provider;
        # only newly created groups need to be inserted before generic Google.
        if provider not in text:
            text = text.replace(anchor, provider + anchor, 1)
        for route in service_routes(service)[:-1]:
            text = text.replace(f'  - {route}\n', '')
        entries = ''.join(f'  - {route}\n' for route in service_routes(service))
        if name == 'OpenAI':
            # 在 B 站直连和广告规则前插入整组，保留原有策略组顺序。
            anchor = '  # 广告拦截\n'
            if text.count(anchor) != 1:
                raise ValueError('missing unique AdBlock section')
            text = text.replace(provider, '', 1).replace(anchor, entries + anchor, 1)
        else:
            text = text.replace(provider, entries, 1)

    text = patch_static(text)
    fallback = '  - RULE-SET,ai,AI\n'
    catchall = '  - RULE-SET,geolocation-!cn,默认代理\n'
    if text.count(fallback) != 1 or text.count(catchall) != 1:
        raise ValueError('invalid static AI fallback structure')
    for route in SHARED_SUPPORT_RULES:
        text = text.replace(f'  - {route}\n', '')
    text = text.replace(fallback, '')
    return text.replace(catchall, fallback + catchall, 1)


if __name__ == '__main__':
    for path in (Path('Script/mihomoScript.js'), Path('Script/concordScript.js')):
        path.write_text(patch_full_script(path.read_text(encoding='utf-8')), encoding='utf-8')
    for path in (Path('Config/mihomoConfig.yaml'), Path('Config/concordConfig.yaml')):
        path.write_text(patch_full_static(path.read_text(encoding='utf-8')), encoding='utf-8')
