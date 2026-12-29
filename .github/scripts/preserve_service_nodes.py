"""Preserve per-service node expansion options across upstream syncs."""
from pathlib import Path

JS_FILES = (Path('Script/mihomoScript.js'), Path('Script/Script.js'))
ANCHOR = "Compatible_With_Bettbox.policyGroupOptions = serviceConfigs.map((svc) => svc.name);"
REGISTER = "// NetWeave：按分流组独立展开节点；Bettbox 在执行脚本后读取这些布尔开关。\nconst serviceNodeOptionName = (name) => `${name}添加所有节点`;\nfor (const svc of serviceConfigs) {\n  if (!svc.includeAll && !svc.reject && !svc.isNodeGroup) {\n    ruleOptionsEnable[serviceNodeOptionName(svc.name)] = false;\n  }\n}"
OLD_LINE = "    const groupProxies = svc.includeAll"
NEW_LINE = "    const addAllNodes = addAllNodesToServiceGroupsEnabled || ruleOptionsEnable[serviceNodeOptionName(svc.name)];\n    const groupProxies = svc.includeAll"
OLD_MEMBER = "...(addAllNodesToServiceGroupsEnabled ? allProxiesNames : []),"
NEW_MEMBER = "...(addAllNodes ? allProxiesNames : []),"


def once(text, before, after, path):
    if text.count(before) != 1:
        raise RuntimeError(f'{path}: expected one node expansion anchor: {before!r}')
    return text.replace(before, after, 1)


def expansion_anchors(text):
    if 'for (const group of functionalGroupConfigs)' in text:
        old = '    const functionalGroupProxyNames = group.reject'
        return old, '    const addAllNodes = addAllNodesToFunctionalGroupsEnabled || ruleOptionsEnable[serviceNodeOptionName(group.name)];\n' + old, '...(addAllNodesToFunctionalGroupsEnabled ? allProxyNames : []),', '...(addAllNodes ? allProxyNames : []),'
    if 'const functionalGroupConfigs = [' in text:
        old = '    const functionalGroupProxies = svc.reject'
        return old, '    const addAllNodes = addAllNodesToServiceGroupsEnabled || ruleOptionsEnable[serviceNodeOptionName(svc.name)];\n' + old, '...(addAllNodesToServiceGroupsEnabled ? allProxyNames : []),', '...(addAllNodes ? allProxyNames : []),'
    old_line, new_line = OLD_LINE, NEW_LINE
    old_member, new_member = OLD_MEMBER, NEW_MEMBER
    if 'const functionalGroupProxies = svc.includeAll' in text:
        old_line = old_line.replace('groupProxies', 'functionalGroupProxies')
        new_line = new_line.replace('groupProxies', 'functionalGroupProxies')
        old_member = old_member.replace('allProxiesNames', 'allProxyNames')
        new_member = new_member.replace('allProxiesNames', 'allProxyNames')
    return old_line, new_line, old_member, new_member


def registration(text):
    return REGISTER.replace('for (const svc of serviceConfigs)', 'for (const svc of functionalGroupConfigs)').replace('!svc.includeAll && !svc.reject && !svc.isNodeGroup', '!svc.reject') if 'const functionalGroupConfigs = [' in text else REGISTER


def patch_js(text, path):
    old_line, new_line, old_member, new_member = expansion_anchors(text)
    register = registration(text)
    old_register = REGISTER.replace(' && !svc.isNodeGroup', '')
    if old_register in text:
        text = once(text, old_register, REGISTER, path)
    if register not in text:
        text = once(text, ANCHOR, ANCHOR + '\n\n' + register, path)
    if new_line not in text:
        text = once(text, old_line, new_line, path)
    if new_member not in text:
        text = once(text, old_member, new_member, path)
    if any(text.count(part) != 1 for part in (register, new_line, new_member)):
        raise RuntimeError(f'{path}: missing or duplicate per-service expansion patch')
    if old_member in text:
        raise RuntimeError(f'{path}: stale global-only node expansion')
    return text


def main():
    for path in JS_FILES:
        source = path.read_text(encoding='utf-8')
        path.write_text(patch_js(source, path), encoding='utf-8')
    print('Per-service node expansion protection applied to both scripts')


if __name__ == '__main__':
    main()
