import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("STORAGE_DIR", tempfile.mkdtemp(prefix="rakshak-test-"))
os.environ["REPORTER_HASH_SALT"] = "test-salt"
os.environ["RAKSHAK_NO_AUTOAPP"] = "1"

from app import clock  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.core import case_service  # noqa: E402
from app.db import create_all, make_engine, make_session_factory  # noqa: E402


@pytest.fixture()
def db():
    engine = make_engine("sqlite://")
    create_all(engine)
    Session = make_session_factory(engine)
    s = Session()
    st = get_settings()
    case_service.bootstrap(s, st.policies_dir, st.data_dir)
    clock.reset()
    yield s
    s.close()
    clock.reset()
