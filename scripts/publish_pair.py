"""Operator-only swap of a prepared API/web pair. Never starts a service."""
import argparse
import fcntl
import os
from pathlib import Path
import re
import tempfile


def publish(root, expected, target):
    root = root.resolve(strict=True)
    for name in (expected, target):
        if not re.fullmatch('[a-f0-9]{40}|baseline', name):
            raise ValueError('invalid release')
    with (root / 'publish.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = root / 'current'
        if not current.is_symlink() or current.resolve(strict=True) != root / expected:
            raise RuntimeError('unexpected active pair')
        for name in (expected, target):
            pair = root / name
            if pair.is_symlink():
                raise ValueError('unexpected alias')
            # A damaged candidate must never prevent recovery to a complete baseline.
            if target == "baseline" and name == expected:
                continue
            for component, entry in [('api', 'buffettvalue/api.py'),
                                     ('web', '.next/BUILD_ID'),
                                     ('web', 'node_modules/next/dist/bin/next')]:
                path = (pair / component).resolve(strict=True)
                release = path if component == 'api' else path.parent
                if name != 'baseline' and release.name != name:
                    raise ValueError('mixed releases')
                if not (path / entry).is_file():
                    raise ValueError('incomplete pair')
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            link = Path(tmp) / 'new'
            link.symlink_to(root / target)
            os.replace(link, current)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--expect', required=True)
    parser.add_argument('--publish', required=True)
    args = parser.parse_args()
    publish(args.root, args.expect, args.publish)
