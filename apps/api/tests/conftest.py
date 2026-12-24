"""Tests run against an isolated temp database and never read the developer's .env (so they can never call Groq)."""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="signalsleuth_test_")
os.environ.update(DATABASE_URL=f"sqlite:///{_tmp}/test.db", STORAGE_DIR=f"{_tmp}/files", MAX_UPLOAD_MB="1",
                  GROQ_API_KEY="", GROQ_MODEL="", GROQ_DAILY_REQUEST_LIMIT="0", AUTO_MIGRATE="true")

from app.config import API_ROOT, Settings, get_settings

Settings.model_config["env_file"] = None
get_settings.cache_clear()

import pytest
from alembic import command
from alembic.config import Config


@pytest.fixture(scope="session", autouse=True)
def _migrated():
    cfg = Config(str(API_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_ROOT / "migrations"))
    command.upgrade(cfg, "head")


@pytest.fixture(autouse=True)
def _clean_state():
    from app.db.models import Base
    from app.db.session import engine
    from app.dsp.signal import clear_signal_cache
    from app.llm.manager import reset_llm_manager

    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())
    clear_signal_cache()
    reset_llm_manager()
    yield
