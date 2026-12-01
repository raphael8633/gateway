"""caddy_routes.py: the one reader of Caddyfile `handle` / `handle_path` blocks."""
import pathlib
import re
import sys
import tempfile
import unittest

GATEWAY = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GATEWAY))
import caddy_routes as C  # noqa: E402

CADDYFILE = """
(proxy_auth) {
	import auth_portal
	reverse_proxy localhost:{args[0]}
}
(reader_public) {
	route {
		reverse_proxy localhost:3005
	}
}
raphtools.com {
	handle / {
		import auth_portal
		file_server {
			root /srv/www
		}
	}
	handle /auth* {
		reverse_proxy 127.0.0.1:9091
	}
	handle /auth-admin* {
		import proxy_auth 5000
	}
	handle /services-status.json {
		import proxy_auth 8030
	}
	handle /reader/api* {
		encode zstd gzip
		import proxy_auth_strip /reader 3005
	}
	handle /reader {
		redir * /reader/ 308
	}
	handle /reader/workbox-*.js {
		import reader_public
	}
	handle /reader* {
		route {
			import proxy_auth_strip /reader 3005
		}
	}
	handle_path /vpn* {
		reverse_proxy localhost:8011
	}
	handle /lib/private* {
		import proxy_auth_strip /lib 8020
	}
	handle_path /lib/* {
		reverse_proxy localhost:8020 {
			header_up -Remote-User
		}
	}
	handle /lib {
		redir * /lib/ 308
	}
	handle_path /public/private* {
		redir * /lib/private{uri} 308
	}
	handle {
		respond "Not Found" 404
	}
}
"""


def by_matcher(handles):
    return {h.matcher: h for h in handles}


class ParseTest(unittest.TestCase):
    def setUp(self):
        self.handles = C.parse(CADDYFILE)
        self.h = by_matcher(self.handles)

    def test_every_handle_and_handle_path_block_in_file_order_without_catch_all(self):
        self.assertEqual([h.matcher for h in self.handles], [
            '/', '/auth*', '/auth-admin*', '/services-status.json', '/reader/api*', '/reader',
            '/reader/workbox-*.js', '/reader*', '/vpn*', '/lib/private*', '/lib/*', '/lib',
            '/public/private*',
        ])

    def test_path_drops_one_trailing_star_then_trailing_slashes_but_root_stays(self):
        self.assertEqual(self.h['/'].path, '/')
        self.assertEqual(self.h['/auth*'].path, '/auth')
        self.assertEqual(self.h['/lib/*'].path, '/lib')
        self.assertEqual(self.h['/reader/workbox-*.js'].path, '/reader/workbox-*.js')
        self.assertEqual(self.h['/services-status.json'].path, '/services-status.json')

    def test_body_is_the_text_inside_the_balanced_braces(self):
        body = self.h['/lib/*'].body
        self.assertIn('header_up -Remote-User', body)
        self.assertIn('reverse_proxy localhost:8020', body)
        self.assertNotIn('/lib/ 308', body)  # the next handle's body

    def test_gated_when_body_imports_any_auth_snippet_even_nested(self):
        gated = [h.matcher for h in self.handles if h.gated]
        self.assertEqual(gated, ['/', '/auth-admin*', '/services-status.json', '/reader/api*',
                                 '/reader*', '/lib/private*'])

    def test_port_from_reverse_proxy_or_auth_snippet_argument(self):
        ports = {h.matcher: h.port for h in self.handles}
        self.assertEqual(ports['/auth*'], '9091')
        self.assertEqual(ports['/auth-admin*'], '5000')
        self.assertEqual(ports['/reader/api*'], '3005')
        self.assertEqual(ports['/reader*'], '3005')
        self.assertEqual(ports['/lib/*'], '8020')
        self.assertIsNone(ports['/'])
        self.assertIsNone(ports['/reader'])
        self.assertIsNone(ports['/reader/workbox-*.js'])  # snippet bodies are not expanded

    def test_load_reads_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / 'Caddyfile'
            path.write_text(CADDYFILE, encoding='utf-8')
            self.assertEqual(C.load(str(path)), self.handles)


class EdgeTest(unittest.TestCase):
    def test_only_one_trailing_star_is_dropped(self):
        self.assertEqual(C.parse('handle /x** {\n}\n')[0].path, '/x*')

    def test_reverse_proxy_port_beats_auth_snippet_argument_in_the_same_body(self):
        h = C.parse('handle /x* {\n\timport proxy_auth 1111\n\treverse_proxy localhost:2222\n}\n')[0]
        self.assertEqual(h.port, '2222')

    def test_unbalanced_block_body_runs_to_end_of_file(self):
        h = C.parse('handle /x* {\n\timport proxy_auth 1111\n')[0]
        self.assertTrue(h.gated)
        self.assertEqual(h.port, '1111')
        self.assertTrue(h.body.endswith('1111\n'))

    def test_named_matcher_handles_are_kept_but_have_no_top_level_path(self):
        handles = C.parse('@api path /api/*\nhandle @api {\n\treverse_proxy localhost:3333\n}\n'
                          'handle /web* {\n\treverse_proxy localhost:4444\n}\n')
        self.assertEqual([h.matcher for h in handles], ['@api', '/web*'])
        self.assertEqual(C.top_level_paths(handles), ['/web'])


class DerivedViewsTest(unittest.TestCase):
    def setUp(self):
        self.handles = C.parse(CADDYFILE)

    def test_port_map_first_handle_per_path_wins_and_skips_portless(self):
        ports = C.port_map(self.handles)
        self.assertEqual(ports['/lib'], '8020')  # /lib/* comes before the redir-only /lib
        self.assertEqual(ports['/reader'], '3005')  # /reader* (the redir /reader has no port)
        self.assertNotIn('/', ports)
        self.assertNotIn('/public/private', ports)
        dup = C.parse('handle /x* {\n\treverse_proxy localhost:1111\n}\nhandle /x {\n\treverse_proxy localhost:2222\n}\n')
        self.assertEqual(C.port_map(dup), {'/x': '1111'})

    def test_top_level_paths_are_first_segments_without_root(self):
        self.assertEqual(C.top_level_paths(self.handles), [
            '/auth', '/auth-admin', '/services-status.json', '/reader', '/vpn', '/lib', '/public',
        ])


class OneParserTest(unittest.TestCase):
    def test_no_other_python_file_parses_handle_blocks(self):
        # Every reader of handle blocks goes through caddy_routes; a second regex drifts.
        # Same-line heuristic: a regex call whose pattern mentions handle (a pattern kept in a
        # variable first slips through).
        regex_on_handle = re.compile(r'\bre\.(?:compile|search|match|finditer|findall)\(.*handle')
        own = {'caddy_routes.py', pathlib.Path(__file__).name}
        others = [str(p.relative_to(GATEWAY)) for p in GATEWAY.rglob('*.py')
                  if p.name not in own and regex_on_handle.search(p.read_text(encoding='utf-8'))]
        self.assertEqual(others, [], f'parse Caddyfile handles through caddy_routes.py instead: {others}')


class RealCaddyfileTest(unittest.TestCase):
    def test_default_load_reads_the_repo_caddyfile(self):
        handles = C.load()
        self.assertIn('/', [h.matcher for h in handles])
        self.assertTrue(any(h.gated for h in handles))


if __name__ == '__main__':
    unittest.main()
