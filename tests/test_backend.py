import importlib.util
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest
import sys
from unittest.mock import AsyncMock, Mock, patch

FILE = Path(__file__).resolve().parents[1] / "backend" / "alexa.py"
sys.path.insert(0, str(FILE.parent))
SPEC = importlib.util.spec_from_file_location("bridge", FILE)
bridge = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bridge)


def device(name="Hall", serial="ABC", online=True):
    return SimpleNamespace(account_name=name, serial_number=serial, online=online,
                           model="Test Echo", device_family="ECHO")


class AlexaBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_password_and_browser_sign_in_stamp_the_saved_session(self):
        sign_in = AsyncMock(return_value={"site": "https://www.amazon.com"})
        api = SimpleNamespace(login=SimpleNamespace(login_mode_interactive=sign_in),
                              _http_wrapper=SimpleNamespace(refresh_data=AsyncMock()))
        with patch.object(bridge, "AmazonEchoApi", return_value=api), patch.object(bridge.time, "time", return_value=200):
            result, saved = await bridge.run(Path("test-only"), {
                "op": "login", "args": ["test", "fake-password", "123456"],
            })
        self.assertEqual(result, {"saved": True})
        self.assertEqual(saved["cookiesRenewedAt"], 200)
        sign_in.assert_awaited_once_with("123456")
        with patch.object(bridge, "browser_login", new=AsyncMock(return_value={})), patch.object(bridge.time, "time", return_value=300):
            _, saved = await bridge.run(Path("test-only"), {"op": "browser-login"})
        self.assertEqual(saved["cookiesRenewedAt"], 300)

    async def test_device_read_returns_online_status(self):
        api = SimpleNamespace(get_devices_data=AsyncMock(return_value={"ABC": device()}))
        self.assertEqual(await bridge.perform(api, {"op": "devices"}), [
            {"id": "ABC", "name": "Hall", "model": "Test Echo", "family": "ECHO", "online": True},
        ])

    async def test_device_details_sync_only_endpoint_data_and_use_its_reachability(self):
        target = device()
        api = SimpleNamespace(get_devices_data=AsyncMock(),
                              _device_handler=SimpleNamespace(devices={"ABC": target}, endpoint_states={},
                                                              update_devices=AsyncMock()),
                              _sensor_handler=Mock())
        api._sensor_handler.update_device_online_statuses.side_effect = lambda devices: setattr(devices["ABC"], "online", False)
        self.assertEqual(await bridge.perform(api, {"op": "device", "args": ["ABC"]}),
                         {"id": "ABC", "name": "Hall", "model": "Test Echo", "family": "ECHO", "online": False})
        api._device_handler.update_devices.assert_awaited_once()
        api._sensor_handler.full_sensor_sync.assert_called_once_with({"ABC": target}, {})
        api.get_devices_data.assert_not_awaited()

    async def test_duplicate_names_are_refused_before_a_write(self):
        api = SimpleNamespace(
            get_devices_data=AsyncMock(return_value={"ABC": device(), "DEF": device(serial="DEF")}),
            set_device_volume=AsyncMock(),
        )
        with self.assertRaisesRegex(bridge.Problem, "several entries"):
            await bridge.perform(api, {"op": "volume", "args": ["Hall", 25]})
        api.set_device_volume.assert_not_awaited()

    async def test_volume_uses_the_selected_device(self):
        target = device()
        api = Mock(spec=bridge.AmazonEchoApi)
        api.get_devices_data.return_value = {"ABC": target}
        await bridge.perform(api, {"op": "volume", "args": ["abc", 25]})
        api.set_device_volume.assert_awaited_once_with(target, 25)

    async def test_guarded_echo_operations_dispatch_the_device_and_named_action(self):
        target = device()
        for op, args, operation, tail in (
            ("dnd", [True], "set_do_not_disturb", [True]),
            ("restart", [], "restart_device", []),
            ("media", ["Play"], "send_media_command", [bridge.AmazonMediaControls.Play]),
            ("speak", ["Test"], "call_alexa_speak", ["Test"]),
            ("announce", ["Test"], "call_alexa_announcement", ["Test"]),
            ("ask", ["Test"], "call_alexa_text_command", ["Test"]),
            ("music-play", ["PROVIDER", "song"], "call_alexa_music", ["song", "PROVIDER"]),
            ("skill-launch", ["skill"], "call_alexa_skill", ["skill"]),
            ("sound-play", ["sound"], "call_alexa_sound", ["sound"]),
            ("comms-calling", ["on"], "set_communication_status", [True]),
            ("comms-dropin", ["home"], "set_dropin_status", [bridge.AmazonDropInStatus.HOME]),
            ("comms-announcements", ["off"], "set_announcement_status", [False]),
        ):
            with self.subTest(op=op):
                call = AsyncMock()
                api = Mock(spec=bridge.AmazonEchoApi)
                api.get_devices_data.return_value = {"ABC": target}
                setattr(api, operation, call)
                await bridge.perform(api, {"op": op, "args": ["Hall", *args]})
                call.assert_awaited_once_with(target, *tail)

    async def test_routine_executes_only_the_selected_routine(self):
        sequence = {"startNode": {"type": "Alexa.System.Wait", "operationPayload": {"waitTimeInSeconds": 5}}}
        morning = {"automationId": "r1", "name": "Morning", "status": "DISABLED", "sequence": sequence, "triggers": []}
        evening = {**morning, "automationId": "r2", "name": "Evening"}
        api = SimpleNamespace(get_devices_data=AsyncMock())
        request = AsyncMock(side_effect=[[morning, evening], None])
        with patch.object(bridge, "SmartHome", return_value=SimpleNamespace(api=api, request=request)):
            await bridge.perform_session(api, None, {"op": "run", "args": ["Morning"]})
        api.get_devices_data.assert_not_awaited()
        run = request.await_args_list[1]
        self.assertEqual(run.args, ("POST", "/api/behaviors/preview"))
        self.assertTrue(run.kwargs["write"])
        self.assertEqual(run.kwargs["body"], {
            "name": "Morning", "status": "ENABLED", "experience": None, "behaviorId": "r1", "triggerJsonList": [],
            "sequenceJson": '{"startNode":{"type":"Alexa.System.Wait","operationPayload":{"waitTimeInSeconds":5}}}',
        })

    async def test_list_reads_and_item_changes_use_the_current_list_and_version(self):
        item = SimpleNamespace(id="item", status="ACTIVE", name="Milk", version=4)
        api = SimpleNamespace(get_devices_data=AsyncMock(return_value={}),
                              _todo_handler=SimpleNamespace(update_lists=AsyncMock()),
                              todo_lists=[SimpleNamespace(name="Shopping", id="list", list_type="SHOP")],
                              get_todo_list_items=AsyncMock(return_value={"item": item}),
                              add_todo_list_item=AsyncMock(), delete_todo_list_item=AsyncMock(), rename_todo_list_item=AsyncMock())
        self.assertEqual((await bridge.perform(api, {"op": "lists"}))[0]["id"], "list")
        self.assertEqual((await bridge.perform(api, {"op": "list-items", "args": ["Shopping"]}))[0]["id"], "item")
        self.assertEqual(api._todo_handler.update_lists.await_count, 2)
        api.get_devices_data.assert_not_awaited()
        await bridge.perform(api, {"op": "list-add", "args": ["Shopping", "Tea"]})
        await bridge.perform(api, {"op": "list-rename", "args": ["Shopping", "Milk", "Cream"]})
        await bridge.perform(api, {"op": "list-remove", "args": ["Shopping", "Milk"]})
        api.add_todo_list_item.assert_awaited_once_with("list", "Tea")
        api.rename_todo_list_item.assert_awaited_once_with("list", "item", "Cream", 4)
        api.delete_todo_list_item.assert_awaited_once_with("list", "item", 4)

    async def test_communication_state_filters_unrelated_device_fields(self):
        target = device()
        target.communication_settings = {"communications": "ON", "dropin": "Home", "unrelated": "discarded"}
        api = SimpleNamespace(get_devices_data=AsyncMock(return_value={"ABC": target}))
        self.assertEqual(await bridge.perform(api, {"op": "comms-state", "args": ["Hall"]}), {
            "communications": "ON", "dropin": "Home", "announcements": None,
        })

    async def test_call_and_drop_in_use_one_source_and_an_exact_destination(self):
        source, target = device(), device(name="Desk", serial="DEF")
        api = SimpleNamespace(get_devices_data=AsyncMock(return_value={"ABC": source, "DEF": target}),
                              call_alexa_text_command=AsyncMock())
        calls = Mock()
        calls.account = AsyncMock(return_value="test-account")
        calls.contacts = AsyncMock(return_value=[{"name": "Test Contact"}])
        calls.contact_name = lambda row: row["name"]
        with patch.object(bridge, "SmartHome"), patch.object(bridge, "Communications", return_value=calls):
            await bridge.perform_session(api, Mock(), {"op": "comms-start", "args": ["Hall", "drop-in", "Desk", ""]})
            api.call_alexa_text_command.assert_awaited_once_with(source, "drop in on Desk")
            api.call_alexa_text_command.reset_mock()
            await bridge.perform_session(api, Mock(), {"op": "comms-start", "args": ["Hall", "call", "Test Contact", ""]})
            api.call_alexa_text_command.assert_awaited_once_with(source, "call Test Contact")

    async def test_check_passes_the_current_item_version(self):
        item = SimpleNamespace(id="I", name="Milk", status="ACTIVE", version=4)
        api = SimpleNamespace(
            get_devices_data=AsyncMock(return_value={}),
            todo_lists=[SimpleNamespace(id="L", name="Shopping")],
            get_todo_list_items=AsyncMock(return_value={"I": item}),
            set_todo_list_item_checked_status=AsyncMock(),
        )
        await bridge.perform(api, {"op": "list-check", "args": ["Shopping", "Milk", "done"]})
        api.set_todo_list_item_checked_status.assert_awaited_once_with("L", "I", True, 4)

    async def test_read_retries_at_the_delay_amazon_requested(self):
        request = SimpleNamespace(url=bridge.URL("https://alexa.amazon.com/api/users/me"), method="GET")
        failed = Mock(status=429, headers={"Retry-After": "7"})
        success = Mock(status=200)
        handler = AsyncMock(side_effect=[failed, success])
        with patch.object(bridge.asyncio, "sleep", new_callable=AsyncMock) as sleep, patch.object(bridge, "emit") as emit:
            self.assertIs(await bridge.check_request(request, handler), success)
        sleep.assert_awaited_once_with(7)
        emit.assert_called_once_with({"retry": {"status": 429, "delayMs": 7000}})

    async def test_failed_mutation_is_not_replayed(self):
        request = SimpleNamespace(url=bridge.URL("https://alexa.amazon.com/nexus/v1/graphql"), method="POST")
        handler = AsyncMock(return_value=Mock(status=503, headers={"Retry-After": "1"}))
        with self.assertRaisesRegex(bridge.Problem, "Check Alexa"):
            await bridge.check_request(request, handler)
        handler.assert_awaited_once()

    async def test_rate_limited_mutation_retries_once(self):
        request = SimpleNamespace(url=bridge.URL("https://alexa.amazon.com/nexus/v1/graphql"), method="POST")
        handler = AsyncMock(return_value=Mock(status=429, headers={"Retry-After": "2"}))
        with patch.object(bridge.asyncio, "sleep", new_callable=AsyncMock) as sleep, patch.object(bridge, "emit") as emit:
            with self.assertRaisesRegex(bridge.Problem, "HTTP 429"):
                await bridge.check_request(request, handler)
        self.assertEqual(handler.await_count, 2)
        sleep.assert_awaited_once_with(2)
        emit.assert_called_once_with({"retry": {"status": 429, "delayMs": 2000}})

    async def test_rate_limit_beyond_the_request_deadline_does_not_retry_early(self):
        request = SimpleNamespace(url=bridge.URL("https://alexa.amazon.com/api/users/me"), method="GET")
        handler = AsyncMock(return_value=Mock(status=429, headers={"Retry-After": "72"}))
        with self.assertRaisesRegex(bridge.Problem, "Wait at least 72 seconds"):
            await bridge.check_request(request, handler)
        handler.assert_awaited_once()

    async def test_unknown_hosts_never_receive_a_request(self):
        request = SimpleNamespace(url=bridge.URL("https://amazon.com.other.example/"))
        handler = AsyncMock()
        with self.assertRaisesRegex(bridge.Problem, "unexpected connection address"):
            await bridge.check_request(request, handler)
        handler.assert_not_awaited()


class RenewalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.saved = {"cookiesRenewedAt": 100, "website_cookies": {"session-token": "old"},
                      "refresh_token": "old-refresh", "account_customer_id": "test-account"}
        self.renewed = {**self.saved, "cookiesRenewedAt": 200, "website_cookies": {"session-token": "new"}}
        self.directory = Path("test-only")
        self.api = SimpleNamespace(_session_state_data=SimpleNamespace(
            login_stored_data=self.saved, domain="com", language="en-US",
            alexa_website_url=bridge.URL("https://alexa.amazon.com"),
        ))
        self.api._http_wrapper = SimpleNamespace(_load_website_cookies=Mock(return_value={}))
        self.operation = AsyncMock(return_value={"checked": True})
        self.renew = AsyncMock(return_value=self.renewed)
        self.save = Mock()
        self.identity = AsyncMock(return_value={"id": "test-account"})
        for name, value in (("session_api", self.session), ("perform_session", self.operation),
                            ("save_renewal", self.save), ("identity", self.identity), ("emit", Mock())):
            self.enterContext(patch.object(bridge, name, value))

    @asynccontextmanager
    async def session(self, _directory, data, **_options):
        self.api._session_state_data.login_stored_data = data
        yield self.api, Mock()

    async def run_operation(self, op="whoami", policy="scheduled"):
        with patch.object(bridge, "renew_session", self.renew), patch.object(bridge.time, "time", return_value=200):
            return await bridge.run_saved(self.directory, {"op": op, "renewal": policy}, self.saved)

    def test_cookie_expiry_controls_renewal_and_legacy_sessions_try_the_saved_cookies(self):
        self.assertFalse(bridge.renewal_due({}, 10_000))
        self.assertTrue(bridge.renewal_due(self.saved, 100 + bridge.COOKIE_RENEWAL_INTERVAL))
        self.assertTrue(bridge.renewal_due({**self.saved, "cookiesExpiresAt": 240}, 200))
        self.assertFalse(bridge.renewal_due({**self.saved, "expires": 1}, 200))

    async def test_renewal_requests_the_regional_cookies_and_checks_identity(self):
        cookies = {".amazon.com": [{"Name": "session-token", "Value": "new"}],
                   ".amazon.co.uk": [{"Name": "session-token", "Value": "wrong-region"}]}
        tokens = {"cookies": cookies, "bearer": {"refresh_token": "new-refresh"}}
        self.api._http_wrapper.refresh_data = AsyncMock(return_value=(True, {"response": {"tokens": tokens}}))
        renewed = await bridge.renew_session(self.directory, self.saved)
        self.api._http_wrapper.refresh_data.assert_awaited_once_with(bridge.REFRESH_AUTH_COOKIES)
        self.identity.assert_awaited_once()
        self.assertEqual(renewed["website_cookies"], {"session-token": "new"})
        self.assertEqual(renewed["store_authentication_cookie"], {"cookie": "new"})
        self.assertEqual(renewed["refresh_token"], "new-refresh")
        self.assertEqual(self.saved["website_cookies"], {"session-token": "old"})

    async def test_renewal_fails_if_the_cookies_belong_to_a_different_account(self):
        cookies = {".amazon.com": [{"Name": "session-token", "Value": "new"}]}
        self.api._http_wrapper.refresh_data = AsyncMock(return_value=(True, {"response": {"tokens": {"cookies": cookies}}}))
        self.identity.return_value = {"id": "another-account"}
        with self.assertRaisesRegex(bridge.Problem, "different account"):
            await bridge.renew_session(self.directory, self.saved)
        self.save.assert_not_called()

    async def test_incomplete_cookies_never_replace_the_saved_session(self):
        with self.assertRaisesRegex(bridge.Problem, "incomplete session"):
            bridge.renewed_credentials(self.saved, {"cookies": {".amazon.com": []}}, "amazon.com", 200)

    async def test_aged_session_is_saved_before_a_command_even_if_the_command_fails(self):
        self.saved["cookiesExpiresAt"] = 210
        self.operation.side_effect = bridge.Problem("command failed")
        with self.assertRaisesRegex(bridge.Problem, "command failed"):
            await self.run_operation()
        self.renew.assert_awaited_once()
        self.save.assert_called_once_with(self.renewed)
        self.operation.assert_awaited_once()

    async def test_failed_save_blocks_the_command(self):
        self.saved["cookiesExpiresAt"] = 210
        self.save.side_effect = bridge.Problem("save failed")
        with self.assertRaisesRegex(bridge.Problem, "save failed"):
            await self.run_operation()
        self.operation.assert_not_awaited()

    async def test_rejected_read_is_replayed_once_with_the_renewed_session(self):
        self.operation.side_effect = [bridge.CannotAuthenticate, {"checked": True}]
        self.assertEqual(await self.run_operation(), ({"checked": True}, None))
        self.assertEqual(self.operation.await_count, 2)
        self.renew.assert_awaited_once()
        self.save.assert_called_once_with(self.renewed)

    async def test_rejected_write_can_retry_once_before_an_accepted_change(self):
        self.operation.side_effect = [bridge.SessionRejected(), {"changed": True}]
        self.assertEqual(await self.run_operation("rename"), ({"changed": True}, None))
        self.renew.assert_awaited_once()
        self.identity.assert_not_awaited()
        self.assertEqual(self.operation.await_count, 2)

    async def test_recovery_does_not_repeat_an_earlier_accepted_write(self):
        traffic = bridge.AUTH_TRAFFIC.set(bridge.AuthTraffic(change_sent=True))
        self.addCleanup(bridge.AUTH_TRAFFIC.reset, traffic)
        self.operation.side_effect = bridge.SessionRejected()
        with self.assertRaisesRegex(bridge.Problem, "accepted an earlier change"):
            await self.run_operation("rename")
        self.renew.assert_awaited_once()
        self.operation.assert_awaited_once()

    async def test_scheduled_failure_leaves_the_saved_session_usable(self):
        self.saved["cookiesExpiresAt"] = 210
        self.renew.side_effect = bridge.CannotConnect
        result, session = await self.run_operation()
        self.assertEqual(result, {"checked": True})
        self.assertEqual(session["authRetryAfter"], 260)
        self.assertEqual(session["website_cookies"], self.saved["website_cookies"])
        self.save.assert_not_called()
        self.operation.assert_awaited_once()

    async def test_read_only_never_renews_even_after_rejection(self):
        del self.saved["cookiesRenewedAt"]
        self.operation.side_effect = bridge.CannotAuthenticate
        with self.assertRaises(bridge.CannotAuthenticate):
            await self.run_operation(policy="off")
        self.renew.assert_not_awaited()
        self.save.assert_not_called()

    async def test_cached_bearer_is_reused_and_an_expired_bearer_rotates_once(self):
        self.saved.update({"access_token": "fake-access", "expires": 500})
        refresh = AsyncMock(return_value=(True, {"access_token": "new-access", "expires_in": 300,
                                               "refresh_token": "new-refresh", "refresh_token_expires_in": 1000}))
        self.api._http_wrapper.refresh_data = refresh
        bridge.cache_access_token(self.api, on_refresh=self.save)
        with patch.object(bridge.time, "time", return_value=200):
            valid, data = await self.api._http_wrapper.refresh_data(bridge.REFRESH_ACCESS_TOKEN)
            self.assertEqual((valid, data["access_token"]), (True, "fake-access"))
            refresh.assert_not_awaited()
            self.saved["expires"] = 210
            calls = [self.api._http_wrapper.refresh_data(bridge.REFRESH_ACCESS_TOKEN) for _ in range(2)]
            results = await bridge.asyncio.gather(*calls)
        self.assertTrue(all(data["access_token"] == "new-access" for valid, data in results if valid))
        refresh.assert_awaited_once_with(bridge.REFRESH_ACCESS_TOKEN)
        self.assertEqual(self.saved["expires"], 500)
        self.assertEqual(self.saved["refreshExpiresAt"], 1200)
        self.assertEqual(self.saved["refresh_token"], "new-refresh")
        self.save.assert_called_once_with(self.saved)

    async def test_read_only_expiry_lets_the_sdk_skip_optional_network_info(self):
        from aioamazondevices.implementation.network import AmazonNetworkHandler, NETWORK_INFO_CAPABILITY

        self.saved.update({"access_token": "fake-expired-access", "expires": 1})
        exchange = AsyncMock()
        self.api._http_wrapper.refresh_data = exchange
        bridge.cache_access_token(self.api, allowed=False)
        handler = AmazonNetworkHandler(self.api._http_wrapper, self.api._session_state_data)
        await handler.update_network_info({"echo": {"capabilities": [NETWORK_INFO_CAPABILITY]}})
        exchange.assert_not_awaited()
        with self.assertRaisesRegex(bridge.SignInRequired, "access token needs renewal"):
            await self.api._http_wrapper.refresh_data(bridge.REFRESH_ACCESS_TOKEN)


class SmartHomeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = object.__new__(bridge.SmartHome)
        self.endpoint_id = "amzn1.alexa.endpoint.example"
        self.mac = "00:11:22:33:44:55"
        self.entity = {"id": "entity-a", "description": "Example Plug, MAC 00-11-22-33-44-55",
                       "displayName": "Old Name", "availability": "AVAILABLE"}
        self.endpoint = {"endpointId": self.endpoint_id,
                         "legacyIdentifiers": {"chrsIdentifier": {"entityId": "entity-a"}},
                         "friendlyNameObject": {"value": {"text": "Old Name"}}}

    async def test_device_control_refusal_reports_amazons_reason(self):
        from aioamazondevices.exceptions import CannotSetFeature
        self.home.api = SimpleNamespace(_http_wrapper=SimpleNamespace(), _feature_handler=SimpleNamespace(
            set_feature=AsyncMock(side_effect=CannotSetFeature(
                "Cannot set power[].turnOn on x: ENDPOINT_UNREACHABLE: AckFailedOnAction"))))
        self.home.csrf_token = AsyncMock(return_value="token")
        self.home.root = bridge.URL("https://alexa.example")
        with self.assertRaisesRegex(bridge.Problem, "ENDPOINT_UNREACHABLE: AckFailedOnAction"):
            await self.home.apply_endpoint_operation("x", {"name": "power"}, {"name": "turnOn"})

    async def test_device_control_hides_a_malformed_amazon_reply(self):
        from aioamazondevices.exceptions import CannotSetFeature
        self.home.api = SimpleNamespace(_http_wrapper=SimpleNamespace(), _feature_handler=SimpleNamespace(
            set_feature=AsyncMock(side_effect=CannotSetFeature("Malformed response received setting x: {}"))))
        self.home.csrf_token = AsyncMock(return_value="token")
        self.home.root = bridge.URL("https://alexa.example")
        with self.assertRaisesRegex(bridge.Problem, r"device control\.$"):
            await self.home.apply_endpoint_operation("x", {"name": "power"}, {"name": "turnOn"})

    async def test_discovery_only_sends_the_guarded_scan_request(self):
        self.home.request = AsyncMock()
        self.assertEqual(await self.home.discover(), {"started": True})
        self.home.request.assert_awaited_once_with("POST", "/api/phoenix/discovery", write=True, response_json=False)

    async def test_remove_targets_a_single_appliance_and_requires_a_readback(self):
        row = {"id": self.endpoint_id, "endpoint": True, "mac": self.mac, "applianceId": "apl", "groups": []}
        self.home.snapshot = AsyncMock(return_value={"devices": [row]})
        self.home.referenced_by_routine = AsyncMock(return_value=False)
        self.home.forget_endpoint = AsyncMock()
        self.home.endpoints = AsyncMock(return_value=[{"endpointId": "other"}])
        self.assertEqual(await self.home.remove_device(self.mac), {"changed": True})
        self.home.forget_endpoint.assert_awaited_once_with(self.endpoint_id)
        self.home.endpoints.assert_awaited_once()

    async def test_remove_virtual_room_linked_to_the_smart_home_device_list(self):
        room = {**self.entity, "description": "[WiZ] Virtual device (Room)", "displayName": "Dining room"}
        self.home.entities = AsyncMock(return_value=[room])
        self.home.endpoints = AsyncMock(side_effect=[[self.endpoint], []])
        self.home.groups = AsyncMock(return_value=[])
        self.home.request = AsyncMock(side_effect=[[], {"data": {"forgetEndpoint": {"endpointId": self.endpoint_id}}}])
        self.assertEqual(await self.home.remove_device(self.endpoint_id), {"changed": True})
        mutation = self.home.request.await_args_list[1]
        self.assertTrue(mutation.kwargs["write"])
        self.assertEqual(mutation.kwargs["body"]["variables"], {"input": {"endpointId": self.endpoint_id}})

    async def test_remove_rejects_an_endpoint_missing_from_the_smart_home_device_list(self):
        self.home.entities = AsyncMock(return_value=[])
        self.home.endpoints = AsyncMock(return_value=[self.endpoint])
        self.home.groups = AsyncMock(return_value=[])
        self.home.request = AsyncMock()
        with self.assertRaisesRegex(bridge.Problem, "removable smart-home device"):
            await self.home.remove_device(self.endpoint_id)
        self.home.request.assert_not_awaited()

    async def test_remove_refuses_ambiguous_devices_and_routine_references(self):
        row = {"id": self.endpoint_id, "endpoint": True, "mac": self.mac, "applianceId": "apl", "groups": []}
        self.home.snapshot = AsyncMock(return_value={"devices": [row, {**row, "id": "other"}]})
        self.home.referenced_by_routine = AsyncMock(return_value=True)
        self.home.forget_endpoint = AsyncMock()
        with self.assertRaisesRegex(bridge.Problem, "Several"):
            await self.home.remove_device(self.mac)
        with self.assertRaisesRegex(bridge.Problem, "routines first"):
            await self.home.remove_device(self.endpoint_id)
        self.home.forget_endpoint.assert_not_awaited()

    async def test_group_lifecycle_uses_the_observed_schema_and_checks_the_inventory(self):
        original = {"id": "group-1", "name": "Test Room", "members": [], "children": []}
        renamed = {**original, "name": "Temporary Room"}
        self.home.groups = AsyncMock(side_effect=[[], [original], [original], [renamed], [renamed], []])
        self.home.referenced_by_routine = AsyncMock(return_value=False)
        self.home.request = AsyncMock(side_effect=[
            {"data": {"createDeviceGroup": {"deviceGroup": {"id": "group-1"}}}},
            {"data": {"updateDeviceGroup": {"deviceGroup": {"id": "group-1"}}}},
            {"data": {"deleteDeviceGroup": {"deviceGroupId": "group-1"}}},
        ])
        for args in [("Test Room", "create"), ("Test Room", "rename", "Temporary Room"), ("group-1", "delete")]:
            self.assertEqual(await self.home.edit_group(*args), {"changed": True})
        bodies = [request.kwargs["body"] for request in self.home.request.await_args_list]
        self.assertEqual([body["variables"]["input"] for body in bodies], [
            {"friendlyName": "Test Room", "memberDeviceIds": []},
            {"deviceGroupId": "group-1", "friendlyName": "Temporary Room"}, {"deviceGroupId": "group-1"},
        ])
        for body, operation in zip(bodies, ("createDeviceGroup", "updateDeviceGroup", "deleteDeviceGroup")):
            self.assertIn(f"{operation}({operation}Input: $input)", body["query"])

    async def test_group_delete_refuses_to_detach_a_child_implicitly(self):
        self.home.groups = AsyncMock(return_value=[
            {"id": "parent", "name": "Parent", "members": [], "children": ["child"]},
            {"id": "child", "name": "Child", "members": [], "children": []},
        ])
        self.home.request = AsyncMock()
        with self.assertRaisesRegex(bridge.Problem, "Detach"):
            await self.home.edit_group("Child", "delete")
        self.home.request.assert_not_awaited()

    async def test_enablement_mutates_one_endpoint_and_confirms_the_returned_state(self):
        self.home.devices = AsyncMock(return_value=[
            {"id": self.endpoint_id, "name": "Desk", "mac": self.mac, "endpoint": True},
        ])
        for enabled, state in [(True, "ENABLED"), (False, "DISABLED_BY_CUSTOMER")]:
            self.home.request = AsyncMock(return_value={"data": {"setEndpointEnablement": {
                "endpoint": {"id": self.endpoint_id, "enablement": state}, "error": None,
            }}})
            self.assertEqual(await self.home.set_enablement(self.mac, enabled), {"changed": True})
            self.assertEqual(self.home.request.await_args.kwargs["body"]["variables"]["input"],
                             {"endpointId": self.endpoint_id, "enablement": state})

    async def test_feature_control_requires_one_advertised_instance_and_operation(self):
        row = {"id": self.endpoint_id, "name": "Desk", "mac": self.mac, "entityId": "entity", "endpoint": True}
        first = {"name": "range", "instance": "one", "operations": [{"name": "setRangeValue"}], "properties": []}
        second = {**first, "instance": "two"}
        self.home.devices = AsyncMock(return_value=[row])
        self.home.endpoint_features = AsyncMock(return_value={self.endpoint_id: [first, second]})
        self.home.apply_endpoint_operation = AsyncMock()
        self.assertEqual((await self.home.feature_list(self.mac))[0]["operations"], ["setRangeValue"])
        with self.assertRaisesRegex(bridge.Problem, "Choose one"):
            await self.home.apply_feature(self.mac, "range", "setRangeValue", "", '{"value":4}')
        with self.assertRaisesRegex(bridge.Problem, "No Alexa entry"):
            await self.home.apply_feature(self.mac, "range", "notOffered", "one", 'null')
        self.home.apply_endpoint_operation.assert_not_awaited()
        await self.home.apply_feature(self.mac, "range", "setRangeValue", "one", '{"value":4}')
        self.home.apply_endpoint_operation.assert_awaited_once_with(self.endpoint_id, first, first["operations"][0], {"value": 4})

    async def test_scene_list_and_activation_ignore_non_scene_endpoints(self):
        self.home.endpoints = AsyncMock(return_value=[
            {**self.endpoint, "displayCategories": {"primary": {"value": "SCENE"}}},
            {"endpointId": "regular-light", "displayCategories": {"primary": {"value": "LIGHT"}}},
        ])
        feature = {"name": "scene", "operations": [{"name": "activate"}]}
        self.home.endpoint_features = AsyncMock(return_value={self.endpoint_id: [feature]})
        self.home.apply_endpoint_operation = AsyncMock()
        self.assertEqual(await self.home.scenes(), [{"id": self.endpoint_id, "name": "Old Name"}])
        await self.home.activate_scene("Old Name")
        self.home.apply_endpoint_operation.assert_awaited_once_with(self.endpoint_id, feature, {"name": "activate"})

    async def test_rename_targets_the_matched_mac_and_verifies_the_returned_name(self):
        self.home.entities = AsyncMock(return_value=[self.entity])
        renamed = {**self.endpoint, "friendlyNameObject": {"value": {"text": "New Name"}}}
        self.home.endpoints = AsyncMock(side_effect=[[self.endpoint], [renamed]])
        self.home.request = AsyncMock(return_value={"data": {"setEndpointFriendlyName": {
            "endpoint": {"id": self.endpoint_id, "friendlyName": "New Name"}}}})
        result = await self.home.rename("00-11-22-33-44-55", "New Name")
        self.assertEqual(result, {"changed": True, "mac": self.mac, "name": "New Name"})
        self.assertEqual(self.home.request.call_args.kwargs["body"]["variables"]["input"],
                         {"endpointId": self.endpoint_id, "friendlyName": "New Name"})
        self.assertIs(self.home.request.call_args.kwargs["write"], True)

    async def test_rename_uses_the_current_name_from_the_endpoint_list(self):
        self.home.entities = AsyncMock(return_value=[self.entity])
        current = {**self.endpoint, "friendlyNameObject": {"value": {"text": "Current Name"}}}
        renamed = {**self.endpoint, "friendlyNameObject": {"value": {"text": "New Name"}}}
        self.home.endpoints = AsyncMock(side_effect=[[current], [renamed]])
        self.home.request = AsyncMock(return_value={"data": {"setEndpointFriendlyName": {
            "endpoint": {"id": self.endpoint_id, "friendlyName": "New Name"}}}})

        result = await self.home.rename("Current Name", "New Name")

        self.assertTrue(result["changed"])
        self.assertEqual(self.home.request.call_args.kwargs["body"]["variables"]["input"]["endpointId"],
                         self.endpoint_id)

    async def test_rename_does_not_write_when_the_name_already_matches(self):
        self.home.entities = AsyncMock(return_value=[self.entity])
        self.home.endpoints = AsyncMock(return_value=[self.endpoint])
        self.home.request = AsyncMock()

        result = await self.home.rename(self.mac, "Old Name")

        self.assertEqual(result, {"changed": False, "name": "Old Name", "mac": self.mac})
        self.home.request.assert_not_awaited()

    async def test_rename_refuses_duplicate_device_names_before_writing(self):
        second = {**self.endpoint, "endpointId": "amzn1.alexa.endpoint.second",
                  "legacyIdentifiers": {"chrsIdentifier": {"entityId": "entity-b"}}}
        self.home.entities = AsyncMock(return_value=[self.entity, {**self.entity, "id": "entity-b"}])
        self.home.endpoints = AsyncMock(return_value=[self.endpoint, second])
        self.home.request = AsyncMock()

        with self.assertRaisesRegex(bridge.Problem, "Several Alexa entries match"):
            await self.home.rename("Old Name", "New Name")
        self.home.request.assert_not_awaited()

    async def test_rename_refuses_a_device_without_an_endpoint_id(self):
        self.home.entities = AsyncMock(return_value=[self.entity])
        self.home.endpoints = AsyncMock(return_value=[])
        self.home.request = AsyncMock()

        with self.assertRaisesRegex(bridge.Problem, "did not provide the ID"):
            await self.home.rename(self.mac, "New Name")
        self.home.request.assert_not_awaited()

    async def test_power_uses_exact_device_and_advertised_operation(self):
        self.home.devices = AsyncMock(return_value=[
            {"id": self.endpoint_id, "name": "Desk", "mac": self.mac, "entityId": "e", "endpoint": True},
        ])
        self.home.endpoint_features = AsyncMock(return_value={
            self.endpoint_id: [{"name": "power", "instance": None, "operations": [{"name": "turnOn"}]}],
        })
        control = AsyncMock()
        self.home.root = bridge.URL("https://alexa.amazon.com")
        self.home.csrf_token = AsyncMock(return_value="example-token")
        self.home.api = SimpleNamespace(_feature_handler=SimpleNamespace(set_feature=control),
                                        _http_wrapper=SimpleNamespace())
        self.assertEqual(await self.home.set_power(self.mac, True), {"changed": True})
        self.home.csrf_token.assert_awaited_once_with(bridge.URL("https://alexa.amazon.com/nexus/v1/graphql"))
        self.assertEqual(self.home.api._http_wrapper._csrf_cookie, "example-token")
        control.assert_awaited_once_with(self.endpoint_id, "power", "turnOn", instance=None)
        with self.assertRaisesRegex(bridge.Problem, "matching power control"):
            await self.home.set_power(self.mac, False)

    async def test_group_add_preserves_other_members_and_verifies_the_result(self):
        self.home.devices = AsyncMock(return_value=[
            {"name": "Desk", "id": self.endpoint_id, "mac": self.mac, "endpoint": True}])
        group = {"id": "g", "name": "Office", "members": ["amzn1.alexa.endpoint.other"]}
        expected = [*group["members"], self.endpoint_id]
        self.home.groups = AsyncMock(side_effect=[[group], [{**group, "members": expected}]])
        self.home.request = AsyncMock(return_value={"data": {"updateDeviceGroup": {"deviceGroup": {"id": "g"}}}})
        self.assertTrue((await self.home.change_group("Office", self.mac, True))["changed"])
        self.assertEqual(self.home.request.call_args.kwargs["body"]["variables"]["memberDeviceIds"], expected)

    async def test_group_removal_leaves_other_members_in_place(self):
        self.home.devices = AsyncMock(return_value=[
            {"name": "Desk", "id": self.endpoint_id, "mac": self.mac, "endpoint": True}])
        group = {"id": "g", "name": "Office", "members": [self.endpoint_id, "other"]}
        self.home.groups = AsyncMock(side_effect=[[group], [{**group, "members": ["other"]}]])
        self.home.request = AsyncMock(return_value={"data": {"updateDeviceGroup": {"deviceGroup": {"id": "g"}}}})
        self.assertTrue((await self.home.change_group("Office", "Desk", False))["changed"])
        self.assertEqual(self.home.request.call_args.kwargs["body"]["variables"]["memberDeviceIds"], ["other"])

    async def test_unavailable_feature_fields_do_not_hide_actual_reachability(self):
        self.home.request = AsyncMock(return_value=[{"data": {"listEndpoints": {"endpoints": [{
            "endpointId": self.endpoint_id, "features": [{"name": "power", "properties": None},
                {"name": "reachability", "properties": [{"reachabilityStatusValue": "UNREACHABLE"}]}],
        }]}}}])
        self.home.entities = AsyncMock(return_value=[self.entity])
        self.home.endpoints = AsyncMock(return_value=[self.endpoint])
        result = await self.home.devices()
        self.assertEqual(result[0]["cloud"], "offline")

    async def test_forget_preserves_a_duplicate_that_a_routine_uses(self):
        active = {"id": "active", "mac": self.mac, "cloud": "online"}
        stale = {"id": self.endpoint_id, "entityId": "entity-a", "mac": self.mac,
                 "endpoint": True, "cloud": "offline", "groups": []}
        self.home.snapshot = AsyncMock(return_value={"devices": [active, stale]})
        self.home.request = AsyncMock(return_value=[{"automationId": "test", "sequence": {"device": "entity-a"}}])
        result = await self.home.forget_stale(self.endpoint_id, self.mac)
        self.assertFalse(result["changed"])
        self.home.request.assert_awaited_once_with("GET", "/api/behaviors/v2/automations")

    async def test_forget_only_changes_the_verified_stale_endpoint(self):
        active = {"id": "active", "mac": self.mac, "cloud": "online"}
        stale = {"id": self.endpoint_id, "entityId": "entity-a", "mac": self.mac,
                 "endpoint": True, "cloud": "offline", "groups": []}
        self.home.snapshot = AsyncMock(return_value={"devices": [active, stale]})
        self.home.request = AsyncMock(side_effect=[[], {"data": {"forgetEndpoint": {"endpointId": self.endpoint_id}}}])
        self.assertEqual(await self.home.forget_stale(self.endpoint_id, self.mac), {"changed": True})
        self.assertEqual(self.home.request.call_args.kwargs["body"]["variables"]["input"], {"endpointId": self.endpoint_id})

    async def test_groups_refuse_a_partial_membership_list(self):
        self.home.request = AsyncMock(return_value={"data": {"listDeviceGroups": {
            "completeResult": True,
            "paginationInfo": {"totalCount": 1},
            "deviceGroups": [{"id": "g", "friendlyName": {"value": {"text": "Office"}},
                              "memberDevices": {"items": [], "paginationInfo": {"totalCount": 1}}}],
        }}})
        with self.assertRaisesRegex(bridge.Problem, "complete Alexa group membership"):
            await self.home.groups()


if __name__ == "__main__":
    unittest.main()
