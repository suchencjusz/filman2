"""HTML and simplified PNG report exporters for watched-together summaries."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any, Callable

import requests
from PIL import Image, ImageDraw, ImageFont

from .summary_service import build_poster_url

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


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip()).strip("_")
    return cleaned or "report"


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _truncate(text: str, max_chars: int) -> str:
    return text if len(text) <= max_chars else text[: max_chars - 1] + "…"


def _plural_pl(count: int, one: str, few: str, many: str) -> str:
    """Polish plural form for 1 / 2-4 / 5+ (with 12-14 exception)."""
    count = abs(int(count))
    if count == 1:
        return one
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return few
    return many


def _fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> str:
    """Trim text to fit ``max_width`` pixels, adding an ellipsis when needed."""
    text = str(text or "")
    bbox = draw.textbbox((0, 0), text, font=font)
    if bbox[2] - bbox[0] <= max_width:
        return text
    ellipsis = "…"
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        candidate = text[:mid].rstrip() + ellipsis
        box = draw.textbbox((0, 0), candidate, font=font)
        if box[2] - box[0] <= max_width:
            low = mid
        else:
            high = mid - 1
    return text[:low].rstrip() + ellipsis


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
            if not raw:
                return None
            return Image.open(io.BytesIO(raw)).convert("RGB")
        resp = requests.get(resolved_url, timeout=timeout)
        if resp.status_code != 200 or not resp.content:
            return None
        return Image.open(io.BytesIO(resp.content)).convert("RGB")
    except Exception:
        return None


def export_html(summary: dict[str, Any], out_path: Path) -> Path:
    """Render standalone analytical HTML report from summary dictionary."""
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    payload = json.dumps(summary, ensure_ascii=False).replace("</", "<\\/")
    html = template.replace("__REPORT_DATA__", payload)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    return out_path


def _format_item_rates(item: dict[str, Any], participants: list[str]) -> str:
    by_user = item.get("by_user") or {}
    values = []
    for user in participants:
        rate = (by_user.get(user) or {}).get("rate")
        values.append(str(rate) if rate is not None else "—")
    return ":".join(values)


def _featured_items(summary: dict[str, Any], participants: list[str]) -> list[tuple[dict[str, Any], str]]:
    extremes = summary.get("extremes") or {}
    featured: list[tuple[dict[str, Any], str]] = []
    seen_ids: set[Any] = set()

    def add(item: dict[str, Any] | None, kind: str) -> None:
        if not item or item.get("id") in seen_ids or len(featured) >= 3:
            return
        seen_ids.add(item.get("id"))
        featured.append((item, kind))

    top_items = extremes.get("top_3") or []
    disagreements = extremes.get("biggest_disagreements_3") or []
    gems = extremes.get("hidden_gems") or []
    add(top_items[0] if top_items else None, "top")
    add(disagreements[0] if disagreements else None, "disagreement")
    add(gems[0] if gems else None, "gem")
    for item in summary.get("titles") or []:
        if len(featured) >= 3:
            break
        add(item, "top")
    return featured


def _featured_caption(item: dict[str, Any], kind: str, participants: list[str]) -> str:
    rates = _format_item_rates(item, participants)
    if kind == "disagreement":
        return f"Δ {item.get('spread', '—')} pkt ({rates})"
    if kind == "gem":
        return f"Wy {item.get('avg_rate', '—')} · Społ {item.get('community_rate', '—')}"
    avg = item.get("avg_rate")
    return f"Śr. {avg:.1f} ({rates})" if isinstance(avg, (int, float)) else f"Oceny: {rates}"



def export_png(
    summary: dict[str, Any],
    out_path: Path,
    poster_fetcher: Callable[[str], bytes | None] | None = None,
) -> Path:
    """Render 900x1200 dark-theme PNG summary card using Pillow."""
    W, H = 900, 1200
    img = Image.new("RGB", (W, H), BG_COLOR)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(34, bold=True)
    f_sub = _load_font(20)
    f_sec = _load_font(18, bold=True)
    f_kpi_lbl = _load_font(15)
    f_kpi_val = _load_font(34, bold=True)
    f_kpi_sub = _load_font(15)
    f_small = _load_font(15)

    meta = summary.get("meta", {})
    basics = summary.get("basics", {})
    ratings = summary.get("ratings", {})
    cinema = summary.get("cinema", {})
    genres = (summary.get("genres") or {}).get("most_watched") or []
    people = ((((summary.get("people") or {}).get("group") or {}).get("actors") or {}).get("most_watched")) or []
    participants = list(meta.get("participants") or [])
    if not participants:
        participants = ["Osoba A", "Osoba B"]
    header_title = _fit_text(draw, " × ".join(participants), f_title, W - 96)
    d_from = meta.get("date_from")
    d_to = meta.get("date_to")
    range_str = f"{d_from or 'początek'} -> {d_to or 'dziś'}" if (d_from or d_to) else "Cały okres"

    # Header
    pad = 48
    draw.text((pad, 44), header_title, fill=TEXT_COLOR, font=f_title)
    draw.text(
        (pad, 92),
        _fit_text(draw, f"Podsumowanie wspólnych seansów  ·  {range_str}", f_sub, W - 96),
        fill=MUTED_COLOR,
        font=f_sub,
    )
    draw.line([(pad, 132), (W - pad, 132)], fill=BORDER_COLOR, width=1)

    # 6 KPI cards in a 3x2 grid
    minutes = basics.get("total_duration_minutes")
    if minutes:
        hours = minutes / 60
        time_value = f"{hours:.1f} h"
        time_sub = f"{hours / 24:.1f} dnia · {basics.get('series_count', 0)} seriali"
    else:
        time_value = "—"
        time_sub = "Brak danych o czasie"

    films_plural = _plural_pl(basics.get("movies_count", 0), "film", "filmy", "filmów")
    shared_outings = cinema.get("shared_outing_count", 0)
    top_genre = genres[0] if genres else None
    top_actor = people[0] if people else None

    metrics = [
        (
            "WSPÓLNE TYTUŁY",
            str(basics.get("total_count", 0)),
            f"{basics.get('movies_count', 0)} {films_plural} · {basics.get('series_count', 0)} seriali",
            TEXT_COLOR,
        ),
        (
            "ZGODNOŚĆ GUSTU",
            f"{ratings.get('agreement_pct', 0.0):.1f}%",
            f"Ocenionych wspólnie: {ratings.get('rated_count', 0)}",
            ACCENT_COLOR,
        ),
        (
            "CZAS FILMÓW",
            time_value,
            time_sub,
            TEXT_COLOR,
        ),
        (
            "WSPÓLNE KINO",
            str(shared_outings),
            f"{cinema.get('pct', 0.0):.1f}% seansów oznaczonych jako kinowe",
            GEM_COLOR if shared_outings else MUTED_COLOR,
        ),
        (
            "TOP GATUNEK",
            top_genre["name"] if top_genre else "—",
            f"{top_genre['count']} {_plural_pl(top_genre['count'], 'tytuł', 'tytuły', 'tytułów')}"
            if top_genre
            else "Brak danych o gatunkach",
            TEXT_COLOR,
        ),
        (
            "TOP AKTOR",
            top_actor["name"] if top_actor else "—",
            f"{top_actor['count']} {_plural_pl(top_actor['count'], 'tytuł', 'tytuły', 'tytułów')}"
            if top_actor
            else "Brak danych o obsadzie",
            TEXT_COLOR,
        ),
    ]

    card_gap = 14
    card_w = (W - 2 * pad - 2 * card_gap) // 3
    card_h = 132
    grid_top = 160
    for idx, (label, value, sub, value_color) in enumerate(metrics):
        col = idx % 3
        row = idx // 3
        x0 = pad + col * (card_w + card_gap)
        y0 = grid_top + row * (card_h + card_gap)
        draw.rounded_rectangle(
            [x0, y0, x0 + card_w, y0 + card_h],
            radius=8,
            fill=SURFACE_COLOR,
            outline=BORDER_COLOR,
            width=1,
        )
        draw.text((x0 + 18, y0 + 18), label, fill=MUTED_COLOR, font=f_kpi_lbl)
        draw.text(
            (x0 + 18, y0 + 44),
            _fit_text(draw, value, f_kpi_val, card_w - 36),
            fill=value_color,
            font=f_kpi_val,
        )
        draw.text(
            (x0 + 18, y0 + 92),
            _fit_text(draw, sub, f_kpi_sub, card_w - 36),
            fill=DIM_COLOR,
            font=f_kpi_sub,
        )


    # Featured posters: top shared, biggest rating gap, biggest hidden gem
    featured = _featured_items(summary, participants)
    posters_top_y = grid_top + 2 * (card_h + card_gap) + 30
    draw.text((pad, posters_top_y), "WYRÓŻNIONE TYTUŁY", fill=MUTED_COLOR, font=f_sec)

    slot_count = 3
    gap = 18
    poster_w = (W - 2 * pad - gap * (slot_count - 1)) // slot_count
    poster_h = int(poster_w * 1.42)
    py0 = posters_top_y + 38

    if not featured:
        draw.rounded_rectangle(
            [pad, py0, W - pad, py0 + 260],
            radius=8,
            fill=SURFACE_COLOR,
            outline=BORDER_COLOR,
            width=1,
        )
        draw.text(
            (pad + 24, py0 + 115),
            "Brak wspólnych tytułów w wybranym okresie.",
            fill=DIM_COLOR,
            font=f_sub,
        )
    else:
        kind_labels = {
            "top": "Top wspólnie",
            "disagreement": "Największy rozjazd",
            "gem": "Perełka vs Filmweb",
        }
        for index, (item, kind) in enumerate(featured):
            px0 = pad + index * (poster_w + gap)
            poster = _fetch_poster_image(item.get("poster_url"), fetcher=poster_fetcher)
            if poster is not None:
                resized = poster.resize((poster_w, poster_h), Image.Resampling.LANCZOS)
                img.paste(resized, (px0, py0))
                draw.rectangle([px0, py0, px0 + poster_w, py0 + poster_h], outline=BORDER_COLOR, width=1)
            else:
                draw.rounded_rectangle(
                    [px0, py0, px0 + poster_w, py0 + poster_h],
                    radius=6,
                    fill=SURFACE_2_COLOR,
                    outline=BORDER_COLOR,
                    width=1,
                )
                draw.text(
                    (px0 + 14, py0 + poster_h // 2 - 10),
                    "Brak plakatu",
                    fill=DIM_COLOR,
                    font=f_small,
                )

            draw.text(
                (px0, py0 + poster_h + 10),
                kind_labels.get(kind, "Tytuł"),
                fill=ACCENT_COLOR if kind == "top" else MUTED_COLOR,
                font=f_small,
            )
            draw.text(
                (px0, py0 + poster_h + 32),
                _fit_text(draw, str(item.get("title", "")), f_small, poster_w),
                fill=TEXT_COLOR,
                font=f_small,
            )
            draw.text(
                (px0, py0 + poster_h + 54),
                _fit_text(draw, _featured_caption(item, kind, participants), f_small, poster_w),
                fill=MUTED_COLOR,
                font=f_small,
            )

    # Footer
    draw.line([(pad, H - 72), (W - pad, H - 72)], fill=BORDER_COLOR, width=1)
    draw.text(
        (pad, H - 50),
        f"filman-reports · wygenerowano {str(meta.get('generated_at', ''))[:10]}",
        fill=DIM_COLOR,
        font=f_small,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG")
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

