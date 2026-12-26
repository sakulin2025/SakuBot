"""Export only committed plugin files from BuildKit Git sources."""
import json
import subprocess
import sys
import tarfile
from pathlib import Path


def export(root, output, base, names):
    output.mkdir(parents=True, exist_ok=True)
    sources = {}
    for name in names:
        repo = 'sbp-' + name
        directory = root / repo
        git = ['git', '-c', 'safe.directory=' + str(directory), '-C', str(directory)]
        commit = subprocess.check_output([*git, 'rev-parse', '--verify', 'HEAD^{commit}'], text=True).strip()
        target = output / name
        target.mkdir()
        with subprocess.Popen([*git, 'archive', '--format=tar', commit], stdout=subprocess.PIPE) as process:
            with tarfile.open(fileobj=process.stdout, mode='r|') as archive:
                for entry in archive:
                    if not entry.isdir() and not entry.isfile():
                        raise ValueError(f'{name}: unexpected entry {entry.name}')
                    archive.extract(entry, target, filter='data')
            process.stdout.read()
            if process.wait():
                raise RuntimeError(f'git archive failed: {name}')
        if not (target / '__init__.py').is_file() or json.loads((target / 'plugin.json').read_text())['name'] != name:
            raise ValueError(f'Invalid plugin package: {name}')
        sources[name] = {'url': base.rstrip('/') + '/' + repo + '.git', 'commit': commit,
                         'ref': 'main', 'ref_kind': 'branch', 'subdir': ''}
        print(name, commit)
    (output / 'sources.json').write_text(json.dumps(sources, indent=2))


if __name__ == '__main__':
    export(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4:])
