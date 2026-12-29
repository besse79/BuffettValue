import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from scripts.publish_pair import publish


class PairTests(unittest.TestCase):
    sha = 'a' * 40

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ('baseline', self.sha):
            pair = self.root / name
            pair.mkdir()
            for component, files in [('api', ['buffettvalue/api.py']),
                                     ('web', ['.next/BUILD_ID', 'node_modules/next/dist/bin/next'])]:
                dest = self.root / 'build' / name
                if component == 'web':
                    dest /= component
                for file in files:
                    (dest / file).parent.mkdir(parents=True, exist_ok=True)
                    (dest / file).touch()
                (pair / component).symlink_to(dest)
        self.current = self.root / 'current'
        self.current.symlink_to('baseline')

    def test_roundtrip(self):
        publish(self.root, 'baseline', self.sha)
        self.assertEqual(self.current.resolve(), self.root / self.sha)
        publish(self.root, self.sha, 'baseline')
        self.assertEqual(self.current.resolve(), self.root / 'baseline')

    def test_fail_closed(self):
        with self.assertRaises(RuntimeError):
            publish(self.root, self.sha, 'baseline')
        with patch.object(os, 'replace', side_effect=OSError), self.assertRaises(OSError):
            publish(self.root, 'baseline', self.sha)
        (self.root / self.sha / 'web/.next/BUILD_ID').unlink()
        with self.assertRaises(ValueError):
            publish(self.root, 'baseline', self.sha)
        self.assertEqual(self.current.resolve(), self.root / 'baseline')

    def test_mixed(self):
        web = self.root / self.sha / 'web'
        web.unlink()
        web.symlink_to(self.root / 'baseline/web')
        with self.assertRaises(ValueError):
            publish(self.root, 'baseline', self.sha)

    def test_recover_after_loss_of_candidate_build(self):
        publish(self.root, 'baseline', self.sha)
        (self.root / self.sha / 'web/.next/BUILD_ID').unlink()
        publish(self.root, self.sha, 'baseline')
        self.assertEqual(self.current.resolve(), self.root / 'baseline')
        with self.assertRaises(ValueError):
            publish(self.root, 'baseline', self.sha)
