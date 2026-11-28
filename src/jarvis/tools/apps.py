"""Launch / close installed applications (Start Menu, UWP, common Windows utilities)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Annotated, Any

import psutil
from loguru import logger
from pydantic import Field
from rapidfuzz import fuzz

from jarvis.config import DATA_DIR
from jarvis.tools import browser
from jarvis.tools.registry import ToolError, tool

INDEX_PATH = DATA_DIR / "apps_index.json"
INDEX_TTL_S = 6 * 3600

# Spoken name → canonical Start-Menu name or a direct launch target.
ALIASES: dict[str, str] = {
    "chrome": "Google Chrome",
    "google": "Google Chrome",
    "edge": "Microsoft Edge",
    "browser": "Microsoft Edge",
    "firefox": "Firefox",
    "code": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "vs code": "Visual Studio Code",
    "cursor": "Cursor",
    "terminal": "Terminal",
    "powershell": "Windows PowerShell",
    "cmd": "cmd:",
    "command prompt": "cmd:",
    "explorer": "explorer:",
    "file explorer": "explorer:",
    "files": "explorer:",
    "computer": "thispc:",  # "open computer" means This PC — a fuzzy match used to land on "Computer Management"
    "my computer": "thispc:",
    "this computer": "thispc:",
    "this pc": "thispc:",
    "my pc": "thispc:",
    "the pc": "thispc:",
    "settings": "ms-settings:",
    "windows settings": "ms-settings:",
    "task manager": "taskmgr:",
    "control panel": "control:",
    "calculator": "Calculator",
    "calc": "Calculator",
    "notepad": "Notepad",
    "paint": "Paint",
    "camera": "Camera",
    "photos": "Photos",
    "store": "Microsoft Store",
    "mail": "Mail",
    "outlook": "Outlook",
    "teams": "Microsoft Teams",
    "word": "Word",
    "excel": "Excel",
    "powerpoint": "PowerPoint",
    "spotify": "Spotify",
    "discord": "Discord",
    "steam": "Steam",
    "whatsapp": "WhatsApp",
    "telegram": "Telegram",
    "vlc": "VLC media player",
    "obs": "OBS Studio",
    "snipping tool": "Snipping Tool",
    "to do": "Microsoft To Do",
    "todo": "Microsoft To Do",
}

DIRECT: dict[str, list[str]] = {
    "cmd:": ["cmd.exe"],
    "explorer:": ["explorer.exe"],
    "thispc:": ["explorer.exe", "shell:MyComputerFolder"],
    "ms-settings:": ["explorer.exe", "ms-settings:"],
    "taskmgr:": ["taskmgr.exe"],
    "control:": ["control.exe"],
}

# Process-name hints for close_app when the app name differs from the exe.
PROCESS_HINTS: dict[str, list[str]] = {
    "google chrome": ["chrome"],
    "microsoft edge": ["msedge"],
    "visual studio code": ["Code"],
    "windows powershell": ["powershell"],
    "terminal": ["WindowsTerminal"],
    "file explorer": ["explorer"],
    "vlc media player": ["vlc"],
    "microsoft teams": ["ms-teams", "Teams"],
    "spotify": ["Spotify"],
    "discord": ["Discord"],
    "steam": ["steam"],
    "whatsapp": ["WhatsApp"],
    "telegram": ["Telegram"],
    "obs studio": ["obs64"],
    "cursor": ["Cursor"],
}


def _is_self(name: str) -> bool:
    """"Jarvis", "J.A.R.V.I.S.", "JARVIS" — our own Start Menu shortcut. Opening it would start a second copy."""
    return re.sub(r"[^a-z]", "", name.lower()) == "jarvis"


def _load_index(force: bool = False) -> list[dict[str, str]]:
    if not force and INDEX_PATH.exists() and time.time() - INDEX_PATH.stat().st_mtime < INDEX_TTL_S:
        try:
            return json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    apps = _scan_start_apps()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_PATH.write_text(json.dumps(apps, ensure_ascii=False, indent=1), encoding="utf-8")
    logger.info("indexed {} apps", len(apps))
    return apps


def _scan_start_apps() -> list[dict[str, str]]:
    """`Get-StartApps` lists every app pinned into the Start Menu: desktop, UWP, Store — with a launchable AppID."""
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW, check=False).stdout
        data = json.loads(out) if out.strip() else []
        if isinstance(data, dict):
            data = [data]
    except Exception as e:  # noqa: BLE001
        logger.warning("Get-StartApps failed: {}", e)
        data = []
    apps: list[dict[str, str]] = []
    seen: set[str] = set()
    for d in data:
        n, i = d.get("Name"), d.get("AppID")
        if n and i and n.lower() not in seen:
            seen.add(n.lower())
            apps.append({"name": n, "id": i})

    # Also scan .lnk shortcuts (catches apps not surfaced by Get-StartApps).
    for root in (
        Path(os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs")),
        Path(os.path.expandvars(r"%AppData%\Microsoft\Windows\Start Menu\Programs")),
    ):
        if not root.exists():
            continue
        for lnk in root.rglob("*.lnk"):
            n = lnk.stem
            if n.lower() in seen or n.lower().startswith(("uninstall", "readme", "help")):
                continue
            seen.add(n.lower())
            apps.append({"name": n, "id": str(lnk)})
    return apps


MATCH_MIN = 70.0  # below this nothing is launched
_FILLER = {"the", "a", "an", "and", "for", "of", "with", "to", "app", "application", "program"}
_NOT_THE_APP = {"uninstall", "help", "manual", "manuals", "documentation", "docs", "faq", "faqs", "readme", "website", "support", "notes"}


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s.lower()).split())


def match_score(said: str, name: str) -> float:
    """How well a spoken name fits an installed app's name, 0–100.

    Deliberately not a general fuzzy score. The old one (rapidfuzz WRatio >= 60) rewards any shared run of letters, so
    on this machine "Gmail" opened Honkai Star Rail (…r*ail*), "Reddit" a video *edit*or, "Netflix" the News app,
    "Slack" and "Zoom" the Zoom *un*installer and "Telegram" Steam: 22 wrong launches in 122 spoken names. What counts:
      - the same name, with or without its spaces ("one drive" / OneDrive, "whats app");
      - every word said is a word of the name, or begins one, or is a longer piece of one ("honkai", "star rail",
        "mongo", "torrent") — less a little for what the name says beyond that, and a lot for an app's uninstaller,
        help or documentation, so "zoom" is Zoom and "7 zip" the file manager;
      - a slip of the tongue or of the recogniser: a word or the whole name off by a letter or two ("discrod",
        "calculater", "genshin impect").
    """
    q, n = _norm(said), _norm(name)
    if not q or not n:
        return 0.0
    if q == n or q.replace(" ", "") == n.replace(" ", ""):
        return 100.0
    qw = [w for w in q.split() if w not in _FILLER] or q.split()
    nw = n.split()
    penalty = min(12, 3 * max(0, len(nw) - len(qw))) + (15 if any(w in _NOT_THE_APP for w in nw) and not any(w in _NOT_THE_APP for w in qw) else 0)

    def hit(w: str) -> float:
        best = 0.0
        for word in nw:
            if w == word:
                return 100.0
            if len(w) >= 4 and word.startswith(w):
                best = max(best, 92.0)
            elif len(w) >= 5 and w in word:
                best = max(best, 86.0)
            elif len(w) >= 4:
                best = max(best, fuzz.ratio(w, word))
        return best

    hits = [hit(w) for w in qw]
    words = min(hits) - penalty if min(hits) >= 85 else 0.0
    whole = fuzz.ratio(q, n) if len(q.split()) == len(nw) else 0.0  # the same number of words: one of them misheard
    joined = fuzz.ratio(q.replace(" ", ""), n.replace(" ", ""))  # "honkai starrail"
    return max(words, whole if whole >= 85 else 0.0, joined - 1 if joined >= 90 else 0.0)


def resolve_app(name: str) -> tuple[str, str, float] | None:
    """Return (display_name, launch_target, score) for the installed app that answers to this name, or None."""
    q = name.strip().lower()
    if q in ALIASES:
        target = ALIASES[q]
        if target in DIRECT:
            return (q.title(), target, 100.0)
        q = target.lower()
    apps = [a for a in _load_index() if not _is_self(a["name"])]  # never a candidate: see open_app
    if not apps:
        return None
    score, best = max(((match_score(q, a["name"]), a) for a in apps), key=lambda sa: (sa[0], -len(sa[1]["name"])))
    return (best["name"], best["id"], score) if score >= MATCH_MIN else None


def _launch(target: str) -> None:
    if target in DIRECT:
        subprocess.Popen(DIRECT[target], creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        return
    if target.lower().endswith(".lnk") or os.path.exists(target):
        os.startfile(target)
        return
    # AppID from Get-StartApps → shell:AppsFolder works for UWP and desktop apps alike.
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{target}"], creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


@tool(summary="Open {name}")
def open_app(name: Annotated[str, Field(description="Application name as the user said it, e.g. 'Spotify', 'Chrome', 'settings'")]) -> str:
    """Launch an installed application, Store app, or Windows utility by name. Use search_files + open_path for files."""
    if _is_self(name):
        raise ToolError("That is you — J.A.R.V.I.S. is already running. Ask which application was meant.")
    r = resolve_app(name)
    site = browser.site_for(name)
    if site and not (r and (_norm(r[0]) + " ").startswith(_norm(name) + " ")):
        # "Open YouTube" / "Gmail" / "Reddit": a website — unless an app of that very name is installed (Spotify,
        # WhatsApp, Claude). The model sends these here as often as to open_url.
        browser._open(site[1])
        return f"Opened {site[0]} in the browser ({site[1]}) — there is no app of that name installed."
    if r is None:
        raise ToolError(f"No installed app matching '{name}'. If it is a website, open it with open_url.")
    display, target, score = r
    _launch(target)
    note = "" if score >= 90 else f" (matched from '{name}')"
    return f"Launched {display}{note}."


@tool(summary="Close {name}", confirm_prompt="Close {name}? Unsaved work may be lost.")
def close_app(name: Annotated[str, Field(description="Application name, e.g. 'Chrome'")]) -> str:
    """Close a running application gracefully (terminates all its processes)."""
    q = name.strip().lower()
    canon = ALIASES.get(q, name).lower()
    hints = {h.lower() for h in PROCESS_HINTS.get(canon, [])} | {q, canon, q.replace(" ", ""), canon.replace(" ", "")}
    killed: list[str] = []
    for p in psutil.process_iter(["name", "pid"]):
        pn = (p.info["name"] or "").lower().removesuffix(".exe")
        if pn and (pn in hints or any(fuzz.ratio(pn, h) >= 90 for h in hints)):
            try:
                p.terminate()
                killed.append(pn)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    if not killed:
        raise ToolError(f"'{name}' does not appear to be running.")
    return f"Closed {name} ({len(killed)} process{'es' if len(killed) != 1 else ''})."


@tool(summary="List installed apps")
def list_apps(filter: Annotated[str, Field(description="Optional substring to filter app names")] = "") -> list[str]:
    """List installed application names (optionally filtered). Use only if the user asks what is installed."""
    apps = _load_index()
    f = filter.lower()
    return sorted(a["name"] for a in apps if f in a["name"].lower())[:60]


def refresh_index() -> int:
    return len(_load_index(force=True))


def _debug() -> list[dict[str, Any]]:  # pragma: no cover
    return _load_index()
