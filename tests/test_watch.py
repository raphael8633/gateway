"""watch.sh: www/index.html is not in git, so the watcher builds it once at startup.

A fresh clone or a restarted gateway-watch gets a nav page without waiting for a README edit.
"""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

GATEWAY = pathlib.Path(__file__).resolve().parent.parent
README = GATEWAY.parent / 'README.md'
COPIED = ['watch.sh', 'gen-index.py', 'readme_table.py', 'www/index.template.html']


@unittest.skipUnless(README.exists(), 'workspace README.md not present')
class StartupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        self.gw = root / 'gateway'
        for rel in COPIED:
            (self.gw / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(GATEWAY / rel, self.gw / rel)
        shutil.copy2(README, root / 'README.md')
        self.marker = root / 'inotifywait-ran'
        bin_dir = root / 'bin'
        bin_dir.mkdir()
        # Stand-in for inotifywait: record that watching started, emit no events, exit.
        stub = bin_dir / 'inotifywait'
        stub.write_text(f'#!/bin/sh\ntouch "{self.marker}"\n')
        stub.chmod(0o755)
        self.env = {**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}'}

    def run_watch(self):
        return subprocess.run(['bash', str(self.gw / 'watch.sh')], env=self.env,
                              capture_output=True, text=True, timeout=30)

    def test_startup_builds_the_nav_page_before_watching(self):
        r = self.run_watch()
        self.assertEqual(r.returncode, 0, r.stderr)
        page = self.gw / 'www' / 'index.html'
        self.assertTrue(page.exists(), r.stdout)
        self.assertIn('<html', page.read_text())
        self.assertTrue(self.marker.exists())

    def test_a_failed_startup_build_is_logged_and_the_watcher_still_runs(self):
        (self.gw / 'www' / 'index.template.html').unlink()
        r = self.run_watch()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('gen-index.py failed', r.stderr)
        self.assertTrue(self.marker.exists(), 'watcher must keep running for Caddyfile reloads')


@unittest.skipUnless((GATEWAY / '.git').exists(), 'not a git checkout')
class NotTrackedTest(unittest.TestCase):
    def git(self, *args):
        return subprocess.run(['git', '-C', str(GATEWAY), *args], capture_output=True, text=True)

    def test_nav_page_is_ignored_and_untracked(self):
        self.assertEqual(self.git('ls-files', 'www/index.html').stdout, '')
        self.assertEqual(self.git('check-ignore', '-q', 'www/index.html').returncode, 0)


if __name__ == '__main__':
    unittest.main()
