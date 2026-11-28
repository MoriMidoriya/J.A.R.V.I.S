"""Imported first by every test: nothing a test does may reach the real installation.

HUD preferences, runtime settings and the conversation database are redirected to a temporary folder before anything
of Jarvis is loaded, and the "start with Windows" shortcut to a folder inside it.
"""

import os
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="jarvis-test-"))
os.environ["JARVIS__MEMORY__DB_PATH"] = str(TMP / "jarvis.db")
os.environ["JARVIS__MEMORY__RESUME_HOURS"] = "0"

from jarvis import config

config.UI_PREFS_PATH = TMP / "ui.json"
config.RUNTIME_PATH = TMP / "settings.json"

from jarvis.config import get_settings
from jarvis.ui import autostart

autostart.shortcut_path = lambda: TMP / "Startup" / "JARVIS.lnk"
assert get_settings().db_path == TMP / "jarvis.db", get_settings().db_path
