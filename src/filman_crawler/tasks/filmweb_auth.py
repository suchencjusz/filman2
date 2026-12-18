"""Authenticated Filmweb access based on a browser "remember me" cookie.

Without a session Filmweb only serves the 100 newest votes of a user (the
first page of ``/users/{id}/votes/{entity}``); further pages answer HTTP 403.
Logging in with a username and password is not possible from the crawler,
because ``POST /api/v1/login`` requires a reCAPTCHA Enterprise token.

Instead the account is logged in once in a regular browser and the value of
its ``_artuser_prm`` cookie is passed to the crawler through the
``FILMWEB_REMEMBER_ME_COOKIE`` environment variable. From that cookie the
crawler mints short-lived (15 minute) JWTs with ``POST /api/v1/jwt`` – the same
call the Filmweb front-end makes – and refreshes them on its own.

Secrets (the remember-me cookie, JWT and XSRF token) are never logged.
"""

from __future__ import annotations

import base64
import binascii
import datetime
import json
import logging
import os
import re
import threading
import time

import requests

from .utils import DEFAULT_TIMEOUT, Updaters, extract_vote_media_ids

FILMWEB_API = "https://www.filmweb.pl/api/v1"
FILMWEB_COOKIE_DOMAIN = "www.filmweb.pl"
REMEMBER_ME_COOKIE = "_artuser_prm"
JWT_COOKIE = "JWT"
XSRF_COOKIE = "XSRF-TOKEN"
REMEMBER_ME_ENV = "FILMWEB_REMEMBER_ME_COOKIE"
INTERNAL_TOKEN_ENV = "FILMAN_INTERNAL_TOKEN"
INTERNAL_TOKEN_HEADER = "X-Filman-Internal-Token"
SERVER_COOKIE_PATH = "/filmweb/session/cookie"
SERVER_COOKIE_TTL_SECONDS = 300.0

JWT_REFRESH_MARGIN_SECONDS = 60.0
VOTES_PAGE_SIZE = 100
MAX_VOTE_PAGES = 500

# Headers that must not leak into the authenticated session: an explicit Cookie
# header would override the session's cookie jar.
_STRIPPED_HEADERS = {"cookie", "host"}


class FilmwebAuthError(Exception):
    """Authentication with Filmweb failed. ``reason`` is a short machine code."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


def _jwt_payload(token: str | None) -> dict:
    """Decode the (unverified) payload of a JWT; ``{}`` when it is malformed."""
    if not token or token.count(".") != 2:
        return {}
    segment = token.split(".")[1]
    try:
        payload = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


_COOKIE_VALUE_RE = r"[A-Za-z0-9+/=_%.-]{16,}"
_NAMED_VALUE_RE = re.compile(re.escape(REMEMBER_ME_COOKIE) + r"""["']?\s*[=:\t ]\s*["']?(""" + _COOKIE_VALUE_RE + ")")
_BARE_VALUE_RE = re.compile(_COOKIE_VALUE_RE)


def _remember_me_from_json(data) -> str | None:
    if isinstance(data, dict):
        value = data.get(REMEMBER_ME_COOKIE)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if data.get("name") == REMEMBER_ME_COOKIE and isinstance(data.get("value"), str):
            return data["value"].strip() or None
        children = data.values()
    elif isinstance(data, list):
        children = data
    else:
        return None
    for child in children:
        found = _remember_me_from_json(child)
        if found:
            return found
    return None


def parse_remember_me(raw) -> str | None:
    """Extract the ``_artuser_prm`` value from whatever a user pasted.

    Accepts the DevTools "Request Cookies" JSON, cookie-editor exports (lists of
    ``{"name", "value"}``), a ``Cookie:`` header, a DevTools cookie table row, a
    ``_artuser_prm=<value>`` pair or the bare value. Other cookies are ignored.
    """
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return _remember_me_from_json(raw)

    text = str(raw).strip()
    if not text:
        return None

    if text[0] in "{[":
        try:
            return _remember_me_from_json(json.loads(text))
        except ValueError:
            pass  # not valid JSON - fall back to the text formats below

    if REMEMBER_ME_COOKIE in text:
        match = _NAMED_VALUE_RE.search(text)
        return match.group(1) if match else None

    text = text.strip("\"'")
    if _BARE_VALUE_RE.fullmatch(text):
        return text
    return None


def remember_me_from_env(environ=None) -> str | None:
    """Read the remember-me cookie value from the environment.

    ``FILMWEB_REMEMBER_ME_COOKIE`` takes anything ``parse_remember_me``
    understands; as a fallback ``_artuser_prm`` is looked up in the legacy
    ``FILMWEB_COOKIE`` header value.
    """
    environ = os.environ if environ is None else environ

    value = parse_remember_me(environ.get(REMEMBER_ME_ENV))
    if value:
        return value

    legacy = (environ.get("FILMWEB_COOKIE") or "").strip()
    if legacy and REMEMBER_ME_COOKIE in legacy:
        return parse_remember_me(legacy)
    return None


class FilmwebAuth:
    """Thread-safe authenticated Filmweb client.

    Uses its own ``requests.Session`` (separate from the anonymous worker
    sessions) and the process-wide Filmweb rate limiter from ``utils``.
    """

    def __init__(
        self,
        remember_me: str,
        headers: dict | None = None,
        session: requests.Session | None = None,
        clock=None,
    ):
        if not remember_me:
            raise ValueError("remember_me cookie value is required")

        self._remember_me = remember_me
        self._headers = {k: v for k, v in (headers or {}).items() if k.lower() not in _STRIPPED_HEADERS}
        self._session = session or requests.Session()
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._jwt_expires_at = 0.0
        self._verified = False
        self.user_id: int | None = None
        self.user_name: str | None = None

        self._set_cookie(REMEMBER_ME_COOKIE, remember_me)
        self._http = Updaters(self._headers, endpoint_url=None, session=self._session)

    def __repr__(self) -> str:
        return f"FilmwebAuth(user_id={self.user_id!r}, verified={self._verified})"

    @property
    def jwt_expires_at(self) -> float | None:
        """Unix time when the current JWT expires (``None`` before the first refresh)."""
        return self._jwt_expires_at or None

    def uses(self, remember_me: str) -> bool:
        return self._remember_me == remember_me

    @classmethod
    def from_env(cls, headers: dict | None = None, environ=None, **kwargs) -> FilmwebAuth | None:
        remember_me = remember_me_from_env(environ)
        if not remember_me:
            return None
        return cls(remember_me, headers=headers, **kwargs)

    # -- cookie helpers -----------------------------------------------------

    def _set_cookie(self, name: str, value: str) -> None:
        self._session.cookies.set(name, value, domain=FILMWEB_COOKIE_DOMAIN, path="/")

    def _cookie(self, name: str) -> str | None:
        # Filmweb sets some cookies on the host and others on ``.filmweb.pl``;
        # take the most recently stored one instead of failing on duplicates.
        value = None
        for cookie in self._session.cookies:
            if cookie.name == name:
                value = cookie.value
        return value

    # -- token lifecycle ----------------------------------------------------

    def _jwt_is_fresh(self) -> bool:
        return self._clock() < self._jwt_expires_at - JWT_REFRESH_MARGIN_SECONDS

    def refresh(self) -> None:
        """Mint a new JWT from the remember-me cookie."""
        with self._lock:
            headers = dict(self._headers)
            xsrf = self._cookie(XSRF_COOKIE)
            if xsrf:
                headers["X-XSRF-TOKEN"] = xsrf

            response = self._http._request("POST", f"{FILMWEB_API}/jwt", headers=headers)
            if response is None:
                raise FilmwebAuthError("network", "Filmweb JWT refresh failed: request error")

            if response.status_code in (401, 403):
                raise FilmwebAuthError(
                    "session_expired",
                    f"Filmweb session expired (HTTP {response.status_code}); log in in a browser "
                    f"and update {REMEMBER_ME_ENV}",
                )
            if response.status_code != 200:
                raise FilmwebAuthError(
                    "refresh_failed", f"Filmweb JWT refresh failed: HTTP {response.status_code}"
                )

            payload = _jwt_payload(self._cookie(JWT_COOKIE))
            user_id = payload.get("userId")
            if not user_id:
                raise FilmwebAuthError(
                    "session_expired",
                    f"Filmweb did not issue a user JWT; log in in a browser and update {REMEMBER_ME_ENV}",
                )

            expires_at = payload.get("exp")
            try:
                self._jwt_expires_at = float(expires_at)
            except (TypeError, ValueError):
                self._jwt_expires_at = self._clock() + 600.0
            self.user_id = int(user_id)

            if not self._verified:
                self._verify()

            logging.info(f"Filmweb JWT refreshed for user id {self.user_id}")

    def _verify(self) -> None:
        """Confirm once that the JWT really belongs to a logged-in account."""
        response = self._http._request("GET", f"{FILMWEB_API}/logged/info", headers=self._auth_headers())
        if response is None or response.status_code != 200:
            status = getattr(response, "status_code", "request error")
            self._jwt_expires_at = 0.0
            raise FilmwebAuthError(
                "session_expired",
                f"Filmweb rejected the session ({status}); log in in a browser and update {REMEMBER_ME_ENV}",
            )
        try:
            info = response.json()
        except ValueError:
            info = {}
        if isinstance(info, dict):
            self.user_name = info.get("name")
            if info.get("id"):
                self.user_id = int(info["id"])
        self._verified = True

    def ensure_authenticated(self) -> None:
        with self._lock:
            if not self._jwt_is_fresh():
                self.refresh()

    # -- requests -------------------------------------------------------------

    def _auth_headers(self, method: str = "GET") -> dict:
        headers = dict(self._headers)
        if method.upper() in {"POST", "PUT", "DELETE"}:
            xsrf = self._cookie(XSRF_COOKIE)
            if xsrf:
                headers["X-XSRF-TOKEN"] = xsrf
        return headers

    def request(self, method: str, url: str, **kwargs) -> requests.Response | None:
        """Authenticated, rate-limited request. Refreshes the JWT once on 401/403."""
        with self._lock:
            self.ensure_authenticated()
            response = self._http._request(method, url, headers=self._auth_headers(method), **kwargs)
            if response is not None and response.status_code in (401, 403):
                logging.info(f"Filmweb answered HTTP {response.status_code}; refreshing JWT and retrying")
                self.refresh()
                response = self._http._request(method, url, headers=self._auth_headers(method), **kwargs)
            return response

    def get_json(self, url: str, **kwargs):
        response = self.request("GET", url, **kwargs)
        if response is None:
            return None
        if response.status_code != 200:
            logging.error(f"Authenticated Filmweb request failed ({url}): HTTP {response.status_code}")
            return None
        try:
            return response.json()
        except ValueError as exc:
            logging.error(f"Invalid JSON from authenticated Filmweb request ({url}): {exc}")
            return None


def fetch_all_votes(
    auth: FilmwebAuth,
    filmweb_user_id: int,
    entity: str = "film",
    filters: dict | None = None,
) -> tuple[list, int | None] | None:
    """Fetch the complete vote list of a user (all pages).

    Filmweb serves 100 votes per page; the first page must be requested
    without ``page`` (``page=1`` is rejected with HTTP 400) and ``pageSize``
    is not supported. ``filters`` are extra query params (e.g. ``rateStart`` /
    ``rateEnd``). Returns ``(votes, total_count)`` with votes deduplicated by
    media id, or ``None`` when a page could not be fetched.
    """
    if entity not in {"film", "serial"}:
        raise ValueError(f"Unsupported entity: {entity}")

    url = f"{FILMWEB_API}/users/{int(filmweb_user_id)}/votes/{entity}"
    votes: list = []
    seen: set = set()
    total_count: int | None = None

    for page in range(1, MAX_VOTE_PAGES + 1):
        params = dict(filters or {})
        if page > 1:
            params["page"] = page
        data = auth.get_json(url, params=params) if params else auth.get_json(url)
        if data is None:
            logging.error(f"Could not fetch {entity} votes page {page} for Filmweb user {filmweb_user_id}")
            return None

        if isinstance(data, dict):
            page_votes = data.get("votes") or []
            if data.get("totalCount") is not None:
                try:
                    total_count = int(data["totalCount"])
                except (TypeError, ValueError):
                    pass
        elif isinstance(data, list):
            page_votes = data
        else:
            page_votes = []

        new_items = 0
        for vote in page_votes:
            media_ids = extract_vote_media_ids([vote])
            if not media_ids or media_ids[0] in seen:
                continue
            media_id = media_ids[0]
            seen.add(media_id)
            votes.append(vote)
            new_items += 1

        if not page_votes or new_items == 0:
            break
        if total_count is not None and len(votes) >= total_count:
            break
        if len(page_votes) < VOTES_PAGE_SIZE and total_count is None:
            break
    else:
        logging.warning(f"Stopped after {MAX_VOTE_PAGES} pages of {entity} votes for {filmweb_user_id}")

    if total_count is not None and len(votes) < total_count:
        logging.warning(
            f"Fetched {len(votes)}/{total_count} {entity} votes for Filmweb user {filmweb_user_id}"
        )
    return votes, total_count


def check_session(remember_me: str | None, headers: dict | None = None, session=None) -> dict:
    """Live check of a remember-me cookie: can it mint a JWT for a logged-in account?

    Uses a throw-away client, so it never disturbs the crawler's shared session.
    The returned dict never contains the cookie or token values.
    """
    status = {
        "configured": bool(remember_me),
        "valid": False,
        "reason": None,
        "account_name": None,
        "account_id": None,
        "jwt_expires_at": None,
    }
    if not remember_me:
        status["reason"] = "not_configured"
        return status

    auth = FilmwebAuth(remember_me, headers=headers, session=session)
    try:
        auth.ensure_authenticated()
    except FilmwebAuthError as exc:
        status["reason"] = exc.reason
        return status

    status.update(valid=True, account_name=auth.user_name, account_id=auth.user_id)
    if auth.jwt_expires_at:
        status["jwt_expires_at"] = datetime.datetime.fromtimestamp(
            auth.jwt_expires_at, datetime.timezone.utc
        ).isoformat()
    return status


_FETCH_FAILED = object()


class RememberMeSource:
    """Where the crawler gets the remember-me cookie from.

    The server copy (pasted on Discord with ``/admin filmweb_cookies``) wins and is
    re-read at most every ``SERVER_COOKIE_TTL_SECONDS``; ``FILMWEB_REMEMBER_ME_COOKIE``
    is the fallback. Reading the server copy needs ``FILMAN_INTERNAL_TOKEN``.
    """

    def __init__(self, endpoint_url=None, session=None, environ=None, clock=None, ttl=SERVER_COOKIE_TTL_SECONDS):
        self.endpoint_url = endpoint_url.rstrip("/") if endpoint_url else endpoint_url
        self._session = session
        self._environ = environ
        self._clock = clock or time.monotonic
        self._ttl = ttl
        self._lock = threading.Lock()
        self._server_value: str | None = None
        self._next_check = 0.0

    @property
    def _env(self):
        return os.environ if self._environ is None else self._environ

    def invalidate(self) -> None:
        with self._lock:
            self._next_check = 0.0

    def get(self) -> str | None:
        with self._lock:
            now = self._clock()
            if now >= self._next_check:
                self._next_check = now + self._ttl
                fetched = self._fetch()
                if fetched is not _FETCH_FAILED:
                    self._server_value = fetched
            return self._server_value or remember_me_from_env(self._env)

    def _fetch(self):
        token = (self._env.get(INTERNAL_TOKEN_ENV) or "").strip()
        if not self.endpoint_url or not token:
            return None

        http = self._session or requests
        try:
            response = http.get(
                f"{self.endpoint_url}{SERVER_COOKIE_PATH}",
                headers={INTERNAL_TOKEN_HEADER: token, "Accept": "application/json"},
                timeout=DEFAULT_TIMEOUT,
            )
        except requests.RequestException as exc:
            logging.warning(f"Could not read the Filmweb session cookie from the server: {exc.__class__.__name__}")
            return _FETCH_FAILED

        if response.status_code == 404:
            return None
        if response.status_code != 200:
            logging.warning(f"Could not read the Filmweb session cookie from the server: HTTP {response.status_code}")
            return _FETCH_FAILED
        try:
            value = response.json().get("remember_me")
        except (ValueError, AttributeError):
            return _FETCH_FAILED
        return value or None


_shared_auth: FilmwebAuth | None = None
_shared_source: RememberMeSource | None = None
_shared_auth_lock = threading.Lock()


def get_filmweb_auth(headers: dict | None = None, endpoint_url: str | None = None, session=None) -> FilmwebAuth | None:
    """Process-wide authenticated client, or ``None`` when no cookie is configured.

    The client is rebuilt whenever the cookie changes (e.g. a new one was pasted
    on Discord), so no crawler restart is needed.
    """
    global _shared_auth, _shared_source
    with _shared_auth_lock:
        if _shared_source is None or (endpoint_url and _shared_source.endpoint_url != endpoint_url.rstrip("/")):
            _shared_source = RememberMeSource(endpoint_url, session=session)
        remember_me = _shared_source.get()
        if not remember_me:
            _shared_auth = None
        elif _shared_auth is None or not _shared_auth.uses(remember_me):
            if _shared_auth is not None:
                logging.info("Filmweb session cookie changed; using the new one")
            _shared_auth = FilmwebAuth(remember_me, headers=headers)
        return _shared_auth


def invalidate_filmweb_auth_cookie() -> None:
    """Re-read the cookie on the next use (e.g. after the session expired)."""
    with _shared_auth_lock:
        if _shared_source is not None:
            _shared_source.invalidate()
