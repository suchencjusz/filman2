import base64
import json
import logging
from unittest.mock import MagicMock

import pytest
import requests

from filman_crawler.tasks import filmweb_auth
from filman_crawler.tasks.filmweb_auth import (
    FILMWEB_API,
    FilmwebAuth,
    FilmwebAuthError,
    fetch_all_votes,
    get_filmweb_auth,
    remember_me_from_env,
)
from filman_crawler.tasks.utils import FilmWebRateLimiter

REMEMBER_ME = "fake-remember-me-cookie-value"
FAKE_USER_ID = 1234567
NOW = 1_800_000_000.0


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def make_jwt(user_id=FAKE_USER_ID, exp=NOW + 900, iat=NOW) -> str:
    payload = {"iat": iat, "exp": exp}
    if user_id is not None:
        payload["userId"] = user_id
    return f"{_b64({'alg': 'HS256'})}.{_b64(payload)}.fake-signature"


def make_response(status=200, payload=None):
    response = MagicMock(status_code=status)
    response.headers = {}
    response.json.return_value = payload if payload is not None else {}
    response.text = json.dumps(payload) if payload is not None else ""
    return response


class FakeFilmwebSession:
    """Minimal ``requests.Session`` stand-in with a real cookie jar."""

    def __init__(self, routes):
        self.cookies = requests.cookies.RequestsCookieJar()
        self.routes = routes
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        handler = self.routes[(method, url.split("?")[0])]
        return handler(self, kwargs)


def jwt_ok(token=None):
    def handler(session, kwargs):
        session.cookies.set("JWT", token or make_jwt(), domain="www.filmweb.pl", path="/")
        session.cookies.set("XSRF-TOKEN", "fake-xsrf", domain="www.filmweb.pl", path="/")
        return make_response(200)

    return handler


def logged_info_ok(session, kwargs):
    return make_response(200, {"id": FAKE_USER_ID, "name": "test_account", "email": "x@example.invalid"})


@pytest.fixture(autouse=True)
def no_rate_limit(monkeypatch):
    monkeypatch.setattr(
        "filman_crawler.tasks.utils._filmweb_rate_limiter",
        FilmWebRateLimiter(min_interval=0, sleep=lambda _s: None),
    )


def make_auth(routes, clock=lambda: NOW):
    session = FakeFilmwebSession(routes)
    auth = FilmwebAuth(REMEMBER_ME, headers={"User-Agent": "ua", "Cookie": "a=b", "Host": "x"}, session=session, clock=clock)
    return auth, session


# -- configuration ---------------------------------------------------------------


@pytest.mark.parametrize(
    "environ, expected",
    [
        ({"FILMWEB_REMEMBER_ME_COOKIE": REMEMBER_ME}, REMEMBER_ME),
        ({"FILMWEB_REMEMBER_ME_COOKIE": f"_artuser_prm={REMEMBER_ME}"}, REMEMBER_ME),
        ({"FILMWEB_REMEMBER_ME_COOKIE": f'"{REMEMBER_ME}"'}, REMEMBER_ME),
        ({"FILMWEB_COOKIE": f"fuid=1; _artuser_prm={REMEMBER_ME}; letc=true"}, REMEMBER_ME),
        ({"FILMWEB_COOKIE": "fuid=1; letc=true"}, None),
        ({}, None),
    ],
)
def test_remember_me_from_env(environ, expected):
    assert remember_me_from_env(environ) == expected


def test_from_env_without_cookie_returns_none():
    assert FilmwebAuth.from_env(environ={}) is None


def test_get_filmweb_auth_without_configuration(monkeypatch):
    monkeypatch.setattr(filmweb_auth, "_shared_auth", None)
    monkeypatch.setattr(filmweb_auth, "_shared_source", None)
    monkeypatch.delenv("FILMWEB_REMEMBER_ME_COOKIE", raising=False)
    monkeypatch.delenv("FILMWEB_COOKIE", raising=False)
    monkeypatch.delenv("FILMAN_INTERNAL_TOKEN", raising=False)
    assert get_filmweb_auth() is None


# -- token lifecycle -----------------------------------------------------------


def test_refresh_mints_jwt_and_verifies_account():
    auth, session = make_auth(
        {("POST", f"{FILMWEB_API}/jwt"): jwt_ok(), ("GET", f"{FILMWEB_API}/logged/info"): logged_info_ok}
    )

    auth.ensure_authenticated()

    assert auth.user_id == FAKE_USER_ID
    assert auth.user_name == "test_account"
    assert [(m, u) for m, u, _ in session.calls] == [
        ("POST", f"{FILMWEB_API}/jwt"),
        ("GET", f"{FILMWEB_API}/logged/info"),
    ]
    # The remember-me cookie travels in the jar, never in an explicit header.
    for _, _, kwargs in session.calls:
        assert "Cookie" not in kwargs["headers"]
        assert "Host" not in kwargs["headers"]
    assert any(c.name == "_artuser_prm" and c.domain == "www.filmweb.pl" for c in session.cookies)


def test_fresh_jwt_is_not_refreshed_again():
    clock = {"now": NOW}
    auth, session = make_auth(
        {("POST", f"{FILMWEB_API}/jwt"): jwt_ok(), ("GET", f"{FILMWEB_API}/logged/info"): logged_info_ok},
        clock=lambda: clock["now"],
    )
    auth.ensure_authenticated()
    auth.ensure_authenticated()
    assert sum(1 for m, u, _ in session.calls if u.endswith("/jwt")) == 1

    clock["now"] = NOW + 900  # past expiry - margin
    auth.ensure_authenticated()
    assert sum(1 for m, u, _ in session.calls if u.endswith("/jwt")) == 2
    # Account is verified only once.
    assert sum(1 for m, u, _ in session.calls if u.endswith("/logged/info")) == 1


@pytest.mark.parametrize("status", [401, 403])
def test_refresh_rejected_means_session_expired(status):
    auth, _ = make_auth({("POST", f"{FILMWEB_API}/jwt"): lambda s, k: make_response(status)})
    with pytest.raises(FilmwebAuthError) as excinfo:
        auth.ensure_authenticated()
    assert excinfo.value.reason == "session_expired"
    assert "FILMWEB_REMEMBER_ME_COOKIE" in str(excinfo.value)


def test_refresh_without_user_in_jwt_means_session_expired():
    auth, _ = make_auth({("POST", f"{FILMWEB_API}/jwt"): jwt_ok(make_jwt(user_id=None))})
    with pytest.raises(FilmwebAuthError) as excinfo:
        auth.ensure_authenticated()
    assert excinfo.value.reason == "session_expired"


def test_rejected_account_verification_means_session_expired():
    auth, _ = make_auth(
        {
            ("POST", f"{FILMWEB_API}/jwt"): jwt_ok(),
            ("GET", f"{FILMWEB_API}/logged/info"): lambda s, k: make_response(401),
        }
    )
    with pytest.raises(FilmwebAuthError) as excinfo:
        auth.ensure_authenticated()
    assert excinfo.value.reason == "session_expired"


def test_refresh_server_error_is_reported():
    auth, _ = make_auth({("POST", f"{FILMWEB_API}/jwt"): lambda s, k: make_response(500)})
    with pytest.raises(FilmwebAuthError) as excinfo:
        auth.ensure_authenticated()
    assert excinfo.value.reason == "refresh_failed"


def test_request_refreshes_once_on_403_and_retries():
    url = f"{FILMWEB_API}/users/{FAKE_USER_ID}/votes/film"
    answers = iter([make_response(403), make_response(200, {"votes": []})])
    auth, session = make_auth(
        {
            ("POST", f"{FILMWEB_API}/jwt"): jwt_ok(),
            ("GET", f"{FILMWEB_API}/logged/info"): logged_info_ok,
            ("GET", url): lambda s, k: next(answers),
        }
    )

    response = auth.request("GET", url, params={"page": 2})

    assert response.status_code == 200
    assert [u.rsplit("/", 1)[-1] for _, u, _ in session.calls] == ["jwt", "info", "film", "jwt", "film"]


# -- pagination ------------------------------------------------------------------


def _votes(ids):
    return [{"id": {"id": media_id, "name": "film"}, "timestamp": 1_700_000_000_000} for media_id in ids]


def test_fetch_all_votes_walks_pages_until_total_count():
    url = f"{FILMWEB_API}/users/{FAKE_USER_ID}/votes/film"
    pages = {
        None: {"votes": _votes(range(1, 101)), "totalCount": 205},
        2: {"votes": _votes(range(101, 201)), "totalCount": 205},
        3: {"votes": _votes([200, 201, 202, 203, 204, 205]), "totalCount": 205},
    }

    def votes_handler(session, kwargs):
        page = (kwargs.get("params") or {}).get("page")
        return make_response(200, pages[page])

    auth, session = make_auth(
        {
            ("POST", f"{FILMWEB_API}/jwt"): jwt_ok(),
            ("GET", f"{FILMWEB_API}/logged/info"): logged_info_ok,
            ("GET", url): votes_handler,
        }
    )

    votes, total = fetch_all_votes(auth, FAKE_USER_ID, "film")

    assert total == 205
    assert len(votes) == 205
    assert len({v["id"]["id"] for v in votes}) == 205
    vote_calls = [k for _, u, k in session.calls if u == url]
    # Filmweb rejects page=1: the first page goes without params.
    assert "params" not in vote_calls[0]
    assert [k["params"]["page"] for k in vote_calls[1:]] == [2, 3]


def test_fetch_all_votes_stops_on_empty_page():
    url = f"{FILMWEB_API}/users/{FAKE_USER_ID}/votes/serial"
    pages = {None: {"votes": _votes(range(1, 101))}, 2: {"votes": []}}
    auth, _ = make_auth(
        {
            ("POST", f"{FILMWEB_API}/jwt"): jwt_ok(),
            ("GET", f"{FILMWEB_API}/logged/info"): logged_info_ok,
            ("GET", url): lambda s, k: make_response(200, pages[(k.get("params") or {}).get("page")]),
        }
    )

    votes, total = fetch_all_votes(auth, FAKE_USER_ID, "serial")

    assert len(votes) == 100
    assert total is None


def test_fetch_all_votes_returns_none_when_a_page_fails():
    url = f"{FILMWEB_API}/users/{FAKE_USER_ID}/votes/film"
    auth, _ = make_auth(
        {
            ("POST", f"{FILMWEB_API}/jwt"): jwt_ok(),
            ("GET", f"{FILMWEB_API}/logged/info"): logged_info_ok,
            ("GET", url): lambda s, k: make_response(500),
        }
    )
    assert fetch_all_votes(auth, FAKE_USER_ID, "film") is None


def test_fetch_all_votes_rejects_unknown_entity():
    auth, _ = make_auth({})
    with pytest.raises(ValueError):
        fetch_all_votes(auth, FAKE_USER_ID, "person")


# -- secret hygiene ----------------------------------------------------------------


def test_secrets_never_reach_logs_or_repr(caplog):
    token = make_jwt()
    url = f"{FILMWEB_API}/users/{FAKE_USER_ID}/votes/film"
    answers = iter([make_response(403), make_response(200, {"votes": []})])
    auth, _ = make_auth(
        {
            ("POST", f"{FILMWEB_API}/jwt"): jwt_ok(token),
            ("GET", f"{FILMWEB_API}/logged/info"): logged_info_ok,
            ("GET", url): lambda s, k: next(answers),
        }
    )

    with caplog.at_level(logging.DEBUG):
        auth.request("GET", url)
        try:
            make_auth({("POST", f"{FILMWEB_API}/jwt"): lambda s, k: make_response(401)})[0].refresh()
        except FilmwebAuthError as exc:
            assert REMEMBER_ME not in str(exc)

    for secret in (REMEMBER_ME, token, "fake-xsrf"):
        assert secret not in caplog.text
        assert secret not in repr(auth)


# -- pasted cookies ---------------------------------------------------------------

PRM = "ZmFrZVNlcmllczpmYWtlVG9rZW4="  # fake, base64-looking value


@pytest.mark.parametrize(
    "pasted",
    [
        # DevTools "Request Cookies" JSON (as copied from Firefox)
        json.dumps({"Request Cookies": {"_fwuser_logged": "101", "_artuser_prm": PRM, "JWT": "x.y.z", "letc": "true"}}),
        # cookie-editor style export
        json.dumps([{"name": "fuid", "value": "1"}, {"name": "_artuser_prm", "value": PRM, "domain": ".filmweb.pl"}]),
        f"Cookie: fuid=1; _artuser_prm={PRM}; XSRF-TOKEN=abc==",
        f"fuid=1;_artuser_prm={PRM}",
        f"_artuser_prm\t{PRM}\t.filmweb.pl\t/\t2027-06-01T10:00:00.000Z",
        f'"_artuser_prm": "{PRM}",',
        f"  {PRM}  ",
        f'"{PRM}"',
    ],
)
def test_parse_remember_me_accepts_common_pastes(pasted):
    assert filmweb_auth.parse_remember_me(pasted) == PRM


@pytest.mark.parametrize(
    "pasted",
    [None, "", "   ", "hello world", "fuid=1; letc=true", '{"Request Cookies": {"JWT": "a.b.c"}}', "{not json"],
)
def test_parse_remember_me_rejects_pastes_without_the_cookie(pasted):
    assert filmweb_auth.parse_remember_me(pasted) is None


# -- cookie source (server copy, env fallback) ----------------------------------------


class _ServerCookieSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _source(responses, environ, clock):
    session = _ServerCookieSession(responses)
    source = filmweb_auth.RememberMeSource("http://filman_server:8000/", session=session, environ=environ, clock=clock)
    return source, session


def test_source_prefers_server_cookie_and_caches_it():
    now = {"t": 0.0}
    env = {"FILMAN_INTERNAL_TOKEN": "s3cret", "FILMWEB_REMEMBER_ME_COOKIE": "env-cookie-value-123"}
    source, session = _source(
        [make_response(200, {"remember_me": "server-cookie-value-1"}), make_response(200, {"remember_me": "server-cookie-value-2"})],
        env,
        lambda: now["t"],
    )

    assert source.get() == "server-cookie-value-1"
    assert source.get() == "server-cookie-value-1"  # cached
    assert len(session.calls) == 1
    url, headers = session.calls[0]
    assert url == "http://filman_server:8000/filmweb/session/cookie"
    assert headers["X-Filman-Internal-Token"] == "s3cret"

    now["t"] = filmweb_auth.SERVER_COOKIE_TTL_SECONDS + 1
    assert source.get() == "server-cookie-value-2"


def test_source_falls_back_to_env_and_survives_server_errors():
    now = {"t": 0.0}
    env = {"FILMAN_INTERNAL_TOKEN": "s3cret", "FILMWEB_REMEMBER_ME_COOKIE": "env-cookie-value-123"}
    source, _ = _source(
        [
            make_response(404),
            make_response(200, {"remember_me": "server-cookie-value-1"}),
            requests.ConnectionError("down"),
            make_response(500),
        ],
        env,
        lambda: now["t"],
    )

    assert source.get() == "env-cookie-value-123"  # nothing stored on the server
    source.invalidate()
    assert source.get() == "server-cookie-value-1"
    source.invalidate()
    assert source.get() == "server-cookie-value-1"  # server down: keep the last known cookie
    source.invalidate()
    assert source.get() == "server-cookie-value-1"  # HTTP 500: same


def test_source_without_internal_token_uses_env_only():
    source, session = _source([], {"FILMWEB_REMEMBER_ME_COOKIE": "env-cookie-value-123"}, lambda: 0.0)
    assert source.get() == "env-cookie-value-123"
    assert session.calls == []


def test_get_filmweb_auth_rebuilds_client_when_cookie_changes(monkeypatch):
    values = iter(["cookie-value-one-1234", "cookie-value-one-1234", "cookie-value-two-5678"])

    class _Source:
        endpoint_url = "http://filman_server:8000"

        def get(self):
            return next(values)

    monkeypatch.setattr(filmweb_auth, "_shared_auth", None)
    monkeypatch.setattr(filmweb_auth, "_shared_source", _Source())

    first = get_filmweb_auth(endpoint_url="http://filman_server:8000")
    assert get_filmweb_auth(endpoint_url="http://filman_server:8000") is first
    second = get_filmweb_auth(endpoint_url="http://filman_server:8000")
    assert second is not first
    assert second.uses("cookie-value-two-5678")


# -- live check used by /info filmweb ------------------------------------------------


def test_check_session_reports_valid_account(monkeypatch):
    session = FakeFilmwebSession(
        {("POST", f"{FILMWEB_API}/jwt"): jwt_ok(), ("GET", f"{FILMWEB_API}/logged/info"): logged_info_ok}
    )
    status = filmweb_auth.check_session(REMEMBER_ME, headers={"User-Agent": "ua"}, session=session)

    assert status["valid"] is True
    assert status["account_name"] == "test_account"
    assert status["account_id"] == FAKE_USER_ID
    assert status["jwt_expires_at"].startswith("2027-")
    assert REMEMBER_ME not in json.dumps(status)


def test_check_session_reports_expired_and_missing_cookie():
    session = FakeFilmwebSession({("POST", f"{FILMWEB_API}/jwt"): lambda s, k: make_response(401)})
    assert filmweb_auth.check_session(REMEMBER_ME, session=session) == {
        "configured": True,
        "valid": False,
        "reason": "session_expired",
        "account_name": None,
        "account_id": None,
        "jwt_expires_at": None,
    }
    assert filmweb_auth.check_session(None)["reason"] == "not_configured"
