"""Public routes must not let a client assert an Authelia identity.

`auth_portal` copies Remote-* headers from Authelia onto gated requests. An upstream that
also serves a gated route trusts those headers, so every public handle that reaches the same
upstream port must drop them first (snippet `strip_identity`). Checked on the expanded text:
comments removed, snippet imports inlined, each `reverse_proxy` checked on its own. Fails closed:
a public `reverse_proxy` whose upstream is not written `localhost:N`／`127.0.0.1:N` counts as a
violation, since the check cannot tell which port it reaches.
"""
import pathlib
import re
import sys
import unittest

GATEWAY = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GATEWAY))
import caddy_routes  # noqa: E402

COPY_HEADERS = re.compile(r'^\s*copy_headers\s+(.+)$', re.MULTILINE)
COMMENT = re.compile(r'(^|\s)#.*$', re.MULTILINE)
# Not copied by auth_portal, but some upstreams trust it as a user name; strip_identity drops it too.
EXTRA_STRIPPED = ['X-Forwarded-User']


def uncomment(text):
    return COMMENT.sub(r'\1', text)


def identity_headers(snips):
    """Headers auth_portal copies from Authelia onto the upstream request (every copy_headers line)."""
    return [h for line in COPY_HEADERS.findall(uncomment(snips['auth_portal'])) for h in line.split()]


def unstripped(text, headers):
    return [h for h in headers if not re.search(rf'header_up\s+-{re.escape(h)}(?=\s|$)', text, re.MULTILINE)]


def proxies(text):
    """One segment per `reverse_proxy` directive: from it up to the next one."""
    starts = [m.start() for m in re.finditer(r'\breverse_proxy\b', text)]
    return [text[a:b] for a, b in zip(starts, starts[1:] + [len(text)])]


def violations(src):
    """[(matcher, port, missing headers)] for public reverse_proxies that may reach a gated upstream."""
    snips = {name: uncomment(body) for name, body in caddy_routes.snippets(src).items()}
    headers = identity_headers(snips)
    handles = caddy_routes.parse(src)
    gated_ports = {caddy_routes.port_of(caddy_routes.expand_imports(uncomment(h.body), snips))
                   for h in handles if h.gated} - {None}
    out = []
    for h in handles:
        if h.gated:
            continue
        for seg in proxies(caddy_routes.expand_imports(uncomment(h.body), snips)):
            port = caddy_routes.port_of(seg)
            missing = unstripped(seg, headers)
            if missing and (port is None or port in gated_ports):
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

    def test_unparsed_upstream_fails_closed(self):
        for upstream in ('http://localhost:7000', ':7000', '[::1]:7000'):
            with self.subTest(upstream=upstream):
                got = violations(self.site(f'\t\treverse_proxy {upstream}'))
                self.assertEqual(got, [('/open*', None, ['Remote-User', 'Remote-Groups'])])

    def test_comments_neither_strip_nor_hide_an_import(self):
        commented = self.site('\t\treverse_proxy localhost:7000 {\n\t\t\t# header_up -Remote-User\n'
                              '\t\t\theader_up -Remote-Groups\n\t\t}')
        self.assertEqual(violations(commented), [('/open*', '7000', ['Remote-User'])])
        self.assertEqual(violations(self.site('\t\timport shell # pwa shell')), [])

    def test_each_reverse_proxy_in_a_handle_is_checked(self):
        two = self.site('\t\treverse_proxy localhost:7001 {\n\t\t\timport strip_identity\n\t\t}\n'
                        '\t\treverse_proxy localhost:7000')
        self.assertEqual(violations(two), [('/open*', '7000', ['Remote-User', 'Remote-Groups'])])

    def test_every_copy_headers_line_counts_and_names_match_whole(self):
        snips = {'auth_portal': 'copy_headers Remote-User\ncopy_headers Remote-Foo\n'}
        self.assertEqual(identity_headers(snips), ['Remote-User', 'Remote-Foo'])
        self.assertEqual(unstripped('header_up -Remote-User-Foo', ['Remote-User']), ['Remote-User'])


class RealCaddyfileTest(unittest.TestCase):
    def setUp(self):
        self.src = (GATEWAY / 'Caddyfile').read_text(encoding='utf-8')

    def test_no_public_handle_leaks_identity_headers_to_a_gated_upstream(self):
        self.assertEqual(violations(self.src), [],
                         'import strip_identity inside the reverse_proxy block of these handles')

    def test_strip_identity_drops_every_header_auth_portal_copies(self):
        snips = {name: uncomment(body) for name, body in caddy_routes.snippets(self.src).items()}
        self.assertEqual(unstripped(snips['strip_identity'], identity_headers(snips) + EXTRA_STRIPPED), [])
