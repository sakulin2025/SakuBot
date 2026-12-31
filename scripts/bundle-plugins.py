"""Install selected immutable marketplace artifacts into the offline image layer."""
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

from sakubot.marketplace_package import distribution_metadata, stage_release
from sakubot.plugin_build import validate_package
from sakubot.plugin_marketplace import default_source, parse_index_payload


async def export(root, output, names):
    local = (root / 'index.json').is_file()
    index = root / ('index.json' if local else 'remote-index.json')
    catalog = parse_index_payload(json.loads(index.read_bytes()), default_source())
    releases = {item['package_id']: item for item in catalog['plugins']}
    output.mkdir(parents=True, exist_ok=True)
    sources = {}
    for name in names:
        key = name + '@sakulin2025'
        if key not in releases:
            raise ValueError(f'Missing compiled marketplace release: {key}')
        item = releases[key]
        artifact = item['artifact']
        metadata = distribution_metadata(item)
        release = {'url': artifact['url'], 'version': item['version'], 'sha256': artifact['sha256'],
                   'local_market': local, 'marketplace': metadata}
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            await stage_release(stage, release, name, local_directory=root)
            validate_package(stage / 'repo', expected_name=name)
            shutil.copytree(stage / 'repo', output / key)
        sources[key] = {**metadata, 'sha256': artifact['sha256']}
        print(key, item['version'], 'r' + str(item['revision']))
    (output / 'sources.json').write_text(json.dumps(sources, indent=2))


if __name__ == '__main__':
    asyncio.run(export(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]))
