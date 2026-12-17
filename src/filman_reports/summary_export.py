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
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .summary_service import build_poster_url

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
ACCENT_COLOR = (56, 189, 248)
WARN_COLOR = (248, 113, 113)
GEM_COLOR = (52, 211, 153)

# Logical card size. The image is rendered SCALE times larger and downsampled for smooth edges.
WIDTH, HEIGHT = 900, 1200
SCALE = 2
PAD = 48
FOOTER_LINE_Y = HEIGHT - 72

# Font families with Polish diacritics, in order of preference (regular, bold).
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


def _plural_pl(count: int, one: str, few: str, many: str) -> str:
    """Polish plural form for 1 / 2-4 / 5+ (with 12-14 exception)."""
    count = abs(int(count))
    if count == 1:
        return one
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return few
    return many


def _as_float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any, default: int = 0) -> int:
    number = _as_float(value)
    return default if number is None else int(number)


def _fmt(value: Any, digits: int = 1, suffix: str = "", default: str = "—") -> str:
    number = _as_float(value)
    return default if number is None else f"{number:.{digits}f}{suffix}"


def _first_entry(entries: Any) -> dict[str, Any] | None:
    if isinstance(entries, list) and entries and isinstance(entries[0], dict):
        return entries[0]
    return None


def _decade_label(start: int) -> str:
    if start % 100 == 0 or start >= 2000:
        return f"lata {start}."
    return f"lata {start % 100}."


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


@dataclass(frozen=True)
class _Kpi:
    label: str
    value: str
    sub: str
    color: tuple[int, int, int] = TEXT_COLOR


def _build_kpis(summary: dict[str, Any]) -> list[_Kpi]:
    basics = summary.get("basics") or {}
    ratings = summary.get("ratings") or {}
    cinema = summary.get("cinema") or {}
    genres = (summary.get("genres") or {}).get("most_watched")
    actors = ((((summary.get("people") or {}).get("group") or {}).get("actors") or {}).get("most_watched"))

    movies = _as_int(basics.get("movies_count"))
    series = _as_int(basics.get("series_count"))
    minutes = _as_float(basics.get("total_duration_minutes"))
    if minutes:
        hours = minutes / 60
        days = round(hours / 24)
        time_value = f"{hours:.1f} h"
        time_sub = f"≈ {days} {_plural_pl(days, 'dzień', 'dni', 'dni')} · tylko filmy" if days else "mniej niż doba · tylko filmy"
    else:
        time_value, time_sub = "—", "Brak danych o czasie"

    outings = _as_int(cinema.get("shared_outing_count"))
    top_genre = _first_entry(genres)
    top_actor = _first_entry(actors)

    def top_entry_kpi(label: str, entry: dict[str, Any] | None, empty_sub: str) -> _Kpi:
        if not entry:
            return _Kpi(label, "—", empty_sub)
        count = _as_int(entry.get("count"))
        return _Kpi(label, str(entry.get("name") or "—"), f"{count} {_plural_pl(count, 'tytuł', 'tytuły', 'tytułów')}")

    return [
        _Kpi(
            "WSPÓLNE TYTUŁY",
            str(_as_int(basics.get("total_count"))),
            f"{movies} {_plural_pl(movies, 'film', 'filmy', 'filmów')} · {series} {_plural_pl(series, 'serial', 'seriale', 'seriali')}",
        ),
        _Kpi(
            "ZGODNOŚĆ GUSTU",
            _fmt(ratings.get("agreement_pct"), 1, "%"),
            f"Ocenionych wspólnie: {_as_int(ratings.get('rated_count'))}",
            ACCENT_COLOR,
        ),
        _Kpi("CZAS FILMÓW", time_value, time_sub),
        _Kpi(
            "WSPÓLNE KINO",
            str(outings),
            f"{_fmt(cinema.get('pct'), 1, '%')} seansów w kinie",
            GEM_COLOR if outings else MUTED_COLOR,
        ),
        top_entry_kpi("TOP GATUNEK", top_genre, "Brak danych o gatunkach"),
        top_entry_kpi("TOP AKTOR", top_actor, "Brak danych o obsadzie"),
    ]


def _range_label(meta: dict[str, Any], basics: dict[str, Any]) -> str:
    date_from, date_to = meta.get("date_from"), meta.get("date_to")
    if date_from or date_to:
        return f"{date_from or 'początek'} – {date_to or 'dziś'}"
    first, last = basics.get("first_watch_date"), basics.get("last_watch_date")
    if first and last:
        return f"Cały okres ({first} – {last})"
    return "Cały okres"


def _format_item_rates(item: dict[str, Any], participants: list[str]) -> str:
    by_user = item.get("by_user") or {}
    rates = [(by_user.get(user) or {}).get("rate") for user in participants]
    if len(participants) > 4:
        known = [rate for rate in rates if rate is not None]
        return f"{min(known)}–{max(known)}" if known else "—"
    return "/".join(str(rate) if rate is not None else "—" for rate in rates)


def _featured_items(summary: dict[str, Any]) -> list[tuple[dict[str, Any], str]]:
    """Up to three titles: top shared, biggest rating gap, biggest hidden gem (padded with top titles)."""
    extremes = summary.get("extremes") or {}
    featured: list[tuple[dict[str, Any], str]] = []
    seen_ids: set[Any] = set()

    def add(item: dict[str, Any] | None, kind: str) -> None:
        if not item or len(featured) >= 3:
            return
        item_id = item.get("id")
        if item_id is not None and item_id in seen_ids:
            return
        seen_ids.add(item_id)
        featured.append((item, kind))

    for key, kind in (("top_3", "top"), ("biggest_disagreements_3", "disagreement"), ("hidden_gems", "gem")):
        add(_first_entry(extremes.get(key)), kind)
    for item in summary.get("titles") or []:
        add(item, "top")
    return featured


def _featured_caption(item: dict[str, Any], kind: str, participants: list[str]) -> str:
    rates = _format_item_rates(item, participants)
    if kind == "disagreement":
        return f"Rozrzut {_fmt(item.get('spread'), 0)} pkt ({rates})"
    if kind == "gem":
        return f"Wy {_fmt(item.get('avg_rate'), 1)} · Społ. {_fmt(item.get('community_rate'), 1)}"
    if _as_float(item.get("avg_rate")) is not None:
        return f"Śr. {_fmt(item.get('avg_rate'), 1)} ({rates})"
    return f"Oceny: {rates}"


# --------------------------------------------------------------------------- PNG: drawing


def _draw_header(canvas: _Canvas, meta: dict[str, Any], basics: dict[str, Any], participants: list[str]) -> None:
    max_width = WIDTH - 2 * PAD
    title_font = canvas.font(34, bold=True)
    sub_font = canvas.font(20)
    canvas.text((PAD, 44), canvas.fit(" × ".join(participants), title_font, max_width), title_font, TEXT_COLOR)
    subtitle = f"Podsumowanie wspólnych seansów  ·  {_range_label(meta, basics)}"
    canvas.text((PAD, 92), canvas.fit(subtitle, sub_font, max_width), sub_font, MUTED_COLOR)
    canvas.line((PAD, 132), (WIDTH - PAD, 132), BORDER_COLOR)


KPI_GRID_TOP = 160
KPI_GAP = 14
KPI_CARD_H = 132


def _draw_kpis(canvas: _Canvas, kpis: list[_Kpi]) -> int:
    """Draw the 3x2 KPI grid and return the y coordinate right below it."""
    card_w = (WIDTH - 2 * PAD - 2 * KPI_GAP) // 3
    inner = card_w - 36
    label_font = canvas.font(15)
    sub_font = canvas.font(15)
    for index, kpi in enumerate(kpis):
        x0 = PAD + (index % 3) * (card_w + KPI_GAP)
        y0 = KPI_GRID_TOP + (index // 3) * (KPI_CARD_H + KPI_GAP)
        canvas.rounded((x0, y0, x0 + card_w, y0 + KPI_CARD_H), 8, fill=SURFACE_COLOR, outline=BORDER_COLOR)
        canvas.text((x0 + 18, y0 + 18), kpi.label, label_font, MUTED_COLOR)
        value_font = canvas.fit_font(kpi.value, inner, (34, 28, 24, 20))
        canvas.text((x0 + 18, y0 + 44), canvas.fit(kpi.value, value_font, inner), value_font, kpi.color)
        canvas.text((x0 + 18, y0 + 92), canvas.fit(kpi.sub, sub_font, inner), sub_font, DIM_COLOR)
    rows = (len(kpis) + 2) // 3
    return KPI_GRID_TOP + rows * (KPI_CARD_H + KPI_GAP) - KPI_GAP


def _section_label(canvas: _Canvas, y: float, text: str) -> None:
    canvas.text((PAD, y), text, canvas.font(18, bold=True), MUTED_COLOR)


FEATURED_KINDS = {
    "top": ("Top wspólnie", ACCENT_COLOR),
    "disagreement": ("Największy rozrzut ocen", WARN_COLOR),
    "gem": ("Perełka vs Filmweb", GEM_COLOR),
}


def _draw_featured(
    canvas: _Canvas,
    featured: list[tuple[dict[str, Any], str]],
    posters: list[Image.Image | None],
    participants: list[str],
    top: int,
) -> int:
    """Draw the featured posters section starting at ``top``; return the y coordinate below it."""
    _section_label(canvas, top, "WYRÓŻNIONE TYTUŁY")
    slots, gap = 3, 18
    poster_w = (WIDTH - 2 * PAD - gap * (slots - 1)) // slots
    poster_h = 340
    y0 = top + 38
    small = canvas.font(15)
    small_bold = canvas.font(15, bold=True)

    if not featured:
        canvas.rounded((PAD, y0, WIDTH - PAD, y0 + 200), 8, fill=SURFACE_COLOR, outline=BORDER_COLOR)
        canvas.text((PAD + 24, y0 + 85), "Brak wspólnych tytułów w wybranym okresie.", canvas.font(20), DIM_COLOR)
        return y0 + 200

    for index, ((item, kind), poster) in enumerate(zip(featured, posters)):
        x0 = PAD + index * (poster_w + gap)
        if poster is not None:
            fitted = ImageOps.fit(
                poster,
                (poster_w * canvas.scale, poster_h * canvas.scale),
                Image.Resampling.LANCZOS,
                centering=(0.5, 0.35),
            )
            canvas.paste_rounded(fitted, (x0, y0), 6)
            canvas.rounded((x0, y0, x0 + poster_w, y0 + poster_h), 6, outline=BORDER_COLOR)
        else:
            canvas.rounded((x0, y0, x0 + poster_w, y0 + poster_h), 6, fill=SURFACE_2_COLOR, outline=BORDER_COLOR)
            canvas.text_centered(x0 + poster_w / 2, y0 + poster_h / 2 - 9, "Brak plakatu", small, DIM_COLOR)

        label, color = FEATURED_KINDS.get(kind, ("Tytuł", MUTED_COLOR))
        canvas.text((x0, y0 + poster_h + 10), canvas.fit(label, small, poster_w), small, color)
        canvas.text((x0, y0 + poster_h + 32), canvas.fit(item.get("title") or "", small_bold, poster_w), small_bold, TEXT_COLOR)
        caption = _featured_caption(item, kind, participants)
        canvas.text((x0, y0 + poster_h + 54), canvas.fit(caption, small, poster_w), small, MUTED_COLOR)
    return y0 + poster_h + 78


def _draw_release_years(canvas: _Canvas, summary: dict[str, Any], top: int) -> None:
    """Compact decade histogram of shared titles in the free band above the footer."""
    decades: Counter[int] = Counter()
    for item in summary.get("titles") or []:
        year = _as_int(item.get("year"), default=0)
        if year > 0:
            decades[(year // 10) * 10] += 1
    if not decades:
        return

    _section_label(canvas, top, "ROCZNIKI PREMIER")
    first, last = min(decades), max(decades)
    starts = list(range(first, last + 10, 10))
    peak = max(decades.values())
    area_left, area_right = PAD, WIDTH - PAD
    baseline = FOOTER_LINE_Y - 34
    max_bar = max(30, baseline - (top + 56))
    slot_w = (area_right - area_left) / len(starts)
    bar_w = min(54.0, slot_w * 0.62)
    value_font = canvas.font(13, bold=True)
    label_font = canvas.font(12)

    for index, start in enumerate(starts):
        count = decades.get(start, 0)
        cx = area_left + slot_w * (index + 0.5)
        bar_h = max(2.0, max_bar * count / peak) if count else 2.0
        color = ACCENT_COLOR if count else BORDER_COLOR
        canvas.rounded((cx - bar_w / 2, baseline - bar_h, cx + bar_w / 2, baseline), 3, fill=color)
        if count:
            canvas.text_centered(cx, baseline - bar_h - 18, count, value_font, TEXT_COLOR)
        canvas.text_centered(cx, baseline + 7, _decade_label(start), label_font, DIM_COLOR)


def _draw_footer(canvas: _Canvas, meta: dict[str, Any], participant_count: int) -> None:
    canvas.line((PAD, FOOTER_LINE_Y), (WIDTH - PAD, FOOTER_LINE_Y), BORDER_COLOR)
    font = canvas.font(15)
    canvas.text((PAD, HEIGHT - 50), f"filman-reports · wygenerowano {str(meta.get('generated_at') or '')[:10]}", font, DIM_COLOR)
    people = f"{participant_count} {_plural_pl(participant_count, 'osoba', 'osoby', 'osób')}"
    canvas.text((WIDTH - PAD - canvas.text_width(people, font), HEIGHT - 50), people, font, DIM_COLOR)


def export_png(
    summary: dict[str, Any],
    out_path: Path,
    poster_fetcher: Callable[[str], bytes | None] | None = None,
) -> Path:
    """Render a 900x1200 dark-theme PNG summary card using Pillow (drawn at 2x and downsampled)."""
    meta = summary.get("meta") or {}
    basics = summary.get("basics") or {}
    participants = [str(p) for p in (meta.get("participants") or [])] or ["Osoba A", "Osoba B"]

    canvas = _Canvas(WIDTH, HEIGHT, SCALE, BG_COLOR)
    _draw_header(canvas, meta, basics, participants)
    grid_bottom = _draw_kpis(canvas, _build_kpis(summary))

    featured = _featured_items(summary)
    posters = _fetch_posters([item for item, _ in featured], poster_fetcher)
    featured_bottom = _draw_featured(canvas, featured, posters, participants, top=grid_bottom + 30)

    _draw_release_years(canvas, summary, top=featured_bottom + 22)
    _draw_footer(canvas, meta, len(participants))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.finish().save(out_path, format="PNG")
    return out_path


def export_summary(
    summary: dict[str, Any],
    out_dir: str | Path = "output",
    poster_fetcher: Callable[[str], bytes | None] | None = None,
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
    png_path = export_png(summary, target_dir / f"{base_name}.png", poster_fetcher=poster_fetcher)
    return html_path, png_path
