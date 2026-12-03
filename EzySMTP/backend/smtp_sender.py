"""Campaign sending over plain SMTP (stdlib `smtplib`), with no browser involved.

Each SMTP credential keeps one open connection for the whole campaign so a
lane doesn't pay a TLS handshake + AUTH per email; the caller owns that
connection object and closes it when the lane finishes.
"""
from __future__ import annotations

import csv
import re
import smtplib
import ssl
from email.utils import formatdate, make_msgid
from pathlib import Path

import certifi

from backend.gmail_oauth import _build_mime_message

DEFAULT_HOST = "smtp.gmail.com"
DEFAULT_PORT = 587
SECURITY_OPTIONS = ("Auto", "None", "SSL", "TLS", "TLS when available")
AUTO_RANDOM_SENDER_NAME = "Auto (Random Name)"
ACCOUNT_SENDER_NAME = "Google account name"
SENDER_NAME_OPTIONS = ("Auto", AUTO_RANDOM_SENDER_NAME, "$fullname", "$spanishname", "Custom")
# Gmail API accounts also have a real name on Google's side; keep it the default there.
API_SENDER_NAME_OPTIONS = (ACCOUNT_SENDER_NAME, *SENDER_NAME_OPTIONS)
SENDER_NAME_TOOLTIPS = {
    ACCOUNT_SENDER_NAME: "The Gmail account's own name from Google",
    "Auto": "A random full name picked once per account and kept for every campaign",
    AUTO_RANDOM_SENDER_NAME: "A new random full name for each account every campaign",
    "$fullname": "A random full name from the $fullname tag for each account every campaign",
    "$spanishname": "A random Spanish name from the $spanishname tag for each account every campaign",
    "Custom": "Type one sender name used by every account",
}

_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
_TIMEOUT_SECONDS = 30

# Google shows App Passwords as four space-separated groups of four letters.
# The separator is matched loosely (any single repeated character, not just
# an ASCII space) because a file saved in a legacy single-byte encoding other
# than the one it's read back in can turn that space into almost anything —
# a non-breaking space, a replacement character, an accented letter, etc.
# Requiring the same byte in all three slots keeps this from matching a
# genuine 19-character password that just isn't one of these.
_GOOGLE_APP_PASSWORD = re.compile(r"^([a-z]{4})(.)([a-z]{4})\2([a-z]{4})\2([a-z]{4})$")
_CREDENTIAL_LINE = re.compile(r"^\s*([^\s,;:|]+@[^\s,;:|]+)\s*[,;:|\t ]\s*(.+?)\s*$")


class SmtpAuthError(RuntimeError):
    """The server rejected the username/password; retrying won't help."""


def resolve_security(security: str, port: int) -> str:
    """Map the UI choice to one concrete transport: ssl, starttls, starttls-optional or none.

    Auto follows the port's convention: 465 is implicit TLS, 587 is the
    submission port where STARTTLS is mandatory, anything else upgrades to
    TLS only if the server offers it.
    """
    if security == "SSL":
        return "ssl"
    if security == "TLS":
        return "starttls"
    if security == "TLS when available":
        return "starttls-optional"
    if security == "None":
        return "none"
    if port == 465:
        return "ssl"
    if port == 587:
        return "starttls"
    return "starttls-optional"


def connect(host: str, port: int, security: str, username: str, password: str) -> smtplib.SMTP:
    transport = resolve_security(security, port)
    try:
        if transport == "ssl":
            client: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=_TIMEOUT_SECONDS, context=_SSL_CONTEXT)
        else:
            client = smtplib.SMTP(host, port, timeout=_TIMEOUT_SECONDS)
        client.ehlo()
        if transport in {"starttls", "starttls-optional"}:
            if client.has_extn("starttls"):
                client.starttls(context=_SSL_CONTEXT)
                client.ehlo()
            elif transport == "starttls":
                client.close()
                raise RuntimeError(f"{host}:{port} does not support TLS. Choose another Security option.")
    except (OSError, smtplib.SMTPException) as exc:
        raise RuntimeError(f"Could not connect to {host}:{port} — {exc}") from exc

    if password:
        try:
            client.login(username, password)
        except smtplib.SMTPAuthenticationError as exc:
            close(client)
            detail = exc.smtp_error.decode("utf-8", errors="replace") if isinstance(exc.smtp_error, bytes) else str(exc.smtp_error)
            hint = " Gmail needs an App Password, not the normal account password." if "gmail" in host.lower() else ""
            raise SmtpAuthError(f"Login rejected for {username} ({exc.smtp_code}): {detail.strip()}.{hint}") from exc
        except smtplib.SMTPNotSupportedError as exc:
            close(client)
            raise RuntimeError(
                f"{host}:{port} does not allow login without TLS. Set Security to Auto, SSL or TLS."
            ) from exc
    return client


def close(client: smtplib.SMTP | None) -> None:
    if client is None:
        return
    try:
        client.quit()
    except Exception:
        try:
            client.close()
        except Exception:
            pass


def send_message(
    client: smtplib.SMTP,
    sender_email: str,
    to: str,
    subject: str,
    body_text: str,
    *,
    sender_name: str = "",
    html_body: str | None = None,
    attachment_paths: list[Path] | None = None,
) -> None:
    domain = sender_email.rsplit("@", 1)[-1] if "@" in sender_email else None
    raw = _build_mime_message(
        sender_email,
        sender_name,
        to,
        subject,
        body_text,
        html_body,
        attachment_paths or [],
        extra_headers={"Date": formatdate(localtime=True), "Message-ID": make_msgid(domain=domain)},
    )
    refused = client.sendmail(sender_email, [to], raw)
    if refused:
        code, reason = refused.get(to, (0, b""))
        reason_text = reason.decode("utf-8", errors="replace") if isinstance(reason, bytes) else str(reason)
        raise RuntimeError(f"Server refused {to} ({code}): {reason_text}")


def is_connection_error(exc: BaseException) -> bool:
    """True when the open connection is unusable and a fresh one may succeed."""
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return True
    # smtplib.SMTPException subclasses OSError; those are protocol replies, not dropped sockets.
    return isinstance(exc, OSError) and not isinstance(exc, smtplib.SMTPException)


CREDENTIAL_FILE_SUFFIXES = (".csv", ".xlsx", ".xlsm", ".xls", ".txt")
MAX_SMTP_ACCOUNTS = 100
SAMPLE_CREDENTIALS_CSV = (
    "email,password,host,port,security\r\n"
    "sender1@gmail.com,abcdefghijklmnop,smtp.gmail.com,587,Auto\r\n"
    "sender2@yourdomain.com,your-smtp-password,mail.yourdomain.com,587,Auto\r\n"
)


def normalize_port(value: object, default: int = DEFAULT_PORT) -> int:
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError, AttributeError):
        return default
    return port if 1 <= port <= 65535 else default


def normalize_security(value: object) -> str:
    text = str(value or "").strip()
    return text if text in SECURITY_OPTIONS else "Auto"


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    # Excel stores an all-digit password as a number; 123456 must not become "123456.0".
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _credential_record(
    email: str, password: str, host: object = "", port: object = "", security: object = ""
) -> dict[str, object]:
    match = _GOOGLE_APP_PASSWORD.match(password)
    if match:
        password = match.group(1) + match.group(3) + match.group(4) + match.group(5)
    return {
        "email": email.strip(),
        "password": password,
        "host": str(host).strip() or DEFAULT_HOST,
        "port": normalize_port(port),
        "security": normalize_security(security),
    }


def _credentials_from_rows(rows) -> list[dict[str, object]]:
    """First cell containing "@" is the email, the next its password, then
    optionally host, port and security — each may be left blank, in which
    case the row defaults to Gmail's server, so a mix of Gmail accounts and
    other domains can share one file.

    A header row has no "@" so it is skipped; a single "email:password"
    cell with no extra columns is split the same way text files are.
    """
    credentials: list[dict[str, object]] = []
    for raw_row in rows:
        cells = [_cell_text(value) for value in raw_row]
        for index, cell in enumerate(cells):
            if "@" not in cell:
                continue
            rest = cells[index + 1 :]
            password = rest[0] if rest else ""
            if password:
                host = rest[1] if len(rest) > 1 else ""
                port = rest[2] if len(rest) > 2 else ""
                security = rest[3] if len(rest) > 3 else ""
                credentials.append(_credential_record(cell, password, host, port, security))
            else:
                credentials.extend(parse_credentials(cell))
            break
    return credentials


def read_credentials_file(path: Path) -> list[dict[str, object]]:
    """Read credential rows from a .csv, .xlsx/.xlsm, .xls or .txt file (first sheet only)."""
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            return _credentials_from_rows(workbook.active.iter_rows(values_only=True))
        finally:
            workbook.close()
    if suffix == ".xls":
        import xlrd

        book = xlrd.open_workbook(str(path))
        sheet = book.sheet_by_index(0)
        return _credentials_from_rows(sheet.row_values(index) for index in range(sheet.nrows))
    return parse_credentials(_read_text_robust(path))


def _read_text_robust(path: Path) -> str:
    """Decode a .csv/.txt file whatever encoding it was saved in.

    Excel's plain "CSV" export (as opposed to "CSV UTF-8") writes the
    system codepage, e.g. Windows-1252 — a lone 0xA0 (its non-breaking
    space) isn't valid UTF-8, so strict utf-8 decoding fails outright
    rather than silently replacing bytes with U+FFFD and corrupting
    passwords copied from a web page.
    """
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def parse_credentials(text: str) -> list[dict[str, object]]:
    """Read one credential per line: `email<sep>password[<sep>host<sep>port<sep>security]`.

    Separators: comma, colon, semicolon, pipe, tab or space. Host, port and
    security are optional and default to Gmail's server when left out.
    Lines without an email address — headers, blanks, comments — are skipped.
    """
    credentials: list[dict[str, object]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip().lstrip("﻿")
        if not line or line.startswith("#"):
            continue
        email = password = ""
        extra: list[str] = []
        if '"' in line:
            fields = [field.strip() for field in next(csv.reader([line]), [])]
            if len(fields) >= 2 and "@" in fields[0]:
                email, password = fields[0], fields[1]
                extra = fields[2:]
        if not email:
            match = _CREDENTIAL_LINE.match(line)
            if not match:
                continue
            email, rest = match.group(1), match.group(2)
            # A Google App Password is "xxxx xxxx xxxx xxxx" — splitting on
            # every separator (including space) would break it apart, so only
            # split on a separator that actually appears, trying the ones a
            # password can't contain first.
            for sep in (",", ";", "|"):
                if sep in rest:
                    parts = [part.strip() for part in rest.split(sep)]
                    password, *extra = parts
                    break
            else:
                password = rest
        host = extra[0] if len(extra) > 0 else ""
        port = extra[1] if len(extra) > 1 else ""
        security = extra[2] if len(extra) > 2 else ""
        if email and password:
            credentials.append(_credential_record(email, password, host, port, security))
    return credentials
