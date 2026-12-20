from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest


class IntegrationTests(unittest.TestCase):
    def test_cli_retries_and_writes_summary_using_local_http_server(self):
        self.run_cli_case(503)

    def test_cli_retries_edge_timeout_then_accepts_already_signed_in(self):
        self.run_cli_case(522)

    def test_cli_reports_exhausted_edge_timeout_in_summary(self):
        self.run_cli_case(522, fail=True)

    def run_cli_case(self, status, *, fail=False):
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_POST(self):
                calls.append(("POST", self.path.split("?")[0]))
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                if fail or len(calls) == 1:
                    self.send_response(status)
                    self.end_headers()
                    self.wfile.write(b"unavailable")
                    return
                self.reply({"code": 10001, "msg": "already signed in"})

            def do_GET(self):
                calls.append(("GET", self.path.split("?")[0]))
                self.reply(
                    {
                        "code": 10000,
                        "msg": "ok",
                        "data": [{"id": 1, "is_get": 1}, {"id": 2, "is_get": -1}],
                    }
                )

            def reply(self, data):
                body = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                summary = Path(directory) / "summary.md"
                env = {
                    **os.environ,
                    "INPUT_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                    "INPUT_COOKIE": "ff14risingstones=integration-secret",
                    "INPUT_USER_AGENT": "integration-agent",
                    "INPUT_RETRY_DELAY": "0",
                    "INPUT_REQUEST_TIMEOUT": "5",
                    "INPUT_REQUEST_ATTEMPTS": "2",
                    "INPUT_CHECK_HOUSE_REMAIN": "false",
                    "INPUT_GET_SIGN_REWARD": "true",
                    "GITHUB_STEP_SUMMARY": str(summary),
                    "NO_PROXY": "127.0.0.1,localhost",
                    "no_proxy": "127.0.0.1,localhost",
                    "PYTHONIOENCODING": "utf-8",
                }
                result = subprocess.run(
                    [sys.executable, "-m", "src"],
                    cwd=Path(__file__).resolve().parents[1],
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=20,
                    check=False,
                )
                if fail:
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertEqual(calls, [("POST", "/api/home/sign/signIn")] * 2)
                    self.assertIn("HTTP 522", result.stderr)
                    self.assertIn("HTTP 522", summary.read_text(encoding="utf-8"))
                    self.assertNotIn("integration-secret", result.stderr)
                    self.assertNotIn("integration-agent", result.stderr)
                    return
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    calls,
                    [
                        ("POST", "/api/home/sign/signIn"),
                        ("POST", "/api/home/sign/signIn"),
                        ("GET", "/api/home/sign/signRewardList"),
                    ],
                )
                self.assertNotIn("integration-secret", result.stderr)
                self.assertNotIn("integration-agent", result.stderr)
                self.assertIn("0/0", summary.read_text(encoding="utf-8"))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
