"""Opening things by name: which installed app a spoken name means, and when it is a website instead.

The app list here is made up — common Windows programs plus the kinds of name that used to cause wrong launches (a
loose fuzzy match made "Gmail" open a game whose name ends in "…ail", "Reddit" a video *edit*or, "Zoom" its own
uninstaller). Nothing is launched: the last step of open_app / open_url is replaced by a recorder.

    uv run python tests/test_apps_and_sites.py        or, with the dev extra:   uv run --extra dev pytest
"""

import sys

import _isolate  # noqa: F401  (first: keeps the test away from the real settings files)

from jarvis.tools import apps, browser
from jarvis.tools.registry import ToolError

INSTALLED = [
    "Calculator", "Notepad", "Paint", "Photos", "Camera", "Clock", "Weather", "News", "Terminal", "Word", "Excel", "PowerPoint", "Outlook", "OneNote", "OneDrive",
    "Google Chrome", "Microsoft Edge", "Firefox", "Opera GX Browser", "Spotify", "Discord", "Steam", "Steam Support Center", "WhatsApp", "Claude", "Prime Video",
    "Visual Studio Code", "Visual Studio Installer", "Git Bash", "Git GUI", "Node.js", "Node.js documentation", "Uninstall Node.js", "Python 3.14", "Python 3.14 Manuals",
    "Python 3.10 Module Docs (64-bit)", "Zoom Workplace", "Uninstall Zoom Workplace", "7-Zip File Manager", "7-Zip Help", "Media Player", "Windows Media Player Legacy",
    "Microsoft Store", "Microsoft To Do", "Click to Do", "Microsoft Clipchamp", "Movie Maker: Video Editor", "Stellar Rail", "Live captions", "Character Map",
    "Defragment and Optimize Drives", "Recovery Drive", "Install Additional Tools for Node.js", "MongoDB Compass", "Windows Defender Firewall with Advanced Security",
    "Computer Management", "Run", "Game Bar", "Epic Games Launcher", "Riot Client", "Wallpaper Engine", "Armoury Crate", "Qbittorrent", "Roblox", "Roblox Studio",
    "Task Manager", "Control Panel", "File Explorer", "Snipping Tool", "Sticky Notes", "Solitaire & Casual Games", "MyASUS", "JARVIS",
]
apps._load_index = lambda force=False: [{"name": n, "id": f"id:{n}"} for n in INSTALLED]
DONE: list[str] = []
apps._launch = lambda target: DONE.append(f"app:{target.removeprefix('id:')}")
browser._open = lambda url: DONE.append(f"web:{url}")

# (said, the app it must be — None = nothing installed answers to that name)
APPS = [
    ("calculator", "Calculator"), ("chrome", "Google Chrome"), ("opera", "Opera GX Browser"), ("steam", "Steam"), ("word", "Word"), ("power point", "PowerPoint"),
    ("one note", "OneNote"), ("one drive", "OneDrive"), ("whats app", "WhatsApp"), ("note pad", "Notepad"), ("vs code", "Visual Studio Code"), ("zoom", "Zoom Workplace"),
    ("node", "Node.js"), ("python", "Python 3.14"), ("7 zip", "7-Zip File Manager"), ("git bash", "Git Bash"), ("media player", "Media Player"), ("to do", "Microsoft To Do"),
    ("store", "Microsoft Store"), ("clipchamp", "Microsoft Clipchamp"), ("stellar", "Stellar Rail"), ("rail", "Stellar Rail"), ("epic games", "Epic Games Launcher"),
    ("epic", "Epic Games Launcher"), ("riot", "Riot Client"), ("mongo", "MongoDB Compass"), ("torrent", "Qbittorrent"), ("my asus", "MyASUS"), ("roblox", "Roblox"),
    ("solitaire", "Solitaire & Casual Games"), ("armory crate", "Armoury Crate"),
    # a slip of the tongue or of the recogniser
    ("spotifi", "Spotify"), ("discrod", "Discord"), ("exel", "Excel"), ("chrom", "Google Chrome"), ("calculater", "Calculator"), ("wallpaper engin", "Wallpaper Engine"),
    ("stellar rial", "Stellar Rail"),
    # not installed: nothing may be launched in their place
    ("gmail", None), ("reddit", None), ("netflix", None), ("github", None), ("instagram", None), ("chatgpt", None), ("twitter", None), ("amazon", None), ("twitch", None),
    ("youtube", None), ("google drive", None), ("photoshop", None), ("minecraft", None), ("slack", None), ("telegram", None), ("vlc", None), ("teams", None), ("notion", None),
    ("hacker news", None), ("the weather forecast", None), ("fortnite", None), ("gta", None), ("wikipedia", None), ("facebook", None),
]
# (what open_app is asked for, what must have happened)
OPEN_APP = [
    ("youtube", "web:https://www.youtube.com"), ("You Tube", "web:https://www.youtube.com"), ("gmail", "web:https://mail.google.com"), ("reddit", "web:https://www.reddit.com"),
    ("netflix", "web:https://www.netflix.com"), ("github", "web:https://github.com"), ("google drive", "web:https://drive.google.com"), ("drive", "web:https://drive.google.com"),
    ("docs", "web:https://docs.google.com"), ("chat gpt", "web:https://chatgpt.com"), ("telegram", "web:https://web.telegram.org"),
    ("spotify", "app:Spotify"), ("whatsapp", "app:WhatsApp"), ("claude", "app:Claude"), ("prime video", "app:Prime Video"), ("discord", "app:Discord"),  # the installed app wins
    ("calculator", "app:Calculator"), ("zoom", "app:Zoom Workplace"),
    ("photoshop", None), ("minecraft", None), ("jarvis", None),  # nothing — and never a second copy of himself
]
OPEN_URL = [
    ("youtube", "web:https://www.youtube.com"), ("the Gmail website", "web:https://mail.google.com"), ("youtube.com", "web:https://www.youtube.com"),
    ("https://example.org/page", "web:https://example.org/page"), ("example.org", "web:https://example.org"), ("bbc", "web:https://www.bbc.com"),
    ("the bbc weather page", "web:https://www.google.com/search?q=the+bbc+weather+page"),
]


def failures() -> list[str]:
    out = []
    for said, want in APPS:
        r = apps.resolve_app(said)
        got = r[0] if r else None
        if got != want:
            out.append(f"resolve_app({said!r}) -> {got!r}   (wanted {want!r})")
    for said, want in OPEN_APP:
        DONE.clear()
        try:
            apps.open_app(said)
        except ToolError:
            pass
        if (DONE[-1] if DONE else None) != want:
            out.append(f"open_app({said!r}) did {DONE or 'nothing'}   (wanted {want})")
    for said, want in OPEN_URL:
        DONE.clear()
        browser.open_url(said)
        if (DONE[-1] if DONE else None) != want:
            out.append(f"open_url({said!r}) did {DONE or 'nothing'}   (wanted {want})")
    return out


def test_apps_and_sites() -> None:
    assert not failures()


def test_a_refusal_points_to_the_web() -> None:
    """An app that is not installed and no site he knows: the model is told what to try next."""
    try:
        apps.open_app("photoshop")
    except ToolError as e:
        assert "open_url" in str(e)
    else:
        raise AssertionError("open_app launched something for an app that is not installed")


if __name__ == "__main__":
    bad = failures()
    print("\n".join(bad))
    total = len(APPS) + len(OPEN_APP) + len(OPEN_URL)
    print(f"{total - len(bad)}/{total} names as expected")
    sys.exit(1 if bad else 0)
