"""Read Echo state and apply named Echo controls over Amazon's cloud."""

import json
import re
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from smart_home import Problem, list_of_objects, unique

MAC = re.compile(r"(?:[A-Fa-f0-9]{2}:){5}[A-Fa-f0-9]{2}")
SETTING_VALUES = {
    "connectedSpeakerOption": ("BUILT_IN", "BLUETOOTH", "AUX"),
    "attentionSpan": (True, False),
    "alexaGestures": (True, False),
    "displayPower": ("ON", "OFF"),
    "adaptiveBrightness": ("ON", "OFF"),
    "timeFormat": ("12H", "24H"),
    "brightness": None,
}
PREFERENCES = ("locale", "timeZoneId", "timeZoneRegion", "distanceUnits", "temperatureScale",
               "notificationEarconEnabled", "responseStyle")
ECHO_DEVICE = {"accountName": str, "serialNumber": str, "deviceType": str, "deviceFamily": str}


def field(body, name, kind):
    if not isinstance(body, dict) or not isinstance(body.get(name), kind):
        raise Problem(f"Amazon returned an unexpected {name} response.")
    return body[name]


def path_part(value):
    if not isinstance(value, str) or not value or value in {".", ".."}:
        raise Problem("Alexa did not provide a valid identifier.")
    return quote(value, safe="")


def query(path, **params):
    return path + "?" + urlencode(params)


def integer(value, minimum, maximum, label):
    if not re.fullmatch(r"-?[0-9]{1,9}", str(value)) or not minimum <= int(value) <= maximum:
        raise Problem(f"{label} must be a whole number from {minimum} to {maximum}.")
    return int(value)


def public_echo(row):
    return {"id": row["serialNumber"], "name": row["accountName"], "family": row["deviceFamily"],
            "type": row["deviceType"], "model": row.get("deviceTypeFriendlyName"),
            "online": row.get("online") if type(row.get("online")) is bool else None}


def public_media(value):
    if isinstance(value, list):
        return [public_media(item) for item in value]
    if isinstance(value, dict):
        return {key: public_media(item) for key, item in value.items()
                if not re.search(r"token|password|cookie|authorization|secret|credential|uri|url", key, re.I)}
    return value


def setting_value(key, raw):
    try:
        value = json.loads(raw)
    except ValueError:
        raise Problem("Enter the device setting as JSON.") from None
    valid = SETTING_VALUES[key]
    if valid is None:
        return integer(value, 0, 100, "Display brightness")
    if not any(type(value) is type(option) and value == option for option in valid):
        raise Problem("Alexa does not support that value for this setting.")
    return value


class EchoControls:
    def __init__(self, home):
        self.home = home

    async def rows(self):
        data = await self.home.request("GET", "/api/devices-v2/device?cached=false")
        return list_of_objects(field(data, "devices", list), ECHO_DEVICE, "Alexa device list")

    async def inventory(self):
        return [public_echo(row) for row in await self.rows() if row["deviceFamily"] in {"ECHO", "KNIGHT", "ROOK", "VOX"}]

    async def target(self, target, *, echo_only=False):
        rows = await self.rows()
        if echo_only:
            rows = [row for row in rows if row["deviceFamily"] in {"ECHO", "KNIGHT", "ROOK"}]
        return unique(rows, target, lambda row: (row["accountName"], row["serialNumber"]))

    async def device_record(self, path, key, serial, required=None):
        data = await self.home.request("GET", path)
        rows = list_of_objects(field(data, key, list), {"deviceSerialNumber": str} | (required or {}), key)
        return unique(rows, serial, lambda row: (row["deviceSerialNumber"],))

    async def preferences(self, serial):
        return await self.device_record("/api/device-preferences?cached=true", "devicePreferences", serial)

    async def wake_word(self, serial):
        return await self.device_record("/api/wake-word", "wakeWords", serial, {"wakeWord": str, "deviceType": str})

    async def get(self, target, action, *args):
        device = await self.target(target)
        serial, model = device["serialNumber"], device["deviceType"]
        s, m = path_part(serial), path_part(model)
        q = {"deviceSerialNumber": serial, "deviceType": model}
        rq = self.home.request
        if action == "preferences":
            row = await self.preferences(serial)
            return {k: row.get(k) for k in PREFERENCES}
        if action == "wake-word":
            row = await self.wake_word(serial)
            data = await rq("GET", query("/api/wake-words-locale", **q, softwareVersion=device.get("softwareVersion") or ""))
            words = field(data, "wakeWords", list)
            if not all(isinstance(word, str) for word in words):
                raise Problem("Amazon returned unexpected wake words.")
            return {"current": row["wakeWord"], "supported": words}
        if action == "dnd":
            row = await self.device_record("/api/dnd/device-status-list", "doNotDisturbDeviceStatusList", serial, {"enabled": bool})
            return {"enabled": row["enabled"]}
        if action == "dnd-schedule":
            row = await rq("GET", query("/api/dnd/schedule", **q))
            field(row, "enabled", bool)
            if any(row.get(key) is not None and not isinstance(row[key], str)
                   for key in ("startTime", "endTime", "recurringPattern")):
                raise Problem("Amazon returned an unexpected Do Not Disturb schedule.")
            return {key: row.get(key) for key in ("enabled", "startTime", "endTime", "recurringPattern")}
        if action == "volume":
            data = await rq("GET", "/api/devices/deviceType/dsn/audio/v1/allDeviceVolumes")
            rows = list_of_objects(field(data, "volumes", list), {"dsn": str}, "Echo volumes")
            row = unique(rows, serial, lambda item: (item["dsn"],))
            if row.get("error"):
                raise Problem("Alexa could not read the Echo's current volume.")
            return {key: row.get(key) for key in ("speakerVolume", "speakerMuted", "alertVolume")}
        if action == "wifi":
            row = await rq("GET", query("/api/device-wifi-details", **q))
            if not isinstance(row, dict):
                raise Problem("Amazon returned unexpected Echo Wi-Fi details.")
            return {k: row[k] for k in ("essid", "ssid", "frequency", "rssi", "macAddress", "bssid", "ipAddress") if k in row}
        if action == "bluetooth":
            state = await self.device_record("/api/bluetooth?cached=true", "bluetoothStates", serial)
            rows = list_of_objects(field(state, "pairedDeviceList", list), {}, "paired Bluetooth devices")
            return [{k: row[k] for k in ("friendlyName", "address", "bluetoothDeviceAddress", "connected", "profiles")
                     if k in row} for row in rows]
        if action == "setting":
            key, = args
            if key not in SETTING_VALUES:
                raise Problem("Choose a supported Echo setting. Run echo get --help.")
            value = field(await rq("GET", self.setting_path(device, key)), "value", str)
            try:
                return {"setting": key, "value": json.loads(value)}
            except ValueError:
                raise Problem("Amazon returned an unreadable Echo setting.") from None
        paths = {
            "media": query("/api/media/state", **q, screenWidth=1392),
            "player": query("/api/np/player", **q, screenWidth=1392),
            "queue": query("/api/np/queue", **q, size=integer(args[0], 1, 100, "Queue size")) if action == "queue" else None,
            "equalizer": f"/api/equalizer/{s}/{m}",
            "equalizer-range": f"/api/devices/{s}/{m}/audio/v1/getEQRange",
            "equalizer-enabled": f"/api/equalizer/enabled/{s}/{m}",
            "aux": f"/api/auxcontroller/{m}/{s}/state",
        }
        if action not in paths:
            raise Problem("Unknown Echo read.")
        result = await rq("GET", paths[action])
        if not isinstance(result, dict):
            raise Problem("Amazon returned an unexpected Echo response.")
        return public_media(result) if action in {"media", "player", "queue"} else result

    @staticmethod
    def setting_path(device, key):
        return f"/api/v1/devices/{path_part(device.get('deviceAccountId'))}/settings/{path_part(key)}"

    async def change(self, target, action, *args):
        device = await self.target(target, echo_only=action in {"rename", "remove"})
        serial, model = device["serialNumber"], device["deviceType"]
        s, m = path_part(serial), path_part(model)
        body, method = None, "PUT"
        if action == "rename":
            name, = args
            if device["accountName"] == name:
                return {"changed": False}
            path = f"/api/devices-v2/device/{s}"
            body = {"accountName": name, "serialNumber": serial, "deviceType": model,
                    "deviceAccountId": device["deviceAccountId"]}
        elif action == "remove":
            method = "DELETE"
            path = query(f"/api/devices/device/{s}", deviceType=model)
            body = {"deviceType": model}
        elif action == "time-zone":
            zone, = args
            # The service takes an IANA zone name. Windows may have no local zone database.
            if not re.fullmatch(r"[A-Za-z_]+(?:/[A-Za-z0-9_+.-]+)+|UTC", zone):
                raise Problem("Enter a time zone such as America/New_York or UTC.")
            try:
                ZoneInfo(zone)
            except ZoneInfoNotFoundError:
                # The service validates the zone when the host has no zone database.
                pass
            body = await self.preferences(serial)
            if body.get("timeZoneId") == zone:
                return {"changed": False}
            body = {**body, "timeZoneId": zone}
            path = f"/api/device-preferences/{s}"
        elif action == "wake-word":
            word, = args
            options = await self.get(serial, "wake-word")
            if word.upper() == options["current"].upper():
                return {"changed": False}
            if word.upper() not in {value.upper() for value in options["supported"]}:
                raise Problem("That wake word is not available on this Echo.")
            body = {**await self.wake_word(serial), "wakeWord": word.upper()}
            path = f"/api/wake-word/{s}"
        elif action == "dnd-schedule":
            enabled, start, end = args
            current = await self.get(serial, "dnd-schedule")
            if bool(start) != bool(end) or any(not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", v) for v in (start, end) if v):
                raise Problem("Give both start and end times as HH:MM UTC.")
            body = {**current, "deviceSerialNumber": serial, "deviceType": model, "enabled": enabled == "on",
                    "recurringPattern": current["recurringPattern"] or "P1D",
                    "startTime": start + ":00" if start else current["startTime"],
                    "endTime": end + ":00" if end else current["endTime"]}
            if body["enabled"] and (not body["startTime"] or not body["endTime"] or body["startTime"] == body["endTime"]):
                raise Problem("Give different start and end times to turn on the schedule.")
            path = "/api/dnd/schedule"
        elif action in {"pair", "disconnect", "unpair"}:
            method = "POST"
            path = f"/api/bluetooth/{action}-sink/{m}/{s}"
            if action != "disconnect":
                address, = args
                if not MAC.fullmatch(address):
                    raise Problem("Enter a Bluetooth address such as 00:11:22:33:44:55.")
                body = {"bluetoothDeviceAddress": address.upper()}
                if action == "unpair":
                    body["bluetoothDeviceClass"] = "OTHER"
        elif action == "equalizer":
            low, mid, high = (integer(v, -30, 30, "Equalizer band") for v in args)
            bounds = await self.get(serial, "equalizer-range")
            minimum, maximum = bounds.get("min"), bounds.get("max")
            if type(minimum) is not int or type(maximum) is not int:
                raise Problem("Alexa did not return this Echo's equalizer range.")
            if any(not minimum <= value <= maximum for value in (low, mid, high)):
                raise Problem(f"Each equalizer band must be from {minimum} to {maximum}.")
            method, path = "POST", f"/api/equalizer/{s}/{m}"
            body = {"bass": low, "mid": mid, "treble": high}
        elif action == "aux":
            port, direction = args
            if direction not in ("INPUT", "OUTPUT"):
                raise Problem("Select INPUT or OUTPUT for the analog audio port.")
            state = await self.get(serial, "aux")
            ports = list_of_objects(field(state, "ports", list), {"id": str, "direction": str}, "analog audio ports")
            current = unique(ports, port, lambda row: (row["id"],))
            if current["direction"] == direction:
                return {"changed": False}
            method, path = "POST", f"/api/auxcontroller/{m}/{s}/ports/{path_part(port)}/setDirection"
            body = {"direction": direction, "deviceId": serial}
        elif action == "setting":
            key, raw = args
            if key not in SETTING_VALUES:
                raise Problem("Choose a supported Echo setting. Run echo set --help.")
            path, body = self.setting_path(device, key), {"value": json.dumps(setting_value(key, raw))}
        else:
            raise Problem("Unknown Echo change.")
        await self.home.request(method, path, body=body, write=True, response_json=False)
        if action in {"rename", "remove"}:
            rows = [row for row in await self.rows() if row["serialNumber"] == serial]
            if action == "remove" and rows or action == "rename" and (len(rows) != 1 or rows[0]["accountName"] != args[0]):
                raise Problem("Amazon accepted the Echo change, but the device list has not confirmed it yet.")
        return {"changed": True}
