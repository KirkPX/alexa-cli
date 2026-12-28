import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from alerts import Alerts, Problem
from amazon_api import AmazonGateway, REFRESH_ACCESS_TOKEN


class AlertTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.target = {"serialNumber": "test-echo", "deviceType": "echo-type", "softwareVersion": "123",
                       "accountName": "Test Echo", "deviceFamily": "ECHO"}
        self.request = AsyncMock()
        self.send = AsyncMock()
        self.refresh = AsyncMock(return_value=(True, {"access_token": "synthetic-token"}))
        wrapper = SimpleNamespace(refresh_data=self.refresh)
        home = SimpleNamespace(request=self.request, _send=self.send, api=SimpleNamespace(_http_wrapper=wrapper))
        self.alerts = Alerts(home)

    async def test_list_selects_the_requested_kind_and_omits_unknown_fields(self):
        self.request.return_value = {"notifications": [{"id": "a", "type": "Alarm", "password": "discard"},
                                                        {"id": "r", "type": "Reminder"}, {"id": "t", "type": "Timer"}]}
        for kind, expected in (("alarm", "a"), ("reminder", "r"), ("timer", "t")):
            with self.subTest(kind=kind):
                rows = await self.alerts.list(kind)
                self.assertEqual([row["id"] for row in rows], [expected])
                self.assertNotIn("password", rows[0])

    async def test_create_reminder_uses_the_device_time_zone(self):
        self.request.side_effect = [{"devices": [self.target]}, {"devicePreferences": [
            {"deviceSerialNumber": "test-echo", "timeZoneId": "UTC"},
        ]}, None]
        await self.alerts.change("Test Echo", "create", "reminder", "2027-01-01T09:00:00", "Test reminder")
        self.assertEqual(self.request.await_args.args, ("PUT", "/api/notifications/null"))
        self.assertEqual(self.request.await_args.kwargs["body"]["timeZoneId"], "UTC")
        self.assertTrue(self.request.await_args.kwargs["write"])

    async def test_edit_cancel_and_delete_are_bound_to_notification_kind_and_id(self):
        self.request.side_effect = [{"notifications": [{"id": "reminder/1", "type": "Reminder"}]}, None]
        await self.alerts.change("reminder/1", "edit", "reminder", "New label")
        self.assertEqual(self.request.await_args.args, ("PUT", "/api/notifications/reminder%2F1"))
        self.assertEqual(self.request.await_args.kwargs["body"]["reminderLabel"], "New label")
        self.request.side_effect = [{"notifications": [{"id": "reminder/1", "type": "Reminder"}]}, None]
        await self.alerts.change("reminder/1", "cancel", "reminder")
        self.assertEqual(self.request.await_args.kwargs["body"]["status"], "INSTANCE_CANCELED")
        for kind, name in (("alarm", "Alarm"), ("reminder", "Reminder"), ("timer", "Timer")):
            self.request.side_effect = [{"notifications": [{"id": "item/1", "type": name}]}, None]
            await self.alerts.change("item/1", "delete", kind)
            self.assertEqual(self.request.await_args.args, ("DELETE", "/api/notifications/item%2F1"))
        self.request.side_effect = [{"notifications": [{"id": "r", "type": "Reminder"}]}]
        with self.assertRaisesRegex(Problem, "No Alexa entry matches"):
            await self.alerts.change("r", "delete", "alarm")

    async def test_alarm_uses_discovered_regional_host_and_only_known_request_fields(self):
        self.request.side_effect = [{"devices": [self.target]}, {"alexaApiUrl": "https://api.eu.amazonalexa.com"}]
        await self.alerts.change("Test Echo", "create", "alarm", "2027-01-01T09:00:00", "tone", '{"freq":"DAILY"}')
        self.refresh.assert_awaited_once_with(REFRESH_ACCESS_TOKEN)
        method, url, payload, headers, _ = self.send.await_args.args
        self.assertEqual((method, url.host, url.path), ("POST", "api.eu.amazonalexa.com", "/v1/alerts/alarms"))
        self.assertEqual(payload, {"trigger": {"scheduledTime": "2027-01-01T09:00:00", "recurrence": {"freq": "DAILY"}},
                                   "extensions": [], "endpointId": "test-echo@echo-type",
                                   "assets": [{"type": "TONE", "assetId": "tone"}]})
        self.assertEqual(headers["Authorization"], "Bearer synthetic-token")

    async def test_alarm_actions_use_the_notification_index_and_refuse_other_origins(self):
        for verb, suffix, args in (("edit", "", ("2027-01-01T09:00:00", "", "")),
                                  ("enable", "/activate", ("2027-01-01T09:00:00", "", "")),
                                  ("disable", "/cancel", ()), ("skip", "/nextOccurrence/cancel", ())):
            self.request.side_effect = [{"notifications": [{"id": "alarm-1", "type": "Alarm", "notificationIndex": "a-index"}]},
                                        {"alexaApiUrl": "https://api.amazonalexa.com"}]
            await self.alerts.change("alarm-1", verb, "alarm", *args)
            self.assertEqual(self.send.await_args.args[1].path, "/v1/alerts/alarms/a-index" + suffix)
        self.request.side_effect = None
        self.request.return_value = {"alexaApiUrl": "https://wrong.example.com"}
        self.alerts.gateway = AmazonGateway(self.alerts.home)
        self.send.reset_mock()
        self.refresh.reset_mock()
        with self.assertRaisesRegex(Problem, "unexpected alarms service"):
            await self.alerts.bearer("POST", "alarms")
        self.refresh.assert_not_awaited()
        self.send.assert_not_awaited()

    async def test_timer_lifecycle_uses_household_timer_ids(self):
        self.request.return_value = {"alexaApiUrl": "https://api.amazonalexa.com"}
        await self.alerts.timer("Test Timer", "create", '{"duration":"PT60S"}')
        self.assertEqual(self.send.await_args.args[1].path, "/v1/alerts/timers")
        self.assertEqual(self.send.await_args.args[2]["timerLabel"], "Test Timer")
        for action, method, suffix in (("pause", "POST", "/pause"), ("resume", "POST", "/resume"), ("cancel", "DELETE", "")):
            self.send.side_effect = [{"timers": [{"timerId": "one"}, {"timerId": "two"}]}, None]
            await self.alerts.timer("two", action)
            self.assertEqual(self.send.await_args.args[1].path, "/v1/alerts/timers/two" + suffix)
            self.assertEqual(self.send.await_args.args[0], method)

    async def test_alert_sound_controls_set_only_one_device(self):
        for action, suffix, args in (("sounds", "/api/notification/sounds", ("alarm",)),
                                     ("default", "/api/notification/default-sound", ("timer",)),
                                     ("volume", "/api/device-notification-state/echo-type/123/test-echo", ()),
                                     ("ascending", "/api/ascending-alarm", ())):
            self.request.side_effect = [{"devices": [self.target]}, {"ascendingAlarmModelList": [{"deviceSerialNumber": "test-echo"}]}]
            await self.alerts.device("Test Echo", action, *args)
            self.assertEqual(self.request.await_args.args[1].split("?")[0], suffix)
        for action, args, path in (("default", ("alarm", "tone"), "/api/notification/default-sound"),
                                   ("volume", ("30",), "/api/device-notification-state/echo-type/123/test-echo"),
                                   ("ascending", ("on",), "/api/ascending-alarm/test-echo")):
            self.request.side_effect = [{"devices": [self.target]}, None]
            await self.alerts.set_device("Test Echo", action, *args)
            self.assertEqual(self.request.await_args.args, ("PUT", path))
            self.assertTrue(self.request.await_args.kwargs["write"])
