from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import re
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlparse

from instant_ai import robot_monitor
from instant_ai.auth import OwnerAuth, SESSION_COOKIE_NAME, configure_owner
from instant_ai.blogger_mcp_oauth import (
    MCP_RESOURCE,
    MCP_SCOPE,
    PUBLIC_ORIGIN,
    ROBOT_OAUTH_TARGET,
    AuthorizationRequest,
    BloggerMcpOAuth,
    BloggerOAuthError,
    BloggerOAuthStore,
)
from instant_ai.blogger_mcp_protocol import attach_oauth_challenge, handle_message, tool_definitions
from instant_ai.oauth_diagnostics import (
    clear_oauth_diagnostics_for_tests,
    oauth_diagnostic_snapshot,
    record_oauth_event,
)
from instant_ai.server import InstantAIHandler


CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"
CALLBACK_ID = "https://chatgpt.com/connector/oauth/instant-ai-test-callback"


def pkce(value: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(value.encode("ascii")).digest()).decode("ascii").rstrip("=")


class FakeLibrary:
    def search_for_mcp(self, question: str, limit: int, offset: int = 0):
        items = [
            {
                "record_id": "cloud-video:" + "a" * 64,
                "creator": "李爱琳rene",
                "title": "最新作品",
                "original_status": "official",
            }
        ]
        return {
            "query": question,
            "count": len(items[offset:offset + limit]),
            "total": len(items),
            "offset": offset,
            "has_more": offset + limit < len(items),
            "items": items[offset:offset + limit],
        }

    def get_for_mcp(self, record_id: str):
        return {
            "found": True,
            "record_id": record_id,
            "video_original": {"text": "正式视频原文", "verified": True, "status": "official"},
        }

    def get_comments_for_mcp(
        self, record_id: str, limit: int, offset: int, view: str, query: str
    ):
        return {
            "found": True,
            "record_id": record_id,
            "view": view,
            "query": query,
            "count": 1,
            "total": 1,
            "offset": offset,
            "has_more": False,
            "items": [{"author_role": "creator", "text": "谢谢关注。"}][:limit],
        }

    def get_author_replies_for_mcp(self, record_id: str, limit: int, offset: int):
        return {
            "found": True,
            "record_id": record_id,
            "count": 1,
            "total": 1,
            "offset": offset,
            "has_more": False,
            "items": [{"creator_reply": {"text": "谢谢关注。"}}][:limit],
        }


class FakeModelMrLibrary:
    def search_works_for_mcp(self, question: str, limit: int, offset: int = 0):
        items = [
            {
                "record_id": "model-mr-work:445",
                "title": "模型先生最新作品",
                "original_status": "official",
            }
        ]
        return {
            "query": question,
            "count": len(items[offset:offset + limit]),
            "total": len(items),
            "offset": offset,
            "has_more": offset + limit < len(items),
            "items": items[offset:offset + limit],
        }

    def get_work_for_mcp(self, record_id: str):
        return {
            "found": True,
            "record_id": record_id,
            "video_original": {"text": "模型先生正式原文", "verified": True, "status": "official"},
            "interpretation": {"text": "已有投资解读"},
        }

    def get_author_replies_for_mcp(self, record_id: str, limit: int, offset: int):
        return {
            "found": True,
            "record_id": record_id,
            "count": 1,
            "total": 1,
            "offset": offset,
            "has_more": False,
            "items": [
                {
                    "question": {"text": "怎么看黄金？"},
                    "author_messages": [{"author": "模型先生", "text": "关注实际利率。"}],
                }
            ][:limit],
        }

    def get_comments_for_mcp(
        self,
        record_id: str,
        limit: int,
        offset: int,
        view: str,
        query: str,
    ):
        return {
            "found": True,
            "record_id": record_id,
            "view": view,
            "query": query,
            "count": 1,
            "matched_total": 1,
            "offset": offset,
            "next_offset": None,
            "has_more": False,
            "items": [
                {
                    "comment_number": 1,
                    "thread_id": "thread-1",
                    "display_name": "粉丝甲",
                    "role": "fan",
                    "text": "怎么看黄金？",
                    "model_mr_liked": True,
                }
            ][:limit],
        }

    def list_thoughts_for_mcp(self, query: str, limit: int):
        return {
            "query": query,
            "count": 1,
            "items": [{"id": 1, "name": "周期判断"}][:limit],
        }


class BloggerMcpCloudTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_oauth_diagnostics_for_tests()
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        auth_file = root / "auth.json"
        configure_owner("amu", "correct horse battery staple", auth_file)
        self.auth = OwnerAuth(required=True, path=auth_file)
        self.store = BloggerOAuthStore(root / "blogger_oauth.db")
        self.oauth = BloggerMcpOAuth(self.auth, self.store)

    def tearDown(self) -> None:
        clear_oauth_diagnostics_for_tests()
        self.temporary.cleanup()

    def handler_request(
        self,
        method: str,
        path: str,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        handler = InstantAIHandler.__new__(InstantAIHandler)
        handler.command = method
        handler.path = path
        message = Message()
        message["Host"] = "127.0.0.1"
        for name, value in (headers or {}).items():
            message[name] = value
        if method == "POST" and message.get("Content-Length") is None:
            message["Content-Length"] = str(len(body))
        handler.headers = message
        handler.rfile = io.BytesIO(body)
        handler.wfile = io.BytesIO()
        handler.server = SimpleNamespace(blogger_transfer=None)
        handler.client_address = ("127.0.0.1", 12345)
        handler.close_connection = False
        statuses: list[int] = []
        response_headers: dict[str, str] = {}
        handler.send_response = lambda status, *args, **kwargs: statuses.append(int(status))
        handler.send_header = lambda name, value: response_headers.__setitem__(str(name), str(value))
        handler.end_headers = lambda: None
        with (
            patch("instant_ai.server.AUTH", self.auth),
            patch("instant_ai.server.BLOGGER_MCP_OAUTH", self.oauth),
            patch("instant_ai.server.BLOGGER_LIBRARY", FakeLibrary()),
            patch("instant_ai.server.MODEL_MR_MCP", FakeModelMrLibrary()),
        ):
            getattr(handler, f"do_{method}")()
        return statuses[-1], response_headers, handler.wfile.getvalue()

    def test_robot_mcp_oauth_isolated_from_library_and_web_session(self) -> None:
        target = ROBOT_OAUTH_TARGET
        root = Path(self.temporary.name)
        oauth = BloggerMcpOAuth(self.auth, BloggerOAuthStore(root / "robot-oauth.db"), target=target)
        json_headers = {"Content-Type": "application/json"}
        form_headers = {"Content-Type": "application/x-www-form-urlencoded", "Origin": PUBLIC_ORIGIN}
        day = (datetime.now(robot_monitor.ZONE).date() - timedelta(days=1)).isoformat()
        call = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "claim_robot_report", "arguments": {"day": day}}}).encode()
        with patch("instant_ai.server.ROBOT_MCP_OAUTH", oauth), patch.object(robot_monitor, "ROOT", root):
            status, headers, _ = self.handler_request("POST", target.resource_path, call, json_headers)
            self.assertEqual(status, 401)
            self.assertIn(target.protected_metadata_path, headers["WWW-Authenticate"])
            status, _, body = self.handler_request("GET", target.protected_metadata_path)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["authorization_servers"], [target.issuer])
            status, _, body = self.handler_request("GET", target.authorization_metadata_path)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["scopes_supported"], [target.scope])

            registration = json.dumps({"redirect_uris": [CALLBACK_ID]}).encode()
            status, _, body = self.handler_request("POST", target.endpoint("register"), registration, json_headers)
            self.assertEqual(status, 201)
            client_id = json.loads(body)["client_id"]
            verifier = "r" * 43
            authorize = {
                "response_type": "code", "client_id": client_id, "redirect_uri": CALLBACK_ID,
                "state": "robot-test", "code_challenge": pkce(verifier), "code_challenge_method": "S256",
                "resource": target.resource, "scope": target.scope,
            }
            status, _, body = self.handler_request("GET", target.endpoint("authorize") + "?" + urlencode(authorize))
            self.assertEqual(status, 200)
            self.assertIn("授权即时 AI 机器人日报回传".encode(), body)
            session, _ = self.auth.create_session("amu")
            owner_headers = {**form_headers, "Cookie": f"{SESSION_COOKIE_NAME}={session}"}
            form = urlencode(authorize).encode()
            wrong_origin = {**owner_headers, "Origin": "null", "Sec-Fetch-Site": "cross-site"}
            status, _, _ = self.handler_request("POST", target.endpoint("authorize"), form, wrong_origin)
            self.assertEqual(status, 403)
            same_origin = {**owner_headers, "Origin": "null", "Sec-Fetch-Site": "same-origin"}
            status, _, body = self.handler_request("POST", target.endpoint("authorize"), form, same_origin)
            self.assertEqual(status, 200)
            callback = re.search(rb'id="oauth-callback"[^>]+href="([^"]+)"', body)
            code = parse_qs(urlparse(html.unescape(callback[1].decode())).query)["code"][0]
            token_form = {"grant_type": "authorization_code", "client_id": client_id,
                          "redirect_uri": CALLBACK_ID, "code_verifier": verifier,
                          "resource": target.resource, "code": code}
            status, _, body = self.handler_request(
                "POST", target.endpoint("token"), urlencode(token_form).encode(), form_headers
            )
            self.assertEqual(status, 200)
            token = json.loads(body)["access_token"]

            library_token, _ = self.auth.create_oauth_token("amu", audience=MCP_RESOURCE, scopes=(MCP_SCOPE,))
            for rejected in (library_token, session):
                status, _, _ = self.handler_request("POST", target.resource_path, call,
                                                     {**json_headers, "Authorization": f"Bearer {rejected}"})
                self.assertEqual(status, 401)
            self.assertIsNone(self.oauth.bearer_session(f"Bearer {token}"))
            self.assertFalse((root / "gpt-monitor.db").exists())

            status, _, body = self.handler_request("POST", target.resource_path, call,
                                                    {**json_headers, "Authorization": f"Bearer {token}"})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["result"]["structuredContent"]["state"], "claimed")

    def test_dcr_pkce_owner_flow_issues_scoped_non_cookie_token(self) -> None:
        registration = self.oauth.register(
            {"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none"}
        )
        client_id = registration["client_id"]
        verifier = "v" * 43
        params = {
            "response_type": ["code"],
            "client_id": [client_id],
            "redirect_uri": [CALLBACK],
            "state": ["state-123"],
            "code_challenge": [pkce(verifier)],
            "code_challenge_method": ["S256"],
            "resource": [MCP_RESOURCE],
            "scope": [MCP_SCOPE],
        }
        request = self.oauth.parse_authorization_request(params)
        code = self.store.issue_code(request, "amu")
        token_result = self.oauth.exchange(
            {
                "grant_type": ["authorization_code"],
                "code": [code],
                "client_id": [client_id],
                "redirect_uri": [CALLBACK],
                "code_verifier": [verifier],
                "resource": [MCP_RESOURCE],
            }
        )
        token = token_result["access_token"]
        self.assertEqual(token_result["scope"], MCP_SCOPE)
        self.assertEqual(self.oauth.bearer_session(f"Bearer {token}").username, "amu")
        self.assertIsNone(self.auth.oauth_session(token, audience="https://example.com/mcp", required_scope=MCP_SCOPE))
        self.assertIsNone(self.auth.oauth_session(token, audience=MCP_RESOURCE, required_scope="write"))
        self.assertIsNone(self.auth.session(f"{SESSION_COOKIE_NAME}={token}"))
        with self.assertRaises(BloggerOAuthError) as replay:
            self.oauth.exchange(
                {
                    "grant_type": ["authorization_code"],
                    "code": [code],
                    "client_id": [client_id],
                    "redirect_uri": [CALLBACK],
                    "code_verifier": [verifier],
                    "resource": [MCP_RESOURCE],
                }
            )
        self.assertEqual(replay.exception.code, "invalid_grant")

    def test_dcr_rejects_non_chatgpt_callback_and_authorization_mismatch(self) -> None:
        with self.assertRaises(BloggerOAuthError):
            self.oauth.register(
                {"redirect_uris": ["https://attacker.example/callback"], "token_endpoint_auth_method": "none"}
            )
        client_id = self.oauth.register(
            {"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none"}
        )["client_id"]
        request = AuthorizationRequest(
            client_id=client_id,
            redirect_uri=CALLBACK,
            state="state",
            code_challenge=pkce("v" * 43),
            resource=MCP_RESOURCE,
            scope=MCP_SCOPE,
        )
        code = self.store.issue_code(request, "amu")
        with self.assertRaises(BloggerOAuthError) as wrong_verifier:
            self.store.consume_code(
                code,
                client_id=client_id,
                redirect_uri=CALLBACK,
                code_verifier="x" * 43,
                resource=MCP_RESOURCE,
            )
        self.assertEqual(wrong_verifier.exception.code, "invalid_grant")
        row = self.store.consume_code(
            code,
            client_id=client_id,
            redirect_uri=CALLBACK,
            code_verifier="v" * 43,
            resource=MCP_RESOURCE,
        )
        self.assertEqual(row["username"], "amu")

    def test_new_connectors_use_callback_id_mode_and_legacy_stable_clients_keep_issuer(self) -> None:
        metadata = self.oauth.authorization_server_metadata()
        self.assertNotIn("authorization_response_iss_parameter_supported", metadata)

        verifier = "c" * 43
        callback_client = self.oauth.register(
            {"redirect_uris": [CALLBACK_ID], "token_endpoint_auth_method": "none"}
        )["client_id"]
        callback_request = self.oauth.parse_authorization_request(
            {
                "response_type": ["code"],
                "client_id": [callback_client],
                "redirect_uri": [CALLBACK_ID],
                "state": ["callback-id-state"],
                "code_challenge": [pkce(verifier)],
                "code_challenge_method": ["S256"],
                "resource": [MCP_RESOURCE],
                "scope": [MCP_SCOPE],
            }
        )
        callback_location = self.oauth.authorization_redirect(callback_request, "amu")
        callback_values = parse_qs(urlparse(callback_location).query)
        self.assertEqual(callback_values["state"], ["callback-id-state"])
        self.assertNotIn("iss", callback_values)

        stable_client = self.oauth.register(
            {"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none"}
        )["client_id"]
        stable_request = AuthorizationRequest(
            client_id=stable_client,
            redirect_uri=CALLBACK,
            state="stable-state",
            code_challenge=pkce(verifier),
            resource=MCP_RESOURCE,
            scope=MCP_SCOPE,
        )
        stable_location = self.oauth.authorization_redirect(stable_request, "amu")
        stable_values = parse_qs(urlparse(stable_location).query)
        self.assertEqual(stable_values["iss"], ["https://grandpaamu.com"])

    def test_dcr_issues_a_dedicated_client_per_connector_and_migrates_legacy_store(self) -> None:
        legacy_path = Path(self.temporary.name) / "legacy_oauth.db"
        connection = sqlite3.connect(legacy_path)
        try:
            connection.executescript(
                """
                CREATE TABLE oauth_clients (
                    client_id TEXT PRIMARY KEY,
                    redirect_uri TEXT NOT NULL UNIQUE,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE oauth_codes (
                    code_hash TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    redirect_uri TEXT NOT NULL,
                    code_challenge TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    username TEXT NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                """
            )
            connection.execute(
                "INSERT INTO oauth_clients(client_id, redirect_uri, created_at) VALUES (?, ?, ?)",
                ("mcp-client-" + "a" * 32, CALLBACK, 1),
            )
            connection.commit()
        finally:
            connection.close()

        migrated = BloggerMcpOAuth(self.auth, BloggerOAuthStore(legacy_path))
        first = migrated.register(
            {"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none"}
        )["client_id"]
        second = migrated.register(
            {"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none"}
        )["client_id"]
        self.assertNotEqual(first, second)
        self.assertNotEqual(first, "mcp-client-" + "a" * 32)
        self.assertTrue(migrated.store.validate_client(first, CALLBACK))
        self.assertTrue(migrated.store.validate_client(second, CALLBACK))

    def test_pkce_accepts_the_full_rfc_verifier_character_set(self) -> None:
        client_id = self.oauth.register(
            {"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none"}
        )["client_id"]
        verifier = "a" * 40 + ".-_~"
        request = AuthorizationRequest(
            client_id=client_id,
            redirect_uri=CALLBACK,
            state="state",
            code_challenge=pkce(verifier),
            resource=MCP_RESOURCE,
            scope=MCP_SCOPE,
        )
        code = self.store.issue_code(request, "amu")
        row = self.store.consume_code(
            code,
            client_id=client_id,
            redirect_uri=CALLBACK,
            code_verifier=verifier,
            resource=MCP_RESOURCE,
        )
        self.assertEqual(row["username"], "amu")

    def test_mcp_lists_read_only_oauth_tools_and_requires_auth_only_for_calls(self) -> None:
        tools = tool_definitions()
        self.assertEqual(
            {tool["name"] for tool in tools},
            {
                "search_blogger_videos",
                "get_blogger_video_text",
                "get_blogger_comments",
                "get_blogger_author_replies",
                "search_model_mr_works",
                "get_model_mr_work_text",
                "get_model_mr_comments",
                "get_model_mr_author_replies",
                "list_model_mr_investment_thoughts",
            },
        )
        for tool in tools:
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["annotations"]["destructiveHint"])
            self.assertEqual(tool["securitySchemes"], [{"type": "oauth2", "scopes": [MCP_SCOPE]}])

        initialized = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"},
            },
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.18.0",
            authenticated=False,
        )
        self.assertEqual(initialized["result"]["serverInfo"]["title"], "即时 AI 资料智能体（云端）")
        listed = handle_message(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.18.0",
            authenticated=False,
        )
        self.assertEqual(len(listed["result"]["tools"]), 9)

        call = {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "search_blogger_videos", "arguments": {"question": "李爱琳最新视频"}},
        }
        denied = handle_message(
            call,
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.18.0",
            authenticated=False,
        )
        challenge = (
            'Bearer resource_metadata="https://grandpaamu.com/.well-known/oauth-protected-resource", '
            'scope="blogger.read", error="invalid_token", '
            'error_description="Owner authorization required"'
        )
        denied = attach_oauth_challenge(denied, challenge)
        self.assertEqual(denied["error"]["code"], -32001)
        self.assertEqual(denied["error"]["data"]["_meta"]["mcp/www_authenticate"], [challenge])

        allowed = handle_message(
            call,
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.18.0",
            authenticated=True,
        )
        self.assertFalse(allowed["result"]["isError"])
        self.assertEqual(allowed["result"]["structuredContent"]["items"][0]["creator"], "李爱琳rene")
        detail = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "get_blogger_video_text",
                    "arguments": {"record_id": "cloud-video:" + "a" * 64},
                },
            },
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.18.0",
            authenticated=True,
        )
        self.assertEqual(detail["result"]["structuredContent"]["video_original"]["text"], "正式视频原文")

        blogger_comments = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 40,
                "method": "tools/call",
                "params": {
                    "name": "get_blogger_comments",
                    "arguments": {
                        "record_id": "cloud-video:" + "a" * 64,
                        "view": "interactions",
                        "limit": 50,
                        "offset": 0,
                    },
                },
            },
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.24.0",
            authenticated=True,
        )
        self.assertEqual(
            blogger_comments["result"]["structuredContent"]["items"][0]["author_role"],
            "creator",
        )
        blogger_replies = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 41,
                "method": "tools/call",
                "params": {
                    "name": "get_blogger_author_replies",
                    "arguments": {"record_id": "cloud-video:" + "a" * 64},
                },
            },
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.24.0",
            authenticated=True,
        )
        self.assertEqual(
            blogger_replies["result"]["structuredContent"]["items"][0]["creator_reply"]["text"],
            "谢谢关注。",
        )

        model_search = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "search_model_mr_works", "arguments": {"question": "最新作品"}},
            },
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.19.0",
            authenticated=True,
        )
        self.assertEqual(
            model_search["result"]["structuredContent"]["items"][0]["record_id"],
            "model-mr-work:445",
        )

        model_detail = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "get_model_mr_work_text",
                    "arguments": {"record_id": "model-mr-work:445"},
                },
            },
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.19.0",
            authenticated=True,
        )
        self.assertEqual(
            model_detail["result"]["structuredContent"]["video_original"]["text"],
            "模型先生正式原文",
        )

        comments = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {
                    "name": "get_model_mr_comments",
                    "arguments": {
                        "record_id": "model-mr-work:445",
                        "view": "interactions",
                        "query": "黄金",
                        "limit": 50,
                        "offset": 0,
                    },
                },
            },
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.22.1",
            authenticated=True,
        )
        self.assertEqual(
            comments["result"]["structuredContent"]["items"][0]["text"],
            "怎么看黄金？",
        )
        self.assertEqual(comments["result"]["structuredContent"]["view"], "interactions")

        author_replies = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "get_model_mr_author_replies",
                    "arguments": {"record_id": "model-mr-work:445", "limit": 30},
                },
            },
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.21.0",
            authenticated=True,
        )
        self.assertEqual(
            author_replies["result"]["structuredContent"]["items"][0]["author_messages"][0]["text"],
            "关注实际利率。",
        )

        thoughts = handle_message(
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {"name": "list_model_mr_investment_thoughts", "arguments": {}},
            },
            library=FakeLibrary(),
            model_mr_library=FakeModelMrLibrary(),
            version="0.19.0",
            authenticated=True,
        )
        self.assertEqual(thoughts["result"]["structuredContent"]["items"][0]["name"], "周期判断")

    def test_http_surface_exposes_metadata_and_challenges_private_tool_calls(self) -> None:
        status, headers, body = self.handler_request(
            "GET", "/.well-known/oauth-protected-resource"
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["resource"], MCP_RESOURCE)
        self.assertEqual(headers["Cache-Control"], "no-store")

        status, headers, body = self.handler_request("GET", "/mcp")
        self.assertEqual(status, 405)
        self.assertEqual(headers["Allow"], "POST")
        self.assertEqual(json.loads(body)["error"], "mcp_get_stream_not_supported")

        initialize = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"},
            }
        ).encode()
        status, _headers, body = self.handler_request(
            "POST",
            "/mcp",
            initialize,
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["result"]["serverInfo"]["title"], "即时 AI 资料智能体（云端）")

        discover = json.dumps(
            {"jsonrpc": "2.0", "id": 10, "method": "server/discover", "params": {}}
        ).encode()
        status, _headers, body = self.handler_request(
            "POST",
            "/mcp",
            discover,
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        discovery = json.loads(body)["result"]
        self.assertEqual(discovery["supportedVersions"], ["2026-07-28"])
        self.assertIn("events", discovery["capabilities"])

        call = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "search_blogger_videos",
                    "arguments": {"question": "李爱琳rene最新视频"},
                },
            }
        ).encode()
        status, headers, body = self.handler_request(
            "POST",
            "/mcp",
            call,
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 401)
        self.assertIn("oauth-protected-resource", headers["WWW-Authenticate"])
        self.assertEqual(json.loads(body)["error"]["code"], -32001)

    def test_oauth_diagnostics_are_bounded_anonymous_and_loopback_only(self) -> None:
        raw_client_id = "mcp-client-" + "sensitive-client-identifier"
        for index in range(70):
            record_oauth_event(
                "authorize",
                "page_served",
                client_id=f"{raw_client_id}-{index}",
            )
        snapshot = oauth_diagnostic_snapshot()
        self.assertEqual(snapshot["schema"], "instant-ai-oauth-diagnostics/v1")
        self.assertEqual(snapshot["retention"], "memory_only")
        self.assertEqual(len(snapshot["events"]), 64)
        self.assertNotIn(raw_client_id, json.dumps(snapshot))
        self.assertEqual(set(snapshot["events"][0]), {"at", "stage", "outcome", "client_ref"})

        status, _headers, body = self.handler_request(
            "GET", "/api/internal/oauth-diagnostics"
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["events"]), 64)

        status, _headers, body = self.handler_request(
            "GET",
            "/api/internal/oauth-diagnostics",
            headers={"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"},
        )
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["error"], "not_found")

        status, _headers, body = self.handler_request(
            "GET",
            "/api/internal/oauth-diagnostics",
            headers={"X-Forwarded-Proto": "https"},
        )
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["error"], "not_found")

    def test_mcp_event_diagnostics_are_loopback_only_and_credential_free(self) -> None:
        status, _headers, body = self.handler_request(
            "GET", "/api/internal/mcp-event-diagnostics"
        )
        self.assertEqual(status, 200)
        snapshot = json.loads(body)
        self.assertEqual(
            snapshot["schema"], "instant-ai-mcp-event-diagnostics/v1"
        )
        self.assertEqual(snapshot["retention"], "memory_only")
        self.assertEqual(
            set(snapshot["store"]),
            {
                "status",
                "total_subscriptions",
                "active_subscriptions",
                "verified_callbacks",
                "pending_deliveries",
                "total_events",
            },
        )
        self.assertNotIn("secret", body.decode().casefold())
        self.assertNotIn("callback_url", body.decode().casefold())

        status, _headers, body = self.handler_request(
            "GET",
            "/api/internal/mcp-event-diagnostics",
            headers={"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"},
        )
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["error"], "not_found")

    def test_http_oauth_flow_unlocks_cloud_tool_call(self) -> None:
        registration_body = json.dumps(
            {"redirect_uris": [CALLBACK_ID], "token_endpoint_auth_method": "none"}
        ).encode()
        status, _headers, body = self.handler_request(
            "POST",
            "/oauth/register",
            registration_body,
            {"Content-Type": "application/json"},
        )
        self.assertEqual(status, 201)
        client_id = json.loads(body)["client_id"]
        verifier = "p" * 43
        authorization = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": CALLBACK_ID,
            "state": "state-http",
            "code_challenge": pkce(verifier),
            "code_challenge_method": "S256",
            "resource": MCP_RESOURCE,
            "scope": MCP_SCOPE,
        }
        status, _headers, body = self.handler_request(
            "GET", "/oauth/authorize?" + urlencode(authorization)
        )
        self.assertEqual(status, 200)
        self.assertIn("确认授权".encode(), body)
        self.assertIn(b'name="username" value="amu"', body)
        self.assertIn(b'readonly aria-readonly="true"', body)
        self.assertIn("博主与模型先生作品、原文、投资思路".encode(), body)
        self.assertIn("新原文就绪的最小作品索引".encode(), body)
        self.assertIn("不会由 MCP 采集、转写、调用 AI、修改作品、回填报告".encode(), body)

        wrong_form = {**authorization, "username": "amu", "password": "wrong password"}
        status, wrong_headers, body = self.handler_request(
            "POST",
            "/oauth/authorize",
            urlencode(wrong_form).encode(),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 200)
        self.assertNotIn("Location", wrong_headers)
        self.assertIn('role="alert"'.encode(), body)
        self.assertIn("主人账号或密码不正确".encode(), body)

        form = {**authorization, "username": "amu", "password": "correct horse battery staple"}
        status, headers, body = self.handler_request(
            "POST",
            "/oauth/authorize",
            urlencode(form).encode(),
            {
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Forwarded-Proto": "https",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn(f"{SESSION_COOKIE_NAME}=", headers["Set-Cookie"])
        self.assertIn("Max-Age=2592000", headers["Set-Cookie"])
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        self.assertIn("Secure", headers["Set-Cookie"])
        self.assertNotIn("Location", headers)
        self.assertIn("账号验证成功".encode(), body)
        self.assertIn("返回 ChatGPT 完成授权".encode(), body)
        callback_match = re.search(rb'<a id="oauth-callback" class="callback" href="([^"]+)"', body)
        self.assertIsNotNone(callback_match)
        redirect = urlparse(html.unescape(callback_match.group(1).decode("utf-8")))
        values = parse_qs(redirect.query)
        self.assertEqual(values["state"], ["state-http"])
        self.assertNotIn("iss", values)

        token_form = {
            "grant_type": "authorization_code",
            "code": values["code"][0],
            "client_id": client_id,
            "redirect_uri": CALLBACK_ID,
            "code_verifier": verifier,
            "resource": MCP_RESOURCE,
        }
        status, _headers, body = self.handler_request(
            "POST",
            "/oauth/token",
            urlencode(token_form).encode(),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 200)
        access_token = json.loads(body)["access_token"]

        call = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {
                    "name": "search_blogger_videos",
                    "arguments": {"question": "李爱琳rene最新一条视频", "limit": 1},
                },
            }
        ).encode()
        status, _headers, body = self.handler_request(
            "POST",
            "/mcp",
            call,
            {"Content-Type": "application/json", "Authorization": f"Bearer {access_token}"},
        )
        self.assertEqual(status, 200)
        result = json.loads(body)["result"]["structuredContent"]
        self.assertEqual(result["items"][0]["creator"], "李爱琳rene")

        model_call = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {
                    "name": "search_model_mr_works",
                    "arguments": {"question": "模型先生最新一条作品", "limit": 1},
                },
            }
        ).encode()
        status, _headers, body = self.handler_request(
            "POST",
            "/mcp",
            model_call,
            {"Content-Type": "application/json", "Authorization": f"Bearer {access_token}"},
        )
        self.assertEqual(status, 200)
        model_result = json.loads(body)["result"]["structuredContent"]
        self.assertEqual(model_result["items"][0]["record_id"], "model-mr-work:445")

        owner_cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
        authorization["state"] = "state-http-again"
        status, _headers, body = self.handler_request(
            "GET",
            "/oauth/authorize?" + urlencode(authorization),
            headers={"Cookie": owner_cookie},
        )
        self.assertEqual(status, 200)
        self.assertIn("已登录：amu".encode(), body)
        self.assertNotIn('name="password"'.encode(), body)

        status, headers, body = self.handler_request(
            "POST",
            "/oauth/authorize",
            urlencode(authorization).encode(),
            {
                "Content-Type": "application/x-www-form-urlencoded",
                "Cookie": owner_cookie,
            },
        )
        self.assertEqual(status, 200)
        self.assertNotIn("Set-Cookie", headers)
        callback_match = re.search(rb'<a id="oauth-callback" class="callback" href="([^"]+)"', body)
        self.assertIsNotNone(callback_match)
        callback_location = html.unescape(callback_match.group(1).decode("utf-8"))
        self.assertEqual(parse_qs(urlparse(callback_location).query)["state"], ["state-http-again"])

        observed = {
            (event["stage"], event["outcome"])
            for event in oauth_diagnostic_snapshot()["events"]
        }
        self.assertTrue(
            {
                ("register", "client_created_callback_id"),
                ("authorize", "page_served_callback_id"),
                ("authorize", "credentials_rejected"),
                ("authorize", "callback_link_shown_callback_id"),
                ("token", "issued"),
            }.issubset(observed)
        )

    def test_stable_callback_keeps_http_redirect(self) -> None:
        registration = self.oauth.register(
            {"redirect_uris": [CALLBACK], "token_endpoint_auth_method": "none"}
        )
        verifier = "s" * 43
        authorization = {
            "response_type": "code",
            "client_id": registration["client_id"],
            "redirect_uri": CALLBACK,
            "state": "stable-state",
            "code_challenge": pkce(verifier),
            "code_challenge_method": "S256",
            "resource": MCP_RESOURCE,
            "scope": MCP_SCOPE,
            "username": "amu",
            "password": "correct horse battery staple",
        }
        status, headers, body = self.handler_request(
            "POST",
            "/oauth/authorize",
            urlencode(authorization).encode(),
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 302)
        self.assertEqual(body, b"")
        values = parse_qs(urlparse(headers["Location"]).query)
        self.assertEqual(values["state"], ["stable-state"])
        self.assertEqual(values["iss"], ["https://grandpaamu.com"])


if __name__ == "__main__":
    unittest.main()
