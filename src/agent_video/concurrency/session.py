from __future__ import annotations

import threading
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

DEFAULT_SESSION_SETTINGS = {
    "pool_connections": 20,
    "pool_maxsize": 40,
    "pool_block": True,
}

_SHARED_SESSION: requests.Session | None = None
_SESSION_LOCK = threading.Lock()


def _normalize_session_settings(settings: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(DEFAULT_SESSION_SETTINGS)
    if settings:
        merged.update(settings)
    return merged


def _create_pooled_session(settings: dict[str, Any]) -> requests.Session:
    session = requests.Session()
    adapter = HTTPAdapter(
        pool_connections=int(settings["pool_connections"]),
        pool_maxsize=int(settings["pool_maxsize"]),
        max_retries=Retry(total=0, connect=0, read=0, redirect=0, status=0),
        pool_block=bool(settings["pool_block"]),
    )
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def get_shared_session(settings: dict[str, Any] | None = None) -> requests.Session:
    global _SHARED_SESSION

    if _SHARED_SESSION is None:
        normalized = _normalize_session_settings(settings)
        with _SESSION_LOCK:
            if _SHARED_SESSION is None:
                _SHARED_SESSION = _create_pooled_session(normalized)
    return _SHARED_SESSION
