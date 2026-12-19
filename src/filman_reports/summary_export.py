"""HTML and PNG report exporters for watched-together summaries."""

from __future__ import annotations

import io
import json
import logging
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .summary_highlights import featured_titles, number, plural, range_label
from .summary_service import build_poster_url

_plural_pl = plural

logger = logging.getLogger(__name__)

TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "summary_report.html"

# Dark zinc/slate palette matching summary_report.html
BG_COLOR = (9, 9, 11)
SURFACE_COLOR = (17, 17, 19)
SURFACE_2_COLOR = (24, 24, 27)
BORDER_COLOR = (39, 39, 42)
TEXT_COLOR = (228, 228, 231)
MUTED_COLOR = (161, 161, 170)
DIM_COLOR = (113, 113, 122)
ACCENT_COLOR = (255, 194, 0)          # the bot's yellow, 0xFFC200
WARN_COLOR = (248, 113, 113)
GEM_COLOR = (52, 211, 153)
# One colour per participant; none of them is the accent yellow.
USER_COLORS = ((56, 189, 248), (244, 114, 182), (52, 211, 153), (167, 139, 250), (251, 146, 60))

# Logical card size, landscape so Discord keeps it readable inside an embed. The image is
# rendered SCALE times larger and downsampled for smooth edges.
WIDTH, HEIGHT = 1000, 744
SCALE = 2
PAD = 40
POSTER_W, POSTER_H, POSTER_GAP = 230, 330, 60
CARDS_TOP = 144
STATS_TOP = 636

# The card's typeface ships with the code (SIL OFL, see fonts/OFL.txt), so it looks the same everywhere.
_BUNDLED_FONTS = Path(__file__).resolve().parent / "fonts"
_BUNDLED_FAMILY = ("Montserrat-Medium.otf", "Montserrat-Bold.otf")
# System fallbacks with Polish diacritics, in order of preference (regular, bold).
_FONT_FAMILIES = (
    ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),  # installed as ttf-dejavu in the Alpine images
    ("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"),
    ("OpenSans-Regular.ttf", "OpenSans-Bold.ttf"),
)
_FONT_ROOTS = (
    "/usr/share/fonts",
    "/usr/local/share/fonts",
    "/Library/Fonts",
    "/System/Library/Fonts/Supplemental",
    str(Path.home() / ".fonts"),
    str(Path.home() / ".local/share/fonts"),
)


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip()).strip("_")
    return cleaned or "report"


@lru_cache(maxsize=2)
def _find_font_file(bold: bool) -> str | None:
    bundled = _BUNDLED_FONTS / _BUNDLED_FAMILY[1 if bold else 0]
    if bundled.is_file():
        return str(bundled)
    for family in _FONT_FAMILIES:
        name = family[1] if bold else family[0]
        for root in _FONT_ROOTS:
            base = Path(root)
            if base.is_dir():
                for path in base.rglob(name):
                    return str(path)
    return None


@lru_cache(maxsize=64)
def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = _find_font_file(bold)
    if path:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            pass
    logger.warning("No TrueType font with Polish glyphs found; the PNG may show missing characters.")
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _as_float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any, default: int = 0) -> int:
    number = _as_float(value)
    return default if number is None else int(number)


class _Canvas:
    """Drawing helper working in logical (WIDTH x HEIGHT) coordinates on a supersampled image."""

    def __init__(self, width: int, height: int, scale: int, background: tuple[int, int, int]) -> None:
        self.size = (width, height)
        self.scale = scale
        self.image = Image.new("RGB", (width * scale, height * scale), background)
        self.draw = ImageDraw.Draw(self.image)

    def _s(self, value: float) -> int:
        return int(round(value * self.scale))

    def font(self, size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        return _load_font(self._s(size), bold)

    def text_width(self, text: str, font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> float:
        left, _, right, _ = self.draw.textbbox((0, 0), text, font=font)
        return (right - left) / self.scale

    def text(self, xy: tuple[float, float], text: Any, font: Any, fill: tuple[int, int, int]) -> None:
        self.draw.text((self._s(xy[0]), self._s(xy[1])), str(text), fill=fill, font=font)

    def text_centered(self, cx: float, y: float, text: Any, font: Any, fill: tuple[int, int, int]) -> None:
        text = str(text)
        self.text((cx - self.text_width(text, font) / 2, y), text, font, fill)

    def fit(self, text: Any, font: Any, max_width: float) -> str:
        """Trim text to fit ``max_width`` logical pixels, adding an ellipsis when needed."""
        text = str(text or "")
        if self.text_width(text, font) <= max_width:
            return text
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if self.text_width(text[:mid].rstrip() + "…", font) <= max_width:
                low = mid
            else:
                high = mid - 1
        return text[:low].rstrip() + "…"

    def fit_font(self, text: str, max_width: float, sizes: tuple[int, ...], bold: bool = True):
        """Largest font from ``sizes`` (descending) in which ``text`` fits; the smallest otherwise."""
        for size in sizes:
            font = self.font(size, bold)
            if self.text_width(text, font) <= max_width:
                return font
        return self.font(sizes[-1], bold)

    def line(self, start: tuple[float, float], end: tuple[float, float], fill: tuple[int, int, int]) -> None:
        self.draw.line(
            [(self._s(start[0]), self._s(start[1])), (self._s(end[0]), self._s(end[1]))],
            fill=fill,
            width=max(1, self._s(1)),
        )

    def rect(self, box: tuple[float, float, float, float], fill=None, outline=None) -> None:
        self.draw.rectangle([self._s(v) for v in box], fill=fill, outline=outline, width=max(1, self._s(1)))

    def rounded(self, box: tuple[float, float, float, float], radius: float, fill=None, outline=None) -> None:
        self.draw.rounded_rectangle(
            [self._s(v) for v in box], radius=self._s(radius), fill=fill, outline=outline, width=max(1, self._s(1))
        )

    def circle(self, center: tuple[float, float], radius: float, fill: tuple[int, int, int]) -> None:
        cx, cy = center
        self.draw.ellipse([self._s(v) for v in (cx - radius, cy - radius, cx + radius, cy + radius)], fill=fill)

    def paste_circle(self, picture: Image.Image, xy: tuple[float, float], diameter: float) -> None:
        fitted = ImageOps.fit(picture, (self._s(diameter), self._s(diameter)), Image.Resampling.LANCZOS)
        mask = Image.new("L", fitted.size, 0)
        ImageDraw.Draw(mask).ellipse([0, 0, fitted.size[0] - 1, fitted.size[1] - 1], fill=255)
        self.image.paste(fitted, (self._s(xy[0]), self._s(xy[1])), mask)

    def wrap(self, text: str, font, max_width: float, max_lines: int) -> list[str]:
        """Break ``text`` into at most ``max_lines`` lines; the last one gets the ellipsis."""
        words, lines = str(text).split(), []
        while words and len(lines) < max_lines - 1:
            line = words[0]
            index = 1
            while index < len(words) and self.text_width(f"{line} {words[index]}", font) <= max_width:
                line = f"{line} {words[index]}"
                index += 1
            lines.append(self.fit(line, font, max_width))
            words = words[index:]
        if words:
            lines.append(self.fit(" ".join(words), font, max_width))
        return lines

    def paste_rounded(self, picture: Image.Image, xy: tuple[float, float], radius: float) -> None:
        mask = Image.new("L", picture.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            [0, 0, picture.size[0] - 1, picture.size[1] - 1], radius=self._s(radius), fill=255
        )
        self.image.paste(picture, (self._s(xy[0]), self._s(xy[1])), mask)

    def finish(self) -> Image.Image:
        return self.image.resize(self.size, Image.Resampling.LANCZOS)


def _fetch_poster_image(
    url: str | None,
    timeout: float = 5.0,
    fetcher: Callable[[str], bytes | None] | None = None,
) -> Image.Image | None:
    resolved_url = build_poster_url(url)
    if not resolved_url:
        return None
    try:
        if fetcher is not None:
            raw = fetcher(resolved_url)
        else:
            resp = requests.get(resolved_url, timeout=timeout)
            raw = resp.content if resp.status_code == 200 else None
        if not raw:
            return None
        return Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception as exc:  # network and decoding errors must never break the report
        logger.warning("Could not load poster %s: %s", resolved_url, exc)
        return None


def _fetch_posters(
    items: list[dict[str, Any]],
    poster_fetcher: Callable[[str], bytes | None] | None,
) -> list[Image.Image | None]:
    """Download all featured posters concurrently, preserving order."""
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=len(items)) as pool:
        return list(pool.map(lambda item: _fetch_poster_image(item.get("poster_url"), fetcher=poster_fetcher), items))


def export_html(summary: dict[str, Any], out_path: Path) -> Path:
    """Render standalone analytical HTML report from summary dictionary."""
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    payload = json.dumps(summary, ensure_ascii=False).replace("</", "<\\/")
    html = template.replace("__REPORT_DATA__", payload)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    return out_path


# --------------------------------------------------------------------------- PNG: data


# --------------------------------------------------------------------------- PNG: drawing


def _fetch_avatar(url: str | None, fetcher: Callable[[str], bytes | None] | None) -> Image.Image | None:
    """Discord avatars are used as given: the poster URL rewriting does not apply to them."""
    if not url:
        return None
    try:
        if fetcher is not None:
            raw = fetcher(url)
        else:
            resp = requests.get(url, timeout=5.0)
            raw = resp.content if resp.status_code == 200 else None
        return Image.open(io.BytesIO(raw)).convert("RGB") if raw else None
    except Exception as exc:  # a missing avatar must never break the report
        logger.warning("Could not load avatar: %s", exc)
        return None


def _draw_backdrop(canvas: _Canvas, poster: Image.Image | None) -> None:
    """A dimmed, blurred version of the best title's poster behind everything."""
    if poster is None:
        return
    size = canvas.image.size
    backdrop = ImageOps.fit(poster, size, Image.Resampling.BILINEAR)
    backdrop = backdrop.filter(ImageFilter.GaussianBlur(26 * canvas.scale))
    canvas.image.paste(Image.blend(backdrop, Image.new("RGB", size, BG_COLOR), 0.8))


def _draw_header(
    canvas: _Canvas, meta: dict[str, Any], participants: list[str], avatars: list[Image.Image | None]
) -> None:
    canvas.rect((0, 0, WIDTH, 8), fill=ACCENT_COLOR)
    count = len(participants)
    slot = (WIDTH - 2 * PAD) / count
    stacked = count > 3          # many people: name under the avatar, so it has the whole slot
    size = 52 if stacked else 64
    top = 18 if stacked else 34
    name_width = slot - 8 if stacked else slot - size - 24
    for index, name in enumerate(participants):
        x = PAD + index * slot
        avatar_x = x + (slot - size) / 2 if stacked else x
        color = USER_COLORS[index % len(USER_COLORS)]
        canvas.circle((avatar_x + size / 2, top + size / 2), size / 2, fill=color)
        if avatars[index] is not None:
            canvas.paste_circle(avatars[index], (avatar_x + 3, top + 3), size - 6)
        else:
            initial = canvas.font(28, bold=True)
            canvas.text_centered(avatar_x + size / 2, top + size / 2 - 17, name[:1].upper(), initial, BG_COLOR)
        font = canvas.fit_font(name, name_width, (22, 20, 18) if stacked else (32, 28, 24, 22))
        label = canvas.fit(name, font, name_width)
        if stacked:
            canvas.text_centered(x + slot / 2, top + size + 3, label, font, TEXT_COLOR)
        else:
            canvas.text((x + size + 12, top + size / 2 - 19), label, font, TEXT_COLOR)

    subtitle = f"Wspólne seanse  ·  {range_label(meta)}"
    canvas.text((PAD, 112), subtitle, canvas.font(18), MUTED_COLOR)


FEATURED_KINDS = {
    "top": ("Najwyżej oceniony", ACCENT_COLOR),
    "disagreement": ("Największa różnica", WARN_COLOR),
    "gem": ("Ukryta perełka", GEM_COLOR),
    "runner_up": ("Też wysoko", ACCENT_COLOR),
    "shared": ("Wspólny seans", MUTED_COLOR),
}


def _draw_ratings(canvas: _Canvas, item: dict[str, Any], participants: list[str], x: float, y: float) -> None:
    """One badge per participant, in their colour."""
    count = len(participants)
    width = min(52.0, (POSTER_W - 4 * (count - 1)) / count)
    left = x + (POSTER_W - (count * width + 4 * (count - 1))) / 2
    font = canvas.font(20, bold=True)
    by_user = item.get("by_user") or {}
    for index, user in enumerate(participants):
        rate = (by_user.get(user) or {}).get("rate")
        bx = left + index * (width + 4)
        canvas.rounded((bx, y, bx + width, y + 32), 8, fill=USER_COLORS[index % len(USER_COLORS)])
        canvas.text_centered(bx + width / 2, y + 5, "—" if rate is None else rate, font, BG_COLOR)


def _draw_featured(
    canvas: _Canvas,
    featured: list[tuple[dict[str, Any], str]],
    posters: list[Image.Image | None],
    participants: list[str],
) -> None:
    if not featured:
        message = "Brak wspólnych tytułów w tym okresie"
        canvas.text_centered(WIDTH / 2, 340, message, canvas.font(24), MUTED_COLOR)
        return

    used = len(featured) * POSTER_W + (len(featured) - 1) * POSTER_GAP
    column = POSTER_W + POSTER_GAP - 16          # captions may be a little wider than the poster
    for index, ((item, kind), poster) in enumerate(zip(featured, posters)):
        x = (WIDTH - used) / 2 + index * (POSTER_W + POSTER_GAP)
        center = x + POSTER_W / 2
        box = (x, CARDS_TOP, x + POSTER_W, CARDS_TOP + POSTER_H)
        canvas.rounded(box, 14, fill=SURFACE_2_COLOR, outline=BORDER_COLOR)
        if poster is not None:
            fitted = ImageOps.fit(poster, (canvas._s(POSTER_W), canvas._s(POSTER_H)), Image.Resampling.LANCZOS)
            canvas.paste_rounded(fitted, (x, CARDS_TOP), 14)
        else:
            canvas.text_centered(center, CARDS_TOP + 152, "Brak plakatu", canvas.font(18), DIM_COLOR)

        label, color = FEATURED_KINDS[kind]
        canvas.text_centered(center, 486, label.upper(), canvas.font(15, bold=True), color)
        title_font = canvas.font(19, bold=True)
        title = str(item.get("title") or "(brak tytułu)")
        lines = canvas.wrap(title, title_font, column, 2)
        for row, line in enumerate(lines):
            canvas.text_centered(center, 510 + row * 25, line, title_font, TEXT_COLOR)
        _draw_ratings(canvas, item, participants, x, 566)
        community = _as_float(item.get("community_rate"))
        if community is not None:
            text = f"społeczność {number(community)}"
            canvas.text_centered(center, 604, text, canvas.font(15), MUTED_COLOR)


def _draw_stats(canvas: _Canvas, summary: dict[str, Any]) -> None:
    """Three tiles: the number on top, its caption below, so neither has to be cut."""
    basics = summary.get("basics") or {}
    total = _as_int(basics.get("total_count"))
    hours = round((_as_float(basics.get("total_duration_minutes")) or 0) / 60)
    outings = _as_int((summary.get("cinema") or {}).get("shared_outing_count"))
    stats = (
        (str(total), plural(total, "wspólny tytuł", "wspólne tytuły", "wspólnych tytułów")),
        (str(hours) if hours else "—", f"{plural(hours, 'godzina', 'godziny', 'godzin')} filmów"),
        (str(outings), f"{plural(outings, 'wspólne wyjście', 'wspólne wyjścia', 'wspólnych wyjść')} do kina"),
    )
    gap = 16
    width = (WIDTH - 2 * PAD - 2 * gap) / 3
    for index, (value, label) in enumerate(stats):
        x = PAD + index * (width + gap)
        canvas.rounded((x, STATS_TOP, x + width, STATS_TOP + 84), 14, fill=SURFACE_COLOR, outline=BORDER_COLOR)
        value_font = canvas.fit_font(value, width - 24, (36, 30, 24))
        canvas.text_centered(x + width / 2, STATS_TOP + 8, value, value_font, ACCENT_COLOR)
        label_font = canvas.fit_font(label, width - 24, (17, 15, 13), bold=False)
        canvas.text_centered(x + width / 2, STATS_TOP + 54, label, label_font, TEXT_COLOR)


def export_png(
    summary: dict[str, Any],
    out_path: Path,
    poster_fetcher: Callable[[str], bytes | None] | None = None,
    avatar_urls: dict[str, str] | None = None,
) -> Path:
    """Render the landscape summary card with Pillow (drawn at 2x and downsampled)."""
    meta = summary.get("meta") or {}
    participants = [str(p) for p in (meta.get("participants") or [])][: len(USER_COLORS)] or ["Osoba A", "Osoba B"]

    canvas = _Canvas(WIDTH, HEIGHT, SCALE, BG_COLOR)
    featured = featured_titles(summary)
    posters = _fetch_posters([item for item, _ in featured], poster_fetcher)
    avatars = [_fetch_avatar((avatar_urls or {}).get(name), poster_fetcher) for name in participants]

    _draw_backdrop(canvas, next((poster for poster in posters if poster is not None), None))
    _draw_header(canvas, meta, participants, avatars)
    _draw_featured(canvas, featured, posters, participants)
    _draw_stats(canvas, summary)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.finish().save(out_path, format="PNG")
    return out_path


def export_summary(
    summary: dict[str, Any],
    out_dir: str | Path = "output",
    poster_fetcher: Callable[[str], bytes | None] | None = None,
    avatar_urls: dict[str, str] | None = None,
) -> tuple[Path, Path]:
    """Export both HTML and PNG reports to out_dir and return (html_path, png_path)."""
    target_dir = Path(out_dir)
    meta = summary.get("meta", {})
    participants = list(meta.get("participants") or [])
    if participants:
        slug_part = "_".join(_slugify(str(p)) for p in participants[:4])
        if len(participants) > 4:
            slug_part += f"_plus{len(participants) - 4}"
    else:
        slug_part = "group"
    stamp = str(meta.get("generated_at", ""))[:10] or "report"
    base_name = f"summary_{slug_part}_{stamp}"

    html_path = export_html(summary, target_dir / f"{base_name}.html")
    png_path = export_png(
        summary, target_dir / f"{base_name}.png", poster_fetcher=poster_fetcher, avatar_urls=avatar_urls
    )
    return html_path, png_path
