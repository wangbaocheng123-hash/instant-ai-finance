from __future__ import annotations

import errno
import json
import html
import mimetypes
import os
import re
import threading
import sqlite3
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Mapping
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .ai_provider import provider_status, queue_analysis
from .auth import AUTH
from .asr_audio import ASR_AUDIO_STORES, AUDIO_PREFIX
from .database import create_backup, initialize, run_restore_drill, seed_sources
from .paths import STATIC_ROOT, ensure_layout
from .service import (
    backfill_notifications,
    dismiss_notification,
    dispatch_web_push_notifications,
    get_item,
    list_notifications,
    list_sources,
    query_hot_items,
    query_items,
    raw_evidence,
    reclassify_items,
    recent_runs,
    run_collection as collect_finance,
    save_web_push_subscription,
    set_item_flag,
    stats,
    toggle_source,
    remove_web_push_subscription,
    web_push_status,
)
from .retention import run_retention_cleanup
from .reader_translation import translate_reader_item
from .translation import translate_items, translation_status
from .watch_translation import annotate_watch_titles, translate_watch_title
from .thumbnails import backfill_thumbnail_candidates, get_thumbnail
from .watch_events import list_watch_events, refresh_watch_events, sync_watch_events
from .monetary_policy import dispatch_policy_signals, policy_snapshot
from .future_events import supply_future_events
from .calendar_notices import calendar_snapshot
from .zijin_buybacks import collect_disclosures, dispatch_disclosures, buyback_snapshot
from . import china_gold, robot_gpt, robot_gpt_mcp, robot_monitor, robot_youtube
from .model_mr import MODEL_MR, ModelMrUnavailable, ModelMrWorkNotFound
from .model_mr_audio import ModelMrAudioUnavailable, prepare_model_mr_audio
from .model_mr_audio_queue import BLOGGER_AUDIO_QUEUES, MODEL_MR_AUDIO_QUEUES
from .model_mr_speech import ModelMrSpeechUnavailable
from .model_mr_learning import ModelMrLearningConflict
from .model_mr_transfer import MODEL_MR_TRANSFER_PROJECTOR
from .model_mr_processing import MODEL_MR_PROCESSOR
from .blogger_http import BloggerTransferHTTP
from .blogger_ingest import WORK_AUDIO_MIME_TYPE, BloggerIngestError, ManifestAuthentication
from .topic_monitor import MONITOR as TOPICS
from .blogger_library import BLOGGER_LIBRARY, BloggerLibraryUnavailable
from .blogger_processing import BLOGGER_PROCESSOR
from .blogger_mcp import GET_PATH as BLOGGER_MCP_GET_PATH
from .blogger_mcp import PATHS as BLOGGER_MCP_PATHS
from .blogger_mcp import SEARCH_PATH as BLOGGER_MCP_SEARCH_PATH
from .blogger_mcp import authorize as authorize_blogger_mcp
from .blogger_mcp_oauth import (
    AUTHORIZATION_METADATA_PATH,
    AUTHORIZE_PATH,
    PUBLIC_ORIGIN,
    PROTECTED_RESOURCE_PATHS,
    ROBOT_OAUTH_TARGET,
    BloggerMcpOAuth,
    BloggerOAuthError,
    BloggerOAuthStore,
)
from .blogger_mcp_protocol import attach_oauth_challenge, handle_message as handle_mcp_message
from .model_mr_mcp import MODEL_MR_MCP
from .model_mr_mcp_events import MODEL_MR_MCP_EVENTS
from .oauth_diagnostics import oauth_diagnostic_snapshot, record_oauth_event


HOST = "127.0.0.1"
PORT = 18765
COLLECTION_LOCK = threading.Lock()
SCHEDULER_INTERVAL_SECONDS = 5 * 60
REQUEST_READ_TIMEOUT_SECONDS = 30
MEDIA_WRITE_TIMEOUT_SECONDS = 5 * 60
MEDIA_OPEN_ENDED_RANGE_BYTES = 4 * 1024 * 1024
MAX_CONCURRENT_REQUESTS = 32
OVERLOAD_RETRY_SECONDS = 1
LEGACY_MEDIA_PATH = re.compile(r"/api/(?:model-mr|blogger-library)/works/[^/]+/(?:video|images/\d+)$")
COLLECTION_STATE: dict[str, object] = {
    "running": False,
    "last_result": None,
    "mode": "automatic",
    "interval_seconds": SCHEDULER_INTERVAL_SECONDS,
}
BLOGGER_MCP_OAUTH = BloggerMcpOAuth(AUTH)
ROBOT_MCP_OAUTH = BloggerMcpOAuth(
    AUTH, BloggerOAuthStore(robot_monitor.ROOT / "robot-oauth.db"), target=ROBOT_OAUTH_TARGET
)
LOCAL_OAUTH_DIAGNOSTICS_PATH = "/api/internal/oauth-diagnostics"
LOCAL_MCP_EVENT_DIAGNOSTICS_PATH = "/api/internal/mcp-event-diagnostics"
LOCAL_CALENDAR_DIAGNOSTICS_PATH = "/api/internal/calendar-diagnostics"


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """Shared HTTP server with an idle read timeout and a hard thread ceiling."""

    daemon_threads = True
    request_queue_size = MAX_CONCURRENT_REQUESTS

    def __init__(
        self,
        server_address,
        request_handler_class,
        *,
        max_concurrent_requests: int = MAX_CONCURRENT_REQUESTS,
    ) -> None:
        limit = max(1, int(max_concurrent_requests))
        self._request_slots = threading.BoundedSemaphore(limit)
        # Leave ordinary API capacity free when media and transfers hold sockets.
        self.bulk_request_slots = threading.BoundedSemaphore(max(1, limit // 2))
        super().__init__(server_address, request_handler_class)

    def get_request(self):
        request, client_address = super().get_request()
        request.settimeout(REQUEST_READ_TIMEOUT_SECONDS)
        return request, client_address

    def process_request(self, request, client_address) -> None:
        if not self._request_slots.acquire(blocking=False):
            try:
                body = b'{"error":"server_overloaded"}'
                request.settimeout(OVERLOAD_RETRY_SECONDS)
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Content-Type: application/json\r\n"
                    + f"Content-Length: {len(body)}\r\n".encode("ascii")
                    + b"Cache-Control: no-store\r\n"
                    + f"Retry-After: {OVERLOAD_RETRY_SECONDS}\r\n".encode("ascii")
                    + b"Connection: close\r\n\r\n"
                    + body
                )
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return

        worker = threading.Thread(
            target=self._process_request_with_slot,
            args=(request, client_address),
            name="instant-ai-http-request",
            daemon=True,
        )
        try:
            worker.start()
        except Exception:
            self._request_slots.release()
            self.shutdown_request(request)
            raise

    def _process_request_with_slot(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()


def run_collection():
    from . import topic_channels
    return collect_finance(lambda key, result=None: topic_channels.financial(TOPICS, key, result))


def _collect_in_background() -> None:
    if not COLLECTION_LOCK.acquire(blocking=False):
        return
    COLLECTION_STATE["running"] = True
    try:
        result = run_collection()
        result["watch_events"] = refresh_watch_events()
        result["mobile_notifications"] = dispatch_web_push_notifications()
        COLLECTION_STATE["last_result"] = result
    except Exception as error:  # keep the desktop service alive
        COLLECTION_STATE["last_result"] = {"status": "failed", "error": f"{type(error).__name__}: {error}"}
    finally:
        COLLECTION_STATE["running"] = False
        COLLECTION_LOCK.release()


def _scheduler_loop() -> None:
    while True:
        threading.Event().wait(SCHEDULER_INTERVAL_SECONDS)
        if not COLLECTION_STATE["running"]:
            threading.Thread(target=_collect_in_background, name="instant-ai-scheduled-collector", daemon=True).start()


def _calendar_scheduler_loop(*, stop_event: threading.Event | None = None,
                             interval_seconds: float = SCHEDULER_INTERVAL_SECONDS) -> None:
    """A slow news source must never delay future-event discovery or its heartbeat."""
    stop = stop_event or threading.Event()
    while not stop.is_set():
        try:
            result = supply_future_events()
            COLLECTION_STATE["future_calendar"] = result
            try:
                result["monetary_policy"] = dispatch_policy_signals()
            except Exception as error:
                result["monetary_policy"] = {"state": "failed", "error": type(error).__name__}
            try:
                result["mobile_notifications"] = dispatch_web_push_notifications()
            except Exception as error:
                result["notification_error"] = type(error).__name__
            if result.get("delivered", 0):
                sync_watch_events()
        except Exception as error:
            COLLECTION_STATE["future_calendar"] = {
                "state": "failed", "errors": [type(error).__name__ + ": " + str(error)[:180]]
            }
        stop.wait(interval_seconds)


def _buyback_scheduler_loop(*, stop_event: threading.Event | None = None,
                            interval_seconds: float = SCHEDULER_INTERVAL_SECONDS) -> None:
    stop = stop_event or threading.Event()
    while not stop.is_set():
        try:
            result = collect_disclosures()
            result['delivery'] = dispatch_disclosures()
            result['mobile_notifications'] = dispatch_web_push_notifications()
            COLLECTION_STATE['zijin_buybacks'] = result
        except Exception as error:
            COLLECTION_STATE['zijin_buybacks'] = {'state': 'failed', 'error': type(error).__name__}
        stop.wait(interval_seconds)


class InstantAIHandler(BaseHTTPRequestHandler):
    server_version = f"InstantAI/{__version__}"

    def handle_one_request(self) -> None:
        self._bulk_slot = None
        try:
            super().handle_one_request()
        finally:
            if self._bulk_slot is not None:
                self._bulk_slot.release()
                self._bulk_slot = None

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        slots = getattr(self.server, "bulk_request_slots", None)
        if slots is None:
            return True
        # Match the same paths as dispatch, including the legacy owner media
        # links and the ASR audio URL. Never read upload bodies to classify them.
        path = urlparse(self.path).path
        if not (path.startswith(("/media/", AUDIO_PREFIX)) or LEGACY_MEDIA_PATH.fullmatch(path)
                or BloggerTransferHTTP.is_candidate(self.path)):
            return True
        if not slots.acquire(blocking=False):
            self.close_connection = True
            self._json({"error": "server_overloaded"}, HTTPStatus.SERVICE_UNAVAILABLE,
                       headers={"Retry-After": str(OVERLOAD_RETRY_SECONDS), "Connection": "close"})
            return False
        self._bulk_slot = slots
        return True

    def log_message(self, format: str, *args: object) -> None:
        return

    def _host_allowed(self) -> bool:
        host = self.headers.get("Host", "").split(":", 1)[0].lower()
        return host in {"127.0.0.1", "localhost"}

    def _json(self, payload: object, status: int = 200, headers: Mapping[str, str] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _secure_request(self) -> bool:
        return self.headers.get("X-Forwarded-Proto", "").split(",", 1)[0].strip().casefold() == "https"

    def _client_key(self) -> str:
        forwarded = self.headers.get("X-Forwarded-For", "").split(",", 1)[0].strip()
        return forwarded or self.client_address[0]

    def _strictly_local_request(self) -> bool:
        return (
            self.client_address[0] in {"127.0.0.1", "::1"}
            and not self.headers.get("X-Forwarded-For", "").strip()
            and not self.headers.get("X-Forwarded-Proto", "").strip()
        )

    @staticmethod
    def _oauth_client_id(payload: Mapping[str, object]) -> str:
        value = payload.get("client_id", "")
        if isinstance(value, list):
            return str(value[0]) if len(value) == 1 else ""
        return str(value or "")

    @staticmethod
    def _oauth_callback_mode(redirect_uri: str) -> str:
        value = str(redirect_uri or "")
        if value.startswith("https://chatgpt.com/connector/oauth/"):
            return "callback_id"
        if value == "https://chatgpt.com/connector_platform_oauth_redirect":
            return "stable"
        return "unknown"

    def _require_auth(self) -> bool:
        if not AUTH.required:
            return True
        if AUTH.setup_required:
            self._json({"error": "auth_setup_required"}, HTTPStatus.SERVICE_UNAVAILABLE)
            return False
        if AUTH.session(self.headers.get("Cookie", "")) is None:
            self._json({"error": "authentication_required"}, HTTPStatus.UNAUTHORIZED)
            return False
        return True

    def _not_found(self) -> None:
        self._json({"error": "not_found"}, HTTPStatus.NOT_FOUND)

    def _html(self, content: str, status: int = 200, headers: Mapping[str, str] | None = None) -> None:
        body = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
        )
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _read_limited_body(self, *, maximum: int) -> bytes | None:
        try:
            content_length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            self._json({"error": "invalid_content_length"}, HTTPStatus.BAD_REQUEST)
            return None
        if content_length < 0 or content_length > maximum:
            self._json({"error": "request_too_large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return None
        return self.rfile.read(content_length)

    def _oauth_authorize_page(self, request, *, error: str = "") -> str:
        owner_session = AUTH.session(self.headers.get("Cookie", ""))
        is_robot = request.scope == ROBOT_OAUTH_TARGET.scope
        title = robot_gpt_mcp.TITLE if is_robot else "即时 AI 资料智能体（云端）"
        action_url = ROBOT_OAUTH_TARGET.endpoint("authorize") if is_robot else AUTHORIZE_PATH
        scope_text = (
            "日报权限：允许 ChatGPT 领取、提交机器人产业公开信息日报并登记失败。"
            "所有报告使用即时 AI 的现有日期和版本校验。"
            if is_robot else
            "资料权限：只读查询新加坡即时 AI 中的博主与模型先生作品、原文、投资思路和已保存评论。"
            "在主人主动订阅后，可向 ChatGPT 回调发送模型先生新原文就绪的最小作品索引。"
            "不会由 MCP 采集、转写、调用 AI、修改作品、回填报告或传输视频文件。"
        )
        hidden = {
            "response_type": "code",
            "client_id": request.client_id,
            "redirect_uri": request.redirect_uri,
            "state": request.state,
            "code_challenge": request.code_challenge,
            "code_challenge_method": "S256",
            "resource": request.resource,
            "scope": request.scope,
        }
        hidden_html = "".join(
            f'<input type="hidden" name="{html.escape(name)}" value="{html.escape(value, quote=True)}">'
            for name, value in hidden.items()
        )
        if owner_session is None:
            configured_username = AUTH.configured_username
            username_value = html.escape(configured_username, quote=True)
            username_attributes = ' readonly aria-readonly="true"' if configured_username else ""
            credentials = f"""
              <label>主人账号<input name="username" value="{username_value}" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false" required{username_attributes}></label>
              <small>账号由即时 AI 当前单主人配置自动带入，只需填写主人密码。</small>
              <label>主人密码<input type="password" name="password" autocomplete="current-password" required></label>
            """
            identity = "请使用即时 AI 现有主人账号授权。"
        else:
            credentials = ""
            identity = f"已登录：{html.escape(owner_session.username)}"
        error_html = f'<p class="error" role="alert" aria-live="assertive">{html.escape(error)}</p>' if error else ""
        return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>授权{title}</title><style>
body{{font-family:system-ui,sans-serif;background:#f4f7fb;color:#152033;margin:0;padding:24px}}
main{{max-width:430px;margin:8vh auto;background:#fff;border-radius:18px;padding:28px;box-shadow:0 14px 40px #17304a1f}}
h1{{font-size:22px;margin:0 0 12px}}p{{line-height:1.65;color:#526172}}label{{display:block;margin:14px 0;color:#334155}}
input{{box-sizing:border-box;width:100%;margin-top:7px;padding:12px;border:1px solid #cbd5e1;border-radius:10px;font-size:16px}}
input[readonly]{{background:#f8fafc;color:#475569}}small{{display:block;margin:-6px 0 14px;color:#64748b;line-height:1.5}}
button{{width:100%;border:0;border-radius:11px;padding:13px;background:#2563eb;color:white;font-size:16px;font-weight:700}}
.scope{{background:#eff6ff;border-radius:10px;padding:12px;color:#1e40af}}.error{{border:1px solid #fecaca;border-radius:10px;background:#fef2f2;padding:12px;color:#b91c1c;font-weight:700}}
</style></head><body><main><h1>授权{title}</h1>
<p>{identity}</p><p class="scope">{scope_text}</p>
{error_html}<form method="post" action="{action_url}">{hidden_html}{credentials}<button type="submit">确认授权</button></form>
</main></body></html>"""

    @staticmethod
    def _oauth_callback_page(location: str) -> str:
        callback = html.escape(location, quote=True)
        return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>完成 ChatGPT 授权</title><style>
body{{font-family:system-ui,sans-serif;background:#f4f7fb;color:#152033;margin:0;padding:24px}}
main{{max-width:430px;margin:8vh auto;background:#fff;border-radius:18px;padding:28px;box-shadow:0 14px 40px #17304a1f}}
h1{{font-size:22px;margin:0 0 12px}}p{{line-height:1.65;color:#526172}}
.success{{background:#ecfdf5;border:1px solid #a7f3d0;border-radius:10px;padding:12px;color:#047857;font-weight:700}}
.callback{{box-sizing:border-box;display:block;width:100%;margin-top:20px;border-radius:11px;padding:13px;background:#2563eb;color:white;text-align:center;text-decoration:none;font-size:16px;font-weight:700}}
small{{display:block;margin-top:14px;color:#64748b;line-height:1.5}}
</style></head><body><main><h1>账号验证成功</h1>
<p class="success">即时 AI 已完成主人身份验证。</p>
<p>请点击下面的按钮，返回 ChatGPT 完成本次连接授权。</p>
<a id="oauth-callback" class="callback" href="{callback}" rel="noreferrer">返回 ChatGPT 完成授权</a>
<small>请直接点击按钮，不要复制地址，也不要刷新或重复提交密码。</small>
</main></body></html>"""

    def _handle_oauth_get(self, path: str, query: Mapping[str, list[str]]) -> bool:
        if path == ROBOT_OAUTH_TARGET.protected_metadata_path:
            self._json(ROBOT_MCP_OAUTH.protected_resource_metadata())
            return True
        if path == ROBOT_OAUTH_TARGET.authorization_metadata_path:
            self._json(ROBOT_MCP_OAUTH.authorization_server_metadata())
            return True
        if path in PROTECTED_RESOURCE_PATHS:
            self._json(BLOGGER_MCP_OAUTH.protected_resource_metadata())
            return True
        if path == AUTHORIZATION_METADATA_PATH:
            self._json(BLOGGER_MCP_OAUTH.authorization_server_metadata())
            return True
        if path == ROBOT_OAUTH_TARGET.endpoint("authorize"):
            oauth = ROBOT_MCP_OAUTH
        elif path == AUTHORIZE_PATH:
            oauth = BLOGGER_MCP_OAUTH
        else:
            return False
        try:
            request = oauth.parse_authorization_request(query)
        except BloggerOAuthError as error:
            record_oauth_event(
                "authorize",
                f"error_{error.code}",
                client_id=self._oauth_client_id(query),
            )
            self._html(
                f"<!doctype html><meta charset=utf-8><title>授权请求无效</title>"
                f"<p>授权请求无效：{html.escape(error.description)}</p>",
                HTTPStatus.BAD_REQUEST,
            )
            return True
        record_oauth_event(
            "authorize",
            f"page_served_{self._oauth_callback_mode(request.redirect_uri)}",
            client_id=request.client_id,
        )
        self._html(self._oauth_authorize_page(request))
        return True

    def _handle_oauth_post(self, path: str) -> bool:
        is_robot = path.startswith(f"{ROBOT_OAUTH_TARGET.issuer_path}/")
        oauth = ROBOT_MCP_OAUTH if is_robot else BLOGGER_MCP_OAUTH
        register_path = oauth.target.endpoint("register")
        token_path = oauth.target.endpoint("token")
        authorize_path = oauth.target.endpoint("authorize")
        if path not in {register_path, token_path, authorize_path}:
            return False
        if not self._host_allowed():
            self._json({"error": "invalid_host"}, HTTPStatus.BAD_REQUEST)
            return True
        if is_robot and path == authorize_path:
            origin = self.headers.get("Origin")
            # A same-origin form under no-referrer can send an opaque Origin.
            same_origin = origin == PUBLIC_ORIGIN or (
                origin in {None, "null"} and self.headers.get("Sec-Fetch-Site") == "same-origin"
            )
            if not same_origin:
                self._json({"error": "request_rejected"}, HTTPStatus.FORBIDDEN)
                return True
        body = self._read_limited_body(maximum=32 * 1024)
        if body is None:
            return True
        oauth_error: BloggerOAuthError | None = None
        try:
            if path == register_path:
                if self.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold() != "application/json":
                    raise BloggerOAuthError("invalid_client_metadata", "DCR 需要 JSON。")
                payload = json.loads(body or b"{}")
                if not isinstance(payload, dict):
                    raise BloggerOAuthError("invalid_client_metadata", "DCR 请求必须是对象。")
                registration = oauth.register(payload)
                callback_mode = self._oauth_callback_mode(
                    str(registration["redirect_uris"][0])
                )
                record_oauth_event(
                    "register",
                    f"client_created_{callback_mode}",
                    client_id=str(registration.get("client_id") or ""),
                )
                self._json(registration, HTTPStatus.CREATED)
                return True

            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
            if content_type != "application/x-www-form-urlencoded":
                raise BloggerOAuthError("invalid_request", "OAuth 请求需要表单编码。")
            payload = parse_qs(body.decode("utf-8"), keep_blank_values=True, max_num_fields=32)
            if path == token_path:
                token_result = oauth.exchange(payload)
                record_oauth_event(
                    "token",
                    "issued",
                    client_id=self._oauth_client_id(payload),
                )
                self._json(token_result)
                return True

            request = oauth.parse_authorization_request(payload)
            session = AUTH.session(self.headers.get("Cookie", ""))
            session_cookie = ""
            if session is None:
                client_key = self._client_key()
                username = str((payload.get("username") or [""])[0])
                password = str((payload.get("password") or [""])[0])
                if not AUTH.login_allowed(client_key):
                    record_oauth_event(
                        "authorize",
                        "rate_limited",
                        client_id=request.client_id,
                    )
                    self._html(
                        self._oauth_authorize_page(request, error="尝试次数过多，请稍后再试。"),
                        HTTPStatus.TOO_MANY_REQUESTS,
                    )
                    return True
                if not AUTH.authenticate(username, password):
                    AUTH.record_failed_login(client_key)
                    record_oauth_event(
                        "authorize",
                        "credentials_rejected",
                        client_id=request.client_id,
                    )
                    self._html(
                        self._oauth_authorize_page(request, error="主人账号或密码不正确。"),
                        HTTPStatus.OK,
                    )
                    return True
                AUTH.clear_failed_logins(client_key)
                token, session = AUTH.create_session(username)
                session_cookie = AUTH.session_cookie(token, secure=self._secure_request())
            location = oauth.authorization_redirect(request, session.username)
            callback_mode = self._oauth_callback_mode(request.redirect_uri)
            if callback_mode == "callback_id":
                record_oauth_event(
                    "authorize",
                    "callback_link_shown_callback_id",
                    client_id=request.client_id,
                )
                response_headers = {"Set-Cookie": session_cookie} if session_cookie else None
                self._html(self._oauth_callback_page(location), headers=response_headers)
                return True
            record_oauth_event(
                "authorize",
                f"redirect_issued_{callback_mode}",
                client_id=request.client_id,
            )
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", location)
            if session_cookie:
                self.send_header("Set-Cookie", session_cookie)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return True
        except (UnicodeDecodeError, json.JSONDecodeError):
            oauth_error = BloggerOAuthError("invalid_request", "请求正文无效。")
        except BloggerOAuthError as caught:
            oauth_error = caught
        assert oauth_error is not None
        record_oauth_event(
            "token" if path == token_path else "register" if path == register_path else "authorize",
            f"error_{oauth_error.code}",
            client_id=self._oauth_client_id(payload) if "payload" in locals() and isinstance(payload, dict) else "",
        )
        self._json(
            {"error": oauth_error.code, "error_description": oauth_error.description},
            HTTPStatus.BAD_REQUEST,
        )
        return True

    def _handle_mcp(self, path: str) -> bool:
        is_robot = path == robot_gpt_mcp.MCP_PATH
        if path != "/mcp" and not is_robot:
            return False
        if not self._host_allowed():
            self._json({"error": "invalid_host"}, HTTPStatus.BAD_REQUEST)
            return True
        body = self._read_limited_body(maximum=robot_gpt.MAX_BODY if is_robot else 64 * 1024)
        if body is None:
            return True
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
        if content_type != "application/json":
            self._json({"error": "json_required"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            return True
        try:
            message = json.loads(body or b"{}")
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            self._json({"error": "invalid_json"}, HTTPStatus.BAD_REQUEST)
            return True
        if not isinstance(message, dict):
            self._json({"error": "json_object_required"}, HTTPStatus.BAD_REQUEST)
            return True
        oauth = ROBOT_MCP_OAUTH if is_robot else BLOGGER_MCP_OAUTH
        session = oauth.bearer_session(self.headers.get("Authorization", ""))
        if is_robot:
            response = robot_gpt_mcp.handle_message(
                message, version=__version__, authenticated=session is not None
            )
        else:
            response = handle_mcp_message(
                message,
                library=BLOGGER_LIBRARY,
                model_mr_library=MODEL_MR_MCP,
                version=__version__,
                authenticated=session is not None,
                events=MODEL_MR_MCP_EVENTS,
                principal=session.username if session is not None else "",
            )
        if response is None:
            self.send_response(HTTPStatus.ACCEPTED)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return True
        error = response.get("error")
        oauth_required = isinstance(error, dict) and int(error.get("code", 0)) == -32001
        if oauth_required:
            challenge = oauth.challenge()
            response = attach_oauth_challenge(response, challenge)
            self._json(
                response,
                HTTPStatus.UNAUTHORIZED,
                headers={"WWW-Authenticate": challenge},
            )
        else:
            self._json(response)
        return True

    def _handle_mcp_get(self, path: str) -> bool:
        if path not in {"/mcp", robot_gpt_mcp.MCP_PATH}:
            return False
        if not self._host_allowed():
            self._json({"error": "invalid_host"}, HTTPStatus.BAD_REQUEST)
            return True
        self._json(
            {"error": "mcp_get_stream_not_supported", "use": "POST"},
            HTTPStatus.METHOD_NOT_ALLOWED,
            headers={"Allow": "POST"},
        )
        return True

    def _handle_blogger_transfer(self) -> bool:
        if not BloggerTransferHTTP.is_candidate(self.path):
            return False
        self.close_connection = True
        application = getattr(self.server, "blogger_transfer", None)
        if application is None:
            self._json(
                {"error_code": "blogger_receiver_unavailable"},
                HTTPStatus.SERVICE_UNAVAILABLE,
                headers={"Connection": "close"},
            )
            return True
        response = application.handle(self.command, self.path, self.headers, self.rfile)
        self._json(
            response.payload,
            response.status,
            headers={"Connection": "close"},
        )
        return True

    def _handle_blogger_mcp(self, path: str) -> bool:
        if path not in BLOGGER_MCP_PATHS:
            return False
        if not self._host_allowed():
            self._json({"error": "invalid_host"}, HTTPStatus.BAD_REQUEST)
            return True
        try:
            content_length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            self._json({"error": "invalid_content_length"}, HTTPStatus.BAD_REQUEST)
            return True
        if content_length < 0 or content_length > 64 * 1024:
            self._json({"error": "request_too_large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return True
        auth_result = authorize_blogger_mcp(self.headers.get("Authorization", ""))
        if auth_result == "not_configured":
            self.rfile.read(content_length)
            self.close_connection = True
            self._json({"error": "blogger_mcp_not_configured"}, HTTPStatus.SERVICE_UNAVAILABLE)
            return True
        if auth_result != "ok":
            self.rfile.read(content_length)
            self.close_connection = True
            self._json({"error": "authentication_required"}, HTTPStatus.UNAUTHORIZED)
            return True
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
        if content_type != "application/json":
            self._json({"error": "json_required"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            return True
        try:
            payload = json.loads(self.rfile.read(content_length) or b"{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json({"error": "invalid_json"}, HTTPStatus.BAD_REQUEST)
            return True
        if not isinstance(payload, dict):
            self._json({"error": "json_object_required"}, HTTPStatus.BAD_REQUEST)
            return True
        try:
            if path == BLOGGER_MCP_SEARCH_PATH:
                result = BLOGGER_LIBRARY.search_for_mcp(
                    str(payload.get("question") or ""),
                    int(payload.get("limit") or 10),
                )
            elif path == BLOGGER_MCP_GET_PATH:
                result = BLOGGER_LIBRARY.get_for_mcp(str(payload.get("record_id") or ""))
            else:  # pragma: no cover - PATHS and explicit routes stay in lockstep.
                return False
        except (TypeError, ValueError) as error:
            self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return True
        except BloggerLibraryUnavailable:
            self._json({"error": "blogger_library_unavailable"}, HTTPStatus.SERVICE_UNAVAILABLE)
            return True
        self._json(result)
        return True

    def _serve_static(self, path: str) -> None:
        relative = "index.html" if path in {"", "/"} else unquote(path.lstrip("/"))
        encoded = relative.encode("utf-8")
        if b"\x00" in encoded or len(encoded) >= 4096 or any(len(part) > 255 for part in encoded.split(b"/")):
            self._not_found()
            return
        static_root = STATIC_ROOT.resolve()
        try:
            target = (STATIC_ROOT / relative).resolve()
            if static_root != target and static_root not in target.parents:
                self._not_found()
                return
            if not target.is_file():
                target = STATIC_ROOT / "index.html"
            content = target.read_bytes()
        except OSError as error:
            if error.errno != errno.ENAMETOOLONG:
                raise
            self._not_found()
            return
        mime_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{mime_type}; charset=utf-8" if mime_type.startswith("text/") else mime_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _serve_private_file(
        self,
        target: Path,
        mime_type: str,
        *,
        max_open_ended_range_bytes: int | None = None,
        cache_control: str = "private, max-age=3600",
    ) -> None:
        if not target.is_file():
            self._not_found()
            return
        file_size = target.stat().st_size
        start = 0
        end = max(file_size - 1, 0)
        status = HTTPStatus.OK
        range_header = self.headers.get("Range", "").strip()
        if range_header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
            if not match or file_size == 0:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.end_headers()
                return
            start_text, end_text = match.groups()
            if not start_text and not end_text:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.end_headers()
                return
            if start_text:
                start = int(start_text)
                end = min(int(end_text), file_size - 1) if end_text else file_size - 1
                if not end_text and max_open_ended_range_bytes:
                    end = min(end, start + max_open_ended_range_bytes - 1)
            else:
                suffix_length = min(int(end_text), file_size)
                start = file_size - suffix_length
                end = file_size - 1
            if start >= file_size or start > end:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.end_headers()
                return
            status = HTTPStatus.PARTIAL_CONTENT
        content_length = max(end - start + 1, 0)
        self.send_response(status)
        self.send_header("Content-Type", mime_type)
        self.send_header("Content-Length", str(content_length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", cache_control)
        self.send_header("Vary", "Cookie")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        previous_timeout = self.connection.gettimeout()
        try:
            self.connection.settimeout(MEDIA_WRITE_TIMEOUT_SECONDS)
            with target.open("rb") as stream:
                stream.seek(start)
                remaining = content_length
                while remaining:
                    chunk = stream.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, TimeoutError):
            return
        finally:
            try:
                self.connection.settimeout(previous_timeout)
            except OSError:
                pass

    def _serve_model_mr_video(self, work_id: int) -> None:
        local = MODEL_MR.video_path(work_id)
        if local is not None:
            self._serve_private_file(
                *local,
                max_open_ended_range_bytes=MEDIA_OPEN_ENDED_RANGE_BYTES,
            )
            return
        try:
            upstream = MODEL_MR.open_live_video(work_id, self.headers.get("Range", ""))
        except (ValueError, ModelMrUnavailable) as error:
            self._json({"error": str(error)}, HTTPStatus.NOT_FOUND)
            return
        try:
            status = int(getattr(upstream, "status", HTTPStatus.OK))
            self.send_response(status)
            for name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                value = upstream.headers.get(name)
                if value:
                    self.send_header(name, value)
            self.send_header("Cache-Control", "private, max-age=3600")
            self.send_header("Vary", "Cookie")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            if self.command != "HEAD":
                previous_timeout = self.connection.gettimeout()
                try:
                    self.connection.settimeout(MEDIA_WRITE_TIMEOUT_SECONDS)
                    while True:
                        chunk = upstream.read(256 * 1024)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                finally:
                    try:
                        self.connection.settimeout(previous_timeout)
                    except OSError:
                        pass
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, TimeoutError):
            return
        finally:
            upstream.close()

    def _serve_model_mr_image(self, work_id: int, ordinal: int) -> None:
        local = MODEL_MR.image_path(work_id, ordinal)
        if local is None:
            self._json({"error": "图文原图不存在。"}, HTTPStatus.NOT_FOUND)
            return
        self._serve_private_file(*local)

    def _serve_blogger_video(self, work_key: str) -> None:
        local = BLOGGER_LIBRARY.video_path(work_key)
        if local is None:
            self._not_found()
            return
        self._serve_private_file(
            *local,
            max_open_ended_range_bytes=MEDIA_OPEN_ENDED_RANGE_BYTES,
        )

    def _serve_blogger_image(self, work_key: str, image_index: int) -> None:
        local = BLOGGER_LIBRARY.image_path(work_key, image_index)
        if local is None:
            self._json({"error": "图文原图不存在。"}, HTTPStatus.NOT_FOUND)
            return
        self._serve_private_file(*local)

    def _serve_blogger_audio(self, work_key: str) -> None:
        try:
            source = BLOGGER_LIBRARY.audio_source(work_key)
            if source is None:
                self._not_found()
                return
            local, mime_type = source
            if mime_type != WORK_AUDIO_MIME_TYPE:
                local = prepare_model_mr_audio(local, BLOGGER_LIBRARY.audio_queue_root)
                mime_type = "audio/mp4"
        except (BloggerLibraryUnavailable, ModelMrAudioUnavailable) as error:
            self._json({"error": str(error)}, HTTPStatus.SERVICE_UNAVAILABLE)
            return
        self._serve_private_file(local, mime_type, max_open_ended_range_bytes=MEDIA_OPEN_ENDED_RANGE_BYTES)

    def _serve_blogger_media_path(self, path: str) -> bool:
        media_match = re.fullmatch(r"/media/blogger/works/([0-9a-f]{64})/(video|audio)", path)
        image_match = re.fullmatch(r"/media/blogger/works/([0-9a-f]{64})/images/(\d+)", path)
        if media_match is None and image_match is None:
            return False
        if not self._require_auth():
            return True
        if media_match is not None:
            work_key, kind = media_match.groups()
            if kind == "audio":
                self._serve_blogger_audio(work_key)
            else:
                self._serve_blogger_video(work_key)
        else:
            assert image_match is not None
            self._serve_blogger_image(image_match.group(1), int(image_match.group(2)))
        return True

    def _serve_work_audio_queue(self, path: str) -> bool:
        match = re.fullmatch(r"/media/(model-mr|blogger)/audio-queues/([0-9a-f]{32})/(index\.m3u8|segments/(\d+)\.ts)", path)
        if match is None:
            return False
        if not self._require_auth():
            return True
        scope, token, _, segment = match.groups()
        queues = BLOGGER_AUDIO_QUEUES if scope == "blogger" else MODEL_MR_AUDIO_QUEUES
        try:
            if segment is None:
                query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
                if any(len(values) != 1 for values in query.values()):
                    raise ValueError("顺序播放参数重复。")
                if query.get("next", ["1"])[0] not in {"0", "1"} or query.get("intro", ["1"])[0] not in {"0", "1"}:
                    raise ValueError("播放设置无效。")
                settings = (
                    int(query.get("minutes", ["0"])[0]), float(query.get("offset", ["0"])[0]),
                    query.get("codec", ["aac"])[0],
                    query.get("next", ["1"])[0] == "1", query.get("intro", ["1"])[0] == "1",
                    float(query.get("seconds", ["0"])[0]),
                )
                start = query.get("start", ["0"])[0]
                if scope == "blogger":
                    content = queues.playlist(
                        BLOGGER_LIBRARY, token, start, *settings, speech_root=MODEL_MR.audio_queue_root
                    ).encode()
                else:
                    content = queues.playlist(MODEL_MR, token, int(start), *settings).encode()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "private, no-store")
                self.send_header("Vary", "Cookie")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(content)
            else:
                local = queues.segment(token, int(segment))
                self._serve_private_file(local, "video/mp2t", max_open_ended_range_bytes=MEDIA_OPEN_ENDED_RANGE_BYTES)
        except (ModelMrAudioUnavailable, ModelMrUnavailable, ModelMrSpeechUnavailable, BloggerLibraryUnavailable):
            self._json({"error": "顺序音频或中文报读准备失败，请稍后重试；仍可选择单曲收听。"}, HTTPStatus.SERVICE_UNAVAILABLE)
        except ValueError:
            self._json({"error": "顺序播放参数或音频分段无效。"}, HTTPStatus.BAD_REQUEST)
        except (BrokenPipeError, ConnectionResetError):
            return True
        except OSError:
            self._json({"error": "顺序音频暂不可用，请稍后重试。"}, HTTPStatus.SERVICE_UNAVAILABLE)
        return True

    def _serve_model_mr_media_path(self, path: str) -> bool:
        video_match = re.fullmatch(r"/media/model-mr/works/(\d+)/video", path)
        audio_match = re.fullmatch(r"/media/model-mr/works/(\d+)/audio", path)
        image_match = re.fullmatch(r"/media/model-mr/works/(\d+)/images/(\d+)", path)
        if video_match is None and image_match is None and audio_match is None:
            return False
        if not self._require_auth():
            return True
        if video_match is not None:
            self._serve_model_mr_video(int(video_match.group(1)))
        elif audio_match is not None:
            try:
                query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
                values = query.get("minutes", ["0"])
                if len(values) != 1 or not re.fullmatch(r"0|[1-9]|[12][0-9]|30|60", values[0]):
                    raise ValueError("定时支持1至30分钟或1小时。")
                local = MODEL_MR.video_path(int(audio_match.group(1)))
                if local is None:
                    self._json({"error": "这条作品暂没有本地视频音轨。"}, HTTPStatus.NOT_FOUND)
                    return True
                audio = prepare_model_mr_audio(local[0], MODEL_MR.snapshot_path.parent, int(values[0]))
            except (ValueError, ModelMrWorkNotFound) as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except (ModelMrAudioUnavailable, ModelMrUnavailable) as error:
                self._json({"error": str(error)}, HTTPStatus.SERVICE_UNAVAILABLE)
            else:
                self._serve_private_file(audio, "audio/mp4", max_open_ended_range_bytes=MEDIA_OPEN_ENDED_RANGE_BYTES)
        else:
            assert image_match is not None
            self._serve_model_mr_image(int(image_match.group(1)), int(image_match.group(2)))
        return True

    def _serve_asr_audio(self) -> bool:
        parsed = urlparse(self.path)
        if not parsed.path.startswith(AUDIO_PREFIX):
            return False
        parts = parsed.path[len(AUDIO_PREFIX):].split("/")
        query = parse_qs(parsed.query)
        tokens = query.get("token", [])
        store = ASR_AUDIO_STORES.get(parts[0]) if len(parts) == 2 else None
        target = store.resolve(parts[1], tokens[0]) if store and len(tokens) == 1 and set(query) == {"token"} else None
        if target is None:
            self._not_found()
        else:
            self._serve_private_file(target, "audio/wav", cache_control="no-store")
        return True

    def do_HEAD(self) -> None:
        if self._handle_blogger_transfer():
            return
        if not self._host_allowed():
            self._json({"error": "invalid_host"}, HTTPStatus.BAD_REQUEST)
            return
        if self._serve_asr_audio():
            return
        path = urlparse(self.path).path
        if path == "/api/health":
            self._json({"ok": True, "version": __version__, "auth_required": AUTH.required})
        elif path == "/api/auth/status":
            self._json(AUTH.status(self.headers.get("Cookie", "")))
        elif self._serve_work_audio_queue(path) or self._serve_model_mr_media_path(path) or self._serve_blogger_media_path(path):
            return
        elif path.startswith("/api/") and not self._require_auth():
            return
        elif re.fullmatch(r"/api/blogger-library/works/[0-9a-f]{64}/video", path):
            self._serve_blogger_video(path.split("/")[4])
        elif re.fullmatch(r"/api/model-mr/works/\d+/video", path):
            self._serve_model_mr_video(int(path.split("/")[4]))
        elif re.fullmatch(r"/api/model-mr/works/\d+/images/\d+", path):
            parts = path.split("/")
            self._serve_model_mr_image(int(parts[4]), int(parts[6]))
        elif path.startswith("/api/"):
            self._not_found()
        else:
            self._serve_static(path)

    def do_GET(self) -> None:
        if self._handle_blogger_transfer():
            return
        if not self._host_allowed():
            self._json({"error": "invalid_host"}, HTTPStatus.BAD_REQUEST)
            return
        if self._serve_asr_audio():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if self._handle_oauth_get(path, query):
            return
        if self._handle_mcp_get(path):
            return
        if path == china_gold.FEED_PATH:
            # Public statistical fields only. No browser, proxy or request-driven downloads.
            if (not self._strictly_local_request() or parsed.query
                    or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
                    or any(name.lower().startswith(("x-forwarded-", "sec-fetch-"))
                           or name.lower() in {"forwarded", "origin", "referer", "x-real-ip", "via"}
                           for name in self.headers)):
                self._not_found()
                return
            self._json(china_gold.snapshot())
        elif path == LOCAL_OAUTH_DIAGNOSTICS_PATH:
            if not self._strictly_local_request():
                self._not_found()
                return
            self._json(oauth_diagnostic_snapshot())
        elif path == LOCAL_MCP_EVENT_DIAGNOSTICS_PATH:
            if not self._strictly_local_request():
                self._not_found()
                return
            self._json(MODEL_MR_MCP_EVENTS.diagnostic_snapshot())
        elif path == LOCAL_CALENDAR_DIAGNOSTICS_PATH:
            if not self._strictly_local_request():
                self._not_found()
                return
            snapshot = calendar_snapshot()
            self._json({
                "enabled": snapshot["enabled"],
                "boj": snapshot.get("bojDiagnostics", {}),
                "confirmed_events": sum(bool(event["time"]) for event in snapshot["events"]),
                "date_only_events": sum(not event["time"] for event in snapshot["events"]),
                "pending_delivery": snapshot["pendingDelivery"],
                "failed_delivery": snapshot["failedDelivery"],
                "sources": [{key: source[key] for key in ("key", "state", "lastSuccessAt", "lastError")} for source in snapshot["sources"]],
                "last_tick": COLLECTION_STATE.get("future_calendar", {}).get("checkedAt"),
                "state": COLLECTION_STATE.get("future_calendar", {}).get("state", "not_started"),
                "notification_error": COLLECTION_STATE.get("future_calendar", {}).get("notification_error", ""),
            })
        elif path == "/api/internal/robot-monitor-diagnostics":
            if not self._strictly_local_request():
                self._not_found()
                return
            result = robot_monitor.view(7)
            points = result.get("today_points", {})
            with robot_monitor.connect() as db:
                social = robot_monitor.robot_social.diagnostics(db)
            self._json({"social": social,
                "source_matches": {row["key"]: row["relevant"] for row in result.get("sources", [])},
                "state": result["state"], "last_tick": result.get("last_tick"),
                "source_states": {row["key"]: row["state"] for row in result.get("sources", [])},
                "today_effective": {key: point["effective"] for key, point in points.items()},
                "external_points": len(result.get("external", [])),
                "hotlist_sampled_days": len(result.get("hotlist", []))})
        elif path == "/api/health":
            self._json({"ok": True, "version": __version__, "auth_required": AUTH.required})
        elif path == "/api/auth/status":
            self._json(AUTH.status(self.headers.get("Cookie", "")))
        elif self._serve_work_audio_queue(path) or self._serve_model_mr_media_path(path) or self._serve_blogger_media_path(path):
            return
        elif path.startswith("/api/") and not self._require_auth():
            return
        elif path == "/api/blogger-library/status":
            self._json(BLOGGER_LIBRARY.status())
        elif path == "/api/blogger-library/processing":
            self._json(BLOGGER_PROCESSOR.status())
        elif path == "/api/blogger-library/creators":
            self._json(BLOGGER_LIBRARY.creators())
        elif re.fullmatch(r"/api/blogger-library/creators/[0-9a-f-]{36}/learning", path):
            try:
                result = BLOGGER_LIBRARY.learning(path.split("/")[4])
                self._json(result) if result is not None else self._not_found()
            except BloggerLibraryUnavailable as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_GATEWAY)
        elif re.fullmatch(r"/api/blogger-library/creators/[0-9a-f-]{36}/works", path):
            result = BLOGGER_LIBRARY.creator_works(path.split("/")[4])
            self._json(result) if result is not None else self._not_found()
        elif re.fullmatch(r"/api/blogger-library/works/[0-9a-f]{64}/video", path):
            self._serve_blogger_video(path.split("/")[4])
        elif re.fullmatch(r"/api/blogger-library/works/[0-9a-f]{64}", path):
            result = BLOGGER_LIBRARY.work_detail(path.rsplit("/", 1)[-1])
            self._json(result) if result is not None else self._not_found()
        elif path == "/api/model-mr/status":
            self._json(MODEL_MR.status())
        elif path == "/api/model-mr/processing":
            self._json(MODEL_MR_PROCESSOR.status())
        elif path == "/api/model-mr/learning":
            try:
                self._json(MODEL_MR.learning())
            except ModelMrUnavailable as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_GATEWAY)
        elif re.fullmatch(r"/api/(model-mr|blogger)/audio-queues/[0-9a-f]{32}/state", path):
            try:
                position = float(query.get("position", ["0"])[0])
                if not 0 <= position <= 1e9:
                    raise ValueError("position")
                _, _, scope, _, token, _ = path.split("/")
                queues = BLOGGER_AUDIO_QUEUES if scope == "blogger" else MODEL_MR_AUDIO_QUEUES
                self._json(queues.state(token, position))
            except (ValueError, ModelMrAudioUnavailable):
                self._json({"error": "顺序播放状态暂不可用，请重新开始收听。"}, HTTPStatus.BAD_REQUEST)
        elif path == "/api/model-mr/works":
            try:
                around_id = int(query["around_id"][0]) if "around_id" in query else None
                relative_offset = int(query["relative_offset"][0]) if "relative_offset" in query else None
                limit = int(query.get("limit", ["24" if around_id is not None else "40"])[0])
                offset = int(query.get("offset", ["0"])[0])
                self._json(MODEL_MR.works(limit=limit, offset=offset, around_id=around_id, relative_offset=relative_offset))
            except ModelMrWorkNotFound as error:
                self._json({"error": str(error)}, HTTPStatus.NOT_FOUND)
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except ModelMrUnavailable as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_GATEWAY)
        elif re.fullmatch(r"/api/model-mr/works/\d+/video", path):
            self._serve_model_mr_video(int(path.split("/")[4]))
        elif re.fullmatch(r"/api/model-mr/works/\d+/images/\d+", path):
            parts = path.split("/")
            self._serve_model_mr_image(int(parts[4]), int(parts[6]))
        elif re.fullmatch(r"/api/model-mr/works/\d+", path):
            try:
                self._json(MODEL_MR.work_detail(int(path.rsplit("/", 1)[-1])))
            except (ValueError, ModelMrUnavailable) as error:
                self._json({"error": str(error)}, HTTPStatus.NOT_FOUND)
        elif re.fullmatch(r"/api/model-mr/thoughts/\d+/works", path):
            try:
                self._json(MODEL_MR.thought_works(
                    int(path.split("/")[4]), limit=int(query.get("limit", ["24"])[0]),
                    offset=int(query.get("offset", ["0"])[0]), query=query.get("q", [""])[0]))
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except ModelMrUnavailable as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_GATEWAY)
        elif path == "/api/model-mr/thoughts":
            try:
                self._json(MODEL_MR.thoughts())
            except ModelMrUnavailable as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_GATEWAY)
        elif path == "/api/model-mr/chat/config":
            try:
                self._json(MODEL_MR.chat_config())
            except ModelMrUnavailable as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_GATEWAY)
        elif path == "/api/status":
            self._json({**stats(), "collection": COLLECTION_STATE})
        elif path == "/api/robots":
            try:
                self._json(robot_monitor.view(int(query.get("days", ["30"])[0])))
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
        elif path == "/api/robots/youtube":
            self._json(robot_youtube.view())
        elif path == "/api/robots/opinion/evidence":
            try:
                self._json(robot_monitor.opinion_evidence(query.get("day", [""])[0], topics=getattr(self.server, "topic_monitor", TOPICS)))
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except sqlite3.OperationalError:
                self._json({"error": "舆情来源暂不可读"}, HTTPStatus.SERVICE_UNAVAILABLE)
        elif path == "/api/robots/gpt":
            try:
                version = query.get("revision", [None])[0]
                self._json(robot_gpt.view(int(query.get("days", ["30"])[0]),
                                          query.get("day", [None])[0],
                                          int(version) if version is not None else None))
            except robot_gpt.IntakeError as error:
                self._json({"error": str(error)}, error.status)
            except ValueError:
                self._json({"error": "查询日期、范围或版本无效"}, HTTPStatus.BAD_REQUEST)
            except sqlite3.OperationalError:
                self._json({"error": "GPT 监测资料暂不可读"}, HTTPStatus.SERVICE_UNAVAILABLE)
        elif path == "/api/robots/evidence":
            try:
                self._json(robot_monitor.evidence(query.get("day", [""])[0],
                                                  cohort=query.get("cohort", ["all"])[0],
                                                  offset=int(query.get("offset", ["0"])[0])))
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
        elif path == "/api/items":
            self._json(
                query_items(
                    topic=query.get("topic", [""])[0],
                    query=query.get("q", [""])[0],
                    saved=query.get("saved", ["0"])[0] == "1",
                    limit=int(query.get("limit", ["100"])[0]),
                    offset=int(query.get("offset", ["0"])[0]),
                )
            )
        elif path == "/api/hot":
            self._json(query_hot_items(limit=int(query.get("limit", ["40"])[0])))
        elif path == "/api/watch-events":
            self._json(annotate_watch_titles({**list_watch_events(), "discovery": calendar_snapshot(), "monetaryPolicy": policy_snapshot(), 'zijinBuybacks': buyback_snapshot()}))
        elif path.startswith("/api/items/") and path.endswith("/thumbnail"):
            parts = path.strip("/").split("/")
            if len(parts) != 4:
                self._not_found()
                return
            try:
                item_id = int(parts[2])
            except ValueError:
                self._not_found()
                return
            thumbnail = get_thumbnail(item_id)
            if thumbnail is None:
                self._not_found()
                return
            etag = f'"{thumbnail.etag}"'
            if self.headers.get("If-None-Match") == etag:
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", f"public, max-age={thumbnail.cache_seconds}")
                self.end_headers()
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", thumbnail.mime_type)
            self.send_header("Content-Length", str(len(thumbnail.content)))
            self.send_header("Cache-Control", f"public, max-age={thumbnail.cache_seconds}")
            self.send_header("ETag", etag)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Instant-AI-Thumbnail", thumbnail.kind)
            self.end_headers()
            self.wfile.write(thumbnail.content)
        elif path.startswith("/api/items/"):
            try:
                item_id = int(path.rsplit("/", 1)[-1])
            except ValueError:
                self._not_found()
                return
            item = get_item(item_id)
            self._json(item) if item else self._not_found()
        elif path == "/api/sources":
            self._json(list_sources())
        elif path == "/api/runs":
            self._json(recent_runs())
        elif path == "/api/notifications":
            self._json(list_notifications())
        elif path == "/api/push/status":
            self._json(web_push_status())
        elif path == "/api/ai/status":
            self._json(provider_status())
        elif path == "/api/translation/status":
            self._json(translation_status())
        elif path.startswith("/api/evidence/") and path.endswith("/raw"):
            evidence_id = path.split("/")[3]
            record = raw_evidence(evidence_id)
            if not record:
                self._not_found()
                return
            target, mime_type = record
            if not target.is_file():
                self._not_found()
                return
            content = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            safe_type = "text/plain; charset=utf-8" if (mime_type or "").startswith("text/") or "xml" in (mime_type or "") else "application/octet-stream"
            self.send_header("Content-Type", safe_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Content-Disposition", f'attachment; filename="{target.name}"')
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
            self.end_headers()
            self.wfile.write(content)
        elif path.startswith("/api/"):
            self._not_found()
        else:
            self._serve_static(path)

    def _topic_post(self, path: str) -> None:
        self.close_connection = True
        worker = path.endswith("/worker")
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1024 * 1024 or self.headers.get_content_type() != "application/json":
                self._json({"error": "需要不超过 1 MiB 的 JSON 请求"}, HTTPStatus.BAD_REQUEST)
                return
            # Consume a bounded body before closing the connection. Unread request
            # bytes can cause Windows to reset the socket before a 401 is delivered.
            body = self.rfile.read(size)
            if not self._host_allowed() or (not worker and self.headers.get("X-Instant-AI") != "1"):
                self._json({"error": "request_rejected"}, HTTPStatus.FORBIDDEN)
                return
            if not worker and not self._require_auth():
                return
            if worker:
                transfer = getattr(self.server, "blogger_transfer", None)
                if not transfer or self.path != path:
                    self._json({"error": "collector_unavailable"}, HTTPStatus.SERVICE_UNAVAILABLE)
                    return
                auth = ManifestAuthentication.from_headers(self.headers)
                transfer.receiver.verifier.verify(body, auth, path=path)
                verified = transfer.receiver.verifier.verify_declared(auth, method="POST", path=path)
                transfer._consume_nonce(verified)
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise TypeError
            service = getattr(self.server, "topic_monitor", TOPICS)
            self._json(service.worker(payload) if worker else service.dispatch(payload))
        except BloggerIngestError:
            self._json({"error": "collector_rejected"}, HTTPStatus.UNAUTHORIZED)
        except (KeyError, TypeError, AttributeError, RecursionError, OverflowError, IndexError, UnicodeError):
            self._json({"error": "请核对题材、账号和请求格式"}, HTTPStatus.BAD_REQUEST)
        except ValueError as exc:
            self._json({"error": str(exc)[:150] if str(exc)[:1] and not str(exc)[0].isascii() else "请检查查询内容与时间范围"}, HTTPStatus.BAD_REQUEST)
        except (sqlite3.Error, OSError, BloggerLibraryUnavailable):
            self._json({"error": "题材资料暂不可用，请稍后重试"}, HTTPStatus.SERVICE_UNAVAILABLE)

    def _handle_robot_gpt_post(self, path: str) -> bool:
        if path not in {"/api/robots/gpt", "/api/robots/gpt/worker"}:
            return False
        worker = path.endswith("/worker")
        self.close_connection = True
        if not self._host_allowed():
            self._json({"error": "request_rejected"}, HTTPStatus.FORBIDDEN)
            return True
        if worker:
            if not robot_gpt.authorized(self.headers.get("Authorization")):
                self._json({"error": "worker_authentication_required"}, HTTPStatus.UNAUTHORIZED)
                return True
        else:
            if self.headers.get("X-Instant-AI") != "1":
                self._json({"error": "request_rejected"}, HTTPStatus.FORBIDDEN)
                return True
            if not self._require_auth():
                return True
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > robot_gpt.MAX_BODY:
                self._json({"error": "request_too_large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return True
            if length <= 0 or self.headers.get_content_type() != "application/json":
                self._json({"error": "需要 JSON 请求正文"}, HTTPStatus.BAD_REQUEST)
                return True
            payload = json.loads(self.rfile.read(length))
            self._json(robot_gpt.dispatch(payload, worker=worker))
        except robot_gpt.IntakeError as error:
            self._json({"error": str(error)}, error.status)
        except (ValueError, RecursionError):
            self._json({"error": "invalid_json"}, HTTPStatus.BAD_REQUEST)
        except sqlite3.OperationalError:
            self._json({"error": "GPT 监测存储暂不可用，可重试同一请求"}, HTTPStatus.SERVICE_UNAVAILABLE,
                       headers={"Retry-After": "5"})
        return True

    def do_POST(self) -> None:
        if self._handle_blogger_transfer():
            return
        path = urlparse(self.path).path
        if path in {"/api/topics", "/api/topics/worker"}:
            self._topic_post(path)
            return
        if self._handle_robot_gpt_post(path):
            return
        if self._handle_oauth_post(path):
            return
        if self._handle_mcp(path):
            return
        if self._handle_blogger_mcp(path):
            return
        if not self._host_allowed() or self.headers.get("X-Instant-AI") != "1":
            self._json({"error": "request_rejected"}, HTTPStatus.FORBIDDEN)
            return
        parsed = urlparse(self.path)
        path = parsed.path
        content_length = int(self.headers.get("Content-Length", "0") or "0")
        max_length = 768 * 1024 if (
            re.fullmatch(r"/api/model-mr/works/\d+/video-text", path)
            or re.fullmatch(r"/api/blogger-library/works/[0-9a-f]{64}/video-text", path)
            or re.fullmatch(r"/api/blogger-library/works/[0-9a-f]{64}/interpretation", path)
        ) else 64 * 1024
        if content_length > max_length:
            self._json({"error": "request_too_large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return
        length = content_length
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._json({"error": "invalid_json"}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/auth/login":
            if not AUTH.required:
                self._json({"ok": True, "required": False})
                return
            if AUTH.setup_required:
                self._json({"error": "auth_setup_required"}, HTTPStatus.SERVICE_UNAVAILABLE)
                return
            client_key = self._client_key()
            if not AUTH.login_allowed(client_key):
                self._json({"error": "too_many_attempts"}, HTTPStatus.TOO_MANY_REQUESTS)
                return
            username = str(payload.get("username") or "")
            password = str(payload.get("password") or "")
            if not AUTH.authenticate(username, password):
                AUTH.record_failed_login(client_key)
                self._json({"error": "invalid_credentials"}, HTTPStatus.UNAUTHORIZED)
                return
            AUTH.clear_failed_logins(client_key)
            token, session = AUTH.create_session(username)
            self._json(
                {"ok": True, "username": session.username, "expires_at": session.expires_at},
                headers={"Set-Cookie": AUTH.session_cookie(token, secure=self._secure_request())},
            )
            return

        if path == "/api/auth/logout":
            self._json(
                {"ok": True},
                headers={"Set-Cookie": AUTH.expired_cookie(secure=self._secure_request())},
            )
            return

        if not self._require_auth():
            return

        if path == "/api/robots/rules":
            try:
                self._json(robot_monitor.save_rules(payload, now=datetime.now(UTC)))
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except sqlite3.OperationalError:
                self._json({"error": "机器人监测尚未就绪，请稍后重试。"}, HTTPStatus.SERVICE_UNAVAILABLE)
            return

        if path == "/api/push/subscribe":
            try:
                self._json(save_web_push_subscription(payload))
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/push/unsubscribe":
            try:
                endpoint = str(payload.get("endpoint") or "")
                self._json({"ok": remove_web_push_subscription(endpoint)})
            except (AttributeError, ValueError) as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/model-mr/chat":
            try:
                messages = payload.get("messages") if isinstance(payload.get("messages"), list) else []
                self._json(MODEL_MR.chat(messages, str(payload.get("model") or "")))
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except ModelMrUnavailable as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_GATEWAY)
            return

        blogger_learned = re.fullmatch(r"/api/blogger-library/creators/([0-9a-f-]{36})/works/([0-9a-f]{64})/learned", path)
        if blogger_learned:
            try:
                if not isinstance(payload, dict) or set(payload) != {"learned", "expected_revision"}:
                    raise ValueError("请提交已学标记和当前版本。")
                result = BLOGGER_LIBRARY.save_learned(
                    *blogger_learned.groups(), payload["learned"], payload["expected_revision"]
                )
                self._json(result) if result is not None else self._not_found()
            except ModelMrLearningConflict as error:
                self._json({"error": str(error)}, HTTPStatus.CONFLICT)
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except BloggerLibraryUnavailable as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_GATEWAY)
            return

        blogger_work_match = re.fullmatch(
            r"/api/blogger-library/works/([0-9a-f]{64})/(title|video-text|keywords|extract-keywords|process|interpretation|transcribe|doubao-transcribe)",
            path,
        )
        if blogger_work_match:
            work_key = blogger_work_match.group(1)
            action = blogger_work_match.group(2)
            try:
                if action == "title":
                    self._json(BLOGGER_LIBRARY.save_title(work_key, str(payload.get("title") or "")))
                elif action == "video-text":
                    self._json(BLOGGER_LIBRARY.save_video_text(work_key, str(payload.get("text") or "")))
                elif action == "keywords":
                    self._json(BLOGGER_LIBRARY.save_keywords(
                        work_key,
                        payload.get("categories"),
                        payload.get("keywords", []),
                        str(payload.get("expected_revision") or ""),
                    ))
                elif action == "extract-keywords":
                    if payload.get("confirm_billing") is not True:
                        raise ValueError("请先确认关键词提炼费用。")
                    self._json(BLOGGER_PROCESSOR.request_keywords(
                        work_key,
                        str(payload.get("expected_revision") or ""),
                    ))
                elif action == "process":
                    if payload.get("confirm_billing") is not True:
                        raise ValueError("请先确认视频原文识别与关键词提炼费用。")
                    self._json(BLOGGER_PROCESSOR.request_pipeline(work_key))
                elif action == "doubao-transcribe":
                    if payload.get("confirm_billing") is not True:
                        raise ValueError("请刷新页面并确认语音识别费用。")
                    self._json(BLOGGER_PROCESSOR.request_transcription(work_key))
                elif action == "interpretation":
                    self._json(BLOGGER_LIBRARY.save_interpretation(
                        work_key,
                        str(payload.get("text") or ""),
                    ))
                else:
                    self._json(
                        BLOGGER_LIBRARY.transcribe(
                            work_key,
                            "doubao" if action == "doubao-transcribe" else "cached",
                        )
                    )
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except BloggerLibraryUnavailable as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_GATEWAY)
            return

        if path in {"/api/blogger-library/processing", "/api/blogger-library/processing/retry"}:
            try:
                if not isinstance(payload, dict) or payload.get("confirm_billing") is not True:
                    raise ValueError("请先确认自动处理费用说明。")
                self._json(
                    BLOGGER_PROCESSOR.retry(int(payload.get("job_id") or 0))
                    if path.endswith("/retry")
                    else BLOGGER_PROCESSOR.set_enabled(payload.get("enabled"), payload.get("creator_id"))
                )
            except (ValueError, TypeError) as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return

        if path in {"/api/model-mr/processing", "/api/model-mr/processing/retry"}:
            try:
                if not isinstance(payload, dict) or payload.get("confirm_billing") is not True:
                    raise ValueError("请先确认自动处理费用说明。")
                self._json(MODEL_MR_PROCESSOR.retry(int(payload.get("job_id") or 0))
                           if path.endswith("/retry") else MODEL_MR_PROCESSOR.set_enabled(payload.get("enabled")))
            except (ValueError, TypeError) as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return

        model_learned_match = re.fullmatch(r"/api/model-mr/works/(\d+)/learned", path)
        if model_learned_match:
            try:
                if not isinstance(payload, dict) or set(payload) != {"learned", "expected_revision"}:
                    raise ValueError("请提交已学标记和当前版本。")
                self._json(MODEL_MR.save_learned(int(model_learned_match.group(1)), payload["learned"], payload["expected_revision"]))
            except ModelMrLearningConflict as error:
                self._json({"error": str(error)}, HTTPStatus.CONFLICT)
            except ModelMrWorkNotFound as error:
                self._json({"error": str(error)}, HTTPStatus.NOT_FOUND)
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except ModelMrUnavailable as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_GATEWAY)
            return

        model_work_match = re.fullmatch(r"/api/model-mr/works/(\d+)/(title|video-text|keywords|extract-keywords|transcribe|doubao-transcribe)", path)
        if model_work_match:
            work_id = int(model_work_match.group(1))
            action = model_work_match.group(2)
            try:
                if action == "title":
                    self._json(MODEL_MR.save_title(work_id, str(payload.get("title") or "")))
                elif action == "video-text":
                    self._json(MODEL_MR.save_video_text(work_id, str(payload.get("text") or "")))
                elif action == "keywords":
                    self._json(MODEL_MR.save_keywords(work_id, payload.get("categories"),
                        payload.get("keywords", []), str(payload.get("expected_revision") or "")))
                elif action == "extract-keywords":
                    if payload.get("confirm_billing") is not True:
                        raise ValueError("请先确认关键词提炼费用。")
                    self._json(MODEL_MR_PROCESSOR.request_keywords(work_id, str(payload.get("expected_revision") or "")))
                else:
                    self._json(MODEL_MR.transcribe(work_id, "doubao" if action == "doubao-transcribe" else "local"))
            except ValueError as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except ModelMrUnavailable as error:
                self._json({"error": str(error)}, HTTPStatus.BAD_GATEWAY)
            return

        if path == "/api/backup":
            target = create_backup(force=True)
            self._json({"ok": True, "path": str(target) if target else None})
            return

        if path == "/api/restore-drill":
            self._json({"ok": True, "result": run_restore_drill()})
            return

        if path == "/api/watch-events/translate":
            if payload.get("visible_only") is not True:
                self._json({"error": "foreground_translation_required"}, HTTPStatus.BAD_REQUEST)
                return
            try:
                result = translate_watch_title(payload.get("kind"), payload.get("key"), payload.get("expected_title"))
                self._json(result)
            except ValueError:
                self._json({"error": "watch_title_changed_or_invalid"}, HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/translate":
            if payload.get("visible_only") is not True:
                self._json({"error": "foreground_translation_required"}, HTTPStatus.BAD_REQUEST)
                return
            raw_ids = payload.get("item_ids", [])
            if not isinstance(raw_ids, list):
                self._json({"error": "item_ids_must_be_a_list"}, HTTPStatus.BAD_REQUEST)
                return
            item_ids: list[int] = []
            for value in raw_ids[:40]:
                try:
                    item_ids.append(int(value))
                except (TypeError, ValueError):
                    continue
            try:
                max_new = int(payload.get("max_new", 12))
            except (TypeError, ValueError):
                max_new = 12
            self._json(translate_items(item_ids[:1], max_new=min(max_new, 1)))
            return

        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["api", "items"] and parts[3] == "reader-translation":
            try:
                item_id = int(parts[2])
            except ValueError:
                self._not_found()
                return
            self._json(translate_reader_item(item_id))
            return

        if len(parts) == 4 and parts[:2] == ["api", "items"] and parts[3] in {"save", "read"}:
            try:
                item_id = int(parts[2])
            except ValueError:
                self._not_found()
                return
            field = "is_saved" if parts[3] == "save" else "is_read"
            ok = set_item_flag(item_id, field, bool(payload.get("value", True)))
            self._json({"ok": ok})
            return

        if len(parts) == 4 and parts[:2] == ["api", "items"] and parts[3] == "analyze":
            try:
                item_id = int(parts[2])
            except ValueError:
                self._not_found()
                return
            result = queue_analysis(item_id)
            self._json(result) if result else self._not_found()
            return

        if len(parts) == 4 and parts[:2] == ["api", "notifications"] and parts[3] == "dismiss":
            try:
                notification_id = int(parts[2])
            except ValueError:
                self._not_found()
                return
            self._json({"ok": dismiss_notification(notification_id)})
            return

        if len(parts) == 4 and parts[:2] == ["api", "sources"] and parts[3] == "toggle":
            try:
                source_id = int(parts[2])
            except ValueError:
                self._not_found()
                return
            ok = toggle_source(source_id, bool(payload.get("enabled", True)))
            self._json({"ok": ok})
            return

        self._not_found()

    def do_PUT(self) -> None:
        if self._handle_blogger_transfer():
            return
        if not self._host_allowed() or self.headers.get("X-Instant-AI") != "1":
            self._json({"error": "request_rejected"}, HTTPStatus.FORBIDDEN)
            return
        if not self._require_auth():
            return
        self._not_found()


def create_server() -> BoundedThreadingHTTPServer:
    ensure_layout()
    create_backup()
    initialize()
    seed_sources()
    run_retention_cleanup()
    reclassify_items()
    backfill_thumbnail_candidates()
    backfill_notifications()
    server = BoundedThreadingHTTPServer((HOST, PORT), InstantAIHandler)
    MODEL_MR_TRANSFER_PROJECTOR.comments_observer = MODEL_MR_MCP_EVENTS.observe_author_replies
    def complete_blogger_transfer(transfer_id: str) -> None:
        MODEL_MR_TRANSFER_PROJECTOR.project(transfer_id)
        BLOGGER_PROCESSOR.enqueue_transfer(transfer_id)

    server.blogger_transfer = BloggerTransferHTTP.from_environment(  # type: ignore[attr-defined]
        on_complete=complete_blogger_transfer,
        on_audio_ready=BLOGGER_PROCESSOR.enqueue_audio,
    )
    if server.blogger_transfer is not None:  # type: ignore[attr-defined]
        print(
            "blogger_artifact_compaction "
            + json.dumps(
                server.blogger_transfer.compaction_report,  # type: ignore[attr-defined]
                ensure_ascii=True,
                sort_keys=True,
                separators=(",", ":"),
            ),
            flush=True,
        )
    return server


def run_server(collect_on_start: bool = True) -> None:
    server = create_server()
    if os.name == "posix":
        MODEL_MR_PROCESSOR.set_arrival_source(MODEL_MR_TRANSFER_PROJECTOR.processing_arrivals_since)
        MODEL_MR_PROCESSOR.set_original_ready_sink(MODEL_MR_MCP_EVENTS.record_original_ready)
        threading.Thread(target=MODEL_MR_PROCESSOR.run, name="model-mr-processing", daemon=True).start()
        threading.Thread(target=MODEL_MR_MCP_EVENTS.run, name="model-mr-mcp-events", daemon=True).start()
        threading.Thread(target=BLOGGER_PROCESSOR.run, name="blogger-processing", daemon=True).start()
        threading.Thread(
            target=MODEL_MR_TRANSFER_PROJECTOR.repair_pending_comment_threads,
            name="model-mr-comment-thread-repair",
            daemon=True,
        ).start()
    threading.Thread(target=_calendar_scheduler_loop, name="instant-ai-future-calendar", daemon=True).start()
    threading.Thread(target=_buyback_scheduler_loop, name="instant-ai-zijin-buybacks", daemon=True).start()
    TOPICS.on_news_ready = robot_monitor.refresh_topic_results
    threading.Thread(target=TOPICS.loop, name="instant-ai-topic-monitor", daemon=True).start()
    threading.Thread(target=robot_monitor.run_monitor, name="instant-ai-robot-monitor", daemon=True).start()
    threading.Thread(target=china_gold.run_monitor, name="instant-ai-china-gold", daemon=True).start()
    threading.Thread(target=_scheduler_loop, name="instant-ai-scheduler", daemon=True).start()
    if collect_on_start:
        threading.Thread(target=_collect_in_background, name="instant-ai-initial-collector", daemon=True).start()
    else:
        threading.Thread(target=refresh_watch_events, name="instant-ai-initial-watch-events", daemon=True).start()
    server.serve_forever(poll_interval=0.5)
