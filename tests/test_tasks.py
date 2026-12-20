import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest
from unittest.mock import Mock, patch

from pydantic import ValidationError

os.environ.setdefault("INPUT_COOKIE", "ff14risingstones=test-session")
os.environ.setdefault("INPUT_USER_AGENT", "test-agent")

from src import client, settings
from src.__main__ import main
from src.models import Settings


def response(payload=None, status=200, headers=None):
    result = Mock(status_code=status, headers=headers or {})
    result.json.return_value = payload if payload is not None else {"code": 10000}
    return result


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.request = self.enterContext(patch("src.client.requests.request"))
        self.sleep = self.enterContext(patch("src.client.time.sleep"))
        self.enterContext(patch("src.client.random.uniform", return_value=0))
        self.enterContext(patch.object(settings, "input_request_attempts", 3))
        self.enterContext(patch.object(settings, "input_retry_delay", 2))
        self.enterContext(
            patch.object(settings, "input_cookie", "ff14risingstones=test-session")
        )
        self.enterContext(patch.object(settings, "input_user_agent", "test-agent"))

    def test_success_uses_existing_headers_and_explicit_timeout(self):
        self.request.return_value = response()
        result = client.sign_in()
        self.assertEqual(result["code"], 10000)
        kwargs = self.request.call_args.kwargs
        self.assertEqual(kwargs["headers"]["User-Agent"], "test-agent")
        self.assertEqual(kwargs["impersonate"], "chrome124")
        self.assertEqual(kwargs["timeout"], (10, 30))
        self.sleep.assert_not_called()

    def test_preserves_original_alternate_sign_in_code(self):
        self.request.return_value = response({"code": 10001})
        self.assertEqual(client.sign_in()["code"], 10001)

    def test_alternate_sign_in_code_keeps_server_message_in_log(self):
        self.request.return_value = response(
            {"code": 10001, "msg": "already signed in"}
        )
        with self.assertLogs(level="INFO") as logs:
            client.sign_in()
        self.assertIn("already signed in", " ".join(logs.output))

    def test_success_message_is_redacted_and_excludes_response_data(self):
        self.request.return_value = response(
            {
                "code": 10001,
                "msg": "already signed in test-session test-agent",
                "data": "private response data",
            }
        )
        with self.assertLogs(level="INFO") as logs:
            client.sign_in()
        message = " ".join(logs.output)
        for private in ("test-session", "test-agent", "private response data"):
            self.assertNotIn(private, message)

    def test_accepts_numeric_string_code(self):
        self.request.return_value = response({"code": "10000"})
        self.assertEqual(client.sign_in()["code"], "10000")

    def test_retries_transient_transport_failures(self):
        self.request.side_effect = [
            client.Timeout("mock timeout"),
            client.ConnectionError("mock reset"),
            response(),
        ]
        client.sign_in()
        self.assertEqual(self.request.call_count, 3)
        self.assertEqual([call.args[0] for call in self.sleep.call_args_list], [2, 4])

    def test_retries_temporary_http_statuses(self):
        for status in client.RETRYABLE_HTTP_CODES:
            with self.subTest(status=status):
                self.request.reset_mock(side_effect=True)
                self.request.side_effect = [response(status=status), response()]
                client.sign_in()
                self.assertEqual(self.request.call_count, 2)

    def test_edge_timeout_retries_are_bounded(self):
        for status in (522, 524):
            with self.subTest(status=status):
                self.request.reset_mock(side_effect=True)
                self.sleep.reset_mock()
                self.request.return_value = response({"code": 10522}, status=status)
                with self.assertRaisesRegex(client.APIError, f"HTTP {status}"):
                    client.sign_in()
                self.assertEqual(self.request.call_count, 3)
                self.assertEqual(self.sleep.call_count, 2)

    def test_non_success_http_is_not_accepted_as_already_signed_in(self):
        self.request.return_value = response({"code": 10001}, status=522)
        with self.assertRaisesRegex(client.APIError, "HTTP 522"):
            client.sign_in()
        self.assertEqual(self.request.call_count, 3)

    def test_edge_timeout_on_other_writes_does_not_retry(self):
        self.request.return_value = response(status=522)
        with self.assertRaisesRegex(client.APIError, "HTTP 522"):
            client.comment()
        self.request.assert_called_once()
        self.sleep.assert_not_called()

    def test_http_error_contains_only_selected_redacted_diagnostics(self):
        self.request.return_value = response(
            {
                "code": 10522,
                "msg": "failure test-session test-agent\nnext line",
                "data": "private response data",
            },
            status=522,
            headers={
                "Server": "TencentEdgeOne",
                "EO-LOG-UUID": "trace-id",
                "Set-Cookie": "private response cookie",
            },
        )
        with self.assertRaises(client.APIError) as caught:
            client.sign_in()
        message = str(caught.exception)
        for expected in ("HTTP 522", "10522", "TencentEdgeOne", "trace-id"):
            self.assertIn(expected, message)
        for private in (
            "test-session",
            "test-agent",
            "private response data",
            "private response cookie",
            "\n",
        ):
            self.assertNotIn(private, message)

    def test_non_json_http_error_does_not_dump_response_body(self):
        error = response(status=522)
        error.json.side_effect = ValueError("sensitive response body")
        self.request.return_value = error
        with self.assertRaises(client.APIError) as caught:
            client.sign_in()
        self.assertIn("HTTP 522", str(caught.exception))
        self.assertNotIn("sensitive response body", str(caught.exception))

    def test_honors_retry_after_seconds(self):
        self.request.side_effect = [
            response(status=429, headers={"Retry-After": "10"}),
            response(),
        ]
        client.sign_in()
        self.sleep.assert_called_once_with(10)

    def test_caps_retry_after(self):
        self.request.side_effect = [
            response(status=429, headers={"Retry-After": "9999"}),
            response(),
        ]
        client.sign_in()
        self.sleep.assert_called_once_with(120)

    def test_non_numeric_retry_after_uses_backoff(self):
        self.request.side_effect = [
            response(status=503, headers={"Retry-After": "later"}),
            response(),
        ]
        client.sign_in()
        self.sleep.assert_called_once_with(2)

    def test_retries_non_json_response(self):
        invalid = response()
        invalid.json.side_effect = ValueError("mock HTML response")
        self.request.side_effect = [invalid, response()]
        client.sign_in()
        self.assertEqual(self.request.call_count, 2)

    def test_exhausted_retries_fail_and_do_not_sleep_again(self):
        self.request.side_effect = client.Timeout("mock timeout")
        with self.assertRaisesRegex(client.APIError, "3"):
            client.sign_in()
        self.assertEqual(self.request.call_count, 3)
        self.assertEqual(self.sleep.call_count, 2)

    def test_permanent_http_error_does_not_retry(self):
        self.request.return_value = response(status=403)
        with self.assertRaisesRegex(client.APIError, "HTTP 403"):
            client.sign_in()
        self.request.assert_called_once()
        self.sleep.assert_not_called()

    def test_authentication_error_does_not_retry(self):
        self.request.return_value = response({"code": 10105, "msg": "请重新登录"})
        with self.assertRaisesRegex(client.APIError, "COOKIE"):
            client.sign_in()
        self.request.assert_called_once()
        self.sleep.assert_not_called()

    def test_unknown_business_codes_are_errors(self):
        for code in (-1, 0, 5000, 10100):
            with self.subTest(code=code):
                self.request.return_value = response({"code": code})
                with self.assertRaises(client.APIError):
                    client.sign_in()

    def test_invalid_business_code_is_a_controlled_error(self):
        for code in (None, True, 1.5, {}, "invalid"):
            with self.subTest(code=code):
                self.request.return_value = response({"code": code})
                with self.assertRaises(client.APIError):
                    client.sign_in()

    def test_non_object_json_is_a_controlled_error(self):
        self.request.return_value = response([])
        with self.assertRaises(client.APIError):
            client.sign_in()

    def test_error_message_redacts_credentials(self):
        self.request.return_value = response(
            {
                "code": 10105,
                "msg": "ff14risingstones=test-session test-session test-agent",
            }
        )
        with self.assertRaises(client.APIError) as caught:
            client.sign_in()
        self.assertNotIn("test-session", str(caught.exception))
        self.assertNotIn("test-agent", str(caught.exception))

    def test_other_transport_errors_are_sanitized_and_do_not_retry(self):
        self.request.side_effect = client.RequestException("test-session test-agent")
        with self.assertRaises(client.APIError) as caught:
            client.sign_in()
        self.assertNotIn("test-session", str(caught.exception))
        self.request.assert_called_once()
        self.sleep.assert_not_called()

    def test_get_requests_retry_without_opt_in(self):
        self.request.side_effect = [
            client.Timeout("mock timeout"),
            response({"code": 10000, "msg": "ok", "data": []}),
        ]
        self.assertEqual(client.get_sign_reward_list("2026-12"), [])
        self.assertEqual(self.request.call_count, 2)

    def test_other_write_requests_do_not_retry(self):
        self.request.side_effect = client.Timeout("mock timeout")
        with self.assertRaises(client.APIError):
            client.comment()
        self.request.assert_called_once()
        self.sleep.assert_not_called()

    def test_reward_list_allows_missing_optional_metadata(self):
        self.request.return_value = response(
            {"code": 10000, "msg": "ok", "data": [{"id": 1, "is_get": 0}]}
        )
        self.assertEqual(client.get_sign_reward_list("2026-12")[0].id, 1)

    def test_reward_list_rejects_invalid_data(self):
        self.request.return_value = response({"code": 10000, "msg": "ok", "data": None})
        with self.assertRaisesRegex(client.APIError, "结构"):
            client.get_sign_reward_list("2026-12")

    def test_reward_business_error_is_checked(self):
        self.request.return_value = response({"code": 10100, "msg": "mock failure"})
        with self.assertRaises(client.APIError):
            client.get_sign_reward(1, "2026-12")


class MainTests(unittest.TestCase):
    def setUp(self):
        self.sign = self.enterContext(patch("src.__main__.sign_in"))
        self.reward_list = self.enterContext(
            patch("src.__main__.get_sign_reward_list", return_value=[])
        )
        self.claim = self.enterContext(patch("src.__main__.get_sign_reward"))
        self.user = self.enterContext(patch("src.__main__.get_user_info"))
        self.enterContext(patch.object(settings, "input_check_house_remain", False))
        self.enterContext(patch.object(settings, "input_get_sign_reward", True))
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.summary = Path(self.temp) / "summary.md"
        self.enterContext(
            patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(self.summary)})
        )

    def test_success_writes_summary(self):
        self.assertEqual(main(), 0)
        self.assertIn("签到 — 完成", self.summary.read_text(encoding="utf-8"))

    def test_sign_in_failure_stops_dependent_tasks(self):
        self.sign.side_effect = client.APIError("mock authentication failure")
        self.assertEqual(main(), 1)
        self.reward_list.assert_not_called()
        self.assertIn(
            "签到 — 失败，mock authentication failure",
            self.summary.read_text(encoding="utf-8"),
        )

    def test_reward_failure_preserves_successful_sign_in(self):
        self.reward_list.side_effect = client.APIError("mock unavailable")
        self.assertEqual(main(), 1)
        summary = self.summary.read_text(encoding="utf-8")
        self.assertIn("签到 — 完成", summary)
        self.assertIn("查询失败，签到已完成，mock unavailable", summary)

    def test_claims_only_available_rewards(self):
        self.reward_list.return_value = [
            SimpleNamespace(id=1, is_get=-1),
            SimpleNamespace(id=2, is_get=0),
            SimpleNamespace(id=3, is_get=1),
        ]
        self.assertEqual(main(), 0)
        self.assertEqual(self.claim.call_count, 1)
        self.assertEqual(self.claim.call_args.args[0], 2)

    def test_failed_claim_does_not_block_other_rewards(self):
        self.reward_list.return_value = [
            SimpleNamespace(id=i, is_get=0) for i in (1, 2)
        ]
        self.claim.side_effect = [client.APIError("mock failure"), {"code": 10000}]
        self.assertEqual(main(), 1)
        self.assertEqual(self.claim.call_count, 2)
        self.assertIn("领取 1/2 项", self.summary.read_text(encoding="utf-8"))
        self.assertIn(
            "奖励 1 失败，mock failure", self.summary.read_text(encoding="utf-8")
        )

    def test_rewards_can_be_disabled(self):
        with patch.object(settings, "input_get_sign_reward", False):
            self.assertEqual(main(), 0)
        self.reward_list.assert_not_called()

    def test_empty_character_list_is_handled(self):
        self.user.return_value = {"data": {"characterDetail": []}}
        with patch.object(settings, "input_check_house_remain", True):
            self.assertEqual(main(), 0)

    def test_house_warning_does_not_block_rewards(self):
        self.user.return_value = {
            "data": {"characterDetail": [{"house_remain_day": 3}]}
        }
        with patch.object(settings, "input_check_house_remain", True):
            self.assertEqual(main(), 1)
        self.reward_list.assert_called_once()

    def test_summary_escapes_server_error_html(self):
        self.sign.side_effect = client.APIError(
            "HTTP 522 <details>server error</details>"
        )
        self.assertEqual(main(), 1)
        summary = self.summary.read_text(encoding="utf-8")
        self.assertIn("HTTP 522", summary)
        self.assertIn("&lt;details&gt;", summary)
        self.assertNotIn("<details>", summary)

    def test_unwritable_summary_does_not_change_task_result(self):
        with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": self.temp}):
            self.assertEqual(main(), 0)


def make_settings(**values: Any) -> Settings:
    options: dict[str, Any] = {"_env_file": None, **values}
    return Settings(**options)


class SettingsTests(unittest.TestCase):
    def test_whitespace_only_credentials_are_rejected(self):
        for field in ("input_cookie", "input_user_agent"):
            values = {
                "input_cookie": "cookie",
                "input_user_agent": "agent",
                field: "  ",
            }
            with self.subTest(field=field), self.assertRaises(ValidationError):
                make_settings(**values)

    def test_invalid_retry_settings_are_rejected(self):
        for values in (
            {"input_request_attempts": 0},
            {"input_request_attempts": 7},
            {"input_request_timeout": 0},
            {"input_retry_delay": -1},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                make_settings(
                    input_cookie="cookie",
                    input_user_agent="agent",
                    **values,
                )

    def test_credentials_are_hidden_from_repr(self):
        settings = make_settings(
            input_cookie="sensitive-cookie",
            input_user_agent="agent",
        )
        self.assertNotIn("sensitive-cookie", repr(settings))
