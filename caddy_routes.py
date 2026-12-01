"""The one reader of Caddyfile `handle` / `handle_path` blocks in this repo.

Used by gen-service-registry.py, scripts/access_stats.py and tests/test_acl_routes.py.
raph-vps-state/sweep/collect.py has its own parser: check it too when the Caddyfile layout changes.
"""
import os
import re
from dataclasses import dataclass

CADDYFILE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'Caddyfile')

_OPEN = re.compile(r'^\s*handle(?:_path)?\s+(\S+)\s*\{', re.MULTILINE)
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


def parse(src):
    handles = []
    for m in _OPEN.finditer(src):
        depth, j = 1, m.end()
        while j < len(src) and depth:
            depth += {'{': 1, '}': -1}.get(src[j], 0)
            j += 1
        body = src[m.end():j - 1] if depth == 0 else src[m.end():]
        matcher = m.group(1)
        handles.append(Handle(matcher, _path(matcher), body, bool(_GATED.search(body)), _port(body)))
    return handles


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
