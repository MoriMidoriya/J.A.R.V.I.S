"""Imported first by every test: nothing a test does may reach the real installation.

HUD preferences, runtime settings and the conversation database are redirected to a temporary folder before anything
of Jarvis is loaded, and the "start with Windows" shortcut to a folder inside it. The folder is removed when the test
ends — and, where that was not possible (a log or a database still open), by a later run.
"""

import atexit
import os
import shutil
import tempfile
import time
from pathlib import Path

for _old in Path(tempfile.gettempdir()).glob("jarvis-test-*"):  # left behind by runs that ended more than an hour ago
    try:
        if time.time() - _old.stat().st_mtime > 3600:
            shutil.rmtree(_old, ignore_errors=True)
    except OSError:
        pass

TMP = Path(tempfile.mkdtemp(prefix="jarvis-test-"))
atexit.register(shutil.rmtree, TMP, ignore_errors=True)
os.environ["JARVIS__MEMORY__DB_PATH"] = str(TMP / "jarvis.db")
os.environ["JARVIS__MEMORY__RESUME_HOURS"] = "0"

from jarvis import config

config.UI_PREFS_PATH = TMP / "ui.json"
config.RUNTIME_PATH = TMP / "settings.json"

from jarvis.config import get_settings
from jarvis.ui import autostart

autostart.shortcut_path = lambda: TMP / "Startup" / "JARVIS.lnk"
assert get_settings().db_path == TMP / "jarvis.db", get_settings().db_path
