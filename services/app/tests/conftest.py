from __future__ import annotations

import os
import tempfile
from pathlib import Path

# dh_app.admin.database creates its engine while test modules are imported. Force the
# settings to a process-local directory before collection imports dh_app.main, so a
# developer's configured database can never receive test fixtures.
_TEST_DATA_DIR = tempfile.TemporaryDirectory(prefix="dh-app-pytest-")
_TEST_DATA_PATH = Path(_TEST_DATA_DIR.name)
os.environ["DH_ADMIN_DATABASE_URL"] = (
    f"sqlite+aiosqlite:///{_TEST_DATA_PATH / 'dh-admin.sqlite3'}"
)
os.environ["DH_ADMIN_ASSET_DIR"] = str(_TEST_DATA_PATH / "admin-assets")
