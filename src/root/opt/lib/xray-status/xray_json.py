"""Read Xray JSON with comments and trailing commas, without touching strings."""
import json
import re

TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/')
TRAILING = re.compile(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])')

def loads(text):
    text = TOKENS.sub(lambda m: m[0] if m[0].startswith('"') else ' ' + '\n' * m[0].count('\n'), text.lstrip('\ufeff'))
    text = TRAILING.sub(lambda m: '' if m[0] == ',' else m[0], text)
    return json.loads(text)

def load(path):
    try:
        return loads(path.read_text(encoding='utf-8-sig'))
    except ValueError as e:
        raise ValueError(f'{path.name}: {e}') from e
