from __future__ import annotations

import json
import os
from pathlib import Path
import re
import threading
import urllib.error
import urllib.request
from urllib.parse import urlparse
from typing import Any


API_HOST = os.getenv("EZYM_MAILER_API_HOST", "127.0.0.1")
# Fixed local API port used by the hosted backend service.
API_PORT = int(os.getenv("EZYM_MAILER_API_PORT", "8765"))
API_BASE_URL = os.getenv("EZYM_MAILER_API_BASE_URL", "http://15.206.161.73:8765")

_DB_CREDENTIALS_PATH = Path(__file__).resolve().parents[1] / "server_credentials" / "Database_Credentials"


def _normalize_db_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def _load_db_credentials() -> dict[str, str]:
    credentials: dict[str, str] = {}
    if not _DB_CREDENTIALS_PATH.exists():
        return credentials
    for raw_line in _DB_CREDENTIALS_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        separator = ":" if ":" in line else "=" if "=" in line else None
        if separator is None:
            continue
        key, value = line.split(separator, 1)
        credentials[_normalize_db_key(key)] = value.strip()
    return credentials


_LIVE_DB_CREDENTIALS = _load_db_credentials()


def _db_config_value(env_name: str, fallback_keys: tuple[str, ...], default: str = "") -> str:
    # Production/dev should prefer the dedicated live database credentials.
    # Environment overrides are still allowed only when the live file is absent.
    for key in fallback_keys:
        fallback_value = _LIVE_DB_CREDENTIALS.get(key)
        if fallback_value not in {None, ""}:
            return fallback_value
    env_value = os.getenv(env_name)
    if env_value not in {None, ""}:
        return env_value
    return default


DB_HOST = _db_config_value("EZYM_MAILER_DB_HOST", ("endpoint", "host"))
DB_PORT = int(_db_config_value("EZYM_MAILER_DB_PORT", ("port",), "3306"))
DB_USER = _db_config_value("EZYM_MAILER_DB_USER", ("user_name", "username", "user"))
DB_PASSWORD = _db_config_value("EZYM_MAILER_DB_PASSWORD", ("password",))
DB_NAME = os.getenv("EZYM_MAILER_DB_NAME", "ezymailer")


def _api_target_is_local() -> bool:
    parsed = urlparse(API_BASE_URL)
    host = (parsed.hostname or "").strip().lower()
    return host in {"", "127.0.0.1", "localhost", "::1"}


# ---------------------------------------------------------------------------
# Direct-to-database helpers used by the desktop app itself (not via HTTP).
#
# pymysql is imported lazily, inside _connect(), rather than at module top
# level. The embedded FastAPI/uvicorn dev server (backend/local_api_server.py)
# and its pymysql/jwt/fastapi/pydantic dependencies only ever matter when
# EZYM_MAILER_API_BASE_URL points at localhost (see _api_target_is_local
# above and ensure_api_server below) -- never true in a shipped build, which
# always targets the remote API. Keeping that whole import graph out of this
# module's top level keeps it out of main.py's own import graph too.
# ---------------------------------------------------------------------------
def _connect(database: str | None = None):
    import pymysql

    tunnel_host = os.getenv("EZYM_MAILER_DB_TUNNEL_HOST")
    tunnel_port = os.getenv("EZYM_MAILER_DB_TUNNEL_PORT")
    host = tunnel_host or DB_HOST
    port = int(tunnel_port or DB_PORT)
    if not host or not DB_USER or not DB_PASSWORD:
        raise RuntimeError("Live database credentials are not configured.")
    return pymysql.connect(
        host=host,
        port=port,
        user=DB_USER,
        password=DB_PASSWORD,
        database=database,
        charset="utf8mb4",
        autocommit=True,
    )


def upsert_setting(
    username: str,
    setting_key: str,
    setting_value: Any,
    user_id: int | None = None,
) -> None:
    connection = _connect(DB_NAME)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO user_settings (user_id, username, setting_key, setting_value_json)
                VALUES (%s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    user_id = VALUES(user_id),
                    setting_value_json = VALUES(setting_value_json)
                """,
                (user_id, username, setting_key, json.dumps(setting_value, ensure_ascii=False)),
            )
    finally:
        connection.close()


def ensure_api_server() -> None:
    """Start the embedded local dev API server if EZYM_MAILER_API_BASE_URL
    points at localhost; a no-op (and does not import fastapi/uvicorn/jwt at
    all) against the real remote API used by shipped builds."""
    if not _api_target_is_local():
        return
    from . import local_api_server

    local_api_server.ensure_api_server()


def login(
    username: str,
    password: str,
    timeout: float = 5.0,
    device_fingerprint: str | None = None,
    device_name: str | None = None,
    force_logout_other_device: bool = False,
) -> dict:
    payload = {
        "username": username,
        "password": password,
    }
    if device_fingerprint:
        payload["device_fingerprint"] = device_fingerprint
    if device_name:
        payload["device_name"] = device_name
    if force_logout_other_device:
        payload["force_logout_other_device"] = True
    request = urllib.request.Request(
        f"{API_BASE_URL}/api/login",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def admin_login_request(
    username: str,
    password: str,
    timeout: float = 5.0,
    device_fingerprint: str | None = None,
    device_name: str | None = None,
    force_logout_other_device: bool = False,
) -> dict:
    payload = {
        "username": username,
        "password": password,
    }
    if device_fingerprint:
        payload["device_fingerprint"] = device_fingerprint
    if device_name:
        payload["device_name"] = device_name
    if force_logout_other_device:
        payload["force_logout_other_device"] = True
    request = urllib.request.Request(
        f"{API_BASE_URL}/api/admin/login",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _authorized_request(
    method: str,
    path: str,
    auth_token: str,
    payload: dict[str, Any] | None = None,
    timeout: float = 5.0,
    query: dict[str, Any] | None = None,
) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Authorization": f"Bearer {auth_token}"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    url = f"{API_BASE_URL}{path}"
    if query:
        from urllib.parse import urlencode

        url = f"{url}?{urlencode(query)}"
    request = urllib.request.Request(
        url,
        data=data,
        headers=headers,
        method=method,
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def get_settings(auth_token: str, timeout: float = 5.0) -> dict:
    return _authorized_request("GET", "/api/settings", auth_token, timeout=timeout)


def record_sent_email_event(
    auth_token: str,
    recipient: str,
    subject: str = "",
    campaign_id: str = "",
    timeout: float = 5.0,
) -> dict:
    return _authorized_request(
        "POST",
        "/api/email-sent",
        auth_token,
        {
            "recipient": recipient,
            "subject": subject,
            "campaign_id": campaign_id,
        },
        timeout=timeout,
    )


def get_content(auth_token: str, timeout: float = 5.0, content_type: str | None = None) -> dict:
    query = {"content_type": content_type} if content_type else None
    return _authorized_request("GET", "/api/content", auth_token, timeout=timeout, query=query)


def save_content(
    auth_token: str,
    content_type: str,
    title: str,
    subject: str = "",
    body_text: str = "",
    body_html: str = "",
    details: dict[str, Any] | None = None,
    timeout: float = 5.0,
) -> dict:
    return _authorized_request(
        "POST",
        "/api/content",
        auth_token,
        {
            "content_type": content_type,
            "title": title,
            "subject": subject,
            "body_text": body_text,
            "body_html": body_html,
            "details": details or {},
        },
        timeout=timeout,
    )


def update_content(
    auth_token: str,
    content_id: int,
    content_type: str,
    title: str,
    subject: str = "",
    body_text: str = "",
    body_html: str = "",
    details: dict[str, Any] | None = None,
    timeout: float = 5.0,
) -> dict:
    return _authorized_request(
        "PUT",
        f"/api/content/{content_id}",
        auth_token,
        {
            "content_id": content_id,
            "content_type": content_type,
            "title": title,
            "subject": subject,
            "body_text": body_text,
            "body_html": body_html,
            "details": details or {},
        },
        timeout=timeout,
    )


def delete_content(auth_token: str, content_id: int, timeout: float = 5.0) -> dict:
    return _authorized_request("DELETE", f"/api/content/{content_id}", auth_token, timeout=timeout)


def get_tags(auth_token: str, timeout: float = 5.0) -> dict:
    return _authorized_request("GET", "/api/tags", auth_token, timeout=timeout)


def save_tags(
    auth_token: str,
    payload: dict[str, Any],
    state_key: str = "tag_state",
    timeout: float = 5.0,
) -> dict:
    return _authorized_request(
        "POST",
        "/api/tags",
        auth_token,
        {
            "state_key": state_key,
            "payload": payload,
        },
        timeout=timeout,
    )


def delete_tags(auth_token: str, timeout: float = 5.0) -> dict:
    return _authorized_request("DELETE", "/api/tags", auth_token, timeout=timeout)


def get_customer_variables(
    auth_token: str,
    email: str | None = None,
    timeout: float = 5.0,
) -> dict:
    query = {"email": email} if email else None
    return _authorized_request("GET", "/api/customer-variables", auth_token, timeout=timeout, query=query)


def save_customer_variables(
    auth_token: str,
    email: str,
    variables: dict[str, Any],
    timeout: float = 5.0,
) -> dict:
    return _authorized_request(
        "POST",
        "/api/customer-variables",
        auth_token,
        {
            "email": email,
            "variables": variables,
        },
        timeout=timeout,
    )


def delete_customer_variables(
    auth_token: str,
    email: str | None = None,
    timeout: float = 5.0,
) -> dict:
    query = {"email": email} if email else None
    return _authorized_request("DELETE", "/api/customer-variables", auth_token, timeout=timeout, query=query)


def list_admin_users(auth_token: str, timeout: float = 5.0) -> dict:
    return _authorized_request("GET", "/api/admin/users", auth_token, timeout=timeout)


def create_admin_user(
    auth_token: str,
    payload: dict[str, Any],
    timeout: float = 5.0,
) -> dict:
    return _authorized_request("POST", "/api/users", auth_token, payload, timeout=timeout)


def get_admin_user(auth_token: str, user_id: int, timeout: float = 5.0) -> dict:
    return _authorized_request("GET", f"/api/admin/users/{user_id}", auth_token, timeout=timeout)


def update_admin_user(
    auth_token: str,
    user_id: int,
    payload: dict[str, Any],
    timeout: float = 5.0,
) -> dict:
    return _authorized_request("PATCH", f"/api/admin/users/{user_id}", auth_token, payload, timeout=timeout)


def reset_admin_user_password(
    auth_token: str,
    user_id: int,
    password: str,
    timeout: float = 5.0,
) -> dict:
    return _authorized_request(
        "POST",
        f"/api/admin/users/{user_id}/reset-password",
        auth_token,
        {"password": password},
        timeout=timeout,
    )


def activate_admin_user(auth_token: str, user_id: int, timeout: float = 5.0) -> dict:
    return _authorized_request("POST", f"/api/admin/users/{user_id}/activate", auth_token, timeout=timeout)


def deactivate_admin_user(auth_token: str, user_id: int, timeout: float = 5.0) -> dict:
    return _authorized_request("POST", f"/api/admin/users/{user_id}/deactivate", auth_token, timeout=timeout)


def reset_admin_user_device(auth_token: str, user_id: int, timeout: float = 5.0) -> dict:
    return _authorized_request("POST", f"/api/admin/users/{user_id}/reset-device", auth_token, timeout=timeout)


def list_admin_activity(
    auth_token: str,
    username: str | None = None,
    limit: int = 200,
    timeout: float = 5.0,
) -> dict:
    query: dict[str, Any] = {"limit": limit}
    if username:
        query["username"] = username
    return _authorized_request("GET", "/api/admin/activity", auth_token, timeout=timeout, query=query)


def list_admin_login_history(
    auth_token: str,
    username: str | None = None,
    limit: int = 200,
    timeout: float = 5.0,
) -> dict:
    query: dict[str, Any] = {"limit": limit}
    if username:
        query["username"] = username
    return _authorized_request("GET", "/api/admin/login-history", auth_token, timeout=timeout, query=query)
