import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from echo_controls import EchoControls, Problem


class EchoControlsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.device = {"accountName": "Office Echo", "serialNumber": "serial-1", "deviceType": "type-A",
                       "deviceFamily": "ECHO", "softwareVersion": "123", "deviceAccountId": "account-device",
                       "deviceTypeFriendlyName": "Echo Dot", "online": True}

    def client(self, *responses):
        request = AsyncMock(side_effect=[{"devices": [self.device]}, *responses])
        return EchoControls(SimpleNamespace(request=request)), request

    async def test_inventory_returns_public_fields(self):
        echo, request = self.client()
        self.assertEqual(await echo.inventory(), [
            {"name": "Office Echo", "id": "serial-1", "family": "ECHO",
             "type": "type-A", "model": "Echo Dot", "online": True},
        ])
        request.assert_awaited_once_with("GET", "/api/devices-v2/device?cached=false")

    async def test_media_and_audio_routes_identify_the_right_device(self):
        for operation, extra, path in (
            ("media", (), "/api/media/state?deviceSerialNumber=serial-1&deviceType=type-A&screenWidth=1392"),
            ("player", (), "/api/np/player?deviceSerialNumber=serial-1&deviceType=type-A&screenWidth=1392"),
            ("queue", ("20",), "/api/np/queue?deviceSerialNumber=serial-1&deviceType=type-A&size=20"),
            ("equalizer", (), "/api/equalizer/serial-1/type-A"),
            ("equalizer-range", (), "/api/devices/serial-1/type-A/audio/v1/getEQRange"),
            ("equalizer-enabled", (), "/api/equalizer/enabled/serial-1/type-A"),
            ("aux", (), "/api/auxcontroller/type-A/serial-1/state"),
        ):
            with self.subTest(operation=operation):
                echo, request = self.client({"state": "test"})
                self.assertEqual(await echo.get("Office Echo", operation, *extra), {"state": "test"})
                self.assertEqual(request.await_args.args, ("GET", path))

    async def test_get_returns_only_appropriate_echo_details(self):
        row = {"deviceSerialNumber": "serial-1"}
        for operation, response, expected in (
            ("wifi", {"ssid": "Lab", "password": "fake-secret"}, {"ssid": "Lab"}),
            ("dnd", {"doNotDisturbDeviceStatusList": [{**row, "enabled": True}]}, {"enabled": True}),
            ("dnd-schedule", {"enabled": True, "startTime": "22:00", "endTime": "07:00"},
             {"enabled": True, "startTime": "22:00", "endTime": "07:00", "recurringPattern": None}),
            ("volume", {"volumes": [{"dsn": "serial-1", "speakerVolume": 30, "speakerMuted": False}]},
             {"speakerVolume": 30, "speakerMuted": False, "alertVolume": None}),
            ("bluetooth", {"bluetoothStates": [{**row, "pairedDeviceList": [
                {"friendlyName": "Headphones", "connected": True, "key": "nope"},
            ]}]}, [{"friendlyName": "Headphones", "connected": True}]),
        ):
            with self.subTest(operation=operation):
                echo, _ = self.client(response)
                self.assertEqual(await echo.get("Office Echo", operation), expected)
        echo, _ = self.client({"devicePreferences": [{**row, "timeZoneId": "UTC", "deviceAddress": "private"}]})
        preferences = await echo.get("Office Echo", "preferences")
        self.assertEqual(preferences["timeZoneId"], "UTC")
        self.assertNotIn("deviceAddress", preferences)

    async def test_echo_rename_and_removal_use_stable_ids_and_verify(self):
        echo, request = self.client(None, {"devices": [{**self.device, "accountName": "New Echo"}]})
        self.assertEqual(await echo.change("Office Echo", "rename", "New Echo"), {"changed": True})
        self.assertEqual(request.await_args_list[1].kwargs["body"], {
            "accountName": "New Echo", "deviceAccountId": "account-device", "deviceType": "type-A", "serialNumber": "serial-1",
        })
        echo, request = self.client(None, {"devices": []})
        self.assertEqual(await echo.change("serial-1", "remove"), {"changed": True})
        self.assertEqual(request.await_args_list[1].args, ("DELETE", "/api/devices/device/serial-1?deviceType=type-A"))
        self.assertTrue(request.await_args_list[1].kwargs["write"])

    async def test_timezone_update_preserves_other_preferences(self):
        prefs = {"deviceSerialNumber": "serial-1", "timeZoneId": "UTC", "distanceUnits": "MILES"}
        echo, request = self.client({"devicePreferences": [prefs]}, None)
        await echo.change("Office Echo", "time-zone", "America/Chicago")
        self.assertEqual(request.await_args.kwargs["body"], {**prefs, "timeZoneId": "America/Chicago"})

    async def test_wake_word_read_and_change_follow_the_available_words(self):
        wake = {"deviceSerialNumber": "serial-1", "deviceType": "type-A", "wakeWord": "ALEXA"}
        echo, _ = self.client({"wakeWords": [wake]}, {"wakeWords": ["ALEXA", "ECHO"]})
        self.assertEqual(await echo.get("Office Echo", "wake-word"), {"current": "ALEXA", "supported": ["ALEXA", "ECHO"]})
        echo, request = self.client({"devices": [self.device]}, {"wakeWords": [wake]},
                                    {"wakeWords": ["ALEXA", "ECHO"]}, {"wakeWords": [wake]}, None)
        await echo.change("Office Echo", "wake-word", "echo")
        self.assertEqual(request.await_args.args, ("PUT", "/api/wake-word/serial-1"))
        self.assertEqual(request.await_args.kwargs["body"], {**wake, "wakeWord": "ECHO"})

    async def test_bluetooth_actions_are_scoped_to_one_echo(self):
        address = "00:11:22:aa:bb:cc"
        for action in ("pair", "disconnect", "unpair"):
            with self.subTest(action=action):
                echo, request = self.client(None)
                args = () if action == "disconnect" else (address,)
                await echo.change("Office Echo", action, *args)
                self.assertEqual(request.await_args.args, ("POST", f"/api/bluetooth/{action}-sink/type-A/serial-1"))
                self.assertTrue(request.await_args.kwargs["write"])
                if args:
                    self.assertEqual(request.await_args.kwargs["body"]["bluetoothDeviceAddress"], address.upper())

    async def test_equalizer_bounds_and_aux_port_are_checked_before_writing(self):
        echo, request = self.client({"devices": [self.device]}, {"min": -6, "max": 6}, None)
        await echo.change("Office Echo", "equalizer", "1", "-2", "0")
        self.assertEqual(request.await_args.kwargs["body"], {"bass": 1, "mid": -2, "treble": 0})
        echo, request = self.client({"devices": [self.device]}, {"min": -6, "max": 6})
        with self.assertRaisesRegex(Problem, "from -6 to 6"):
            await echo.change("Office Echo", "equalizer", "10", "1", "0")
        self.assertTrue(all(call.args[0] == "GET" for call in request.await_args_list))
        echo, request = self.client({"devices": [self.device]}, {"ports": [{"id": "aux0", "direction": "INPUT"}]}, None)
        await echo.change("Office Echo", "aux", "aux0", "OUTPUT")
        self.assertEqual(request.await_args.args, ("POST", "/api/auxcontroller/type-A/serial-1/ports/aux0/setDirection"))

    async def test_echo_settings_use_the_named_json_value(self):
        echo, request = self.client({"value": "true"})
        self.assertEqual(await echo.get("Office Echo", "setting", "alexaGestures"), {"setting": "alexaGestures", "value": True})
        self.assertEqual(request.await_args.args, ("GET", "/api/v1/devices/account-device/settings/alexaGestures"))
        for key, value in [("connectedSpeakerOption", '"BUILT_IN"'), ("attentionSpan", "false"), ("displayPower", '"OFF"'),
                           ("alexaGestures", "true"), ("adaptiveBrightness", '"ON"'), ("timeFormat", '"12H"'), ("brightness", "50")]:
            with self.subTest(key=key):
                echo, request = self.client({"value": value})
                self.assertEqual((await echo.get("Office Echo", "setting", key))["setting"], key)
                self.assertEqual(request.await_args.args, ("GET", f"/api/v1/devices/account-device/settings/{key}"))
                echo, request = self.client(None)
                await echo.change("Office Echo", "setting", key, value)
                self.assertEqual(request.await_args.args, ("PUT", f"/api/v1/devices/account-device/settings/{key}"))
                self.assertEqual(request.await_args.kwargs["body"], {"value": value})

    async def test_dnd_schedule_uses_the_app_time_format_and_daily_default(self):
        echo, request = self.client({"devices": [self.device]}, {"enabled": False}, None)
        await echo.change("Office Echo", "dnd-schedule", "on", "23:00", "07:30")
        self.assertEqual(request.await_args.args, ("PUT", "/api/dnd/schedule"))
        self.assertEqual(request.await_args.kwargs["body"], {
            "enabled": True, "deviceSerialNumber": "serial-1", "deviceType": "type-A",
            "startTime": "23:00:00", "endTime": "07:30:00", "recurringPattern": "P1D",
        })
