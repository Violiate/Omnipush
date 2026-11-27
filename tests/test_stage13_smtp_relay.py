"""Stage 13 tests: Built-in SMTP Relay (multi-password isolation, multi-upstream routing,
MIME preservation, push bridge, security hardening, STARTTLS/SSL, REST API, backup masking, UI)."""

from __future__ import annotations

import asyncio
import base64
import email
import email.header
import email.policy
from email.mime.application import MIMEApplication
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import json
from pathlib import Path
import re
import smtplib
import ssl
import tempfile
import unittest
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import httpx

from omnipush.backup import BackupManager
from omnipush.engine import OmniPushEngine
from omnipush.models import (
    AppToken,
    ChannelInstance,
    PushDispatchReport,
    PushMessage,
    SmtpRelayUpstream,
)
from omnipush.server.app import create_app
from omnipush.server.auth import reset_app_token_rate_limiter
from omnipush.smtp_relay import (
    RELAY_HOP_HEADER,
    SECRET_MASK,
    SmtpRelayManager,
    match_recipient_allowlist,
    rewrite_mime_message,
    verify_relay_password,
)
from omnipush.storage import OmniPushStorage

WEB_STATIC_DIR = Path(__file__).resolve().parent.parent / "omnipush" / "web" / "static"

# Minimal valid 1x1 PNG image bytes
_TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
_SAMPLE_PDF_BYTES = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n\x00\xff\xfe\xfd%%EOF\n"

# Test-only self-signed ECDSA P-256 certificate for 127.0.0.1 / localhost (valid 2024-01-01 to 2049-12-31).
# Embedded directly so STARTTLS / implicit SSL tests run deterministically offline without requiring openssl CLI.
_TEST_LOCALHOST_CERT_PEM = """-----BEGIN CERTIFICATE-----
MIIBhTCCASugAwIBAgICEAAwCgYIKoZIzj0EAwIwFDESMBAGA1UEAwwJbG9jYWxo
b3N0MB4XDTI0MDEwMTAwMDAwMFoXDTQ5MTIzMTIzNTk1OVowFDESMBAGA1UEAwwJ
bG9jYWxob3N0MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE6gsq8968mU8PVpVT
/J4fTClFfUuatITxG8pNthz4Yxx1CScM9IsNU7EW4Qbermn4xERkNmyXflUZ46Nz
FWvTk6NtMGswGgYDVR0RBBMwEYcEfwAAAYIJbG9jYWxob3N0MAwGA1UdEwQFMAMB
Af8wCwYDVR0PBAQDAgKkMBMGA1UdJQQMMAoGCCsGAQUFBwMBMB0GA1UdDgQWBBR8
tO9gvAmZ9Mi+P077P+qnd1ikbTAKBggqhkjOPQQDAgNIADBFAiBwRa73R9ZPIwhq
dPStp5pIbQstM1VNIihpGTOonT3RiwIhANvwEZMVgvkQEj9NKzScvYasbHaHRG7n
UTKjfsCU5fYH
-----END CERTIFICATE-----
"""

_TEST_LOCALHOST_KEY_PEM = """-----BEGIN EC PRIVATE KEY-----
MHcCAQEEIPLCZGYK0olWsvEySeXzVak60A5c5nMTpgM174vUjzeyoAoGCCqGSM49
AwEHoUQDQgAE6gsq8968mU8PVpVT/J4fTClFfUuatITxG8pNthz4Yxx1CScM9IsN
U7EW4Qbermn4xERkNmyXflUZ46NzFWvTkw==
-----END EC PRIVATE KEY-----
"""


async def _shutdown_app_managers(app: Any) -> None:
    """Cleanly stop all background managers attached to a FastAPI app."""
    for attr in (
        "smtp_relay_manager",
        "inbox_manager",
        "watcher_manager",
        "remote_bridge",
        "escalation_manager",
        "watchdog_manager",
        "mcp_guard_manager",
    ):
        mgr = getattr(app.state, attr, None)
        if mgr is not None and hasattr(mgr, "shutdown"):
            try:
                await mgr.shutdown()
            except Exception:
                pass
    eng = getattr(app.state, "engine", None)
    if eng is not None and hasattr(eng, "aclose"):
        try:
            await eng.aclose()
        except Exception:
            pass


class _LocalMockUpstreamSmtpServer:
    """Lightweight offline asyncio SMTP server used to test real upstream TCP auth & delivery."""

    def __init__(self, expected_user: str = "relay@example.com", expected_pass: str = "UP_PASS_OK") -> None:
        self.expected_user = expected_user
        self.expected_pass = expected_pass
        self.received: List[Dict[str, Any]] = []
        self._server: Optional[asyncio.base_events.Server] = None
        self.port: int = 0

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle, host="127.0.0.1", port=0)
        sockname = self._server.sockets[0].getsockname()
        self.port = int(sockname[1])
        return self.port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=2.0)
            except Exception:
                pass
            self._server = None

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            writer.write(b"220 mock.upstream.local ESMTP Ready\r\n")
            await writer.drain()
            mail_from = ""
            rcpt_to: List[str] = []
            while True:
                raw = await asyncio.wait_for(reader.readline(), timeout=5.0)
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                upper = line.upper()
                if upper.startswith("EHLO"):
                    writer.write(
                        b"250-mock.upstream.local Hello\r\n"
                        b"250-AUTH PLAIN LOGIN\r\n"
                        b"250 8BITMIME\r\n"
                    )
                    await writer.drain()
                elif upper.startswith("HELO"):
                    writer.write(b"250 mock.upstream.local Hello\r\n")
                    await writer.drain()
                elif upper.startswith("AUTH PLAIN"):
                    parts = line.split(None, 2)
                    if len(parts) == 3:
                        b64 = parts[2]
                    else:
                        writer.write(b"334 \r\n")
                        await writer.drain()
                        b64 = (await asyncio.wait_for(reader.readline(), timeout=5.0)).decode("ascii").strip()
                    decoded = base64.b64decode(b64).split(b"\x00")
                    user = decoded[1].decode("utf-8") if len(decoded) == 3 else ""
                    pwd = decoded[2].decode("utf-8") if len(decoded) == 3 else ""
                    if user == self.expected_user and pwd == self.expected_pass:
                        writer.write(b"235 2.7.0 Authentication successful\r\n")
                    else:
                        writer.write(b"535 5.7.8 Authentication credentials invalid\r\n")
                    await writer.drain()
                elif upper.startswith("AUTH LOGIN"):
                    parts = line.split(None, 2)
                    if len(parts) == 3:
                        user_b64 = parts[2]
                    else:
                        writer.write(b"334 VXNlcm5hbWU6\r\n")
                        await writer.drain()
                        user_b64 = (await asyncio.wait_for(reader.readline(), timeout=5.0)).decode("ascii").strip()
                    user = base64.b64decode(user_b64).decode("utf-8")
                    writer.write(b"334 UGFzc3dvcmQ6\r\n")
                    await writer.drain()
                    pass_b64 = (await asyncio.wait_for(reader.readline(), timeout=5.0)).decode("ascii").strip()
                    pwd = base64.b64decode(pass_b64).decode("utf-8")
                    if user == self.expected_user and pwd == self.expected_pass:
                        writer.write(b"235 2.7.0 Authentication successful\r\n")
                    else:
                        writer.write(b"535 5.7.8 Authentication credentials invalid\r\n")
                    await writer.drain()
                elif upper.startswith("MAIL FROM:"):
                    m = re.search(r"<([^>]*)>", line)
                    mail_from = m.group(1) if m else ""
                    rcpt_to = []
                    writer.write(b"250 2.1.0 OK\r\n")
                    await writer.drain()
                elif upper.startswith("RCPT TO:"):
                    m = re.search(r"<([^>]*)>", line)
                    if m:
                        rcpt_to.append(m.group(1))
                    writer.write(b"250 2.1.5 OK\r\n")
                    await writer.drain()
                elif upper == "DATA":
                    writer.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                    await writer.drain()
                    chunks: List[bytes] = []
                    while True:
                        dline = await asyncio.wait_for(reader.readline(), timeout=5.0)
                        if not dline or dline == b".\r\n":
                            break
                        if dline.startswith(b".."):
                            dline = dline[1:]
                        chunks.append(dline)
                    self.received.append(
                        {
                            "mail_from": mail_from,
                            "rcpt_to": list(rcpt_to),
                            "raw_bytes": b"".join(chunks),
                        }
                    )
                    writer.write(b"250 2.0.0 OK\r\n")
                    await writer.drain()
                elif upper == "RSET":
                    mail_from = ""
                    rcpt_to = []
                    writer.write(b"250 2.0.0 OK\r\n")
                    await writer.drain()
                elif upper == "NOOP":
                    writer.write(b"250 2.0.0 OK\r\n")
                    await writer.drain()
                elif upper == "QUIT":
                    writer.write(b"221 2.0.0 Bye\r\n")
                    await writer.drain()
                    break
                else:
                    writer.write(b"502 Command not implemented\r\n")
                    await writer.drain()
        except Exception:
            pass
        finally:
            try:
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
            except Exception:
                pass


async def _read_smtp_reply(reader: asyncio.StreamReader, timeout: float = 5.0) -> Tuple[int, str]:
    """Read a single or multi-line SMTP response from an asyncio StreamReader."""
    lines: List[str] = []
    code = 0
    while True:
        raw = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if not raw:
            break
        text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        lines.append(text)
        if len(text) >= 3 and text[:3].isdigit():
            code = int(text[:3])
            if len(text) == 3 or text[3] == " ":
                break
    return code, "\n".join(lines)


async def _send_cmd(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    raw: bytes,
    timeout: float = 5.0,
) -> Tuple[int, str]:
    writer.write(raw)
    await writer.drain()
    return await _read_smtp_reply(reader, timeout=timeout)


def _smtp_send_sync(
    host: str,
    port: int,
    username: str,
    password: str,
    mail_from: str,
    rcpt_to: List[str],
    raw_msg: bytes,
    *,
    auth_method: str = "auto",
    use_starttls: bool = False,
    use_ssl: bool = False,
    ssl_context: Optional[ssl.SSLContext] = None,
) -> None:
    """Send an email via real stdlib smtplib.SMTP / SMTP_SSL (meant for asyncio.to_thread)."""
    if use_ssl:
        smtp: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=10, context=ssl_context)
    else:
        smtp = smtplib.SMTP(host, port, timeout=10)
    try:
        smtp.ehlo("testclient.local")
        if use_starttls:
            smtp.starttls(context=ssl_context)
            smtp.ehlo("testclient.local")

        if auth_method == "plain":
            token = base64.b64encode(f"\x00{username}\x00{password}".encode("utf-8")).decode("ascii")
            code, resp = smtp.docmd("AUTH", f"PLAIN {token}")
            if code != 235:
                raise smtplib.SMTPAuthenticationError(code, resp)
        elif auth_method == "login":
            code, resp = smtp.docmd("AUTH", "LOGIN")
            if code != 334:
                raise smtplib.SMTPAuthenticationError(code, resp)
            code, resp = smtp.docmd(base64.b64encode(username.encode("utf-8")).decode("ascii"))
            if code != 334:
                raise smtplib.SMTPAuthenticationError(code, resp)
            code, resp = smtp.docmd(base64.b64encode(password.encode("utf-8")).decode("ascii"))
            if code != 235:
                raise smtplib.SMTPAuthenticationError(code, resp)
        else:
            smtp.login(username, password)

        smtp.sendmail(mail_from, rcpt_to, raw_msg)
    finally:
        try:
            smtp.quit()
        except Exception:
            try:
                smtp.close()
            except Exception:
                pass


def _build_simple_utf8_email(
    from_header: str,
    to_header: str,
    subject: str,
    body: str,
    extra_headers: Optional[Dict[str, str]] = None,
) -> bytes:
    msg = MIMEText(body, "plain", "utf-8")
    msg["From"] = from_header
    msg["To"] = to_header
    msg["Subject"] = email.header.Header(subject, "utf-8")
    for k, v in (extra_headers or {}).items():
        msg[k] = v
    return msg.as_bytes()


def _build_gbk_email_with_image(
    subject: str,
    from_display: str,
    from_addr: str,
    html_body: str,
    png_bytes: bytes,
) -> bytes:
    msg = MIMEMultipart()
    msg["Subject"] = str(email.header.Header(subject, "gbk"))
    msg["From"] = f"{email.header.Header(from_display, 'gbk').encode()} <{from_addr}>"
    msg["To"] = "alert@example.com"
    msg.attach(MIMEText(html_body, "html", "gbk"))
    img = MIMEImage(png_bytes, _subtype="png")
    img.add_header("Content-Disposition", "attachment", filename="chart_gbk.png")
    msg.attach(img)
    return msg.as_bytes()


class TestStage13SmtpRelay(unittest.IsolatedAsyncioTestCase):
    """Comprehensive offline Stage 13 SMTP Relay functional, security & API test suite."""

    async def asyncSetUp(self) -> None:
        reset_app_token_rate_limiter()
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.storage = OmniPushStorage(self.tmp_root / "stage13.db")
        self.engine = OmniPushEngine(storage=self.storage, retry_base_delay=0.0)
        self.app = create_app(engine=self.engine, storage=self.storage)
        self.relay: SmtpRelayManager = self.app.state.smtp_relay_manager

        self.delivered: List[Dict[str, Any]] = []
        self._upstream_behavior: Dict[str, Any] = {}

        def _fake_upstream_sender(
            upstream: SmtpRelayUpstream,
            envelope_from: str,
            rcpt_to: List[str],
            mime_bytes: bytes,
        ) -> None:
            hook = self._upstream_behavior.get(upstream.id)
            if callable(hook):
                hook(upstream, envelope_from, rcpt_to, mime_bytes)
            elif isinstance(hook, BaseException):
                raise hook
            self.delivered.append(
                {
                    "upstream_id": upstream.id,
                    "upstream_name": upstream.name,
                    "upstream_password": upstream.password,
                    "envelope_from": envelope_from,
                    "rcpt_to": list(rcpt_to),
                    "mime_bytes": mime_bytes,
                }
            )

        self.relay._upstream_sender_fn = _fake_upstream_sender

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("127.0.0.1", 51300)),
            base_url="http://127.0.0.1:8765",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        await _shutdown_app_managers(self.app)
        self.storage.close()
        self._tmpdir.cleanup()
        reset_app_token_rate_limiter()

    async def _start_relay(self, **config_overrides: Any) -> int:
        payload: Dict[str, Any] = {
            "enabled": True,
            "listen_host": "127.0.0.1",
            "listen_port": 0,
            "tls_mode": "plain",
            "require_tls_for_auth": False,
        }
        payload.update(config_overrides)
        resp = await self.client.put("/api/v1/smtp-relay/config", json=payload)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertTrue(data["running"], f"Relay failed to start: {data}")
        self.assertGreater(data["bound_port"], 0)
        return int(data["bound_port"])

    async def _create_upstream(
        self,
        name: str = "主发件邮箱",
        host: str = "smtp.mock.local",
        port: int = 465,
        security: str = "ssl",
        user: str = "relay@qq.com",
        password: str = "REAL_UPSTREAM_AUTH_CODE_999",
        sender: str = "relay@qq.com",
        sender_name: str = "统一发信中心",
        daily_limit: int = 0,
    ) -> Dict[str, Any]:
        resp = await self.client.post(
            "/api/v1/smtp-relay/upstreams",
            json={
                "name": name,
                "host": host,
                "port": port,
                "security": security,
                "user": user,
                "password": password,
                "sender": sender,
                "sender_name": sender_name,
                "daily_limit": daily_limit,
            },
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()

    async def _create_account(self, **kwargs: Any) -> Tuple[Dict[str, Any], str]:
        resp = await self.client.post("/api/v1/smtp-relay/accounts", json=kwargs)
        self.assertEqual(resp.status_code, 201, resp.text)
        body = resp.json()
        return body["account"], body["password"]

    # -----------------------------------------------------------------------
    # 1. Single Upstream, Multiple Isolated Sub-Accounts + Instant Revocation/Rotation
    # -----------------------------------------------------------------------

    async def test_01_single_upstream_multi_subaccounts_instant_revocation_and_rotation(
        self,
    ) -> None:
        port = await self._start_relay()
        upstream = await self._create_upstream(
            name="QQ 主邮箱",
            user="owner@qq.com",
            password="REAL_QQ_MASTER_AUTH_SECRET",
            sender="owner@qq.com",
        )

        acc_gitlab, pwd_gitlab = await self._create_account(name="GitLab", username="gitlab")
        acc_nas, pwd_nas = await self._create_account(name="群晖 NAS", username="nas")
        acc_script, pwd_script = await self._create_account(
            name="测试脚本", username="test_script"
        )

        # All 3 sub-accounts authenticate via real TCP smtplib (both AUTH PLAIN and AUTH LOGIN)
        raw_msg = _build_simple_utf8_email(
            "Service <svc@internal.local>", "me@example.com", "健康检查", "一切正常"
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "gitlab",
            pwd_gitlab,
            "gitlab@internal.local",
            ["me@example.com"],
            raw_msg,
            auth_method="plain",
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "nas",
            pwd_nas,
            "nas@internal.local",
            ["me@example.com"],
            raw_msg,
            auth_method="login",
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "test_script",
            pwd_script,
            "script@internal.local",
            ["me@example.com"],
            raw_msg,
            auth_method="auto",
        )

        self.assertEqual(len(self.delivered), 3)
        for item in self.delivered:
            self.assertEqual(item["upstream_id"], upstream["id"])
            self.assertEqual(item["envelope_from"], "owner@qq.com")

        # Open 3 already-authenticated TCP sessions for test_script BEFORE revoking:
        #   conn_a: authenticated, waiting before MAIL FROM
        #   conn_b: authenticated + MAIL FROM done, waiting before RCPT TO
        #   conn_c: authenticated + MAIL FROM + RCPT TO done, waiting before DATA
        auth_b64 = base64.b64encode(f"\x00test_script\x00{pwd_script}".encode("utf-8")).decode("ascii")

        async def _open_authed_conn() -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            r, w = await asyncio.open_connection("127.0.0.1", port)
            code, _ = await _read_smtp_reply(r)
            self.assertEqual(code, 220)
            code, _ = await _send_cmd(r, w, b"EHLO held.local\r\n")
            self.assertEqual(code, 250)
            code, _ = await _send_cmd(r, w, f"AUTH PLAIN {auth_b64}\r\n".encode("ascii"))
            self.assertEqual(code, 235)
            return r, w

        r_a, w_a = await _open_authed_conn()
        r_b, w_b = await _open_authed_conn()
        r_c, w_c = await _open_authed_conn()
        try:
            code, _ = await _send_cmd(r_b, w_b, b"MAIL FROM:<script@internal.local>\r\n")
            self.assertEqual(code, 250)
            code, _ = await _send_cmd(r_c, w_c, b"MAIL FROM:<script@internal.local>\r\n")
            self.assertEqual(code, 250)
            code, _ = await _send_cmd(r_c, w_c, b"RCPT TO:<me@example.com>\r\n")
            self.assertEqual(code, 250)

            # Admin disables test_script immediately!
            dis_resp = await self.client.put(
                f"/api/v1/smtp-relay/accounts/{acc_script['id']}",
                json={"enabled": False},
            )
            self.assertEqual(dis_resp.status_code, 200)

            # Old password immediately fails new login
            with self.assertRaises(smtplib.SMTPAuthenticationError):
                await asyncio.to_thread(
                    _smtp_send_sync,
                    "127.0.0.1",
                    port,
                    "test_script",
                    pwd_script,
                    "script@internal.local",
                    ["me@example.com"],
                    raw_msg,
                )

            # ALL THREE already-authenticated open TCP connections MUST be rejected with 530!
            code_a, _ = await _send_cmd(r_a, w_a, b"MAIL FROM:<script@internal.local>\r\n")
            self.assertEqual(code_a, 530)
            code_b, _ = await _send_cmd(r_b, w_b, b"RCPT TO:<me@example.com>\r\n")
            self.assertEqual(code_b, 530)
            code_c, _ = await _send_cmd(r_c, w_c, b"DATA\r\n")
            self.assertEqual(code_c, 530)
        finally:
            for w in (w_a, w_b, w_c):
                w.close()
                await w.wait_closed()

        # Re-enable test_script, open an authenticated connection, then ROTATE password!
        en_resp = await self.client.put(
            f"/api/v1/smtp-relay/accounts/{acc_script['id']}",
            json={"enabled": True},
        )
        self.assertEqual(en_resp.status_code, 200)

        r_rot, w_rot = await _open_authed_conn()
        try:
            rot_resp = await self.client.post(
                f"/api/v1/smtp-relay/accounts/{acc_script['id']}/rotate"
            )
            self.assertEqual(rot_resp.status_code, 200, rot_resp.text)
            new_pwd_script = rot_resp.json()["password"]
            self.assertNotEqual(new_pwd_script, pwd_script)

            # Open connection authenticated with old password MUST be rejected immediately with 530!
            code_rot, _ = await _send_cmd(r_rot, w_rot, b"MAIL FROM:<script@internal.local>\r\n")
            self.assertEqual(code_rot, 530)
        finally:
            w_rot.close()
            await w_rot.wait_closed()

        # Old password fails new login; rotated password works immediately!
        with self.assertRaises(smtplib.SMTPAuthenticationError):
            await asyncio.to_thread(
                _smtp_send_sync,
                "127.0.0.1",
                port,
                "test_script",
                pwd_script,
                "script@internal.local",
                ["me@example.com"],
                raw_msg,
            )

        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "test_script",
            new_pwd_script,
            "script@internal.local",
            ["me@example.com"],
            raw_msg,
        )

        # gitlab and nas continue sending completely uninterrupted with zero config changes!
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "gitlab",
            pwd_gitlab,
            "gitlab@internal.local",
            ["me@example.com"],
            raw_msg,
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "nas",
            pwd_nas,
            "nas@internal.local",
            ["me@example.com"],
            raw_msg,
        )
        self.assertEqual(len(self.delivered), 6)

    # -----------------------------------------------------------------------
    # 2. Multi-Upstream Routing: Fixed, Failover, Round-Robin, Daily Quota Skip
    # -----------------------------------------------------------------------

    async def test_02_multi_upstream_routing_fixed_failover_round_robin_and_quota_skip(
        self,
    ) -> None:
        port = await self._start_relay()
        u1 = await self._create_upstream(
            name="出口一-QQ", user="u1@qq.com", sender="u1@qq.com", host="u1.mock.local"
        )
        u2 = await self._create_upstream(
            name="出口二-163", user="u2@163.com", sender="u2@163.com", host="u2.mock.local"
        )

        raw_msg = _build_simple_utf8_email(
            "App <app@local.lan>", "user@example.com", "多出口路由测试", "hello"
        )

        # (A) Fixed upstream pinned to [u2]
        _, pwd_fixed = await self._create_account(
            name="固定走出口二", username="acc_fixed", upstream_ids=[u2["id"]]
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "acc_fixed",
            pwd_fixed,
            "app@local.lan",
            ["user@example.com"],
            raw_msg,
        )
        self.assertEqual(self.delivered[-1]["upstream_id"], u2["id"])
        self.assertEqual(self.delivered[-1]["envelope_from"], "u2@163.com")

        # (B) Failover: u1 raises SMTPServerDisconnected -> automatically falls back to u2
        acc_fo, pwd_fo = await self._create_account(
            name="主备兜底账号",
            username="acc_failover",
            upstream_ids=[u1["id"], u2["id"]],
            routing_strategy="failover",
        )
        self._upstream_behavior[u1["id"]] = smtplib.SMTPServerDisconnected("upstream u1 dropped")

        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "acc_failover",
            pwd_fo,
            "app@local.lan",
            ["user@example.com"],
            raw_msg,
        )
        self.assertEqual(self.delivered[-1]["upstream_id"], u2["id"])

        u1_after = self.storage.get_smtp_relay_upstream(u1["id"])
        u2_after = self.storage.get_smtp_relay_upstream(u2["id"])
        assert u1_after is not None and u2_after is not None
        self.assertEqual(u1_after.total_failed, 1)
        self.assertTrue(bool(u1_after.last_error))
        self.assertEqual(u2_after.total_sent, 2)

        logs_resp = await self.client.get(
            f"/api/v1/smtp-relay/logs?account_id={acc_fo['id']}&limit=5"
        )
        self.assertEqual(logs_resp.status_code, 200)
        fo_logs = logs_resp.json()["items"]
        self.assertEqual(len(fo_logs), 1)
        self.assertEqual(fo_logs[0]["status"], "sent")
        self.assertEqual(fo_logs[0]["upstream_id"], u2["id"])
        self.assertEqual(fo_logs[0]["upstream_name"], "出口二-163")

        # Clear u1 failure for round-robin tests
        self._upstream_behavior.pop(u1["id"], None)

        # (C) Round-robin: alternates u1, u2, u1, u2 AND still fails over if one fails!
        _, pwd_rr = await self._create_account(
            name="轮流分摊账号",
            username="acc_rr",
            upstream_ids=[u1["id"], u2["id"]],
            routing_strategy="round_robin",
        )
        start_idx = len(self.delivered)
        for _ in range(4):
            await asyncio.to_thread(
                _smtp_send_sync,
                "127.0.0.1",
                port,
                "acc_rr",
                pwd_rr,
                "app@local.lan",
                ["user@example.com"],
                raw_msg,
            )
        rr_seq = [d["upstream_id"] for d in self.delivered[start_idx:]]
        self.assertEqual(rr_seq, [u1["id"], u2["id"], u1["id"], u2["id"]])

        # Next RR turn is u1; simulate u1 connection error -> automatically fails over to u2!
        self._upstream_behavior[u1["id"]] = ConnectionRefusedError("u1 refused")
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "acc_rr",
            pwd_rr,
            "app@local.lan",
            ["user@example.com"],
            raw_msg,
        )
        self.assertEqual(self.delivered[-1]["upstream_id"], u2["id"])
        self._upstream_behavior.pop(u1["id"], None)

        # (D) Upstream daily quota skip: u_q1 has daily_limit=1 -> 2nd mail skips u_q1 to u_q2
        u_q1 = await self._create_upstream(
            name="限额主出口", user="q1@qq.com", sender="q1@qq.com", daily_limit=1
        )
        u_q2 = await self._create_upstream(
            name="限额备出口", user="q2@163.com", sender="q2@163.com", daily_limit=0
        )
        _, pwd_q = await self._create_account(
            name="额度切换账号",
            username="acc_quota",
            upstream_ids=[u_q1["id"], u_q2["id"]],
            routing_strategy="failover",
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "acc_quota",
            pwd_q,
            "app@local.lan",
            ["user@example.com"],
            raw_msg,
        )
        self.assertEqual(self.delivered[-1]["upstream_id"], u_q1["id"])

        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "acc_quota",
            pwd_q,
            "app@local.lan",
            ["user@example.com"],
            raw_msg,
        )
        self.assertEqual(self.delivered[-1]["upstream_id"], u_q2["id"])

    # -----------------------------------------------------------------------
    # 3. Sender Rewrite Modes, Subject Prefix & Full Multipart MIME Preservation
    # -----------------------------------------------------------------------

    async def test_03_sender_rewrite_modes_subject_prefix_and_full_mime_preservation(
        self,
    ) -> None:
        port = await self._start_relay()
        await self._create_upstream(
            name="统一出口",
            user="relay@qq.com",
            sender="relay@qq.com",
            sender_name="公司发信中心",
        )

        # (A) rewrite_preserve_name (default) with Chinese display name + subject_prefix
        _, pwd_pres = await self._create_account(
            name="保留名称账号",
            username="acc_pres",
            sender_rewrite_mode="rewrite_preserve_name",
            subject_prefix="[NAS告警] ",
        )
        cn_from = f"{email.header.Header('群晖存储节点', 'utf-8').encode()} <nas@local.lan>"
        msg_cn = _build_simple_utf8_email(
            cn_from, "admin@example.com", "硬盘温度过高", "当前温度 58°C"
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "acc_pres",
            pwd_pres,
            "nas@local.lan",
            ["admin@example.com"],
            msg_cn,
        )
        d1 = self.delivered[-1]
        self.assertEqual(d1["envelope_from"], "relay@qq.com")
        p1 = email.message_from_bytes(d1["mime_bytes"], policy=email.policy.default)
        self.assertIn("群晖存储节点", str(p1["From"]))
        self.assertIn("relay@qq.com", str(p1["From"]))
        self.assertIn("nas@local.lan", str(p1["Reply-To"]))
        self.assertIn("群晖存储节点", str(p1["Reply-To"]))
        self.assertEqual(str(p1["Subject"]), "[NAS告警] 硬盘温度过高")
        self.assertEqual(str(p1[RELAY_HOP_HEADER]), "1")

        # Existing Reply-To MUST NOT be overwritten, and existing subject prefix MUST NOT double-prefix
        msg_existing_rt = _build_simple_utf8_email(
            cn_from,
            "admin@example.com",
            "[NAS告警] 已带前缀主题",
            "正文",
            extra_headers={"Reply-To": "ops-team@company.com"},
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "acc_pres",
            pwd_pres,
            "nas@local.lan",
            ["admin@example.com"],
            msg_existing_rt,
        )
        p2 = email.message_from_bytes(self.delivered[-1]["mime_bytes"], policy=email.policy.default)
        self.assertEqual(str(p2["Reply-To"]), "ops-team@company.com")
        self.assertEqual(str(p2["Subject"]), "[NAS告警] 已带前缀主题")

        # (B) rewrite_strict: overwrites BOTH display name and email
        _, pwd_strict = await self._create_account(
            name="严格改写账号",
            username="acc_strict",
            sender_rewrite_mode="rewrite_strict",
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "acc_strict",
            pwd_strict,
            "spoof@local.lan",
            ["admin@example.com"],
            msg_cn,
        )
        d_strict = self.delivered[-1]
        self.assertEqual(d_strict["envelope_from"], "relay@qq.com")
        p_strict = email.message_from_bytes(d_strict["mime_bytes"], policy=email.policy.default)
        self.assertIn("公司发信中心", str(p_strict["From"]))
        self.assertIn("relay@qq.com", str(p_strict["From"]))
        self.assertNotIn("群晖存储节点", str(p_strict["From"]))
        self.assertIsNone(p_strict["Reply-To"])

        # (C) passthrough: preserves original envelope sender and From header
        _, pwd_pass = await self._create_account(
            name="原样透传账号",
            username="acc_pass",
            sender_rewrite_mode="passthrough",
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "acc_pass",
            pwd_pass,
            "custom-sender@mydomain.org",
            ["admin@example.com"],
            _build_simple_utf8_email(
                "Custom Bot <custom-sender@mydomain.org>",
                "admin@example.com",
                "透传测试",
                "body",
            ),
        )
        d_pass = self.delivered[-1]
        self.assertEqual(d_pass["envelope_from"], "custom-sender@mydomain.org")
        p_pass = email.message_from_bytes(d_pass["mime_bytes"], policy=email.policy.default)
        self.assertIn("custom-sender@mydomain.org", str(p_pass["From"]))

        # (D) Full multipart MIME preservation: plain + HTML + inline CID image + binary PDF
        mixed = MIMEMultipart("mixed")
        mixed["From"] = f"{email.header.Header('报表机器人', 'utf-8').encode()} <bot@local.lan>"
        mixed["To"] = "boss@example.com"
        mixed["Subject"] = email.header.Header("每日财务报表（含图表与 PDF）", "utf-8")

        related = MIMEMultipart("related")
        alt = MIMEMultipart("alternative")
        alt.attach(MIMEText("纯文本版本：今日营收增长 18.5%。", "plain", "utf-8"))
        alt.attach(
            MIMEText(
                '<html><body><h1>日报</h1><img src="cid:chart01" /><p>营收 +18.5%</p></body></html>',
                "html",
                "utf-8",
            )
        )
        related.attach(alt)
        inline_img = MIMEImage(_TINY_PNG_BYTES, _subtype="png")
        inline_img.add_header("Content-ID", "<chart01>")
        inline_img.add_header("Content-Disposition", "inline", filename="chart.png")
        related.attach(inline_img)
        mixed.attach(related)

        pdf_part = MIMEApplication(_SAMPLE_PDF_BYTES, _subtype="pdf")
        pdf_part.add_header("Content-Disposition", "attachment", filename="daily_report.pdf")
        mixed.attach(pdf_part)

        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "acc_pres",
            pwd_pres,
            "bot@local.lan",
            ["boss@example.com"],
            mixed.as_bytes(),
        )
        out_parsed = email.message_from_bytes(
            self.delivered[-1]["mime_bytes"], policy=email.policy.default
        )
        found_plain = ""
        found_html = ""
        found_cid_bytes: Optional[bytes] = None
        found_pdf_bytes: Optional[bytes] = None
        found_pdf_name: Optional[str] = None
        for part in out_parsed.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                found_plain = part.get_content()
            elif ctype == "text/html":
                found_html = part.get_content()
            elif ctype == "image/png" and part.get("Content-ID") == "<chart01>":
                found_cid_bytes = part.get_payload(decode=True)
            elif ctype == "application/pdf":
                found_pdf_bytes = part.get_payload(decode=True)
                found_pdf_name = part.get_filename()

        self.assertIn("今日营收增长 18.5%", found_plain)
        self.assertIn("cid:chart01", found_html)
        self.assertEqual(found_cid_bytes, _TINY_PNG_BYTES)
        self.assertEqual(found_pdf_bytes, _SAMPLE_PDF_BYTES)
        self.assertEqual(found_pdf_name, "daily_report.pdf")

    # -----------------------------------------------------------------------
    # 4. Protocol Bridge Modes: push_only and both
    # -----------------------------------------------------------------------

    async def test_04_protocol_bridge_modes_push_only_and_both(self) -> None:
        port = await self._start_relay()
        await self._create_upstream(name="真实邮箱出口", user="relay@qq.com", sender="relay@qq.com")

        dispatched: List[PushMessage] = []
        should_fail_push = False

        async def _fake_dispatch(msg: PushMessage, *args: Any, **kwargs: Any) -> PushDispatchReport:
            dispatched.append(msg)
            if should_fail_push:
                raise RuntimeError("mock push channel offline")
            return PushDispatchReport(
                message_id=f"msg_{len(dispatched)}",
                title=msg.title,
                overall_success=True,
            )

        # (A) push_only: GBK Chinese subject + HTML + PNG attachment -> PushMessage, NO upstream SMTP call
        _, pwd_push = await self._create_account(
            name="老旧机房监控",
            username="legacy_ups",
            delivery_mode="push_only",
            push_profile="ops-oncall",
        )
        gbk_raw = _build_gbk_email_with_image(
            subject="机房市电断电告警",
            from_display="UPS 电源主机",
            from_addr="ups@idc.local",
            html_body=(
                "<html><head><style>body{color:red;}</style><script>evil();</script></head>"
                "<body><h2>市电中断</h2><p>UPS 电池剩余电量 65%，预计续航 22 分钟。</p></body></html>"
            ),
            png_bytes=_TINY_PNG_BYTES,
        )

        with patch.object(self.engine, "dispatch", side_effect=_fake_dispatch):
            await asyncio.to_thread(
                _smtp_send_sync,
                "127.0.0.1",
                port,
                "legacy_ups",
                pwd_push,
                "ups@idc.local",
                ["oncall@company.com"],
                gbk_raw,
            )

        self.assertEqual(len(self.delivered), 0, "push_only MUST NOT call upstream SMTP!")
        self.assertEqual(len(dispatched), 1)
        pm = dispatched[0]
        self.assertEqual(pm.source, "smtp_relay:legacy_ups")
        self.assertEqual(pm.profile, "ops-oncall")
        self.assertIn("机房市电断电告警", pm.title)
        self.assertIn("UPS 电池剩余电量 65%", pm.content)
        self.assertNotIn("evil();", pm.content)
        self.assertEqual(len(pm.attachments), 1)
        self.assertEqual(pm.attachments[0].filename, "chart_gbk.png")
        self.assertEqual(base64.b64decode(pm.attachments[0].base64_data or ""), _TINY_PNG_BYTES)

        # (B) both: sends via upstream SMTP AND pushes a copy; if push fails, SMTP STILL returns 250!
        _, pwd_both = await self._create_account(
            name="双通道告警",
            username="dual_alert",
            delivery_mode="both",
        )
        utf8_raw = _build_simple_utf8_email(
            "Alert <alert@idc.local>", "me@example.com", "核心数据库切换", "主库已切换到从库"
        )

        with patch.object(self.engine, "dispatch", side_effect=_fake_dispatch):
            await asyncio.to_thread(
                _smtp_send_sync,
                "127.0.0.1",
                port,
                "dual_alert",
                pwd_both,
                "alert@idc.local",
                ["me@example.com"],
                utf8_raw,
            )
        self.assertEqual(len(self.delivered), 1)
        self.assertEqual(len(dispatched), 2)
        self.assertEqual(dispatched[-1].source, "smtp_relay:dual_alert")

        # Now make push fail -> SMTP MUST STILL return 250 and deliver via upstream!
        should_fail_push = True
        with patch.object(self.engine, "dispatch", side_effect=_fake_dispatch):
            await asyncio.to_thread(
                _smtp_send_sync,
                "127.0.0.1",
                port,
                "dual_alert",
                pwd_both,
                "alert@idc.local",
                ["me@example.com"],
                utf8_raw,
            )
        self.assertEqual(len(self.delivered), 2)
        self.assertEqual(len(dispatched), 3)

    # -----------------------------------------------------------------------
    # 5. Security Hardening: Open Relay, Privilege Guard, Secret Masking, Policy & Quotas
    # -----------------------------------------------------------------------

    async def test_05_security_open_relay_privilege_guard_masking_allowlist_and_quotas(
        self,
    ) -> None:
        port = await self._start_relay()

        # (A) No Open Relay: MAIL FROM before AUTH -> 530
        r, w = await asyncio.open_connection("127.0.0.1", port)
        try:
            code, _ = await _read_smtp_reply(r)
            self.assertEqual(code, 220)
            code, _ = await _send_cmd(r, w, b"EHLO stranger.local\r\n")
            self.assertEqual(code, 250)
            code, _ = await _send_cmd(r, w, b"MAIL FROM:<spammer@evil.com>\r\n")
            self.assertEqual(code, 530)
        finally:
            w.close()
            await w.wait_closed()

        # (B) Privilege Escalation Guard: scoped AppToken (opk_...) MUST get 403 on /api/v1/smtp-relay/*
        self.storage.set_setting("api_key", "MASTER_ADMIN_KEY_XYZ")
        self.storage.set_setting("allow_local_no_auth", False)
        scoped_tok = self.storage.save_app_token(
            AppToken(name="scoped-ci", rate_limit_per_minute=100)
        )
        scoped_headers = {"Authorization": f"Bearer {scoped_tok.token}"}
        master_headers = {"Authorization": "Bearer MASTER_ADMIN_KEY_XYZ"}

        for method, path, body in (
            ("GET", "/api/v1/smtp-relay/status", None),
            ("PUT", "/api/v1/smtp-relay/config", {"enabled": False}),
            ("GET", "/api/v1/smtp-relay/upstreams", None),
            ("POST", "/api/v1/smtp-relay/upstreams", {"name": "x", "host": "a.b"}),
            ("POST", "/api/v1/smtp-relay/upstreams/import-channels", None),
            ("POST", "/api/v1/smtp-relay/upstreams/test", {"host": "a.b"}),
            ("GET", "/api/v1/smtp-relay/accounts", None),
            ("POST", "/api/v1/smtp-relay/accounts", {"name": "x", "username": "x1"}),
            ("GET", "/api/v1/smtp-relay/logs", None),
            ("DELETE", "/api/v1/smtp-relay/logs", None),
        ):
            resp = await self.client.request(method, path, json=body, headers=scoped_headers)
            self.assertEqual(
                resp.status_code,
                403,
                f"Scoped AppToken MUST receive 403 on {method} {path}, got {resp.status_code}: {resp.text}",
            )

        # Master API key works normally
        st_ok = await self.client.get("/api/v1/smtp-relay/status", headers=master_headers)
        self.assertEqual(st_ok.status_code, 200)

        # Restore allow_local_no_auth for rest of this test
        self.storage.set_setting("allow_local_no_auth", True)
        self.storage.set_setting("api_key", "")

        # (C) Secret Non-Leakage (accounts, upstreams, PUT mask preservation, upstream error hiding)
        u_sec = await self._create_upstream(
            name="保密上游",
            host="secret-mail.internal.corp",
            user="real@corp.com",
            password="SUPER_SECRET_UPSTREAM_PW_777",
            sender="real@corp.com",
        )
        up_list = (await self.client.get("/api/v1/smtp-relay/upstreams")).json()
        self.assertEqual(up_list[0]["password"], SECRET_MASK)
        self.assertNotIn("SUPER_SECRET_UPSTREAM_PW_777", json.dumps(up_list))

        # PUT with password="********" MUST preserve original stored password
        upd_u = await self.client.put(
            f"/api/v1/smtp-relay/upstreams/{u_sec['id']}",
            json={"name": "保密上游-改名", "password": SECRET_MASK},
        )
        self.assertEqual(upd_u.status_code, 200)
        self.assertEqual(upd_u.json()["password"], SECRET_MASK)
        stored_u = self.storage.get_smtp_relay_upstream(u_sec["id"])
        assert stored_u is not None
        self.assertEqual(stored_u.password, "SUPER_SECRET_UPSTREAM_PW_777")

        acc_sec, pwd_sec = await self._create_account(name="保密子账号", username="sec_user")
        acc_list = (await self.client.get("/api/v1/smtp-relay/accounts")).json()
        acc_item = next(a for a in acc_list if a["id"] == acc_sec["id"])
        self.assertNotIn("password_hash", acc_item)
        self.assertNotIn("password_salt", acc_item)
        self.assertNotIn(pwd_sec, json.dumps(acc_item))
        self.assertTrue(acc_item["password_hint"].startswith("smr_****"))

        # Upstream error returned to SMTP client MUST be generic 451 and NEVER leak password or host
        self._upstream_behavior[u_sec["id"]] = RuntimeError(
            "failed on secret-mail.internal.corp with SUPER_SECRET_UPSTREAM_PW_777"
        )
        raw_msg = _build_simple_utf8_email(
            "Sec <s@local.lan>", "ok@company.com", "报错防泄露", "body"
        )
        with self.assertRaises(smtplib.SMTPDataError) as ctx_err:
            await asyncio.to_thread(
                _smtp_send_sync,
                "127.0.0.1",
                port,
                "sec_user",
                pwd_sec,
                "s@local.lan",
                ["ok@company.com"],
                raw_msg,
            )
        self.assertEqual(ctx_err.exception.smtp_code, 451)
        err_reply_str = ctx_err.exception.smtp_error.decode("utf-8", errors="replace")
        self.assertNotIn("SUPER_SECRET_UPSTREAM_PW_777", err_reply_str)
        self.assertNotIn("secret-mail.internal.corp", err_reply_str)

        # Even audit log masks upstream password!
        fail_logs = (await self.client.get("/api/v1/smtp-relay/logs?status=failed")).json()["items"]
        self.assertTrue(fail_logs)
        self.assertNotIn("SUPER_SECRET_UPSTREAM_PW_777", fail_logs[0]["error_message"])
        self._upstream_behavior.pop(u_sec["id"], None)

        # (D) Recipient Allowlist & Max Recipients
        acc_pol, pwd_pol = await self._create_account(
            name="白名单测试账号",
            username="pol_user",
            allowed_recipients=["@company.com", "boss@qq.com", "*.sub.org"],
            max_recipients_per_mail=2,
        )
        r2, w2 = await asyncio.open_connection("127.0.0.1", port)
        try:
            await _read_smtp_reply(r2)
            await _send_cmd(r2, w2, b"EHLO pol.local\r\n")
            pol_b64 = base64.b64encode(f"\x00pol_user\x00{pwd_pol}".encode("utf-8")).decode("ascii")
            code, _ = await _send_cmd(r2, w2, f"AUTH PLAIN {pol_b64}\r\n".encode("ascii"))
            self.assertEqual(code, 235)
            code, _ = await _send_cmd(r2, w2, b"MAIL FROM:<s@local.lan>\r\n")
            self.assertEqual(code, 250)

            # Matching allowlist entries succeed up to max_recipients_per_mail=2
            self.assertEqual((await _send_cmd(r2, w2, b"RCPT TO:<alice@company.com>\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r2, w2, b"RCPT TO:<boss@qq.com>\r\n"))[0], 250)
            # 3rd recipient exceeds max_recipients_per_mail -> 452 4.5.3
            code_max, msg_max = await _send_cmd(r2, w2, b"RCPT TO:<dev@team.sub.org>\r\n")
            self.assertEqual(code_max, 452)
            self.assertIn("4.5.3", msg_max)

            # RSET and verify wildcard subdomain allowed vs outsider & bare root rejected with 550 5.7.1
            self.assertEqual((await _send_cmd(r2, w2, b"RSET\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r2, w2, b"MAIL FROM:<s@local.lan>\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r2, w2, b"RCPT TO:<dev@team.sub.org>\r\n"))[0], 250)
            code_out, msg_out = await _send_cmd(r2, w2, b"RCPT TO:<outsider@evil.com>\r\n")
            self.assertEqual(code_out, 550)
            self.assertIn("5.7.1", msg_out)
            code_root, _ = await _send_cmd(r2, w2, b"RCPT TO:<dev@sub.org>\r\n")
            self.assertEqual(code_root, 550)
        finally:
            w2.close()
            await w2.wait_closed()

        rej_logs = (
            await self.client.get(f"/api/v1/smtp-relay/logs?account_id={acc_pol['id']}&status=rejected")
        ).json()["items"]
        self.assertGreaterEqual(len(rej_logs), 3)
        self.assertTrue(any("outsider@evil.com" in lg["error_message"] for lg in rej_logs))

        # (E) Per-Minute Rate Limit & Daily Quota
        _, pwd_rpm = await self._create_account(
            name="限频账号", username="rpm_user", rate_limit_per_minute=2, daily_limit=0
        )
        for _ in range(2):
            await asyncio.to_thread(
                _smtp_send_sync,
                "127.0.0.1",
                port,
                "rpm_user",
                pwd_rpm,
                "s@local.lan",
                ["me@example.com"],
                raw_msg,
            )
        with self.assertRaises(smtplib.SMTPDataError) as ctx_rpm:
            await asyncio.to_thread(
                _smtp_send_sync,
                "127.0.0.1",
                port,
                "rpm_user",
                pwd_rpm,
                "s@local.lan",
                ["me@example.com"],
                raw_msg,
            )
        self.assertEqual(ctx_rpm.exception.smtp_code, 451)
        self.assertIn(b"4.7.1", ctx_rpm.exception.smtp_error)

        _, pwd_day = await self._create_account(
            name="日限额账号", username="day_user", rate_limit_per_minute=0, daily_limit=1
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "day_user",
            pwd_day,
            "s@local.lan",
            ["me@example.com"],
            raw_msg,
        )
        with self.assertRaises(smtplib.SMTPDataError) as ctx_day:
            await asyncio.to_thread(
                _smtp_send_sync,
                "127.0.0.1",
                port,
                "day_user",
                pwd_day,
                "s@local.lan",
                ["me@example.com"],
                raw_msg,
            )
        self.assertEqual(ctx_day.exception.smtp_code, 451)
        self.assertIn(b"4.7.1", ctx_day.exception.smtp_error)

    # -----------------------------------------------------------------------
    # 6. SMTP Smuggling, Framing, Size OOM Guard, Brute-Force & Loop Defenses
    # -----------------------------------------------------------------------

    async def test_06_smuggling_framing_size_limit_bruteforce_and_loop_defenses(self) -> None:
        port = await self._start_relay(max_message_size_mb=1, auth_fail_max_attempts=3)
        await self._create_upstream(name="主出口", user="relay@qq.com", sender="relay@qq.com")
        acc, pwd = await self._create_account(name="安全测试账号", username="sec_frame")
        auth_b64 = base64.b64encode(f"\x00sec_frame\x00{pwd}".encode("utf-8")).decode("ascii")

        # (A) Bare LF, Bare CR, NUL byte, Overlong command line
        r, w = await asyncio.open_connection("127.0.0.1", port)
        try:
            await _read_smtp_reply(r)
            # Bare LF -> 500 5.5.2
            c_lf, m_lf = await _send_cmd(r, w, b"EHLO barelf\n")
            self.assertEqual(c_lf, 500)
            self.assertIn("5.5.2", m_lf)

            # Bare CR inside command -> 500 5.5.2
            c_cr, m_cr = await _send_cmd(r, w, b"EHLO bare\rNOOP\r\n")
            self.assertEqual(c_cr, 500)
            self.assertIn("5.5.2", m_cr)

            # Anti-enumeration: VRFY -> 252, EXPN -> 502
            self.assertEqual((await _send_cmd(r, w, b"VRFY admin\r\n"))[0], 252)
            self.assertEqual((await _send_cmd(r, w, b"EXPN staff\r\n"))[0], 502)

            # NUL byte -> 500 5.5.2 + disconnect
            c_nul, m_nul = await _send_cmd(r, w, b"EHLO bad\x00host\r\n")
            self.assertEqual(c_nul, 500)
            self.assertIn("5.5.2", m_nul)
            eof = await asyncio.wait_for(r.read(64), timeout=2.0)
            self.assertEqual(eof, b"")
        finally:
            w.close()
            await w.wait_closed()

        # Bare CR without LF (followed by non-LF byte) -> 500 5.5.2 + disconnect
        r_cr2, w_cr2 = await asyncio.open_connection("127.0.0.1", port)
        try:
            await _read_smtp_reply(r_cr2)
            c_cr2, m_cr2 = await _send_cmd(r_cr2, w_cr2, b"EHLO a\rX")
            self.assertEqual(c_cr2, 500)
            self.assertIn("5.5.2", m_cr2)
            self.assertEqual(await asyncio.wait_for(r_cr2.read(64), timeout=2.0), b"")
        finally:
            w_cr2.close()
            await w_cr2.wait_closed()

        # Overlong command line (> 8192 bytes) -> 500 5.5.2 + disconnect
        r_long, w_long = await asyncio.open_connection("127.0.0.1", port)
        try:
            await _read_smtp_reply(r_long)
            c_long, m_long = await _send_cmd(r_long, w_long, b"EHLO " + b"A" * 9000 + b"\r\n")
            self.assertEqual(c_long, 500)
            self.assertIn("5.5.2", m_long)
            self.assertEqual(await asyncio.wait_for(r_long.read(64), timeout=2.0), b"")
        finally:
            w_long.close()
            await w_long.wait_closed()

        # (B) SMTP Smuggling (CVE-2023-51764): bare \n.\n inside DATA is NOT end-of-DATA + dot-unstuffing
        #     AND (C) SIZE= OOM guard + streaming DATA oversize -> 552 5.3.4 + rejected log
        #     AND (D) Loop hop header X-OmniPush-Relay-Hops: 3 -> 554 5.4.6
        r_d, w_d = await asyncio.open_connection("127.0.0.1", port)
        try:
            await _read_smtp_reply(r_d)
            await _send_cmd(r_d, w_d, b"EHLO data.local\r\n")
            self.assertEqual((await _send_cmd(r_d, w_d, f"AUTH PLAIN {auth_b64}\r\n".encode("ascii")))[0], 235)

            # 1) Bare \n.\n inside DATA + RFC 5321 dot-unstuffing (..hello -> .hello)
            self.assertEqual((await _send_cmd(r_d, w_d, b"MAIL FROM:<a@b.com>\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r_d, w_d, b"RCPT TO:<c@d.com>\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r_d, w_d, b"DATA\r\n"))[0], 354)
            smuggle_payload = (
                b"Subject: Smuggle Test\r\n"
                b"From: a@b.com\r\n"
                b"To: c@d.com\r\n"
                b"\r\n"
                b"before\n.\nMAIL FROM:<smuggled@evil.com>\r\n"
                b"..hello-dot\r\n"
                b".\r\n"
            )
            c_smug, _ = await _send_cmd(r_d, w_d, smuggle_payload)
            self.assertEqual(c_smug, 250)
            self.assertEqual(len(self.delivered), 1)
            body_out = email.message_from_bytes(
                self.delivered[-1]["mime_bytes"], policy=email.policy.default
            ).get_content()
            self.assertIn("MAIL FROM:<smuggled@evil.com>", body_out)
            self.assertIn("\n.hello-dot", body_out)
            self.assertNotIn("..hello-dot", body_out)

            # 2) Declared MAIL FROM SIZE=999999999 -> immediate 552 5.3.4
            c_sz, m_sz = await _send_cmd(
                r_d, w_d, b"MAIL FROM:<a@b.com> SIZE=999999999\r\n"
            )
            self.assertEqual(c_sz, 552)
            self.assertIn("5.3.4", m_sz)

            # 3) Streaming DATA exceeding 1 MB without declaring SIZE -> 552 5.3.4 + logged as rejected
            self.assertEqual((await _send_cmd(r_d, w_d, b"MAIL FROM:<a@b.com>\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r_d, w_d, b"RCPT TO:<c@d.com>\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r_d, w_d, b"DATA\r\n"))[0], 354)
            big_line = b"X" * 1000 + b"\r\n"
            w_d.write(b"Subject: Huge\r\n\r\n")
            for _ in range(1150):  # ~1.15 MB > 1 MB cap
                w_d.write(big_line)
            w_d.write(b".\r\n")
            await w_d.drain()
            c_big, m_big = await _read_smtp_reply(r_d)
            self.assertEqual(c_big, 552)
            self.assertIn("5.3.4", m_big)

            # 4) Loop hop guard: X-OmniPush-Relay-Hops: 3 -> 554 5.4.6
            self.assertEqual((await _send_cmd(r_d, w_d, b"MAIL FROM:<a@b.com>\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r_d, w_d, b"RCPT TO:<c@d.com>\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r_d, w_d, b"DATA\r\n"))[0], 354)
            loop_payload = (
                b"Subject: Looped\r\n"
                b"X-OmniPush-Relay-Hops: 3\r\n\r\n"
                b"loop body\r\n.\r\n"
            )
            c_loop, m_loop = await _send_cmd(r_d, w_d, loop_payload)
            self.assertEqual(c_loop, 554)
            self.assertIn("5.4.6", m_loop)
        finally:
            w_d.close()
            await w_d.wait_closed()

        rej_items = (
            await self.client.get(f"/api/v1/smtp-relay/logs?account_id={acc['id']}&status=rejected")
        ).json()["items"]
        self.assertTrue(any("超出上限" in lg["error_message"] for lg in rej_items))
        self.assertTrue(any("循环转发" in lg["error_message"] for lg in rej_items))

        # (E) Creating upstream pointing at relay's own loopback + bound_port -> HTTP 400
        for bad_host in ("127.0.0.1", "localhost", "::1"):
            bad_up = await self.client.post(
                "/api/v1/smtp-relay/upstreams",
                json={"name": "自环出口", "host": bad_host, "port": port, "security": "plain"},
            )
            self.assertEqual(
                bad_up.status_code,
                400,
                f"Expected 400 for self-loop upstream {bad_host}:{port}, got {bad_up.status_code}",
            )

        # (F) Brute-force IP lockout (auth_fail_max_attempts=3 -> 421 4.7.0 + disconnect)
        bad_b64 = base64.b64encode(b"\x00sec_frame\x00WRONG_PASSWORD").decode("ascii")
        r_bf, w_bf = await asyncio.open_connection("127.0.0.1", port)
        try:
            await _read_smtp_reply(r_bf)
            await _send_cmd(r_bf, w_bf, b"EHLO brute.local\r\n")
            self.assertEqual((await _send_cmd(r_bf, w_bf, f"AUTH PLAIN {bad_b64}\r\n".encode("ascii")))[0], 535)
            self.assertEqual((await _send_cmd(r_bf, w_bf, f"AUTH PLAIN {bad_b64}\r\n".encode("ascii")))[0], 535)
            c_lock, m_lock = await _send_cmd(r_bf, w_bf, f"AUTH PLAIN {bad_b64}\r\n".encode("ascii"))
            self.assertEqual(c_lock, 421)
            self.assertIn("4.7.0", m_lock)
            self.assertEqual(await asyncio.wait_for(r_bf.read(64), timeout=2.0), b"")
        finally:
            w_bf.close()
            await w_bf.wait_closed()

        # Subsequent connection from same IP is immediately rejected with 421 4.7.0 on AUTH
        r_bf2, w_bf2 = await asyncio.open_connection("127.0.0.1", port)
        try:
            await _read_smtp_reply(r_bf2)
            await _send_cmd(r_bf2, w_bf2, b"EHLO brute2.local\r\n")
            c_lock2, m_lock2 = await _send_cmd(r_bf2, w_bf2, f"AUTH PLAIN {auth_b64}\r\n".encode("ascii"))
            self.assertEqual(c_lock2, 421)
            self.assertIn("4.7.0", m_lock2)
        finally:
            w_bf2.close()
            await w_bf2.wait_closed()

    # -----------------------------------------------------------------------
    # 7. STARTTLS, require_tls_for_auth, CVE-2011-0411 Pipelining & Implicit SSL
    # -----------------------------------------------------------------------

    async def test_07_starttls_require_tls_cve_2011_0411_and_implicit_ssl(self) -> None:
        cert_path = self.tmp_root / "localhost_cert.pem"
        key_path = self.tmp_root / "localhost_key.pem"
        cert_path.write_text(_TEST_LOCALHOST_CERT_PEM, encoding="utf-8")
        key_path.write_text(_TEST_LOCALHOST_KEY_PEM, encoding="utf-8")

        client_ssl_ctx = ssl.create_default_context(cafile=str(cert_path))

        await self._create_upstream(name="TLS出口", user="tls@qq.com", sender="tls@qq.com")
        _, pwd = await self._create_account(name="加密客户端", username="tls_client")
        auth_b64 = base64.b64encode(f"\x00tls_client\x00{pwd}".encode("utf-8")).decode("ascii")
        raw_msg = _build_simple_utf8_email(
            "TLS App <app@local.lan>", "user@example.com", "TLS 加密测试", "encrypted body"
        )

        # (A) STARTTLS + require_tls_for_auth=True
        port_stls = await self._start_relay(
            tls_mode="starttls",
            require_tls_for_auth=True,
            tls_cert_path=str(cert_path),
            tls_key_path=str(key_path),
        )

        # Before STARTTLS: EHLO advertises STARTTLS, hides AUTH; AUTH returns 530
        r_pre, w_pre = await asyncio.open_connection("127.0.0.1", port_stls)
        try:
            self.assertEqual((await _read_smtp_reply(r_pre))[0], 220)
            c_ehlo, m_ehlo = await _send_cmd(r_pre, w_pre, b"EHLO pre.local\r\n")
            self.assertEqual(c_ehlo, 250)
            self.assertIn("STARTTLS", m_ehlo)
            self.assertNotIn("AUTH ", m_ehlo)
            c_auth, m_auth = await _send_cmd(r_pre, w_pre, f"AUTH PLAIN {auth_b64}\r\n".encode("ascii"))
            self.assertEqual(c_auth, 530)
            self.assertIn("STARTTLS", m_auth)
        finally:
            w_pre.close()
            await w_pre.wait_closed()

        # CVE-2011-0411: Pipelined plaintext bytes after STARTTLS MUST be rejected (501 5.5.4) + closed!
        r_pipe, w_pipe = await asyncio.open_connection("127.0.0.1", port_stls)
        try:
            self.assertEqual((await _read_smtp_reply(r_pipe))[0], 220)
            self.assertEqual((await _send_cmd(r_pipe, w_pipe, b"EHLO pipe.local\r\n"))[0], 250)
            c_pipe, m_pipe = await _send_cmd(
                r_pipe,
                w_pipe,
                f"STARTTLS\r\nAUTH PLAIN {auth_b64}\r\n".encode("ascii"),
            )
            self.assertEqual(c_pipe, 501)
            self.assertIn("5.5.4", m_pipe)
            self.assertEqual(await asyncio.wait_for(r_pipe.read(64), timeout=2.0), b"")
        finally:
            w_pipe.close()
            await w_pipe.wait_closed()

        # Valid STARTTLS upgrade + AUTH + send via real stdlib smtplib.SMTP
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port_stls,
            "tls_client",
            pwd,
            "app@local.lan",
            ["user@example.com"],
            raw_msg,
            use_starttls=True,
            ssl_context=client_ssl_ctx,
        )
        self.assertEqual(len(self.delivered), 1)

        # (B) Implicit SSL (tls_mode="ssl") via real stdlib smtplib.SMTP_SSL
        port_ssl = await self._start_relay(
            tls_mode="ssl",
            require_tls_for_auth=False,
            tls_cert_path=str(cert_path),
            tls_key_path=str(key_path),
        )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port_ssl,
            "tls_client",
            pwd,
            "app@local.lan",
            ["user@example.com"],
            raw_msg,
            use_ssl=True,
            ssl_context=client_ssl_ctx,
        )
        self.assertEqual(len(self.delivered), 2)

    # -----------------------------------------------------------------------
    # 8. REST API Full Lifecycle, Channel Import, Upstream Test & Backup Masking
    # -----------------------------------------------------------------------

    async def test_08_rest_api_crud_channel_import_upstream_test_and_backup_masking(
        self,
    ) -> None:
        # (A) Channel import: seed an existing smtp notification channel
        self.storage.save_channel(
            ChannelInstance(
                id="ch_smtp_existing",
                channel_type="smtp",
                name="已有 QQ 邮箱通道",
                enabled=True,
                config={
                    "host": "smtp.qq.com",
                    "port": 465,
                    "use_ssl": True,
                    "user": "importme@qq.com",
                    "password": "IMPORTED_SMTP_SECRET_123",
                    "sender": "importme@qq.com",
                },
            )
        )
        imp1 = await self.client.post("/api/v1/smtp-relay/upstreams/import-channels")
        self.assertEqual(imp1.status_code, 200, imp1.text)
        self.assertEqual(imp1.json()["imported"], 1)
        self.assertEqual(imp1.json()["skipped"], 0)
        self.assertEqual(imp1.json()["upstreams"][0]["password"], SECRET_MASK)

        # Second import skips duplicate cleanly
        imp2 = await self.client.post("/api/v1/smtp-relay/upstreams/import-channels")
        self.assertEqual(imp2.status_code, 200)
        self.assertEqual(imp2.json()["imported"], 0)
        self.assertEqual(imp2.json()["skipped"], 1)

        imported_uid = imp1.json()["upstreams"][0]["id"]

        # (B) POST /api/v1/smtp-relay/upstreams/test against a real local mock SMTP server
        mock_up = _LocalMockUpstreamSmtpServer(
            expected_user="tester@local.test", expected_pass="MOCK_UP_SECRET_456"
        )
        mock_up_port = await mock_up.start()
        try:
            u_live = await self._create_upstream(
                name="本地模拟上游",
                host="127.0.0.1",
                port=mock_up_port,
                security="plain",
                user="tester@local.test",
                password="MOCK_UP_SECRET_456",
                sender="tester@local.test",
            )

            # 1) Auth-only test using saved upstream_id (masked secret preserved)
            t_auth = await self.client.post(
                "/api/v1/smtp-relay/upstreams/test",
                json={"upstream_id": u_live["id"]},
            )
            self.assertEqual(t_auth.status_code, 200, t_auth.text)
            self.assertTrue(t_auth.json()["ok"])
            self.assertFalse(t_auth.json()["sent_test_mail"])
            self.assertEqual(len(mock_up.received), 0)

            # 2) Test mail with test_recipient -> real email arrives at mock upstream
            t_mail = await self.client.post(
                "/api/v1/smtp-relay/upstreams/test",
                json={
                    "upstream_id": u_live["id"],
                    "password": SECRET_MASK,
                    "test_recipient": "verify@example.com",
                },
            )
            self.assertEqual(t_mail.status_code, 200, t_mail.text)
            self.assertTrue(t_mail.json()["ok"])
            self.assertTrue(t_mail.json()["sent_test_mail"])
            self.assertEqual(len(mock_up.received), 1)
            self.assertEqual(mock_up.received[0]["rcpt_to"], ["verify@example.com"])
            parsed_test = email.message_from_bytes(
                mock_up.received[0]["raw_bytes"], policy=email.policy.default
            )
            self.assertEqual(str(parsed_test[RELAY_HOP_HEADER]), "1")

            # 3) Wrong password -> HTTP 400 with friendly Chinese guidance & no password leak
            t_bad = await self.client.post(
                "/api/v1/smtp-relay/upstreams/test",
                json={
                    "host": "127.0.0.1",
                    "port": mock_up_port,
                    "security": "plain",
                    "user": "tester@local.test",
                    "password": "WRONG_SECRET_PW_999",
                },
            )
            self.assertEqual(t_bad.status_code, 400)
            detail = t_bad.json()["detail"]
            self.assertIn("认证失败", detail)
            self.assertIn("授权码", detail)
            self.assertNotIn("WRONG_SECRET_PW_999", detail)
        finally:
            await mock_up.stop()

        # (C) Account CRUD + Stats + Logs + Clear Logs
        port = await self._start_relay()
        acc_crud, pwd_crud = await self._create_account(
            name="CRUD 账号",
            username="crud_app",
            upstream_ids=[imported_uid],
        )
        upd_acc = await self.client.put(
            f"/api/v1/smtp-relay/accounts/{acc_crud['id']}",
            json={"name": "CRUD 账号-已改名", "daily_limit": 50},
        )
        self.assertEqual(upd_acc.status_code, 200)
        self.assertEqual(upd_acc.json()["name"], "CRUD 账号-已改名")
        self.assertEqual(upd_acc.json()["daily_limit"], 50)

        # Send 1 mail to populate logs & stats
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "crud_app",
            pwd_crud,
            "crud@local.lan",
            ["dest@example.com"],
            _build_simple_utf8_email("CRUD <crud@local.lan>", "dest@example.com", "日志测试", "ok"),
        )
        stats = (await self.client.get("/api/v1/stats")).json()
        self.assertTrue(stats["smtp_relay_running"])
        self.assertGreaterEqual(stats["smtp_relay_accounts_count"], 1)
        self.assertGreaterEqual(stats["smtp_relay_upstreams_count"], 2)

        logs_before = (await self.client.get("/api/v1/smtp-relay/logs")).json()
        self.assertGreaterEqual(logs_before["total"], 1)
        clr = await self.client.delete("/api/v1/smtp-relay/logs")
        self.assertEqual(clr.status_code, 200)
        self.assertGreaterEqual(clr.json()["cleared"], 1)
        self.assertEqual((await self.client.get("/api/v1/smtp-relay/logs")).json()["total"], 0)

        # (D) BackupManager masking & restore invariants
        bm = BackupManager(self.storage, self.engine)
        masked_bundle = bm.export_backup(include_secrets=False)
        masked_json = json.dumps(masked_bundle, ensure_ascii=False)
        self.assertNotIn("IMPORTED_SMTP_SECRET_123", masked_json)
        self.assertNotIn("MOCK_UP_SECRET_456", masked_json)

        b_up = next(u for u in masked_bundle["smtp_relay_upstreams"] if u["id"] == imported_uid)
        self.assertEqual(b_up["password"], SECRET_MASK)
        b_acc = next(a for a in masked_bundle["smtp_relay_accounts"] if a["id"] == acc_crud["id"])
        self.assertEqual(b_acc["password_hash"], SECRET_MASK)
        self.assertEqual(b_acc["password_salt"], SECRET_MASK)

        # Re-importing masked backup over SAME DB (merge & replace) MUST preserve secrets & working SMTP auth!
        for mode in ("merge", "replace"):
            bm.import_backup(masked_bundle, mode=mode)
            restored_u = self.storage.get_smtp_relay_upstream(imported_uid)
            restored_a = self.storage.get_smtp_relay_account(acc_crud["id"])
            assert restored_u is not None and restored_a is not None
            self.assertEqual(restored_u.password, "IMPORTED_SMTP_SECRET_123")
            self.assertTrue(restored_a.enabled)
            self.assertTrue(
                verify_relay_password(pwd_crud, restored_a.password_hash, restored_a.password_salt)
            )
        await asyncio.to_thread(
            _smtp_send_sync,
            "127.0.0.1",
            port,
            "crud_app",
            pwd_crud,
            "crud@local.lan",
            ["dest@example.com"],
            _build_simple_utf8_email("CRUD <crud@local.lan>", "dest@example.com", "备份回导验证", "ok"),
        )

        # Importing masked backup onto a CLEAN DB MUST disable accounts & strip masked upstream passwords
        clean_storage = OmniPushStorage(self.tmp_root / "clean_masked.db")
        clean_engine = OmniPushEngine(storage=clean_storage, retry_base_delay=0.0)
        try:
            BackupManager(clean_storage, clean_engine).import_backup(masked_bundle, mode="merge")
            clean_u = clean_storage.get_smtp_relay_upstream(imported_uid)
            clean_a = clean_storage.get_smtp_relay_account(acc_crud["id"])
            assert clean_u is not None and clean_a is not None
            self.assertEqual(clean_u.password, "")
            self.assertFalse(clean_a.enabled)
            self.assertEqual(clean_a.password_hash, "")
            self.assertEqual(clean_a.password_salt, "")
            self.assertFalse(
                verify_relay_password(SECRET_MASK, clean_a.password_hash, clean_a.password_salt)
            )
            self.assertFalse(
                verify_relay_password(pwd_crud, clean_a.password_hash, clean_a.password_salt)
            )
        finally:
            clean_storage.close()

        # Exporting with include_secrets=True onto a BRAND-NEW DB preserves full working SMTP auth!
        full_bundle = bm.export_backup(include_secrets=True)
        migrated_storage = OmniPushStorage(self.tmp_root / "migrated_full.db")
        migrated_engine = OmniPushEngine(storage=migrated_storage, retry_base_delay=0.0)
        migrated_delivered: List[Tuple[str, List[str]]] = []
        migrated_relay = SmtpRelayManager(
            storage=migrated_storage,
            engine=migrated_engine,
            upstream_sender_fn=lambda up, ef, rcpts, _b: migrated_delivered.append((up.password, rcpts)),
        )
        try:
            BackupManager(migrated_storage, migrated_engine).import_backup(full_bundle, mode="merge")
            mig_status = await migrated_relay.update_config(
                {"enabled": True, "listen_host": "127.0.0.1", "listen_port": 0, "tls_mode": "plain"}
            )
            self.assertTrue(mig_status["running"])
            await asyncio.to_thread(
                _smtp_send_sync,
                "127.0.0.1",
                int(mig_status["bound_port"]),
                "crud_app",
                pwd_crud,
                "crud@local.lan",
                ["dest@example.com"],
                _build_simple_utf8_email("Migrated <crud@local.lan>", "dest@example.com", "迁移成功", "ok"),
            )
            self.assertEqual(len(migrated_delivered), 1)
            self.assertEqual(migrated_delivered[0][0], "IMPORTED_SMTP_SECRET_123")
        finally:
            await migrated_relay.shutdown()
            migrated_storage.close()

        # Deleting upstream automatically cleans account.upstream_ids; deleting account removes it
        del_u = await self.client.delete(f"/api/v1/smtp-relay/upstreams/{imported_uid}")
        self.assertEqual(del_u.status_code, 200)
        acc_after_del_u = self.storage.get_smtp_relay_account(acc_crud["id"])
        assert acc_after_del_u is not None
        self.assertNotIn(imported_uid, acc_after_del_u.upstream_ids)

        del_a = await self.client.delete(f"/api/v1/smtp-relay/accounts/{acc_crud['id']}")
        self.assertEqual(del_a.status_code, 200)
        self.assertIsNone(self.storage.get_smtp_relay_account(acc_crud["id"]))

    # -----------------------------------------------------------------------
    # 9. UI Smoke, Plain-Language & XSS Regression Checks
    # -----------------------------------------------------------------------

    async def test_09_ui_smoke_plain_language_and_xss_regression(self) -> None:
        resp = await self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html_text = resp.text
        app_js = (WEB_STATIC_DIR / "app.js").read_text(encoding="utf-8")

        for required_marker in (
            'id="view-smtp-relay"',
            "邮箱发信中继",
            'id="smtp-relay-subtabs"',
            'id="sr-once-password-banner"',
            'id="sr-enabled-switch"',
            'id="sr-accounts-list"',
            'id="sr-upstreams-list"',
            'id="sr-logs-tbody"',
        ):
            self.assertIn(required_marker, html_text)

        # Duplicate HTML ID check across entire index.html
        all_ids = re.findall(r"""\bid\s*=\s*["']([^"']+)["']""", html_text)
        self.assertEqual(len(all_ids), len(set(all_ids)), "Duplicate HTML IDs detected in index.html!")

        # Extract #view-smtp-relay section and verify zero inline event handlers (onclick= etc.)
        m_section = re.search(
            r'<section\s+class="view-pane"\s+id="view-smtp-relay">.*?</section>',
            html_text,
            re.DOTALL,
        )
        self.assertIsNotNone(m_section, "Could not locate #view-smtp-relay section!")
        sr_section_html = m_section.group(0)
        inline_handlers = re.findall(r"\bon[a-z]+\s*=", sr_section_html, re.IGNORECASE)
        self.assertEqual(
            inline_handlers,
            [],
            f"Inline event handlers found in #view-smtp-relay: {inline_handlers}",
        )

        # Stage 11 & Stage 12 banned jargon words MUST remain 100% absent
        banned_jargon = (
            "pbbp2",
            "SSRF",
            "169.254.169.254",
            "Ack Escalation",
            "Storm Guard",
            "Active Watchers",
            "MCP 保镖上游",
            "智能掩码去重",
            "强触达阶梯升级",
            "本地日志异常流旁路监控",
            "正向 WS",
            "反向 WS",
            "Require Ack",
            "确认已知晓 (Ack)",
            "IMAP IDLE",
            "UID 基线",
            "Loopback",
            "回环地址",
            "SSE 流",
            "Ephemeral",
            "Pub/Sub",
        )
        for word in banned_jargon:
            self.assertNotIn(word, html_text, f"Banned jargon '{word}' found in index.html!")
            self.assertNotIn(word, app_js, f"Banned jargon '{word}' found in app.js!")

    # -----------------------------------------------------------------------
    # 10. Security Audit Regressions (Privilege Escalation, Bare LF DoS,
    #     Credential Exfiltration Guard, Concurrent Daily Quota TOCTOU,
    #     Mid-DATA Revocation & Edge Cases)
    # -----------------------------------------------------------------------

    async def test_10_security_audit_regressions(self) -> None:
        # (A) Scoped AppToken MUST be blocked (403) from backup/export, backup/import, settings, and app-tokens
        up = await self._create_upstream(
            name="真实企业邮",
            host="smtp.qq.com",
            port=465,
            security="ssl",
            user="corp@qq.com",
            password="REAL_MAILBOX_AUTH_CODE_999",
        )
        self.storage.set_setting("api_key", "MASTER_AUDIT_SECRET_777")
        self.storage.set_setting("allow_local_no_auth", False)
        scoped_tok = AppToken(
            name="Restricted Push Bot",
            token="opk_audit_restricted_token_123456",
            enabled=True,
        )
        self.storage.save_app_token(scoped_tok)
        remote_scoped = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app, client=("203.0.113.88", 52222)),
            base_url="http://127.0.0.1:8765",
            headers={"Authorization": f"Bearer {scoped_tok.token}"},
        )
        try:
            for method, path, body in (
                ("GET", "/api/v1/backup/export?include_secrets=true", None),
                ("POST", "/api/v1/backup/import", {"bundle": {}, "mode": "merge"}),
                ("GET", "/api/v1/settings?reveal_secrets=true", None),
                ("PUT", "/api/v1/settings", {"dnd_enabled": True}),
                ("GET", "/api/v1/app-tokens?reveal_secrets=true", None),
                ("POST", "/api/v1/app-tokens", {"name": "escalated"}),
                ("GET", "/api/v1/smtp-relay/status", None),
                ("GET", "/api/v1/smtp-relay/upstreams?reveal_secrets=true", None),
            ):
                if method == "GET":
                    resp = await remote_scoped.get(path)
                elif method == "POST":
                    resp = await remote_scoped.post(path, json=body)
                else:
                    resp = await remote_scoped.put(path, json=body)
                self.assertEqual(
                    resp.status_code,
                    403,
                    f"Scoped AppToken MUST receive 403 on {method} {path}, got {resp.status_code}",
                )
        finally:
            await remote_scoped.aclose()
            # Restore local no-auth for subsequent admin checks
            self.storage.set_setting("allow_local_no_auth", True)
            self.storage.set_setting("api_key", "")

        # (B) test_upstream credential exfiltration guard: overriding host/port or downgrading
        #     to plain while inheriting saved password MUST be rejected (HTTP 400)
        exfil_host = await self.client.post(
            "/api/v1/smtp-relay/upstreams/test",
            json={
                "upstream_id": up["id"],
                "host": "evil.attacker.invalid",
                "port": 25,
                "security": "plain",
                "password": "********",
            },
        )
        self.assertEqual(exfil_host.status_code, 400)
        self.assertIn("重新填写", exfil_host.json()["detail"])

        exfil_downgrade = await self.client.post(
            "/api/v1/smtp-relay/upstreams/test",
            json={
                "upstream_id": up["id"],
                "security": "plain",
            },
        )
        self.assertEqual(exfil_downgrade.status_code, 400)

        # (C) Bare LF amplification guard: 3 consecutive bare LFs MUST disconnect
        port = await self._start_relay()
        r_lf, w_lf = await asyncio.open_connection("127.0.0.1", port)
        try:
            self.assertEqual((await _read_smtp_reply(r_lf))[0], 220)
            for _ in range(3):
                c_lf, _ = await _send_cmd(r_lf, w_lf, b"\n")
                self.assertEqual(c_lf, 500)
            # Server must close socket after 3rd bare CR/LF error
            self.assertEqual(await asyncio.wait_for(r_lf.read(64), timeout=2.0), b"")
        finally:
            w_lf.close()
            await w_lf.wait_closed()

        # (D) Mid-DATA revocation: rotate password while client is inside DATA -> 530 on "."
        acc_rev, pwd_rev = await self._create_account(
            name="流式吊销测试",
            username="mid_data_rev",
            upstream_ids=[up["id"]],
        )
        auth_b64 = base64.b64encode(
            f"\x00mid_data_rev\x00{pwd_rev}".encode("utf-8")
        ).decode("ascii")
        r_m, w_m = await asyncio.open_connection("127.0.0.1", port)
        try:
            self.assertEqual((await _read_smtp_reply(r_m))[0], 220)
            self.assertEqual((await _send_cmd(r_m, w_m, b"EHLO mid.local\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r_m, w_m, f"AUTH PLAIN {auth_b64}\r\n".encode("ascii")))[0], 235)
            self.assertEqual((await _send_cmd(r_m, w_m, b"MAIL FROM:<a@local>\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r_m, w_m, b"RCPT TO:<b@example.com>\r\n"))[0], 250)
            self.assertEqual((await _send_cmd(r_m, w_m, b"DATA\r\n"))[0], 354)
            w_m.write(b"Subject: Mid-Stream\r\n\r\nPartial body...\r\n")
            await w_m.drain()

            # Admin rotates password BEFORE client sends terminating "."
            rot_r = await self.client.post(f"/api/v1/smtp-relay/accounts/{acc_rev['id']}/rotate")
            self.assertEqual(rot_r.status_code, 200)

            c_fin, m_fin = await _send_cmd(r_m, w_m, b".\r\n")
            self.assertEqual(c_fin, 530)
            self.assertIn("revoked", m_fin.lower())
            self.assertEqual(len(self.delivered), 0)
        finally:
            w_m.close()
            await w_m.wait_closed()

        # (E) Concurrent TOCTOU daily_limit=1 guard: 2 simultaneous DATA sessions -> only 1 succeeds!
        acc_conc, pwd_conc = await self._create_account(
            name="并发限额测试",
            username="conc_quota",
            upstream_ids=[up["id"]],
            daily_limit=1,
            rate_limit_per_minute=0,
        )
        auth_conc = base64.b64encode(
            f"\x00conc_quota\x00{pwd_conc}".encode("utf-8")
        ).decode("ascii")
        r1, w1 = await asyncio.open_connection("127.0.0.1", port)
        r2, w2 = await asyncio.open_connection("127.0.0.1", port)
        try:
            for r_x, w_x in ((r1, w1), (r2, w2)):
                self.assertEqual((await _read_smtp_reply(r_x))[0], 220)
                self.assertEqual((await _send_cmd(r_x, w_x, b"EHLO conc.local\r\n"))[0], 250)
                self.assertEqual((await _send_cmd(r_x, w_x, f"AUTH PLAIN {auth_conc}\r\n".encode("ascii")))[0], 235)
                self.assertEqual((await _send_cmd(r_x, w_x, b"MAIL FROM:<a@local>\r\n"))[0], 250)
                self.assertEqual((await _send_cmd(r_x, w_x, b"RCPT TO:<b@example.com>\r\n"))[0], 250)

            # Connection 1 enters DATA and holds the in-flight daily_limit=1 slot
            self.assertEqual((await _send_cmd(r1, w1, b"DATA\r\n"))[0], 354)
            # Connection 2 attempts DATA simultaneously -> MUST be blocked 451!
            c2, m2 = await _send_cmd(r2, w2, b"DATA\r\n")
            self.assertEqual(c2, 451)
            self.assertIn("4.7.1", m2)

            # Finish Connection 1 cleanly
            c1, _ = await _send_cmd(r1, w1, b"Subject: First\r\n\r\nOnly one allowed\r\n.\r\n")
            self.assertEqual(c1, 250)
            self.assertEqual(len(self.delivered), 1)
        finally:
            for w_x in (w1, w2):
                w_x.close()
                await w_x.wait_closed()

        # (F) Low edge-case unit assertions: trailing FQDN dot, Chinese comma allowlist, colon+comma display name
        bad_fqdn = await self.client.post(
            "/api/v1/smtp-relay/upstreams",
            json={"name": "FQDN自环", "host": "localhost.", "port": port, "security": "plain"},
        )
        self.assertEqual(bad_fqdn.status_code, 400)

        self.assertTrue(match_recipient_allowlist("a@qq.com", ["@163.com，@qq.com"]))
        _, rewritten_bytes, _ = rewrite_mime_message(
            raw_bytes=b"From: =?utf-8?b?TkFTOiDlkYrorqYsIOmHjeimgg==?= <nas@lan>\r\nSubject: Hi\r\n\r\nbody\r\n",
            mail_from="nas@lan",
            upstream_sender="real@qq.com",
            sender_rewrite_mode="rewrite_preserve_name",
        )
        parsed_rw = email.message_from_bytes(rewritten_bytes, policy=email.policy.default)
        self.assertIn("real@qq.com", str(parsed_rw["From"]))
        self.assertNotIn(";", str(parsed_rw["From"]))


if __name__ == "__main__":
    unittest.main()
