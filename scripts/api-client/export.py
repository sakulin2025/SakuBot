"""Export the canonical contract without opening the user's database or running services."""
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
with tempfile.TemporaryDirectory() as root:
    os.environ['SAKUBOT_DATA'] = root
    from sakubot.web import app, store

    try:
        json.dump(app.state.management_schema(), sys.stdout, ensure_ascii=False, indent=2)
    finally:
        store.db.close()
