import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from routines import Problem, Routines
from smart_home import GraphQLProblem


def response(items):
    return [{"automationId": item["id"], "name": item["name"], "status": item["enablementStatus"]} for item in items]


class RoutineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.row = {"id": "r1", "type": "ROUTINE", "name": "Kitchen", "enablementStatus": "ENABLED"}
        self.request = AsyncMock()
        self.routines = Routines(SimpleNamespace(request=self.request))

    async def test_lists_account_routines_and_refuses_duplicate_ids(self):
        self.request.return_value = response([self.row, {**self.row, "id": "r2"}])
        self.assertEqual([row["id"] for row in await self.routines.list()], ["r1", "r2"])
        self.assertEqual(self.request.await_args.args[1], "/api/behaviors/v2/automations?limit=2000")
        self.request.return_value = response([self.row, self.row])
        with self.assertRaisesRegex(Problem, "complete"):
            await self.routines.list()

    async def test_show_and_catalog_read_the_correct_objects_without_secrets(self):
        self.request.side_effect = [
            [{"automationId": "r1", "name": "Kitchen", "triggers": [], "owner": "private",
              "sequence": {"startNode": {}, "authorizationToken": "fake-secret"}}],
            [{"id": "sound", "displayName": "Beep", "sessionToken": "fake-secret"}],
        ]
        show = await self.routines.show("Kitchen")
        self.assertEqual(show, {"automationId": "r1", "name": "Kitchen", "triggers": [], "sequence": {"startNode": {}}})
        self.assertEqual(await self.routines.catalog("sounds"), [{"id": "sound", "displayName": "Beep"}])
        self.assertIn("skillId=amzn1.ask.1p.sound", self.request.await_args.args[1])

    async def test_run_fills_device_placeholders_for_routine_selected_by_id(self):
        node = {"operationPayload": {"deviceSerialNumber": "ALEXA_CURRENT_DSN", "deviceType": "ALEXA_CURRENT_DEVICE_TYPE"}}
        record = {"automationId": "r1", "name": "Example", "triggers": [], "sequence": {"startNode": node}}
        device = SimpleNamespace(serial_number="echo-serial", device_type="echo-type")
        self.routines.home.api = SimpleNamespace(get_devices_data=AsyncMock(), get_default_device=AsyncMock(return_value=device))
        self.request.side_effect = [[record], None]
        await self.routines.run("r1")
        self.routines.home.api.get_devices_data.assert_awaited_once()
        sent = json.loads(self.request.await_args.kwargs["body"]["sequenceJson"])
        self.assertEqual(sent["startNode"]["operationPayload"], {"deviceSerialNumber": "echo-serial", "deviceType": "echo-type"})
        self.assertEqual(node["operationPayload"]["deviceSerialNumber"], "ALEXA_CURRENT_DSN")

    async def test_run_refuses_ambiguous_names_and_incomplete_sequences(self):
        record = {"automationId": "r1", "name": "Example", "triggers": []}
        for records, error in (([record, {**record, "automationId": "r2"}], "Several"), ([record], "complete")):
            with self.subTest(error=error):
                self.request.reset_mock()
                self.request.side_effect = [records]
                with self.assertRaisesRegex(Problem, error):
                    await self.routines.run("Example")
                self.request.assert_awaited_once_with("GET", "/api/behaviors/v2/automations?limit=2000")

    async def test_toggle_and_delete_target_one_routine_and_verify_the_change(self):
        for verb, before, after, route in (
            ("enable", {**self.row, "enablementStatus": "DISABLED"}, [self.row], "/api/routines/routine/r1/status?value=ENABLED"),
            ("disable", self.row, [{**self.row, "enablementStatus": "DISABLED"}], "/api/routines/routine/r1/status?value=DISABLED"),
            ("delete", self.row, [], "/api/behaviors/automations/r1"),
        ):
            with self.subTest(verb=verb):
                self.request.reset_mock()
                self.request.side_effect = [response([before]), None, response(after)]
                self.assertEqual(await self.routines.change("Kitchen", verb), {"changed": True})
                mutation = self.request.await_args_list[1]
                self.assertTrue(mutation.kwargs["write"])
                self.assertEqual(mutation.args, ("DELETE" if verb == "delete" else "PUT", route))
                self.assertEqual(mutation.kwargs.get("body"), None if verb == "delete" else {"automationId": "r1"})

    async def test_create_and_edit_use_the_app_json_string_fields(self):
        self.request.side_effect = [[], {"automationId": "new"}, [{"automationId": "new", "name": "New"}]]
        definition = {"triggers": [{"type": "test", "skillId": "example", "payload": {"hours": 3}}, {"type": "backup"}],
                      "sequence": {"startNode": {"type": "Alexa.System.Wait", "operationPayload": {"waitTimeInSeconds": 5}}},
                      "condition": {"type": "example"}, "tags": ["example"]}
        payload = json.dumps(definition)
        self.assertEqual(await self.routines.save("New", "create", payload), {"changed": True, "id": "new"})
        create = self.request.await_args_list[1]
        self.assertEqual(create.args, ("POST", "/api/behaviors/automations"))
        trigger_type = "com.amazon.alexa.behaviors.model.Trigger"
        serialized_triggers = [
            '{"@type":"' + trigger_type + '","type":"test","skillId":"example","payload":"{\\"hours\\":3}"}',
            '{"@type":"' + trigger_type + '","type":"backup"}',
        ]
        expected = {"name": "New", "status": "DISABLED", "experience": None, "triggerJson": serialized_triggers[0],
                    "triggerJsonList": serialized_triggers,
                    "sequenceJson": '{"startNode":{"type":"Alexa.System.Wait","operationPayload":{"waitTimeInSeconds":5}}}',
                    "conditionJson": '{"type":"example"}', "tags": '["example"]'}
        self.assertEqual(create.kwargs["body"], expected)
        self.assertTrue(create.kwargs["write"])
        original = {"automationId": "r1", "name": "Kitchen", "status": "DISABLED", **definition}
        self.request.reset_mock()
        self.request.side_effect = [[original], None, [{**original, "name": "Renamed"}]]
        await self.routines.save("Kitchen", "edit", '{"name":"Renamed"}')
        edit = self.request.await_args_list[1]
        self.assertEqual(edit.args, ("PUT", "/api/behaviors/automations/r1"))
        self.assertEqual(edit.kwargs["body"], {**expected, "behaviorId": "r1", "name": "Renamed"})

    async def test_edit_schedule_verifies_trigger_values_when_alexa_replaces_ids(self):
        trigger = {"id": "saved", "primitiveId": "old", "type": "AbsoluteTimeSchedule",
                   "payload": {"schedule": {"triggerTime": "120000", "timeZoneId": "UTC"}}}
        original = {"automationId": "r1", "name": "Example", "status": "DISABLED", "triggers": [trigger],
                    "sequence": {"startNode": {"type": "Alexa.System.Wait"}}}
        new_trigger = {**trigger, "payload": {"schedule": {"triggerTime": "130000", "timeZoneId": "UTC"}}}
        updated = {**original, "triggers": [{**new_trigger, "id": "assigned", "primitiveId": "new"}]}
        self.request.side_effect = [[original], None, [updated]]
        result = await self.routines.save("Example", "edit", json.dumps({"triggers": [new_trigger]}))
        self.assertEqual(result, {"changed": True, "id": "r1"})
        self.request.reset_mock()
        self.request.side_effect = [[updated]]
        result = await self.routines.save("Example", "edit", json.dumps({"triggers": [new_trigger]}))
        self.assertEqual(result, {"changed": False})
        self.request.assert_awaited_once()

    async def test_schedule_override_requests_include_the_stable_control_id(self):
        for action, method, rest in (
            ("skip", "setRoutineSkip", ("2026-12-12T08:00:00+00:00", "2026-12-12T09:00:00+00:00")),
            ("snooze", "setRoutineSnooze", ("2026-12-12T08:00:00+00:00", "2026-12-12T09:00:00+00:00")),
            ("cancel-override", "cancelRoutineOccurrenceControl", ()),
        ):
            with self.subTest(action=action):
                self.request.side_effect = [response([self.row]), {"data": {method: {"automation": {"id": "r1"}}}}]
                await self.routines.change("Kitchen", action, "control-42", *rest)
                self.assertEqual(self.request.await_args.kwargs["body"]["variables"]["input"]["controlId"], "control-42")
                self.assertTrue(self.request.await_args.kwargs["write"])

    async def test_schedule_override_reports_server_failure_without_replaying_the_write(self):
        self.request.side_effect = [response([self.row]), GraphQLProblem([
            {"message": "private account details", "extensions": {"classification": "DataFetchingException"}},
        ])]
        with self.assertRaisesRegex(Problem, "Amazon reported a server error while changing the routine schedule"):
            await self.routines.change("Kitchen", "skip", "control-42", "2026-12-12T08:00:00+00:00", "2026-12-12T09:00:00+00:00")
        self.assertEqual(self.request.await_count, 2)
