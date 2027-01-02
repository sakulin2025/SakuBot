"""Run inside the exact release image, with a writable output directory."""
import base64
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives.serialization import load_pem_private_key
from sakubot import __version__
from sakubot.overlay import ASSET, PUBLIC_KEY, REQUIRED, canonical

root, dest = Path('/app'), Path(sys.argv[1])
manifest = dest / 'release-manifest.json'
data = json.loads(manifest.read_text())
if data['version'] != __version__:
    raise ValueError('image version mismatch')
key = load_pem_private_key(os.environ['SAKUBOT_UPDATE_SIGNING_KEY'].encode(), password=None)
package = dest / ASSET
with zipfile.ZipFile(package, 'w', zipfile.ZIP_DEFLATED) as archive:
    for name in ('sakubot', 'plugin-sdk'):
        for directory, dirs, files in os.walk(root / name):
            dirs[:] = sorted(set(dirs) - {'node_modules', '__pycache__'})
            for file in sorted(files):
                path = Path(directory) / file
                if path.is_symlink() or file.endswith('.pyc'):
                    continue
                archive.write(path, path.relative_to(root))
with zipfile.ZipFile(package) as archive:
    if not REQUIRED.issubset(archive.namelist()):
        raise ValueError('incomplete application bundle')
with package.open('rb') as stream:
    data['overlay'] = {'name': ASSET, 'size': package.stat().st_size,
                       'sha256': hashlib.file_digest(stream, 'sha256').hexdigest()}
signature = key.sign(canonical(data))
from cryptography.hazmat.primitives.serialization import load_pem_public_key
load_pem_public_key(PUBLIC_KEY.read_bytes()).verify(signature, canonical(data))
data['signature'] = base64.b64encode(signature).decode()
manifest.write_text(json.dumps(data, indent=2) + '\n')
