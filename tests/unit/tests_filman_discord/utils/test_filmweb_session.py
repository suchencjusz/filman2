import datetime

from filman_discord.utils.filmweb_session import (
    COLOUR_ALERT,
    COLOUR_OK,
    COLOUR_WARN,
    FILMWEB_COOKIE_ADMIN_DISCORD_ID,
    format_session_status,
    is_cookie_admin,
)


def test_only_the_configured_account_is_cookie_admin():
    assert FILMWEB_COOKIE_ADMIN_DISCORD_ID == 321309474667233284
    assert is_cookie_admin(321309474667233284) is True
    assert is_cookie_admin("321309474667233284") is True
    assert is_cookie_admin(123) is False
    assert is_cookie_admin(None) is False


def test_valid_session_shows_account_and_token_expiry():
    expires = datetime.datetime(2027, 1, 1, 12, 0, tzinfo=datetime.timezone.utc)
    colour, title, fields = format_session_status(
        {
            "configured": True,
            "valid": True,
            "account_name": "test_account",
            "account_id": 1234,
            "jwt_expires_at": expires.isoformat(),
            "cookie_updated_at": "2026-12-18T10:00:00",
        }
    )
    assert colour == COLOUR_OK
    assert "ważna" in title
    by_name = dict(fields)
    assert by_name["Konto"] == "test_account (id 1234)"
    assert f"<t:{int(expires.timestamp())}:R>" in by_name["Token (JWT) ważny do"]
    assert by_name["Ciastko ustawione"].startswith("<t:")


def test_missing_and_expired_sessions_explain_what_to_do():
    colour, title, fields = format_session_status({"configured": False, "valid": False, "reason": "not_configured"})
    assert colour == COLOUR_WARN
    assert "/admin filmweb_cookies" in dict(fields)["Powód"]

    colour, title, fields = format_session_status({"configured": True, "valid": False, "reason": "session_expired"})
    assert colour == COLOUR_ALERT
    assert "wygasła" in dict(fields)["Powód"]

    _, _, fields = format_session_status({"configured": True, "valid": False, "reason": "weird"})
    assert dict(fields)["Powód"] == "`weird`"
