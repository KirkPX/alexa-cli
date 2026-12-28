"""Run the built CLI and real bridge against a loopback-only Amazon fake."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "dist/index.js"
TRACE_WITHOUT_AUTH = "0 sign-in, 0 token exchange, 0 capability registration"


class AmazonFake(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def handle_request(self):
        path = urlsplit(self.path).path
        data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.calls[path] += 1
        status, value = self.route(path, data)
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream" if path == "/api/behaviors/v2/automations"
                         else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = handle_request
    do_POST = handle_request
    do_PUT = handle_request

    def route(self, path, body):
        server = self.server
        if path == "/auth/register":
            time.sleep(0.2)
            server.cookie = "fake-cookie-" + str(server.calls[path])
            return 200, {"site": "https://www.amazon.com", "account_customer_id": "fake-account",
                         "device_info": {"device_serial_number": "fake-device"},
                         "device_private_key": "fake-key", "adp_token": "fake-adp", "access_token": "fake-access",
                         "refresh_token": "fake-refresh", "expires": time.time() + 3600,
                         "website_cookies": {"session-id": "fake-id", "session-token": server.cookie},
                         "store_authentication_cookie": {"cookie": server.cookie}}
        if path == "/auth/token":
            form = parse_qs(body.decode())
            if form.get("source_token") not in (["fake-refresh"], ["fake-rotated-refresh"]):
                return 400, {"error": "invalid_grant"}
            time.sleep(0.2)
            if server.reject_refresh:
                return 400, {"error": "invalid_grant"}
            if form.get("requested_token_type") == ["access_token"]:
                return 200, {"access_token": "fake-renewed-access", "expires_in": 3600,
                             "refresh_token": "fake-rotated-refresh", "refresh_token_expires_in": 7200}
            server.cookie = "fake-renewed-cookie"
            return 200, {"response": {"tokens": {"cookies": {".amazon.com": [
                {"Name": "session-id", "Value": "fake-renewed-id"},
                {"Name": "session-token", "Value": server.cookie}]}}}}
        cookies = SimpleCookie(self.headers.get("Cookie", ""))
        if "session-token" not in cookies or cookies["session-token"].value != server.cookie:
            return 401, {}
        if path == "/api/users/me":
            return 200, {"id": "fake-account", "countryOfResidence": "US"}
        if path in {"/api/behaviors/v2/automations", "/api/behaviors/entities"}:
            return 200, []
        if path == "/nexus/v1/graphql":
            query = json.loads(body)["query"]
            if "listDeviceGroups" in query:
                return 200, {"data": {"listDeviceGroups": {"completeResult": True, "deviceGroups": [],
                                                          "paginationInfo": {"totalCount": 0}}}}
            return 200, {"data": {"listEndpoints": {"endpoints": []}}}
        return 404, {}


def fake_bridge(lock_path):
    """Keep the production HTTPS checks, then send the request to the fake server."""
    from aiohttp import ClientSession
    from aioamazondevices.login import AmazonLogin
    from yarl import URL

    sys.path.insert(0, str(ROOT / "backend"))
    import alexa

    fake_origin = URL.build(scheme="http", host="127.0.0.1", port=int(os.environ["ALEXA_TEST_PORT"]))

    async def loopback(request, handler):
        request.url = fake_origin.with_path(request.url.path).with_query(request.url.query)
        return await handler(request)

    def test_session(*args, middlewares=(), **kwargs):
        return ClientSession(*args, middlewares=(*middlewares, loopback), **kwargs)

    async def login(self, _otp):
        async with self._http_wrapper._session.post("https://api.amazon.com/auth/register", json={}) as reply:
            data = await reply.json()
        self._session_state_data.login_stored_data = data
        return data

    alexa.ClientSession = test_session
    AmazonLogin.login_mode_interactive = login
    sys.argv = [str(ROOT / "backend/alexa.py"), lock_path]
    alexa.main()


@unittest.skipUnless(shutil.which("node") and CLI.is_file(), "Build the Alexa CLI first with npm run build")
class SessionReuseTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), AmazonFake))
        self.server.calls = Counter()
        self.server.reject_refresh = False
        self.server.cookie = None
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 3)
        self.addCleanup(self.server.shutdown)
        self.credentials = self.folder / "credentials.json"
        self.preload = self.folder / "fake-bridge.mjs"
        self.preload.write_text('''
import childProcess from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
const start = childProcess.spawn;
childProcess.spawn = (program, args, opts) => {
  if (program !== "uv") throw new Error("Unexpected child process");
  return start(process.env.ALEXA_TEST_PYTHON, [process.env.ALEXA_TEST_RUNNER, "--bridge", args.at(-1)], opts);
};
syncBuiltinESMExports();
''', encoding="utf-8")

    def cli(self, *args, password=False):
        env = {**os.environ, "XDG_CONFIG_HOME": str(self.folder), "APPDATA": str(self.folder),
               "ALEXA_CLI_CONFIG_FILE": str(self.folder / "config.json"), "ALEXA_READ_ONLY": "0",
               "ALEXA_CLI_NO_BROWSER": "1", "ALEXA_ACCOUNT": "default", "ALEXA_API_KEY": "",
               "ALEXA_CLI_CREDENTIAL_STORE": "file", "ALEXA_CLI_CREDENTIALS_FILE": str(self.credentials),
               "ALEXA_TEST_PYTHON": sys.executable, "ALEXA_TEST_RUNNER": str(Path(__file__).resolve()),
               "ALEXA_TEST_PORT": str(self.server.server_port), "ALEXA_EMAIL": "fake@example.invalid" if password else "",
               "ALEXA_PASSWORD": "fake-password" if password else "", "ALEXA_OTP": "123456" if password else ""}
        return subprocess.run(["node", "--import", self.preload.as_uri(), str(CLI), *args, "--json", "--verbose"],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=25, check=False)

    def sign_in(self):
        result = self.cli("login", "--password", password=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)["saved"])
        self.assertEqual(self.server.calls["/auth/register"], 1)

    def saved(self):
        return json.loads(json.loads(self.credentials.read_text())["apiKey:default"])

    def store(self, session):
        self.credentials.write_text(json.dumps({"apiKey:default": json.dumps(session)}), encoding="utf-8")

    def test_one_sign_in_then_three_sequential_and_two_parallel_commands(self):
        self.sign_in()
        original = self.saved()
        self.assertGreater(original["expires"], time.time())
        self.assertGreater(original["cookiesExpiresAt"], time.time())
        self.assertEqual(original["website_cookies"]["session-id"], "fake-id")
        self.assertEqual(original["device_private_key"], "fake-key")
        self.assertEqual(original["refresh_token"], "fake-refresh")
        results = [self.cli(op, password=True) for op in ("whoami", "routines", "doctor")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results.extend(pool.map(lambda op: self.cli(op, password=True), ("whoami", "routines")))
        for result in results:
            self.assertIn(TRACE_WITHOUT_AUTH, result.stderr)
            self.assertNotIn("fake-refresh", result.stderr + result.stdout)
        self.assertEqual(json.loads(results[2].stdout)["cli"], "alexa")
        self.assertTrue(any(check["name"] == "Amazon Alexa" and check["ok"]
                            for check in json.loads(results[2].stdout)["checks"]))
        for result in [*results[:2], *results[3:]]:
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.calls["/auth/register"], 1)
        self.assertEqual(self.server.calls["/auth/token"], 0)
        self.assertEqual(self.server.calls["/v1/devices/@self/capabilities"], 0)

    def test_parallel_commands_share_one_cookie_refresh_on_401(self):
        self.sign_in()
        self.server.cookie = "fake-invalidated-cookie"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.cli("whoami"), range(2)))
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.calls["/auth/token"], 1)
        self.assertEqual(self.server.calls["/auth/register"], 1)
        self.assertEqual(self.saved()["website_cookies"]["session-id"], "fake-renewed-id")
        # One rejected request, one identity check, one retry, one parallel read.
        self.assertEqual(self.server.calls["/api/users/me"], 4)

    def test_parallel_commands_renew_expiring_cookies_before_they_are_rejected(self):
        self.sign_in()
        self.store({**self.saved(), "cookiesExpiresAt": time.time() + 20})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.cli("whoami"), range(2)))
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.calls["/auth/token"], 1)
        self.assertEqual(self.server.calls["/auth/register"], 1)
        self.assertEqual(self.server.calls["/api/users/me"], 3)

    def test_parallel_commands_share_one_replacement_sign_in_after_rejected_refresh(self):
        self.sign_in()
        self.server.cookie = "fake-invalidated-cookie"
        self.server.reject_refresh = True
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.cli("whoami", password=True), range(2)))
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.server.calls["/auth/token"], 1)
        self.assertEqual(self.server.calls["/auth/register"], 2)
        self.assertEqual(self.saved()["account_customer_id"], "fake-account")

    def test_overlapping_explicit_logins_share_the_first_saved_session(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.cli("login", "--password", password=True), range(2)))
        for result in results:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(result.stdout)["saved"])
        self.assertEqual(self.server.calls["/auth/register"], 1)

    def test_rejected_refresh_without_login_credentials_does_not_loop(self):
        self.sign_in()
        self.server.cookie = "fake-invalidated-cookie"
        self.server.reject_refresh = True
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.cli("whoami"), range(2)))
        for result in results:
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("alexa login", result.stderr)
        self.assertEqual(self.server.calls["/auth/token"], 1)
        self.assertEqual(self.server.calls["/auth/register"], 1)


if __name__ == "__main__" and sys.argv[1:2] == ["--bridge"]:
    fake_bridge(sys.argv[2])
