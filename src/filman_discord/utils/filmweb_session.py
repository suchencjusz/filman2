"""Pure helpers for the Filmweb session commands (no hikari imports, unit-testable)."""

from __future__ import annotations

import datetime

# Only this Discord account may paste Filmweb session cookies.
FILMWEB_COOKIE_ADMIN_DISCORD_ID = 321309474667233284

COLOUR_OK = 0x2ECC71
COLOUR_ALERT = 0xE74C3C
COLOUR_WARN = 0xFFC200

REASON_TEXT = {
    "not_configured": "brak ciastka — wklej je komendą `/admin filmweb_cookies`",
    "session_expired": "sesja wygasła — zaloguj się w przeglądarce i wklej nowe ciastka",
    "refresh_failed": "Filmweb odrzucił odświeżenie tokenu (błąd po stronie Filmwebu?)",
    "network": "brak połączenia z Filmwebem",
}


def is_cookie_admin(discord_user_id) -> bool:
    try:
        return int(discord_user_id) == FILMWEB_COOKIE_ADMIN_DISCORD_ID
    except (TypeError, ValueError):
        return False


def _discord_timestamp(value, style: str = "R") -> str | None:
    """Render an ISO datetime as a Discord timestamp tag (``<t:unix:R>``)."""
    if not value:
        return None
    if isinstance(value, str):
        try:
            value = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime.datetime):
        return None
    # Naive datetimes come from the server in its local time zone.
    return f"<t:{int(value.timestamp())}:{style}>"


def format_session_status(data: dict) -> tuple[int, str, list[tuple[str, str]]]:
    """Return ``(colour, title, fields)`` describing a ``/filmweb/session/status`` payload."""
    data = data or {}
    fields: list[tuple[str, str]] = []

    if data.get("valid"):
        colour, title = COLOUR_OK, "✅ Sesja Filmweb ważna"
        account = data.get("account_name") or "?"
        if data.get("account_id"):
            account += f" (id {data['account_id']})"
        fields.append(("Konto", account))
        token_expiry = _discord_timestamp(data.get("jwt_expires_at"))
        if token_expiry:
            fields.append(("Token (JWT) ważny do", f"{token_expiry} — odnawiany automatycznie"))
    elif not data.get("configured"):
        colour, title = COLOUR_WARN, "⚠️ Brak sesji Filmweb"
        fields.append(("Powód", REASON_TEXT["not_configured"]))
    else:
        colour, title = COLOUR_ALERT, "❌ Sesja Filmweb nieważna"
        reason = data.get("reason") or "unknown"
        fields.append(("Powód", REASON_TEXT.get(reason, f"`{reason}`")))

    cookie_updated = _discord_timestamp(data.get("cookie_updated_at"))
    if cookie_updated:
        fields.append(("Ciastko ustawione", cookie_updated))

    fields.append(
        (
            "Do czego to służy",
            "pełna historia ocen (ponad 100 ostatnich) — konto musi być znajomym śledzonych osób",
        )
    )
    return colour, title, fields
