"""Use one complete, repository-owned SVG catalogue for every proxy group.

This runs after semantic downstream patches, on both passes of upstream sync.
Unknown new groups may keep an existing local SVG, but broken/missing icons
fail closed so a future sync cannot silently ship broken references.
"""
from pathlib import Path
import re
from xml.etree import ElementTree

ICON_BASE = 'https://fastly.jsdelivr.net/gh/anamaxlec/NetWeave@main/Icons/svg/'
UPSTREAM_ICON_BASE = 'https://fastly.jsdelivr.net/gh/AIsouler/MyClash@main/Icons/svg/'
JS_PATHS = tuple(Path('Script') / name for name in (
    'Script.js', 'mihomoScript.js', 'mihomoScriptLite.js', 'concordScript.js', 'concordScriptLite.js',
))
STATIC_PATHS = tuple(Path('Config') / name for name in (
    'mihomoConfig.yaml', 'mihomoConfigLite.yaml', 'concordConfig.yaml', 'concordConfigLite.yaml',
))
GROUP_ICONS = {
    '默认代理': 'Proxy', '手动选择': 'Static', '自动选择': 'Auto', '智能选择': 'Smart',
    '直连': 'China', '漏网之鱼': 'Stack', 'GLOBAL': 'Global',
    'FCM': 'Fcm', 'AI': 'AI', 'OpenAI': 'OpenAI', 'Gemini': 'Gemini', 'Anthropic': 'Anthropic',
    'BT': 'BT', 'Nintendo': 'Nintendo', 'SofaScore': 'SofaScore', 'Twitter': 'X',
    'Crypto': 'Bitcoin', '香港': 'HongKong', '日本': 'Japan', '美国': 'America',
    '新加坡': 'Singapore', '台湾': 'Taiwan', '韩国': 'Korea', '英国': 'UnitedKingdom',
    '法国': 'France', '德国': 'Germany', '加拿大': 'Canada', '澳大利亚': 'Australia', '俄罗斯': 'Russia',
    '印度': 'India', '马来西亚': 'Malaysia', '低倍率节点': 'RateLow', '高倍率节点': 'RateHigh',
    '家宽节点': 'Home', '其他节点': 'WorldMap', '自建节点': 'Server',
    '链式落地': 'Server', '链式中转': 'Bypass', '负载均衡': 'RoundRobin',
}
GROUP_ICONS.update({name: name for name in (
    'YouTube', 'Google', 'GitHub', 'Microsoft', 'Apple', 'Telegram', 'Steam',
    'TikTok', 'Meta', 'Netflix', 'Emby', 'Spotify', 'Cloudflare', 'Reddit',
    'Line', 'PikPak', 'PayPal', 'EHentai', 'Patreon', 'AdBlock',
)})
VARIABLE_GROUPS = {
    'lowRateGroupName': '低倍率节点', 'highRateGroupName': '高倍率节点',
    'homeGroupName': '家宽节点',
}

def expected_icon(name):
    if name.endswith('-自动选择'):
        return 'Auto.svg'
    if name.endswith('-智能选择'):
        return 'Smart.svg'
    if name.endswith('-负载均衡'):
        return 'RoundRobin.svg'
    return f'{GROUP_ICONS[name]}.svg' if name in GROUP_ICONS else None

def validate_asset(filename):
    if not re.fullmatch(r'[A-Za-z0-9_-]+\.svg', filename):
        raise RuntimeError(f'invalid icon filename: {filename}')
    path = Path('Icons/svg') / filename
    if not path.is_file():
        raise RuntimeError(f'missing icon asset: {path}')
    root = ElementTree.parse(path).getroot()
    if root.tag != '{http://www.w3.org/2000/svg}svg':
        raise RuntimeError(f'invalid SVG root: {path}')

def resolve_icon(name, block, path):
    filename = expected_icon(name)
    if filename is None:
        m = re.search(r"(?:\$\{iconBaseUrl\}|"+re.escape(ICON_BASE)+r")([A-Za-z0-9_-]+\.svg)", block)
        if m is None:
            raise RuntimeError(f'{path}: no local SVG for new group {name!r}')
        filename = m.group(1)
    validate_asset(filename)
    return filename

def patch_js(text, path):
    text = text.replace(UPSTREAM_ICON_BASE, ICON_BASE)
    if text.count(f"const iconBaseUrl = '{ICON_BASE}';") != 1:
        raise RuntimeError(f'{path}: unknown iconBaseUrl declaration')
    # Only static group definitions. Dynamic group objects already use
    # iconBaseUrl and the shared auto/smart base configuration.
    for section in ('baseGroupConfigs', 'functionalGroupConfigs', 'nodeGroupConfigs'):
        start = text.find(f'const {section} = [')
        end = text.find('\n];', start)
        if start < 0 or end < 0:
            raise RuntimeError(f'{path}: group catalogue {section} missing')
        body = text[start:end]
        pattern = re.compile(r"(?ms)^  \{\n    name: (?:'([^']+)'|(\w+)),\n.*?^  \},")
        def fix(m):
            name = m.group(1) or VARIABLE_GROUPS.get(m.group(2), m.group(2))
            block = m.group(0)
            filename = resolve_icon(name, block, path)
            line = f'    icon: `${{iconBaseUrl}}{filename}`,'
            icon_line = r'(?m)^    icon: [^\n]+,\s*$'
            found = list(re.finditer(icon_line, block))
            if len(found) > 1:
                raise RuntimeError(f'{path}: duplicate icon for {name}')
            if found:
                return re.sub(icon_line, lambda _: line, block, count=1)
            insert = block.index('\n', block.index('\n')+1)+1
            return block[:insert] + line + '\n' + block[insert:]
        body, num = pattern.subn(fix, body)
        if num == 0:
            raise RuntimeError(f'{path}: no groups found in {section}')
        text = text[:start] + body + text[end:]
    # Validate every template-based reference, including generated groups.
    for filename in re.findall(r'\$\{iconBaseUrl\}([^\x60]+)', text):
        if filename == '${icon}.svg' and 'function createFunctionalGroupConfig(name, options)' in text:
            # The retained upstream factory has no runtime call sites after
            # layout normalization. Every materialized group is checked above.
            if text.count('createFunctionalGroupConfig(') != 1:
                raise RuntimeError(f'{path}: unvalidated dynamic icon factory call')
            continue
        validate_asset(filename)
    if re.search(r"(?m)^\s*icon: ['\x60]https?://(?!"+re.escape(ICON_BASE)+r")", text):
        raise RuntimeError(f'{path}: external/legacy icon remains')
    return text

def patch_static(text, path):
    text = text.replace(UPSTREAM_ICON_BASE, ICON_BASE)
    start = text.find('proxy-groups:\n')
    end = text.find('\nrules:\n', start)
    if start < 0 or end < 0:
        raise RuntimeError(f'{path}: group/rule boundaries missing')
    body = text[start:end]
    pattern = re.compile(r"(?ms)^  - name: '([^']+)'\n.*?(?=^  - name: '|\Z)")
    def fix(m):
        name = m.group(1)
        block = m.group(0)
        filename = resolve_icon(name, block, path)
        line = f"    icon: '{ICON_BASE}{filename}'\n"
        icon_line = r"(?m)^    icon: [^\n]+\n?"
        found = list(re.finditer(icon_line, block))
        if len(found) > 1:
            raise RuntimeError(f'{path}: duplicate icon for {name}')
        if found:
            return re.sub(icon_line, lambda _: line, block, count=1)
        # Explicit per-group icon for auto/smart groups too, so an upstream
        # shared YAML anchor cannot override or omit their correct image.
        ending = block[len(block.rstrip('\n')):]
        return block.rstrip('\n') + '\n' + line + ending[1:]
    body, num = pattern.subn(fix, body)
    if num == 0:
        raise RuntimeError(f'{path}: no groups found')
    text = text[:start] + body + text[end:]
    refs = re.findall(r"(?m)^\s+icon: '([^']+)'", text)
    for url in refs:
        if not url.startswith(ICON_BASE):
            raise RuntimeError(f'{path}: external/legacy icon {url}')
        validate_asset(url.removeprefix(ICON_BASE))
    return text

def main():
    for path in JS_PATHS:
        source = path.read_text(encoding='utf-8')
        path.write_text(patch_js(source, path), encoding='utf-8')
    for path in STATIC_PATHS:
        source = path.read_text(encoding='utf-8')
        path.write_text(patch_static(source, path), encoding='utf-8')
    print('All proxy group icons resolve to the NetWeave SVG catalogue')

if __name__ == '__main__':
    main()
