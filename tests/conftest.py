import os
import atexit
import shutil
import tempfile
from pathlib import Path

# The suite uses a temporary SQLite build and an explicit test-only Redis bypass.
os.environ["CVBIO_TESTING"] = "true"
_test_data_dir = Path(tempfile.mkdtemp(prefix="cvbio-tests-"))
_test_db = _test_data_dir / "cvbio.sqlite3"
from db.example_seed import build

build(_test_db)
os.environ["CVBIO_SQLITE_PATH"] = str(_test_db)
atexit.register(lambda: shutil.rmtree(_test_data_dir, ignore_errors=True))

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.rate_limiter import limiter


@pytest.fixture
def client():
    limiter.reset()
    with TestClient(app) as c:
        yield c
