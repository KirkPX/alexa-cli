import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from aioamazondevices.exceptions import CannotAuthenticate
from events import check_event_host, collect, Problem, SessionRejected


class EventTests(unittest.IsolatedAsyncioTestCase):
    async def test_event_sample_closes_subscription_and_filters_credentials(self):
        async def start(_http, **_options):
            await api.on_media_state_event[0]({"echo": {"state": "PLAYING", "accessToken": "test"}})
            task = asyncio.get_running_loop().create_future()
            task.set_result(None)
            return task

        signals = [f"on_{name}_event" for name in ("sensor", "media_state", "volume_state", "dnd", "notification", "todo", "history")]
        api = SimpleNamespace(start_http2_processing=start, stop_http2_processing=AsyncMock(),
                              _http2_client=SimpleNamespace(_has_connected=True), **{name: [] for name in signals})
        result = await collect(api, "1")
        self.assertEqual(result["events"][0]["data"], {"echo": {"state": "PLAYING"}})
        self.assertEqual(result["events"][0]["type"], "media")
        self.assertEqual(result["dropped"], 0)
        api.stop_http2_processing.assert_awaited_once()
        self.assertTrue(all(not getattr(api, name) for name in signals))

    async def test_event_stream_returns_rate_limit_or_rejected_bearer_without_reconnecting(self):
        signals = [f"on_{name}_event" for name in ("sensor", "media_state", "volume_state", "dnd", "notification", "todo", "history")]
        for status, error in ((429, Problem), (401, SessionRejected)):
            async def start(http, *, on_reauth_required):
                async def exchange():
                    with self.assertRaises(CannotAuthenticate):
                        await http.event_hooks["response"][0](httpx.Response(status, headers={"Retry-After": "27"}))
                    await on_reauth_required()
                return asyncio.create_task(exchange())

            api = SimpleNamespace(start_http2_processing=start, stop_http2_processing=AsyncMock(),
                                  _http2_client=None, **{name: [] for name in signals})
            with self.assertRaises(error) as rejected:
                await collect(api, "1")
            if status == 429:
                self.assertEqual(rejected.exception.status, 429)
                self.assertIn("27 seconds", str(rejected.exception))
            else:
                self.assertTrue(rejected.exception.bearer)

    async def test_event_transport_refuses_to_send_credentials_to_other_hosts(self):
        await check_event_host(httpx.Request("GET", "https://bob-dispatch-prod-na.amazon.com/v1/directives"))
        with self.assertRaisesRegex(Problem, "unexpected event service"):
            await check_event_host(httpx.Request("GET", "https://bob-dispatch-prod-na.amazon.com.example.com/v1/directives"))
