"""The one reader of Caddyfile `handle` / `handle_path` blocks and `(snippet)` definitions in this repo.

Used by gen-service-registry.py, scripts/access_stats.py, tests/test_acl_routes.py and
tests/test_identity_headers.py.
raph-vps-state/sweep/collect.py has its own parser: check it too when the Caddyfile layout changes.
"""
import os
import re
from dataclasses import dataclass

CADDYFILE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'Caddyfile')

_OPEN = re.compile(r'^\s*handle(?:_path)?\s+(\S+)\s*\{', re.MULTILINE)
_SNIPPET = re.compile(r'^\(([\w-]+)\)\s*\{', re.MULTILINE)
_IMPORT = re.compile(r'^([ \t]*)import[ \t]+([\w-]+)((?:[ \t]+[^\s#]+)*)[ \t]*$', re.MULTILINE)
_GATED = re.compile(r'import\s+(auth_portal|proxy_auth|proxy_auth_strip)\b')
_PORT_PATTERNS = [
    re.compile(r'reverse_proxy\s+(?:localhost|127\.0\.0\.1):(\d+)'),
    re.compile(r'import\s+proxy_auth\s+(\d+)\b'),
    re.compile(r'import\s+proxy_auth_strip\s+\S+\s+(\d+)\b'),
]


@dataclass(frozen=True)
class Handle:
    matcher: str
    path: str
    body: str
    gated: bool
    port: str | None


def _port(body):
    for pat in _PORT_PATTERNS:
        hit = pat.search(body)
        if hit:
            return hit.group(1)
    return None


def _path(matcher):
    return (matcher[:-1] if matcher.endswith('*') else matcher).rstrip('/') or '/'


def _block(src, start):
    """Text from `start` (just past an opening brace) to its matching close; unbalanced runs to EOF."""
    depth, j = 1, start
    while j < len(src) and depth:
        depth += {'{': 1, '}': -1}.get(src[j], 0)
        j += 1
    return src[start:j - 1] if depth == 0 else src[start:]


def port_of(text):
    """Upstream port named in a handle body (or expanded text), first pattern that matches."""
    return _port(text)


def parse(src):
    handles = []
    for m in _OPEN.finditer(src):
        body = _block(src, m.end())
        matcher = m.group(1)
        handles.append(Handle(matcher, _path(matcher), body, bool(_GATED.search(body)), _port(body)))
    return handles


def snippets(src):
    """{name: body} for top-level `(name) { ... }` snippet definitions."""
    return {m.group(1): _block(src, m.end()) for m in _SNIPPET.finditer(src)}


def expand_imports(text, snips, _depth=0):
    """Inline `import name args...` lines whose name is a known snippet, recursively, filling {args[i]}."""
    if _depth > 10:
        raise ValueError('snippet imports nest too deep (cycle?)')

    def inline(m):
        indent, name, args = m.group(1), m.group(2), m.group(3).split()
        if name not in snips:
            return m.group(0)
        body = re.sub(r'\{args\[(\d+)\]\}', lambda a: args[int(a.group(1))], snips[name])
        return indent + expand_imports(body, snips, _depth + 1).strip('\n')

    return _IMPORT.sub(inline, text)


def load(path=CADDYFILE_PATH):
    with open(path, encoding='utf-8') as f:
        return parse(f.read())


def port_map(handles):
    ports = {}
    for h in handles:
        if h.port is not None:
            ports.setdefault(h.path, h.port)
    return ports


def top_level_paths(handles):
    seen = {}
    for h in handles:
        # Named matchers (`handle @name`) carry no path of their own.
        if h.path.startswith('/') and h.path != '/':
            seen.setdefault('/' + h.path.split('/')[1], None)
    return list(seen)
