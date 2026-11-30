"""HTML and simplified PNG report exporters for watched-together summaries."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any, Callable

import requests
from PIL import Image, ImageDraw, ImageFont

from filman_crawler.summary_service import build_poster_url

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


def export_png(
    summary: dict[str, Any],
    out_path: Path,
    poster_fetcher: Callable[[str], bytes | None] | None = None,
) -> Path:
    """Render 900x1200 simplified dark-theme PNG summary card using Pillow."""
    W, H = 900, 1200
    img = Image.new("RGB", (W, H), BG_COLOR)
    draw = ImageDraw.Draw(img)

    f_title = _load_font(34, bold=True)
    f_sub = _load_font(20)
    f_sec = _load_font(18, bold=True)
    f_kpi_lbl = _load_font(16)
    f_kpi_val = _load_font(38, bold=True)
    f_kpi_sub = _load_font(16)
    f_small = _load_font(15)

    meta = summary.get("meta", {})
    basics = summary.get("basics", {})
    ratings = summary.get("ratings", {})
    extremes = summary.get("extremes", {})

    participants = list(meta.get("participants") or [])
    if not participants:
        participants = ["Osoba A", "Osoba B"]
    header_title = _truncate(" × ".join(participants), 42)
    d_from = meta.get("date_from")
    d_to = meta.get("date_to")
    range_str = f"{d_from or 'początek'} -> {d_to or 'dziś'}" if (d_from or d_to) else "Cały okres"

    # Header
    pad = 48
    draw.text((pad, 44), header_title, fill=TEXT_COLOR, font=f_title)
    draw.text((pad, 92), f"Podsumowanie wspólnych seansów  ·  {range_str}", fill=MUTED_COLOR, font=f_sub)
    draw.line([(pad, 132), (W - pad, 132)], fill=BORDER_COLOR, width=1)

    # 4 Main Metrics (2x2 grid)
    bias = ratings.get("bias", {})
    pearson_r = ratings.get("pearson_r")
    pearson_str = f"r = {pearson_r:.2f}" if pearson_r is not None else "r = —"
    harsher = bias.get("harsher_person")
    harsher_by = bias.get("harsher_by", 0.0)
    bias_sub = f"Surowszy: {harsher} (-{harsher_by:.2f})" if harsher else "Brak różnicy średnich"

    def _format_item_rates(item: dict[str, Any]) -> str:
        by_user = item.get("by_user") or {}
        vals = [str(by_user.get(u, {}).get("rate") or "—") for u in participants]
        return ":".join(vals)

    disagreements = extremes.get("biggest_disagreements_3") or []
    if disagreements:
        top_dis = disagreements[0]
        dis_val = f"Δ {top_dis.get('spread', 0)} pkt"
        dis_sub = _truncate(
            f"{top_dis.get('title', '')} ({_format_item_rates(top_dis)})", 34
        )
    else:
        dis_val = "—"
        dis_sub = "Brak ocenionych tytułów"

    metrics = [
        (
            "WSPÓLNE TYTUŁY",
            str(basics.get("total_count", 0)),
            f"{basics.get('movies_count', 0)} filmów · {basics.get('series_count', 0)} seriali",
            TEXT_COLOR,
        ),
        (
            "ZGODNOŚĆ GUSTU",
            f"{ratings.get('agreement_pct', 0.0):.1f}%",
            f"Ocenionych wspólnie: {ratings.get('rated_count', 0)}",
            ACCENT_COLOR,
        ),
        (
            "KORELACJA / BIAS",
            pearson_str,
            _truncate(bias_sub, 34),
            TEXT_COLOR,
        ),
        (
            "NAJWIĘKSZY ROZJAZD",
            dis_val,
            dis_sub,
            WARN_COLOR if disagreements else MUTED_COLOR,
        ),
    ]

    card_w = (W - 2 * pad - 20) // 2
    card_h = 160
    grid_top = 160
    for idx, (lbl, val, sub, val_color) in enumerate(metrics):
        col = idx % 2
        row = idx // 2
        x0 = pad + col * (card_w + 20)
        y0 = grid_top + row * (card_h + 20)
        draw.rounded_rectangle(
            [x0, y0, x0 + card_w, y0 + card_h],
            radius=8,
            fill=SURFACE_COLOR,
            outline=BORDER_COLOR,
            width=1,
        )
        draw.text((x0 + 22, y0 + 20), lbl, fill=MUTED_COLOR, font=f_kpi_lbl)
        draw.text((x0 + 22, y0 + 54), val, fill=val_color, font=f_kpi_val)
        draw.text((x0 + 22, y0 + 114), sub, fill=DIM_COLOR, font=f_kpi_sub)

    # Top Posters Section (3-4 top titles)
    posters_top_y = grid_top + 2 * (card_h + 20) + 28
    draw.text((pad, posters_top_y), "NAJWYŻEJ OCENIONE WSPÓLNE TYTUŁY", fill=MUTED_COLOR, font=f_sec)

    top_items = list(extremes.get("top_3") or [])
    if len(top_items) < 4:
        seen_ids = {t.get("id") for t in top_items}
        for t in summary.get("titles", []):
            if t.get("id") not in seen_ids and len(top_items) < 4:
                top_items.append(t)
                seen_ids.add(t.get("id"))
    top_items = top_items[:4]

    slot_count = max(len(top_items), 3)
    gap = 18
    poster_w = (W - 2 * pad - gap * (slot_count - 1)) // slot_count
    poster_h = int(poster_w * 1.45)
    py0 = posters_top_y + 38

    if not top_items:
        draw.rounded_rectangle(
            [pad, py0, W - pad, py0 + 260],
            radius=8,
            fill=SURFACE_COLOR,
            outline=BORDER_COLOR,
            width=1,
        )
        draw.text((pad + 24, py0 + 115), "Brak tytułów w wybranym okresie.", fill=DIM_COLOR, font=f_sub)
    else:
        for i, item in enumerate(top_items):
            px0 = pad + i * (poster_w + gap)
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
                draw.text((px0 + 14, py0 + poster_h // 2 - 10), "Brak plakatu", fill=DIM_COLOR, font=f_small)

            title_txt = _truncate(str(item.get("title", "")), 20)
            avg_r = item.get("avg_rate")
            score_txt = (
                _truncate(f"Śr. {avg_r:.1f} ({_format_item_rates(item)})", 24)
                if avg_r is not None
                else "Bez oceny"
            )
            draw.text((px0, py0 + poster_h + 10), title_txt, fill=TEXT_COLOR, font=f_small)
            draw.text((px0, py0 + poster_h + 32), score_txt, fill=MUTED_COLOR, font=f_small)

    # Footer
    draw.line([(pad, H - 72), (W - pad, H - 72)], fill=BORDER_COLOR, width=1)
    draw.text(
        (pad, H - 50),
        f"filman-crawler · wygenerowano {str(meta.get('generated_at', ''))[:10]}",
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
