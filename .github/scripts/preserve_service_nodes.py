"""Preserve per-service node expansion options across upstream syncs."""
from pathlib import Path

JS_FILES = (Path('Script/mihomoScript.js'), Path('Script/Script.js'))
ANCHOR = "Compatible_With_Bettbox.policyGroupOptions = serviceConfigs.map((svc) => svc.name);"
REGISTER = "// NetWeave：按分流组独立展开节点；Bettbox 在执行脚本后读取这些布尔开关。\nconst serviceNodeOptionName = (name) => `${name}添加所有节点`;\nfor (const svc of serviceConfigs) {\n  if (!svc.includeAll && !svc.reject) {\n    ruleOptionsEnable[serviceNodeOptionName(svc.name)] = false;\n  }\n}"
OLD_LINE = "    const groupProxies = svc.includeAll"
NEW_LINE = "    const addAllNodes = addAllNodesToServiceGroupsEnabled || ruleOptionsEnable[serviceNodeOptionName(svc.name)];\n    const groupProxies = svc.includeAll"
OLD_MEMBER = "...(addAllNodesToServiceGroupsEnabled ? allProxiesNames : []),"
NEW_MEMBER = "...(addAllNodes ? allProxiesNames : []),"


def once(text, before, after, path):
    if text.count(before) != 1:
        raise RuntimeError(f'{path}: expected one node expansion anchor: {before!r}')
    return text.replace(before, after, 1)


def patch_js(text, path):
    if REGISTER not in text:
        text = once(text, ANCHOR, ANCHOR + '\n\n' + REGISTER, path)
    if NEW_LINE not in text:
        text = once(text, OLD_LINE, NEW_LINE, path)
    if NEW_MEMBER not in text:
        text = once(text, OLD_MEMBER, NEW_MEMBER, path)
    if any(text.count(part) != 1 for part in (REGISTER, NEW_LINE, NEW_MEMBER)):
        raise RuntimeError(f'{path}: missing or duplicate per-service expansion patch')
    if OLD_MEMBER in text:
        raise RuntimeError(f'{path}: stale global-only node expansion')
    return text


def main():
    for path in JS_FILES:
        source = path.read_text(encoding='utf-8')
        path.write_text(patch_js(source, path), encoding='utf-8')
    print('Per-service node expansion protection applied to both scripts')


if __name__ == '__main__':
    main()
