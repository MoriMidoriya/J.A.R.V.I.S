"""pytest loads this before any test module: see _isolate.py (the tests also run as plain scripts, which import it
themselves)."""

import _isolate  # noqa: F401
