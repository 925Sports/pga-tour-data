#!/usr/bin/env python3
"""Shared Data Golf API client for 925Sports/pga-tour-data.

Docs: https://datagolf.com/api-access
Base URL: https://feeds.datagolf.com

Reads DATAGOLF_API_KEY from the environment unless an explicit api_key is passed.
Includes built-in rate limiting, exponential backoff retries on HTTP 429/5xx,
sensible timeouts, and key redaction on all errors/logs.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, Optional, Union

import requests

BASE_URL = "https://feeds.datagolf.com"
DEFAULT_TIMEOUT = 30
DEFAULT_MAX_RETRIES = 4
DEFAULT_BACKOFF_BASE = 1.5
DEFAULT_MIN_INTERVAL = 0.35  # seconds between requests (~3 req/sec conservative limit)
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}

_KEY_PARAM_RE = re.compile(r"([?&]key=)[^&\s]+", re.I)


def redact_api_key(text: str, api_key: Optional[str] = None) -> str:
    """Scrub any API key from URLs or error strings before logging/raising."""
    out = _KEY_PARAM_RE.sub(r"\1REDACTED", str(text or ""))
    if api_key:
        out = out.replace(api_key, "REDACTED")
    return out

ERROR_BODY_MAX_CHARS = 300


def _body_snippet(resp: Any, api_key: Optional[str] = None, limit: int = ERROR_BODY_MAX_CHARS) -> str:
    """Return Data Golf's error response body, whitespace-collapsed, truncated and key-redacted."""
    try:
        text = resp.text or ""
    except Exception:
        text = ""
    text = " ".join(str(text).split())
    text = redact_api_key(text, api_key)
    if len(text) > limit:
        text = text[:limit] + "..."
    return text


class DataGolfError(Exception):
    """Base exception for Data Golf API client errors."""


class DataGolfAuthError(DataGolfError):
    """Raised when DATAGOLF_API_KEY is missing or rejected (HTTP 401/403)."""


class DataGolfRequestError(DataGolfError):
    """Raised when a Data Golf API request fails after retries."""

    def __init__(self, message: str, status_code: Optional[int] = None, endpoint: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.endpoint = endpoint


class DataGolfClient:
    """HTTP client for feeds.datagolf.com with rate limiting and retries."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: str = BASE_URL,
        timeout: int = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_base: float = DEFAULT_BACKOFF_BASE,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        session: Optional[requests.Session] = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.environ.get("DATAGOLF_API_KEY", "")).strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max(1, int(max_retries))
        self.backoff_base = float(backoff_base)
        self.min_interval = max(0.0, float(min_interval))
        self._last_request_ts = 0.0
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", "925Sports-pga-tour-data/1.0")
        self.session.headers.setdefault("Accept", "application/json, text/csv;q=0.9, */*;q=0.8")

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _require_key(self) -> str:
        if not self.api_key:
            raise DataGolfAuthError("DATAGOLF_API_KEY is not set")
        return self.api_key

    def _throttle(self) -> None:
        if self.min_interval <= 0:
            return
        now = time.monotonic()
        elapsed = now - self._last_request_ts
        if self._last_request_ts > 0 and elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self._last_request_ts = time.monotonic()

    def request(
        self,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
        file_format: str = "json",
    ) -> Union[Dict[str, Any], list, str]:
        """Make a GET request to a Data Golf endpoint with retries and rate limiting."""
        key = self._require_key()
        ep = "/" + endpoint.lstrip("/")
        url = f"{self.base_url}{ep}"

        query: Dict[str, Any] = {}
        if params:
            for k, v in params.items():
                if v is not None and v != "":
                    query[k] = v
        query["file_format"] = file_format
        query["key"] = key

        last_exc: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 1):
            self._throttle()
            try:
                resp = self.session.get(url, params=query, timeout=self.timeout)
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    time.sleep(self.backoff_base * (2 ** (attempt - 1)))
                    continue
                raise DataGolfRequestError(
                    f"Request failed for {ep}: {redact_api_key(str(exc), key)}",
                    endpoint=ep,
                ) from exc

            status = resp.status_code
            if status in (401, 403):
                snippet = _body_snippet(resp, key)
                detail = f": {snippet}" if snippet else ""
                raise DataGolfAuthError(f"Data Golf auth failed on {ep} (HTTP {status}){detail}")

            if status in RETRYABLE_STATUS_CODES:
                retry_after = resp.headers.get("Retry-After")
                if attempt < self.max_retries:
                    try:
                        delay = float(retry_after) if retry_after else self.backoff_base * (2 ** (attempt - 1))
                    except ValueError:
                        delay = self.backoff_base * (2 ** (attempt - 1))
                    time.sleep(max(0.1, min(delay, 60.0)))
                    continue
                snippet = _body_snippet(resp, key)
                detail = f": {snippet}" if snippet else ""
                raise DataGolfRequestError(
                    f"Data Golf HTTP {status} on {ep} after {self.max_retries} attempts{detail}",
                    status_code=status,
                    endpoint=ep,
                )

            if status >= 400:
                snippet = _body_snippet(resp, key)
                raise DataGolfRequestError(
                    f"Data Golf HTTP {status} on {ep}: {snippet}",
                    status_code=status,
                    endpoint=ep,
                )

            if file_format == "csv":
                return resp.text

            try:
                return resp.json()
            except ValueError as exc:
                snippet = redact_api_key((resp.text or "").strip()[:200], key)
                raise DataGolfRequestError(
                    f"Invalid JSON from {ep}: {snippet}",
                    status_code=status,
                    endpoint=ep,
                ) from exc

        raise DataGolfRequestError(
            f"Request failed for {ep}: {redact_api_key(str(last_exc), key)}",
            endpoint=ep,
        )

    # ------------------------------------------------------------------
    # General / Tour endpoints
    # ------------------------------------------------------------------

    def get_schedule(
        self,
        tour: str = "pga",
        season: Optional[Union[int, str]] = None,
        upcoming_only: str = "no",
        file_format: str = "json",
    ) -> Any:
        """GET /get-schedule"""
        params: Dict[str, Any] = {"tour": tour, "upcoming_only": upcoming_only}
        if season is not None:
            params["season"] = str(season)
        return self.request("/get-schedule", params=params, file_format=file_format)

    def get_field_updates(
        self,
        tour: str = "pga",
        file_format: str = "json",
    ) -> Any:
        """GET /field-updates (tour: pga, opp, euro, kft, alt, upcoming_pga)"""
        return self.request("/field-updates", params={"tour": tour}, file_format=file_format)

    # ------------------------------------------------------------------
    # Model Predictions endpoints
    # ------------------------------------------------------------------

    def get_dg_rankings(self, file_format: str = "json") -> Any:
        """GET /preds/get-dg-rankings"""
        return self.request("/preds/get-dg-rankings", file_format=file_format)

    def get_skill_ratings(
        self,
        display: str = "value",
        file_format: str = "json",
    ) -> Any:
        """GET /preds/skill-ratings (display: value or rank)"""
        return self.request("/preds/skill-ratings", params={"display": display}, file_format=file_format)

    def get_pre_tournament_preds(
        self,
        tour: str = "pga",
        add_position: Optional[str] = None,
        dead_heat: str = "yes",
        odds_format: str = "percent",
        file_format: str = "json",
    ) -> Any:
        """GET /preds/pre-tournament"""
        params: Dict[str, Any] = {
            "tour": tour,
            "dead_heat": dead_heat,
            "odds_format": odds_format,
        }
        if add_position:
            params["add_position"] = add_position
        return self.request("/preds/pre-tournament", params=params, file_format=file_format)

    def get_live_tournament_stats(
        self,
        stats: str = "sg_putt,sg_arg,sg_app,sg_ott,sg_t2g,sg_bs,sg_total,distance,accuracy,gir,prox_fw,prox_rgh,scrambling",
        round_num: str = "event_avg",
        display: str = "value",
        file_format: str = "json",
    ) -> Any:
        """GET /preds/live-tournament-stats"""
        params = {
            "stats": stats,
            "round": str(round_num),
            "display": display,
        }
        return self.request("/preds/live-tournament-stats", params=params, file_format=file_format)

    def get_in_play_preds(
        self,
        tour: str = "pga",
        dead_heat: str = "no",
        odds_format: str = "percent",
        file_format: str = "json",
    ) -> Any:
        """GET /preds/in-play"""
        params = {
            "tour": tour,
            "dead_heat": dead_heat,
            "odds_format": odds_format,
        }
        return self.request("/preds/in-play", params=params, file_format=file_format)

    def get_dfs_projections(
        self,
        tour: str = "pga",
        site: str = "draftkings",
        slate: str = "main",
        file_format: str = "json",
    ) -> Any:
        """GET /preds/fantasy-projection-defaults"""
        params = {
            "tour": tour,
            "site": site,
            "slate": slate,
        }
        return self.request("/preds/fantasy-projection-defaults", params=params, file_format=file_format)

    # ------------------------------------------------------------------
    # Betting Tools endpoints
    # ------------------------------------------------------------------

    def get_outright_odds(
        self,
        tour: str = "pga",
        market: str = "win",
        odds_format: str = "american",
        file_format: str = "json",
    ) -> Any:
        """GET /betting-tools/outrights (market: win, top_5, top_10, top_20, mc, make_cut, frl)"""
        params = {
            "tour": tour,
            "market": market,
            "odds_format": odds_format,
        }
        return self.request("/betting-tools/outrights", params=params, file_format=file_format)

    def get_matchup_odds(
        self,
        tour: str = "pga",
        market: str = "tournament_matchups",
        odds_format: str = "american",
        file_format: str = "json",
    ) -> Any:
        """GET /betting-tools/matchups (market: tournament_matchups, round_matchups, 3_balls)"""
        params = {
            "tour": tour,
            "market": market,
            "odds_format": odds_format,
        }
        return self.request("/betting-tools/matchups", params=params, file_format=file_format)

    # ------------------------------------------------------------------
    # Historical Raw Data endpoints
    # ------------------------------------------------------------------

    def get_historical_rounds(
        self,
        tour: str = "pga",
        event_id: Union[int, str] = "all",
        year: Optional[Union[int, str]] = None,
        file_format: str = "json",
    ) -> Any:
        """GET /historical-raw-data/rounds"""
        params: Dict[str, Any] = {
            "tour": tour,
            "event_id": str(event_id),
        }
        if year is not None:
            params["year"] = str(year)
        return self.request("/historical-raw-data/rounds", params=params, file_format=file_format)

    def get_historical_raw_event_list(
        self,
        tour: Optional[str] = None,
        file_format: str = "json",
    ) -> Any:
        """GET /historical-raw-data/event-list (tour optional)."""
        params: Dict[str, Any] = {}
        if tour:
            params["tour"] = tour
        return self.request("/historical-raw-data/event-list", params=params, file_format=file_format)

    # ------------------------------------------------------------------
    # Historical Betting Odds endpoints
    # ------------------------------------------------------------------

    def get_historical_odds_event_list(
        self,
        tour: str = "pga",
        file_format: str = "json",
    ) -> Any:
        """GET /historical-odds/event-list (tour: pga (default), euro, alt)."""
        return self.request("/historical-odds/event-list", params={"tour": tour}, file_format=file_format)

    def get_historical_outrights(
        self,
        tour: str = "pga",
        event_id: Union[int, str, None] = None,
        year: Optional[Union[int, str]] = None,
        market: str = "win",
        book: str = "draftkings",
        odds_format: str = "decimal",
        file_format: str = "json",
    ) -> Any:
        """GET /historical-odds/outrights.

        tour: pga (default), euro, alt. event_id may be a specific ID or "all"
        (every event for the given year); if omitted Data Golf returns the most recent event.
        market and book are required by the API.
        """
        params: Dict[str, Any] = {
            "tour": tour,
            "market": market,
            "book": book,
            "odds_format": odds_format,
        }
        if event_id is not None:
            params["event_id"] = str(event_id)
        if year is not None:
            params["year"] = str(year)
        return self.request("/historical-odds/outrights", params=params, file_format=file_format)

    # ------------------------------------------------------------------
    # Historical DFS endpoints
    # ------------------------------------------------------------------

    def get_historical_dfs_event_list(self, file_format: str = "json") -> Any:
        """GET /historical-dfs-data/event-list (no tour parameter; covers pga and euro)."""
        return self.request("/historical-dfs-data/event-list", file_format=file_format)

    def get_historical_dfs_points(
        self,
        tour: str,
        event_id: Union[int, str],
        year: Union[int, str],
        site: str = "draftkings",
        file_format: str = "json",
    ) -> Any:
        """GET /historical-dfs-data/points.

        tour: pga or euro. event_id must be a specific event ID from
        /historical-dfs-data/event-list ("all" is not supported and returns HTTP 400).
        """
        if str(event_id).strip().lower() == "all":
            raise ValueError("/historical-dfs-data/points requires a specific event_id; 'all' is not supported")
        params: Dict[str, Any] = {
            "tour": tour,
            "site": site,
            "event_id": str(event_id),
            "year": str(year),
        }
        return self.request("/historical-dfs-data/points", params=params, file_format=file_format)
