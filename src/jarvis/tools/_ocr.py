"""Finding text that is visibly on screen — the second way to locate "the Subscribe button" (tools/inputs.py).

UI Automation (tools/_uia.py) is the first: exact, and it knows what is a button. But a web page in a Chromium browser
is only described to assistive tools in some states (measured with Opera GX: sometimes the whole page, usually nothing
below the window frame, and none of the documented ways of asking reliably switches it on), and games and canvas apps
describe nothing at all. Text that can be read off the window can always be found:

  1. a picture of the window itself (PrintWindow — not of the screen, so Jarvis' own HUD and anything overlapping it are
     not in it, and it works while the window is partly covered);
  2. Windows' built-in text recognition (Windows.Media.Ocr, on this machine, nothing leaves it), run through a small
     PowerShell script because Python has no binding for it without an extra package. The picture is read in
     overlapping tiles: given a whole 2900 × 1800 window the recogniser skips small print such as a 13 px button
     label, given a part of it the same label is read (measured — see `TILE`);
  3. the words asked for, found in the recognised lines (`find` — pure, tested without a screen).

It only finds what is written: an icon without a label has no text to find.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from loguru import logger
from rapidfuzz import fuzz

from jarvis.config import DATA_DIR

_SCRIPT = r"""
param([string]$Images)  # the picture files, separated by |
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait() | Out-Null; $t.Result }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) { throw 'no text recognition language is installed' }
$all = foreach ($image in ($Images -split '\|')) {
  $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($image)) ([Windows.Storage.StorageFile])
  $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
  $stream.Dispose()
  $lines = foreach ($line in @($result.Lines)) {
    $words = foreach ($w in @($line.Words)) { $r = $w.BoundingRect; [pscustomobject]@{ t = $w.Text; x = [int]$r.X; y = [int]$r.Y; w = [int]$r.Width; h = [int]$r.Height } }
    [pscustomobject]@{ words = @($words) }
  }
  [pscustomobject]@{ lines = @($lines) }
}
ConvertTo-Json -InputObject @($all) -Depth 6 -Compress
"""
MATCH_MIN = 80.0
TILE = (1500, 620)  # the size of the parts the picture is read in …
OVERLAP = (220, 140)  # … and how much neighbours share, so that no label is cut in two in every tile it touches
_FILLER = frozenset({"the", "a", "an", "on", "in", "at", "of", "to", "that", "this", "which", "one", "says", "saying", "labelled", "labeled", "called", "named", "marked", "with", "for", "my"})
_KIND_WORDS = frozenset({"button", "link", "tab", "menu", "option", "checkbox", "box", "field", "bar", "input", "icon", "item", "dropdown", "entry", "text"})


@dataclass(frozen=True)
class Word:
    text: str
    rect: tuple[int, int, int, int]  # left, top, right, bottom — screen pixels


@dataclass(frozen=True)
class Found:
    text: str  # as it is written on screen
    rect: tuple[int, int, int, int]
    count: int  # how many places fit equally well (the first, top-most, is this one)

    @property
    def centre(self) -> tuple[int, int]:
        return (self.rect[0] + self.rect[2]) // 2, (self.rect[1] + self.rect[3]) // 2


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s.lower()).split())


def find(lines: list[list[Word]], target: str) -> Found | None:
    """The place where the words asked for are written. A label that says just that ("Subscribe") beats the same
    words inside a sentence; a slightly misread word still counts."""
    said = [w for w in _norm(target).split() if w not in _FILLER]
    if not said:
        return None
    plain = [w for w in said if w not in _KIND_WORDS] or said  # "the subscribe button" is written "Subscribe"
    hits: list[tuple[float, Found]] = []
    for line in lines:
        # the words that count, with their place in the line: "Add to cart" is asked for as "add cart" (little words dropped)
        kept = [(i, t) for i, t in enumerate(_norm(w.text) for w in line) if t and t not in _FILLER]
        for words in (said, plain) if plain != said else (said,):
            n = len(words)
            for k in range(len(kept) - n + 1):
                span = kept[k : k + n]
                score = min(100.0 if a == b else fuzz.ratio(a, b) for a, (_i, b) in zip(words, span, strict=True))
                if score < MATCH_MIN:
                    continue
                score -= min(12, 2 * (len(kept) - n))  # part of a longer line: less likely to be the control itself
                found = line[span[0][0] : span[-1][0] + 1]
                box = (min(w.rect[0] for w in found), min(w.rect[1] for w in found), max(w.rect[2] for w in found), max(w.rect[3] for w in found))
                hits.append((score, Found(" ".join(w.text for w in found), box, 1)))
    if not hits:
        return None
    best = max(score for score, _f in hits)
    top: list[Found] = []
    for _score, f in sorted((h for h in hits if h[0] >= best - 2), key=lambda h: (h[1].rect[1] // 12, h[1].rect[0])):  # reading order
        if not any(_same_place(f.rect, g.rect) for g in top):  # read twice, in two overlapping tiles
            top.append(f)
    return Found(top[0].text, top[0].rect, len(top))


def _same_place(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    """Two boxes that mostly cover each other — the same words, seen in two tiles (one may have them cut short)."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return False
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h >= 0.5 * max(1, smaller)


def _script_path() -> Path:
    path = DATA_DIR / "ocr.ps1"
    with contextlib.suppress(OSError):
        if not path.exists() or path.read_text(encoding="utf-8") != _SCRIPT:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(_SCRIPT, encoding="utf-8")
    return path


def _picture(hwnd: int):
    """The window as it draws itself → (PIL image, the window's top-left corner on screen), or None."""
    import win32gui
    import win32ui
    from PIL import Image

    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    w, h = right - left, bottom - top
    if w < 20 or h < 20:
        return None
    wdc = win32gui.GetWindowDC(hwnd)
    try:
        mfc = win32ui.CreateDCFromHandle(wdc)
        mem = mfc.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(mfc, w, h)
        mem.SelectObject(bmp)
        ok = ctypes.windll.user32.PrintWindow(hwnd, mem.GetSafeHdc(), 2)  # 2 = PW_RENDERFULLCONTENT: also GPU-drawn windows (browsers)
        img = Image.frombuffer("RGB", (w, h), bmp.GetBitmapBits(True), "raw", "BGRX", 0, 1).copy() if ok else None
        mem.DeleteDC()
        mfc.DeleteDC()
        win32gui.DeleteObject(bmp.GetHandle())
    finally:
        win32gui.ReleaseDC(hwnd, wdc)
    return (img, (left, top)) if img is not None else None


def _tiles(size: tuple[int, int]) -> list[tuple[int, int, int, int]]:
    """Overlapping boxes that cover a picture of this size."""

    def cuts(total: int, tile: int, overlap: int) -> list[tuple[int, int]]:
        if total <= tile:
            return [(0, total)]
        n = -(-(total - overlap) // (tile - overlap))  # ceil
        step = (total - tile) / (n - 1)
        return [(round(i * step), round(i * step) + tile) for i in range(n)]

    return [(x0, y0, x1, y1) for y0, y1 in cuts(size[1], TILE[1], OVERLAP[1]) for x0, x1 in cuts(size[0], TILE[0], OVERLAP[0])]


def recognise(images: list[Path]) -> list[list[list[tuple[str, int, int, int, int]]]]:
    """Text recognition on picture files, one PowerShell process for all of them → per picture, lines of
    (text, x, y, width, height). Empty lists if it cannot be done."""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(_script_path()), "-Images", "|".join(str(p) for p in images)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=subprocess.CREATE_NO_WINDOW, check=False,
        )
        if r.returncode != 0:
            logger.debug("text recognition failed: {}", r.stderr.strip()[:300])
            return [[] for _ in images]
        data = json.loads(r.stdout, strict=False) if r.stdout.strip() else []  # (strict=False: a misread glyph may be a control character)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        logger.debug("text recognition failed: {}", e)
        return [[] for _ in images]
    out = []
    for picture in data:
        lines = []
        for line in (picture or {}).get("lines") or []:
            words = [(str(w["t"]), int(w["x"]), int(w["y"]), int(w["w"]), int(w["h"])) for w in (line or {}).get("words") or []]
            if words:
                lines.append(words)
        out.append(lines)
    return out + [[] for _ in range(len(images) - len(out))]


def read(hwnd: int) -> list[list[Word]]:
    """Every line of text visible in this window, words with their place on screen. Empty if it cannot be read."""
    from jarvis.tools._uia import per_monitor_dpi

    per_monitor_dpi()
    t0 = time.perf_counter()
    shot = _picture(hwnd)
    if shot is None:
        return []
    img, (ox, oy) = shot
    boxes = _tiles(img.size)
    folder = Path(tempfile.mkdtemp(prefix="jarvis-ocr-"))
    try:
        files = []
        for i, box in enumerate(boxes):
            files.append(folder / f"{i}.bmp")
            img.crop(box).save(files[-1])
        results = recognise(files)
    finally:
        for f in folder.glob("*"):
            with contextlib.suppress(OSError):
                f.unlink()
        with contextlib.suppress(OSError):
            folder.rmdir()
    lines: list[list[Word]] = []
    for (x0, y0, _x1, _y1), tile_lines in zip(boxes, results, strict=True):
        for words in tile_lines:
            lines.append([Word(t, (ox + x0 + x, oy + y0 + y, ox + x0 + x + w, oy + y0 + y + h)) for t, x, y, w, h in words])
    logger.debug("text recognition: {} lines from {} tiles in {:.0f} ms", len(lines), len(boxes), (time.perf_counter() - t0) * 1000)
    return lines
