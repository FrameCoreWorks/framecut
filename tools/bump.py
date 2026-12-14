#!/usr/bin/env python3
"""Set the FrameCut release in every place that names it, in one command.

Usage: python3 tools/bump.py X.Y.Z

Writes the version into the three plugin manifests, capabilities.json, the marketplace entry and the README's
"Current plugin version" line. The changelog entries stay hand-written: add `## X.Y.Z (date)` to
plugins/framecut/CHANGELOG.md and a `FrameCut X.Y.Z:` line to the repository CHANGELOG.md, then run tools/check.py,
which fails on any place this script or a person missed.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / 'plugins/framecut'
MANIFESTS = (PLUGIN / 'plugin.json', PLUGIN / '.codex-plugin/plugin.json', PLUGIN / '.claude-plugin/plugin.json')


def write(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def main(argv):
    if len(argv) != 1 or not re.fullmatch(r'\d+\.\d+\.\d+', argv[0]):
        raise SystemExit(__doc__)
    version = argv[0]
    for path in MANIFESTS:
        data = json.loads(path.read_text(encoding='utf-8'))
        data['version'] = version
        write(path, data)
    caps = PLUGIN / 'capabilities.json'
    data = json.loads(caps.read_text(encoding='utf-8'))
    data['plugin']['version'] = version
    write(caps, data)
    market = ROOT / '.claude-plugin/marketplace.json'
    data = json.loads(market.read_text(encoding='utf-8'))
    for entry in data['plugins']:
        if entry['name'] == 'framecut':
            entry['version'] = version
    write(market, data)
    readme = ROOT / 'README.md'
    text, count = re.subn(r'\*\*Current plugin version: \d+\.\d+\.\d+\.\*\*', f'**Current plugin version: {version}.**',
                          readme.read_text(encoding='utf-8'))
    if count != 1:
        raise SystemExit('README.md: "Current plugin version" line not found')
    readme.write_text(text, encoding='utf-8')
    print(f'FrameCut {version}: manifests, capabilities, marketplace and README set. Now write both changelog entries '
          'and run python3 tools/check.py.')


if __name__ == '__main__':
    main(sys.argv[1:])
