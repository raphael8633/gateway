"""Every Authelia ACL rule must be reachable from a forward_auth route in the Caddyfile.

Authelia only evaluates paths that Caddy sends through `auth_portal` (directly or via
proxy_auth / proxy_auth_strip). A rule for a path Caddy serves without forward_auth,
or for a path Caddy does not route at all, is dead and only misleads the reader.

The rules come from $GATEWAY_ACL_AUTHELIA_CONFIG when set (global-auth's commit gate passes
its own checkout's file, worktrees included), else ../global-auth/config/configuration.yml.
"""
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

GATEWAY = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(GATEWAY))
import caddy_routes  # noqa: E402

ENV = 'GATEWAY_ACL_AUTHELIA_CONFIG'
DEFAULT_AUTHELIA = GATEWAY.parent / 'global-auth' / 'config' / 'configuration.yml'


def authelia_config(environ):
    """(configuration.yml to check, whether it must exist): a file named in the env never skips."""
    named = environ.get(ENV)
    return (pathlib.Path(named), True) if named else (DEFAULT_AUTHELIA, False)


AUTHELIA, AUTHELIA_REQUIRED = authelia_config(os.environ)


def sample_path(matcher):
    """A concrete request path a Caddy path matcher accepts."""
    return matcher.rstrip('*') if matcher.endswith('*') else matcher


def acl_resources(src):
    return re.findall(r'^\s*-\s+(\^\S+)\s*$', src, re.MULTILINE)


def matching_variant(rule, path):
    """The form of `path` (bare or with a trailing slash) that `rule` matches, or None."""
    for p in (path, path + '/'):
        if re.match(rule, p):
            return p
    return None


@unittest.skipUnless(AUTHELIA_REQUIRED or AUTHELIA.exists(), 'global-auth checkout not present')
class AclRouteTest(unittest.TestCase):
    def setUp(self):
        self.paths = [sample_path(h.matcher) for h in caddy_routes.load() if h.gated]
        self.rules = acl_resources(AUTHELIA.read_text())

    def test_every_acl_matches_a_gated_route(self):
        self.assertIn('/', self.paths)
        dead = [r for r in self.rules if not any(matching_variant(r, p) for p in self.paths)]
        self.assertEqual(dead, [], f'ACL rules no gated Caddy route can reach: {dead}')

    def test_every_gated_route_has_an_acl_rule(self):
        # default_policy is deny: a forward_auth route with no rule answers 403, not 302 /auth.
        uncovered = [p for p in self.paths if not any(matching_variant(r, p) for r in self.rules)]
        self.assertEqual(uncovered, [], f'gated Caddy routes without an Authelia ACL rule: {uncovered}')

    def test_acl_rules_accept_a_query_string(self):
        # Authelia matches the rule against path+query: `^/app$` lets /app in and 403s /app?x=1.
        broken = []
        for r in self.rules:
            for p in self.paths:
                v = matching_variant(r, p)
                if v and not re.match(r, v + '?x=1'):
                    broken.append(f'{r} rejects {v}?x=1')
        self.assertEqual(broken, [], f'ACL rules that drop requests carrying a query string: {broken}')


class AutheliaConfigPathTest(unittest.TestCase):
    def test_unset_or_empty_reads_the_sibling_checkout_and_may_skip(self):
        for env in ({}, {ENV: ''}):
            self.assertEqual(authelia_config(env), (DEFAULT_AUTHELIA, False))

    def test_env_names_the_file_and_makes_it_required(self):
        self.assertEqual(authelia_config({ENV: '/x/configuration.yml'}),
                         (pathlib.Path('/x/configuration.yml'), True))

    def run_acl_tests(self, config):
        env = {**os.environ, ENV: str(config)}
        return subprocess.run(
            [sys.executable, '-m', 'pytest', f'{__file__}::AclRouteTest', '-q', '-p', 'no:cacheprovider'],
            env=env, capture_output=True, text=True, timeout=60)

    def test_a_named_file_that_does_not_exist_fails_instead_of_skipping(self):
        r = self.run_acl_tests('/nonexistent/configuration.yml')
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotIn('skipped', r.stdout)
        self.assertIn('FileNotFoundError', r.stdout)

    def test_the_named_file_is_the_one_checked(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = pathlib.Path(d) / 'configuration.yml'
            cfg.write_text('access_control:\n  rules:\n    - resources:\n        - ^/no-such-route(\\?.*)?$\n')
            r = self.run_acl_tests(cfg)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('^/no-such-route', r.stdout)


if __name__ == '__main__':
    unittest.main()
