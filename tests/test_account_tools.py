import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from yarl import URL

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from account_tools import Calendars, Lists, Problem


class AccountToolsTests(unittest.IsolatedAsyncioTestCase):
    async def test_calendar_read_uses_pagination_and_only_increasing_ranges(self):
        home = SimpleNamespace(request=AsyncMock(side_effect=[
            {"id": "customer"},
            {"events": [{"id": "one"}], "paginationToken": "next"},
            {"events": [{"id": "two", "accessToken": "secret"}]},
            {"scheduleItemList": [{"id": "schedule-item"}]},
            {"id": "customer"}, {"accountList": [{"provider": "Example", "accessToken": "secret"}]},
        ]))
        service = Calendars(home)
        times = ("2026-12-12T00:00:00+00:00", "2026-12-13T00:00:00+00:00")
        self.assertEqual(await service.read("events", *times), [{"id": "one"}, {"id": "two"}])
        self.assertIn("paginationToken=next", home.request.await_args.args[1])
        self.assertEqual(await service.read("schedule", *times), [{"id": "schedule-item"}])
        self.assertEqual(await service.read("accounts"), [{"provider": "Example"}])
        with self.assertRaisesRegex(Problem, "after"):
            await service.read("events", *times[::-1])

    async def test_list_lifecycle_preserves_version_and_protects_built_in_lists(self):
        send = AsyncMock()
        wrapper = SimpleNamespace(refresh_data=AsyncMock(return_value=(True, {"access_token": "test"})))
        state = SimpleNamespace(domain="com", language="en-US", retail_site_url=URL("https://www.amazon.com"))
        api = SimpleNamespace(_http_wrapper=wrapper, _session_state_data=state)
        service = Lists(SimpleNamespace(api=api, _send=send))
        send.return_value = {"listInfo": {"listId": "custom"}}
        self.assertEqual(await service.change("List", "create"), {"changed": True, "id": "custom"})
        self.assertEqual(send.await_args.args[1].path, "/alexashoppinglists/api/v2/lists")
        self.assertEqual(send.await_args.args[3]["x-amz-access-token"], "test")
        self.assertNotIn("Authorization", send.await_args.args[3])
        record = {"listId": "list", "listType": "CUSTOM", "listName": "List"}
        for action, expected in (("rename", "listName"), ("archive", "listStatus"), ("restore", "listStatus"), ("delete", None)):
            send.side_effect = [{"listInfoList": [record]}, {"listInfo": {**record, "version": 42}}, None]
            await service.change("List", action, "New")
            self.assertEqual(send.await_args.args[1].query["version"], "42")
            if expected:
                self.assertEqual(send.await_args.args[2]["listAttributesToUpdate"][0]["type"], expected)
            else:
                self.assertEqual(send.await_args.args[0], "DELETE")
        send.side_effect = [{"listInfoList": [{**record, "listType": "SHOP"}]}]
        with self.assertRaisesRegex(Problem, "built-in"):
            await service.change("List", "delete")
