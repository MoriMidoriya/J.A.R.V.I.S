"""Live context for the model: slow-changing facts go into the system prompt (`build_stable_context`: date, machine,
remembered facts), fast-changing ones are prepended to each user message as a bracketed line (`build_context`: time,
battery, active window, pending reminders) — keeping the system prompt byte-identical so the prompt cache hits."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

import psutil
from loguru import logger

# Providers can register extra context lines. `stable=True` providers go into the system prompt (slow-changing,
# e.g. remembered facts); the rest are appended to each user message (fast-changing, e.g. pending reminders).
_providers: list[Callable[[], str | None]] = []
_stable_providers: list[Callable[[], str | None]] = []


def register_context_provider(fn: Callable[[], str | None], *, stable: bool = False) -> None:
    (_stable_providers if stable else _providers).append(fn)


def day_part(now: datetime | None = None) -> str:
    h = (now or datetime.now()).hour
    if 5 <= h < 12:
        return "morning"
    if 12 <= h < 17:
        return "afternoon"
    if 17 <= h < 22:
        return "evening"
    return "night"


def active_window_title() -> str | None:
    try:
        import pygetwindow as gw

        w = gw.getActiveWindow()
        title = w.title if w else None
        return title.strip() if title else None
    except Exception:  # noqa: BLE001
        return None


def battery_line() -> str | None:
    b = psutil.sensors_battery()
    if not b:
        return None
    state = "charging" if b.power_plugged else "on battery"
    return f"Battery {int(b.percent)}% ({state})"


def build_stable_context() -> str:
    """Slow-changing facts → system prompt (keeps the LLM prompt cache valid across turns)."""
    now = datetime.now()
    lines = [f"- Today: {now.strftime('%A %d %B %Y')}", "- Machine: Windows 11 laptop (ASUS ROG Zephyrus G14)"]
    for p in _stable_providers:
        try:
            if s := p():
                lines.append(s)
        except Exception:  # noqa: BLE001
            logger.exception("stable context provider failed")
    return "\n".join(lines)


def build_context(window: bool = True) -> str:
    """Fast-changing facts → prepended to the user message each turn.

    `window=False` leaves the active-window title out: it matters for commands ("close this", "what am I looking
    at?") but in small talk the model cannot resist commenting on whatever is on screen, and in the stored history
    it is stale anyway."""
    now = datetime.now()
    parts = [f"{now.strftime('%H:%M')} {day_part(now)}"]
    if bl := battery_line():
        parts.append(bl.lower())
    if window and (title := active_window_title()):
        parts.append(f"active window: {title[:100]}")
    for p in _providers:
        try:
            if s := p():
                parts.append(s)
        except Exception:  # noqa: BLE001
            logger.exception("context provider failed")
    return "; ".join(parts)
