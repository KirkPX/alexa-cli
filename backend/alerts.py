"""Read and manage Alexa reminders, alarms, timers and their device settings."""

import json
from datetime import datetime
import re

from amazon_api import AmazonGateway
from echo_controls import EchoControls, field, integer, path_part, public_media, query
from smart_home import Problem, list_of_objects, unique

KINDS = {"alarm": {"Alarm", "MusicAlarm"}, "reminder": {"Reminder"}, "timer": {"Timer"}}
SOUND_KINDS = {"alarm": "Alarm", "timer": "Timer", "reminder": "Reminder"}
ALERT_FIELDS = ("id", "type", "deviceName", "deviceSerialNumber", "status", "notificationIndex",
                "alarmTime", "originalDate", "originalTime", "originalDurationInMillis", "remainingTime",
                "reminderLabel", "timerLabel", "alarmLabel", "timeZoneId", "recurringPattern", "rRuleData", "sound")


def local_time(value):
    try:
        date = datetime.fromisoformat(value)
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}", value):
            raise ValueError()
        return date
    except (TypeError, ValueError):
        raise Problem("Enter the time on the Echo as YYYY-MM-DDTHH:MM:SS.") from None


class Alerts:
    def __init__(self, home):
        self.home = home
        self.echo = EchoControls(home)
        self.gateway = AmazonGateway(home)

    async def records(self):
        data = await self.home.request("GET", "/api/notifications?cached=false")
        return list_of_objects(field(data, "notifications", list), {"id": str, "type": str}, "Alexa notifications")

    async def list(self, kind):
        if kind not in KINDS and kind != "all":
            raise Problem("Choose alarm, reminder, timer or all.")
        return [public_media({k: row.get(k) for k in ALERT_FIELDS}) for row in await self.records()
                if kind == "all" or row["type"] in KINDS[kind]]

    async def row(self, kind, id):
        return unique([row for row in await self.records() if row["type"] in KINDS[kind]], id, lambda row: (row["id"],))

    async def bearer(self, method, path, body=None):
        return await self.gateway.request(method, f"/v1/alerts/{path}", body, response_json=method == "GET")

    @staticmethod
    def alarm_payload(when, sound, recurrence):
        local_time(when)
        trigger = {"scheduledTime": when}
        if recurrence:
            try:
                repeat = json.loads(recurrence)
                if not isinstance(repeat, dict) or not isinstance(repeat.get("freq"), str):
                    raise ValueError()
            except (ValueError, TypeError):
                raise Problem("Use an alarm recurrence JSON object with a freq field.") from None
            trigger["recurrence"] = repeat
        body = {"trigger": trigger, "extensions": []}
        if sound:
            body["assets"] = [{"type": "TONE", "assetId": sound}]
        return body

    async def change(self, target, action, kind, *args):
        if kind not in KINDS:
            raise Problem("Choose alarm, reminder or timer.")
        rq = self.home.request
        if action == "delete":
            row = await self.row(kind, target)
            await rq("DELETE", f"/api/notifications/{path_part(row['id'])}", body=row, write=True, response_json=False)
            return {"changed": True}
        if kind == "alarm":
            if action == "create":
                when, sound, recurrence = args
                device = await self.echo.target(target)
                payload = self.alarm_payload(when, sound, recurrence)
                payload["endpointId"] = f"{device['serialNumber']}@{device['deviceType']}"
                await self.bearer("POST", "alarms", payload)
            else:
                row = await self.row(kind, target)
                index = path_part(row.get("notificationIndex"))
                suffix = {"edit": "", "enable": "/activate", "disable": "/cancel", "skip": "/nextOccurrence/cancel"}[action]
                body = self.alarm_payload(*args) if action in {"edit", "enable"} else None
                await self.bearer("PUT", f"alarms/{index}{suffix}", body)
            return {"changed": True}
        if kind == "reminder" and action == "create":
            when, label = args
            selected = await self.echo.target(target)
            prefs = await self.echo.preferences(selected["serialNumber"])
            zone = prefs.get("timeZoneId")
            if not isinstance(zone, str) or not zone:
                raise Problem("Alexa did not report this Echo's time zone.")
            date = local_time(when)
            body = {"type": "Reminder", "id": None, "status": "ON", "deviceSerialNumber": selected["serialNumber"],
                    "deviceType": selected["deviceType"], "originalDate": date.date().isoformat(),
                    "originalTime": date.time().isoformat() + ".000", "timeZoneId": zone,
                    "reminderLabel": label, "isRecurring": False, "recurringPattern": None}
            await rq("PUT", "/api/notifications/null", body=body, write=True, response_json=False)
            return {"changed": True}
        if kind == "reminder" and action in {"edit", "cancel"}:
            row = await self.row(kind, target)
            update = {"reminderLabel": args[0]} if action == "edit" else {"status": "INSTANCE_CANCELED"}
            await rq("PUT", f"/api/notifications/{path_part(row['id'])}", body={**row, **update}, write=True, response_json=False)
            return {"changed": True}
        raise Problem("This Alexa alert action is unavailable.")

    async def timer(self, target, action, raw=None):
        if action == "create":
            try:
                data = json.loads(raw)
                duration = data["duration"]
                if not (type(duration) is int and duration > 0 or isinstance(duration, str) and re.fullmatch(r"PT[0-9HMS.]+", duration)):
                    raise ValueError()
                if set(data) - {"duration", "creationBehavior", "triggeringBehavior"}:
                    raise ValueError()
            except (KeyError, TypeError, ValueError):
                raise Problem("Use a timer JSON object with a positive duration and optional behavior fields.") from None
            await self.bearer("POST", "timers", {**data, "timerLabel": target})
        else:
            # The alerts inventory uses a different ID format on some devices. Read from
            # the same timer service used for the mutation and refuse an ambiguous match.
            data = await self.bearer("GET", "timers")
            if isinstance(data, dict):
                data = data.get("timers", data.get("items"))
            entries = list_of_objects(data, {}, "Alexa timers")
            row = unique(entries, target, lambda item: (item.get("timerId"), item.get("id")))
            path = f"timers/{path_part(row.get('timerId') or row.get('id'))}"
            if action == "cancel":
                await self.bearer("DELETE", path)
            elif action in {"pause", "resume"}:
                await self.bearer("POST", f"{path}/{action}")
            else:
                raise Problem("Unknown Alexa timer action.")
        return {"changed": True}

    async def device(self, target, action, *args):
        row = await self.echo.target(target)
        serial, kind = row["serialNumber"], row["deviceType"]
        s, k = path_part(serial), path_part(kind)
        software = path_part(row.get("softwareVersion"))
        rq = self.home.request
        notification = {"deviceType": kind, "deviceSerialNumber": serial}
        if action == "sounds":
            alert = SOUND_KINDS[args[0]]
            data = await rq("GET", query("/api/notification/sounds", **notification,
                                         softwareVersion=row["softwareVersion"], alertType=alert))
        elif action == "default":
            alert = SOUND_KINDS[args[0]]
            data = await rq("GET", query("/api/notification/default-sound", **notification, notificationType=alert))
        elif action == "volume":
            data = await rq("GET", f"/api/device-notification-state/{k}/{software}/{s}")
        elif action == "ascending":
            data = await self.echo.device_record("/api/ascending-alarm", "ascendingAlarmModelList", serial)
        else:
            raise Problem("Unknown Echo alert read.")
        if not isinstance(data, (dict, list)):
            raise Problem("Amazon returned unexpected Echo alert settings.")
        return public_media(data)

    async def set_device(self, target, action, *args):
        row = await self.echo.target(target)
        serial, kind = row["serialNumber"], row["deviceType"]
        s, k = path_part(serial), path_part(kind)
        if action == "default":
            alert, sound = args
            path = "/api/notification/default-sound"
            body = {"deviceType": kind, "deviceSerialNumber": serial, "notificationType": SOUND_KINDS[alert], "soundId": sound}
        elif action == "volume":
            path = f"/api/device-notification-state/{k}/{path_part(row.get('softwareVersion'))}/{s}"
            body = {"volumeLevel": integer(args[0], 0, 100, "Alarm volume")}
        elif action == "ascending":
            path = f"/api/ascending-alarm/{s}"
            body = {"deviceSerialNumber": serial, "deviceType": kind, "ascendingAlarmEnabled": args[0] == "on"}
        else:
            raise Problem("Unknown Echo alert change.")
        await self.home.request("PUT", path, body=body, write=True, response_json=False)
        return {"changed": True}
