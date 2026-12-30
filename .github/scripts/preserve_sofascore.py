"""Keep the optional SofaScore service in each script on upstream sync."""
from pathlib import Path

JS_FILES = (
    Path('Script/Script.js'),
    Path('Script/mihomoScript.js'),
    Path('Script/concordScript.js'),
    Path('Script/concordScriptLite.js'),
)
OPTION = "  SofaScore: false, // SofaScore 体育比分（默认关闭）\n"
OPTION_ANCHOR = "  Steam: true,"
SERVICE_ANCHOR = "  {\n    name: 'Steam',\n"
DOMAINS = ('sofascore.com', 'sofascore.app', 'sofascore.ro', 'sofascore.com.tr')
SERVICE = (
    "  {\n"
    "    name: 'SofaScore',\n"
    "    baseOption: selectBaseOption,\n"
    "    direct: true,\n"
    "    icon: `${iconBaseUrl}SofaScore.svg`,\n"
    "    rules: [\n"
    + ''.join(f"      'DOMAIN-SUFFIX,{domain},SofaScore',\n" for domain in DOMAINS)
    + "    ],\n"
    "  },\n"
)


def ensure(text, block, anchor, marker, path):
    count = text.count(marker)
    if count:
        if count != 1 or text.count(block) != 1:
            raise RuntimeError(f'{path}: unexpected SofaScore option or group definition')
        return text
    if text.count(anchor) != 1:
        raise RuntimeError(f'{path}: missing or duplicate insertion anchor: {anchor!r}')
    return text.replace(anchor, block + anchor, 1)


def patch_js(text, path):
    text = ensure(text, OPTION, OPTION_ANCHOR, '  SofaScore:', path)
    return ensure(text, SERVICE, SERVICE_ANCHOR, "    name: 'SofaScore',", path)


def main():
    for path in JS_FILES:
        source = path.read_text(encoding='utf-8')
        path.write_text(patch_js(source, path), encoding='utf-8')
    print('Optional SofaScore routing restored for all script variants')


if __name__ == '__main__':
    main()
