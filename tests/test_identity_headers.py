"""Public routes must not let a client assert an Authelia identity.

`auth_portal` copies Remote-* headers from Authelia onto gated requests. An upstream that
also serves a gated route trusts those headers, so every public handle that reaches the same
upstream port must drop them first (snippet `strip_identity`). Checked on the expanded text:
snippet imports are inlined, so the rule holds however the handle is written.
"""
import pathlib
import re
import sys
import unittest

GATEWAY = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GATEWAY))
import caddy_routes  # noqa: E402

COPY_HEADERS = re.compile(r'^\s*copy_headers\s+(.+)$', re.MULTILINE)


def identity_headers(snips):
    """Headers auth_portal copies from Authelia onto the upstream request."""
    m = COPY_HEADERS.search(snips['auth_portal'])
    return m.group(1).split()


def unstripped(text, headers):
    return [h for h in headers if not re.search(rf'header_up\s+-{re.escape(h)}\b', text)]


def violations(src):
    """[(matcher, port, missing headers)] for public handles sharing a port with a gated handle."""
    snips = caddy_routes.snippets(src)
    headers = identity_headers(snips)
    handles = caddy_routes.parse(src)
    gated_ports = {caddy_routes.port_of(caddy_routes.expand_imports(h.body, snips))
                   for h in handles if h.gated} - {None}
    out = []
    for h in handles:
        if h.gated:
            continue
        text = caddy_routes.expand_imports(h.body, snips)
        port = caddy_routes.port_of(text)
        missing = unstripped(text, headers)
        if port in gated_ports and missing:
            out.append((h.matcher, port, missing))
    return out


SNIPPETS = """
(auth_portal) {
	forward_auth 127.0.0.1:9091 {
		copy_headers Remote-User Remote-Groups
	}
}
(proxy_auth) {
	import auth_portal
	reverse_proxy localhost:{args[0]}
}
(strip_identity) {
	header_up -Remote-User
	header_up -Remote-Groups
}
(shell) {
	reverse_proxy localhost:7000 {
		import strip_identity
	}
}
"""


class ExpandImportsTest(unittest.TestCase):
    def test_snippets_are_the_top_level_parenthesised_blocks(self):
        snips = caddy_routes.snippets(SNIPPETS)
        self.assertEqual(sorted(snips), ['auth_portal', 'proxy_auth', 'shell', 'strip_identity'])
        self.assertIn('header_up -Remote-Groups', snips['strip_identity'])

    def test_imports_expand_recursively_and_substitute_args(self):
        snips = caddy_routes.snippets(SNIPPETS)
        text = caddy_routes.expand_imports('\n\t\timport shell\n', snips)
        self.assertIn('reverse_proxy localhost:7000', text)
        self.assertIn('header_up -Remote-User', text)
        gated = caddy_routes.expand_imports('import proxy_auth 7000', snips)
        self.assertIn('reverse_proxy localhost:7000', gated)
        self.assertIn('copy_headers Remote-User', gated)

    def test_unknown_imports_are_left_as_is(self):
        self.assertEqual(caddy_routes.expand_imports('import nope 1', {}), 'import nope 1')


class InvariantTest(unittest.TestCase):
    def site(self, public_body):
        return SNIPPETS + 'example.com {\n\thandle /gated* {\n\t\timport proxy_auth 7000\n\t}\n' \
            f'\thandle /open* {{\n{public_body}\n\t}}\n}}\n'

    def test_public_handle_on_a_gated_port_must_strip_every_copied_header(self):
        bare = self.site('\t\treverse_proxy localhost:7000')
        self.assertEqual(violations(bare), [('/open*', '7000', ['Remote-User', 'Remote-Groups'])])
        partial = self.site('\t\treverse_proxy localhost:7000 {\n\t\t\theader_up -Remote-User\n\t\t}')
        self.assertEqual(violations(partial), [('/open*', '7000', ['Remote-Groups'])])

    def test_stripping_through_a_snippet_counts(self):
        self.assertEqual(violations(self.site('\t\timport shell')), [])
        inline = self.site('\t\treverse_proxy localhost:7000 {\n\t\t\timport strip_identity\n\t\t}')
        self.assertEqual(violations(inline), [])

    def test_public_handle_on_its_own_port_is_not_constrained(self):
        self.assertEqual(violations(self.site('\t\treverse_proxy localhost:7001')), [])


class RealCaddyfileTest(unittest.TestCase):
    def setUp(self):
        self.src = (GATEWAY / 'Caddyfile').read_text(encoding='utf-8')

    def test_no_public_handle_leaks_identity_headers_to_a_gated_upstream(self):
        self.assertEqual(violations(self.src), [],
                         'import strip_identity inside the reverse_proxy block of these handles')

    def test_strip_identity_drops_every_header_auth_portal_copies(self):
        snips = caddy_routes.snippets(self.src)
        self.assertEqual(unstripped(snips['strip_identity'], identity_headers(snips)), [])
