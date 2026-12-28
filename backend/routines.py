"""Read Alexa routines and apply account-scoped changes."""

import asyncio
from datetime import datetime, timezone
import json

from aioamazondevices.utils import replace_routine_placeholders

from echo_controls import field, path_part, public_media, query
from smart_home import GRAPHQL, GraphQLProblem, Problem, list_of_objects, unique

ROUTINE_HEADERS = {"Routines-Version": "3.0.286155"}
EDITABLE = {"name", "nlDescription", "triggers", "sequence", "condition", "status", "tags", "experience"}
TRIGGER_TYPE = "com.amazon.alexa.behaviors.model.Trigger"
DEVICE_PLACEHOLDERS = (
    "ALEXA_CURRENT_DSN", "ALEXA_CURRENT_DEVICE_TYPE",
    "<$Trigger.Alexa.Trigger.Alarms.NotificationStopped.$.payload.object.device.deviceSerialNumber$>",
    "<$Trigger.Alexa.Trigger.Alarms.NotificationStopped.$.payload.object.device.productId$>",
)


def routine_settings(raw):
    try:
        value = json.loads(raw)
        if not isinstance(value, dict) or not value or not value.keys() <= EDITABLE:
            raise ValueError()
        if any(key in value and not isinstance(value[key], kind) for key, kind in
               {"name": str, "triggers": list, "sequence": dict, "status": str, "tags": list}.items()):
            raise ValueError()
        if "status" in value and value["status"] not in {"ENABLED", "DISABLED"}:
            raise ValueError()
        if any(not isinstance(trigger, dict) or not isinstance(trigger.get("type"), str)
               for trigger in value.get("triggers", [])):
            raise ValueError()
        if "sequence" in value and not isinstance(value["sequence"].get("startNode"), dict):
            raise ValueError()
        return value
    except (TypeError, ValueError):
        raise Problem("Provide a routine JSON object with valid triggers, sequence, name or status.") from None


def json_string(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def routine_request(definition):
    """Translate the routine inventory format to the Android app's write format."""
    sequence = definition.get("sequence")
    triggers = definition.get("triggers")
    if not isinstance(sequence, dict) or not isinstance(sequence.get("startNode"), dict) or not isinstance(triggers, list):
        raise Problem("Alexa did not supply a complete routine definition to save.")
    encoded_triggers = []
    for trigger in triggers:
        if not isinstance(trigger, dict) or not isinstance(trigger.get("type"), str):
            raise Problem("Alexa returned a routine trigger with an unexpected format.")
        encoded = {"@type": TRIGGER_TYPE, **{key: value for key, value in trigger.items() if value is not None}}
        if "payload" in encoded and not isinstance(encoded["payload"], str):
            encoded["payload"] = json_string(encoded["payload"])
        encoded_triggers.append(json_string(encoded))
    body = {"name": definition.get("name"), "status": definition.get("status"),
            "experience": definition.get("experience"), "sequenceJson": json_string(sequence),
            "triggerJsonList": encoded_triggers}
    if encoded_triggers:
        body["triggerJson"] = encoded_triggers[0]
    fields = {"automationId": "behaviorId", "condition": "conditionJson", "tags": "tags",
              "presentationDataList": "presentationDataList", "identifiers": "identifiers",
              "personId": "personId", "groupId": "groupId", "nlDescription": "nlDescription"}
    for source, target in fields.items():
        value = definition.get(source)
        if value is not None:
            body[target] = (json_string(value) if source in {"condition", "tags", "presentationDataList", "identifiers"}
                            and not isinstance(value, str) else value)
    return body


def routine_matches(record, patch):
    # Alexa assigns fresh trigger IDs when it saves a schedule.
    def trigger_settings(triggers):
        if not isinstance(triggers, list) or not all(isinstance(item, dict) for item in triggers):
            return None
        return [{key: value for key, value in item.items() if key not in {"id", "primitiveId"}}
                for item in triggers]

    return all(trigger_settings(record.get(key)) == trigger_settings(value) if key == "triggers"
               else record.get(key) == value for key, value in patch.items())


def timestamp(value):
    try:
        date = datetime.fromisoformat(value)
        if date.tzinfo is not None:
            return date.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError):
        pass
    raise Problem("Enter an ISO date and time with a time zone, such as 2026-12-12T09:00:00-05:00.")


class Routines:
    def __init__(self, home):
        self.home = home

    async def list(self):
        return [{"id": row["automationId"], "name": row.get("name"), "status": row.get("status"),
                 "createdAt": row.get("creationTimeEpochMillis"), "lastUpdatedAt": row.get("lastUpdatedTimeEpochMillis")}
                for row in await self.records()]

    async def records(self):
        rows = list_of_objects(await self.home.request("GET", "/api/behaviors/v2/automations?limit=2000"),
                               {"automationId": str}, "routine definitions")
        if len(rows) >= 2000 or len({row["automationId"] for row in rows}) != len(rows):
            raise Problem("Alexa did not return the complete routine list.")
        if any(row.get("name") is not None and not isinstance(row["name"], str) for row in rows):
            raise Problem("Alexa returned a routine with an unexpected name.")
        return rows

    async def show(self, target):
        record = unique(await self.records(), target, lambda item: (item["automationId"], item.get("name")))
        return public_media({key: record[key] for key in (
            "automationId", "name", "nlDescription", "status", "triggers", "sequence", "condition",
        ) if key in record})

    async def run(self, target):
        record = unique(await self.records(), target, lambda item: (item["automationId"], item.get("name")))
        body = routine_request({**record, "status": "ENABLED"})
        if any(json_string(placeholder) in body["sequenceJson"] for placeholder in DEVICE_PLACEHOLDERS):
            api = self.home.api
            await api.get_devices_data()
            device = await api.get_default_device()
            body["sequenceJson"] = json_string(replace_routine_placeholders(record["sequence"], device))
        await self.home.request("POST", "/api/behaviors/preview", body=body, write=True,
                                response_json=False, headers=ROUTINE_HEADERS)

    async def save(self, target, action, raw):
        patch = routine_settings(raw)
        records = await self.records()
        if action == "create":
            if any(isinstance(row.get("name"), str) and row["name"].casefold() == target.casefold() for row in records):
                raise Problem("An Alexa routine already has that name.")
            if not patch.get("triggers") or not patch.get("sequence"):
                raise Problem("A new routine needs both triggers and a sequence of actions.")
            payload = routine_request({"status": "DISABLED", **patch, "name": target})
            reply = await self.home.request("POST", "/api/behaviors/automations", body=payload, write=True, headers=ROUTINE_HEADERS)
            id = field(reply, "automationId", str)
        else:
            current = unique(records, target, lambda row: (row["automationId"], row.get("name")))
            id = current["automationId"]
            if routine_matches(current, patch):
                return {"changed": False}
            await self.home.request("PUT", f"/api/behaviors/automations/{path_part(id)}", body=routine_request({**current, **patch}),
                                    write=True, response_json=False, headers=ROUTINE_HEADERS)
        for delay in (0, 1, 2):
            if delay:
                await asyncio.sleep(delay)
            matches = [row for row in await self.records() if row["automationId"] == id]
            expected_name = target if action == "create" else patch.get("name", current.get("name"))
            if (len(matches) == 1 and matches[0].get("name") == expected_name and
                    (action == "create" or routine_matches(matches[0], patch))):
                return {"changed": True, "id": id}
        raise Problem("Amazon accepted the routine change, but the routine list has not confirmed it yet.")

    async def catalog(self, kind):
        skill = {"smart-home": "smarthome", "fire-tv": "routines.firetv", "sounds": "sound"}.get(kind)
        if not skill:
            raise Problem("Choose the smart-home, fire-tv or sounds catalog.")
        path = "/api/behaviors/actionDefinitions" if kind == "smart-home" else "/api/behaviors/entities"
        rows = await self.home.request("GET", f"{path}?skillId=amzn1.ask.1p.{skill}")
        if not isinstance(rows, (list, dict)):
            raise Problem("Amazon returned an unexpected routine action catalog.")
        return public_media(rows)

    async def mutation(self, operation, type_name, result_fields, payload):
        reply = await self.home.request("POST", GRAPHQL, write=True, body={
            "query": f"mutation Routine($input: {type_name}!) {{ {operation}(input: $input) {{ {result_fields} }} }}",
            "variables": {"input": payload},
        })
        return field(field(reply, "data", dict), operation, dict)

    async def change(self, target, action, *args):
        selected = unique(await self.list(), target, lambda row: (row["name"], row["id"]))
        id = selected["id"]
        if action in {"skip", "snooze", "cancel-override"}:
            control = {"skip": ("setRoutineSkip", "SetRoutineSkipInput", "skipFrom", "skipUntil"),
                       "snooze": ("setRoutineSnooze", "SetRoutineSnoozeInput", "occurrenceAt", "runAt"),
                       "cancel-override": ("cancelRoutineOccurrenceControl", "CancelRoutineOccurrenceControlInput", None, None)}
            operation, type_name, first, second = control[action]
            payload = {"automationId": id, "controlId": args[0]}
            if first:
                start, end = timestamp(args[1]), timestamp(args[2])
                if datetime.fromisoformat(start) >= datetime.fromisoformat(end):
                    raise Problem("The end time must be after the start time.")
                payload.update({first: start, second: end})
            try:
                result = await self.mutation(operation, type_name, "automation { id }", payload)
            except GraphQLProblem as error:
                if "DataFetchingException" in error.classifications:
                    raise Problem("Amazon reported a server error while changing the routine schedule.") from None
                if "ValidationError" in error.classifications:
                    raise Problem("Amazon could not validate the routine schedule request.") from None
                raise
            if field(result, "automation", dict).get("id") != id:
                raise Problem("Amazon did not confirm the routine schedule change.")
            return {"changed": True}

        status = {"enable": "ENABLED", "disable": "DISABLED", "delete": None}[action]
        if status is not None and selected["status"] == status:
            return {"changed": False}
        if action == "delete":
            await self.home.request("DELETE", f"/api/behaviors/automations/{path_part(id)}",
                                    write=True, response_json=False, headers=ROUTINE_HEADERS)
        else:
            route = query(f"/api/routines/routine/{path_part(id)}/status", value=status)
            await self.home.request("PUT", route, body={"automationId": id}, write=True,
                                    response_json=False, headers=ROUTINE_HEADERS)
        for delay in (0, 1, 2):
            if delay:
                await asyncio.sleep(delay)
            current = [row for row in await self.list() if row["id"] == id]
            if action == "delete" and not current or status is not None and len(current) == 1 and current[0]["status"] == status:
                return {"changed": True}
        raise Problem("Amazon accepted the routine change, but the routine list has not confirmed it yet.")
