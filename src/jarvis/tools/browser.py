"""Browser & web tools."""

from __future__ import annotations

import re
import webbrowser
from typing import Annotated, Literal
from urllib.parse import quote_plus

from pydantic import Field

from jarvis.tools.registry import ToolError, tool

SEARCH_ENGINES = {
    "google": "https://www.google.com/search?q={q}",
    "bing": "https://www.bing.com/search?q={q}",
    "duckduckgo": "https://duckduckgo.com/?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "github": "https://github.com/search?q={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "amazon": "https://www.amazon.in/s?k={q}",
    "maps": "https://www.google.com/maps/search/{q}",
}

# Websites people ask for by name: (what he calls it, address, the names it goes by). "Open YouTube" may reach either
# open_url or open_app — the model picks one or the other from run to run — and both look the name up here.
_SITES = (
    ("YouTube", "https://www.youtube.com", "youtube"),
    ("YouTube Music", "https://music.youtube.com", "youtube music"),
    ("Gmail", "https://mail.google.com", "gmail", "google mail"),
    ("Google", "https://www.google.com", "google"),
    ("Google Drive", "https://drive.google.com", "drive", "google drive"),
    ("Google Docs", "https://docs.google.com", "docs", "google docs"),
    ("Google Sheets", "https://sheets.google.com", "sheets", "google sheets"),
    ("Google Maps", "https://maps.google.com", "maps", "google maps"),
    ("Google Calendar", "https://calendar.google.com", "calendar", "google calendar"),
    ("Google Photos", "https://photos.google.com", "google photos"),
    ("Google Translate", "https://translate.google.com", "translate", "google translate"),
    ("Google Meet", "https://meet.google.com", "meet", "google meet"),
    ("GitHub", "https://github.com", "github"),
    ("Reddit", "https://www.reddit.com", "reddit"),
    ("X", "https://x.com", "x", "twitter"),
    ("Netflix", "https://www.netflix.com", "netflix"),
    ("Prime Video", "https://www.primevideo.com", "prime video", "amazon prime"),
    ("ChatGPT", "https://chatgpt.com", "chatgpt"),
    ("Claude", "https://claude.ai", "claude"),
    ("WhatsApp Web", "https://web.whatsapp.com", "whatsapp", "whatsapp web"),
    ("Spotify", "https://open.spotify.com", "spotify"),
    ("LinkedIn", "https://www.linkedin.com", "linkedin"),
    ("Instagram", "https://www.instagram.com", "instagram"),
    ("Facebook", "https://www.facebook.com", "facebook"),
    ("Twitch", "https://www.twitch.tv", "twitch"),
    ("Amazon", "https://www.amazon.in", "amazon"),
    ("Wikipedia", "https://www.wikipedia.org", "wikipedia"),
    ("Stack Overflow", "https://stackoverflow.com", "stack overflow"),
    ("Hacker News", "https://news.ycombinator.com", "hacker news"),
    ("Discord", "https://discord.com/app", "discord"),
    ("Telegram", "https://web.telegram.org", "telegram"),
    ("Notion", "https://www.notion.so", "notion"),
    ("Figma", "https://www.figma.com", "figma"),
    ("Canva", "https://www.canva.com", "canva"),
    ("Pinterest", "https://www.pinterest.com", "pinterest"),
    ("Hotstar", "https://www.hotstar.com", "hotstar", "jiohotstar"),
    ("Flipkart", "https://www.flipkart.com", "flipkart"),
)
# name with the spaces taken out → (label, address): speech recognition writes "you tube", "git hub", "chat gpt"
SITES: dict[str, tuple[str, str]] = {name.replace(" ", ""): (label, url) for label, url, *names in _SITES for name in names}
_SITE_NOISE = re.compile(r"\b(?:the|my|a|website|web ?site|site|web ?page|page|homepage|home ?page|dot ?com|app|on the web|online|in the browser)\b")


def site_for(name: str) -> tuple[str, str] | None:
    """A website asked for by name ("YouTube", "you tube", "the Gmail website", "youtube.com") → (label, address)."""
    key = name.strip().lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")
    key = re.sub(r"\.(?:com|org|net|tv|in|ai|so)$", "", key)
    key = _SITE_NOISE.sub(" ", re.sub(r"[^a-z0-9 ]+", " ", key))
    return SITES.get(key.replace(" ", ""))


def _open(url: str) -> None:
    webbrowser.open(url, new=2)


@tool(summary="Open {url}")
def open_url(url: Annotated[str, Field(description="Full URL, or a well-known site name like 'youtube', 'gmail', 'github'")]) -> str:
    """Open a website in the default browser."""
    said = url.strip()
    if not said:
        raise ToolError("No website given.")
    if "://" not in said and (site := site_for(said)):
        _open(site[1])
        return f"Opened {site[0]} ({site[1]})."
    if "://" in said or (" " not in said and "." in said):  # an address: "https://…", "example.org/page"
        target = said if "://" in said else f"https://{said}"
        _open(target)
        return f"Opened {target}."
    if " " not in said:  # one word that is no site he knows: most sites answer to their name
        target = f"https://www.{said.lower()}.com"
        _open(target)
        return f"Opened {target} — a guess from the name; say so if that is the wrong site."
    _open(SEARCH_ENGINES["google"].format(q=quote_plus(said)))  # "the bbc weather page": not an address — look for it
    return f"I know no site called '{said}', so I searched the web for it."


@tool(summary="Search web: {query}")
def web_search(
    query: Annotated[str, Field(description="What to search for")],
    engine: Annotated[Literal["google", "bing", "duckduckgo", "youtube", "github", "wikipedia", "amazon", "maps"], Field(description="Where to search")] = "google",
) -> str:
    """Open a web search for the query in the browser (Google by default; use engine='youtube' to search YouTube).
    Only when asked to search, look something up or find it online — it opens a browser tab and tells you nothing, so
    answer questions from your own knowledge instead of searching."""
    _open(SEARCH_ENGINES[engine].format(q=quote_plus(query)))
    return f"Searching {engine} for '{query}'."
