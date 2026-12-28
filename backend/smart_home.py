"""Headless Alexa smart-home requests using the existing Amazon session."""

import asyncio
from contextvars import ContextVar
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import re
from http import HTTPStatus

from aioamazondevices.const.queries import QUERY_DEVICE_DATA, QUERY_DEVICE_FEATURES
from aioamazondevices.exceptions import CannotAuthenticate, CannotSetFeature
from yarl import URL

ENTITIES = "/api/behaviors/entities?skillId=amzn1.ask.1p.smarthome"
GRAPHQL = "/nexus/v1/graphql"
READ_REQUEST = ContextVar("alexa_read_request", default=False)
RENAME = """
mutation SetEndpointFriendlyName($input: SetEndpointFriendlyNameInput!) {
  setEndpointFriendlyName(input: $input) { endpoint { id friendlyName } }
}
"""
DEVICE_GROUPS = """
query listDeviceGroups {
  listDeviceGroups(listDeviceGroupsInput: {}) {
    deviceGroups {
      id
      friendlyName { value { text } }
      memberDevices { items { id } paginationInfo { totalCount nextToken } }
      childDeviceGroups { id }
    }
    completeResult
    paginationInfo { totalCount nextToken }
  }
}
"""
GROUP_MEMBERS = """
mutation replaceDevicesInGroup($deviceGroupId: String!, $memberDeviceIds: [String!]) {
  updateDeviceGroup(updateDeviceGroupInput: {
    deviceGroupId: $deviceGroupId
    memberDeviceIds: $memberDeviceIds
    memberDeviceIdsUpdateOperation: REPLACE
  }) { deviceGroup { id } }
}
"""
FORGET = """
mutation ForgetEndpoint($input: ForgetEndpointInput!) {
  forgetEndpoint(forgetEndpointInput: $input) { endpointId }
}
"""
MAC = re.compile(r"\bMAC\s*:?[ \t]+([0-9a-f]{2}(?:[:-][0-9a-f]{2}){5})(?![0-9a-f:-])", re.I)


class Problem(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class SessionRejected(CannotAuthenticate):
    def __init__(self, bearer=False, at_refresh=False):
        super().__init__("Amazon rejected the Alexa session.")
        self.bearer = bearer
        self.at_refresh = at_refresh


def retry_delay(value):
    if not value:
        return 1
    value = value.strip()
    if value.isascii() and value.isdigit():
        try:
            return int(value)
        except ValueError:
            return 1
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return max(0, (date - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return 1


class GraphQLProblem(Problem):
    def __init__(self, errors):
        super().__init__("Amazon rejected the Alexa request.")
        self.classifications = set()
        if isinstance(errors, list):
            for error in errors:
                extensions = error.get("extensions") if isinstance(error, dict) else None
                classification = extensions.get("classification") if isinstance(extensions, dict) else None
                if isinstance(classification, str):
                    self.classifications.add(classification)


def mac_address(value):
    if not isinstance(value, str):
        return ""
    normalized = re.sub(r"[:-]", "", value.strip()).lower()
    return ":".join(re.findall("..", normalized)) if re.fullmatch(r"[0-9a-f]{12}", normalized) else ""


def mac_from_entity(entity):
    match = MAC.search(entity.get("description") or "")
    return mac_address(match[1]) if match else ""


def list_of_objects(value, required, label):
    if not isinstance(value, list) or any(
        not isinstance(row, dict) or any(not isinstance(row.get(key), typ) for key, typ in required.items())
        for row in value
    ):
        raise Problem(f"Amazon returned an unexpected {label}.")
    return value


def unique(rows, query, names):
    query = query.strip().casefold()
    matches = [row for row in rows if query and any(
        query == value.casefold() for value in names(row) if isinstance(value, str) and value
    )]
    if len(matches) != 1:
        raise Problem("Several Alexa entries match. Use the exact ID." if matches else "No Alexa entry matches that name or ID.")
    return matches[0]


def text_field(endpoint, key):
    return ((endpoint.get(key) or {}).get("value") or {}).get("text")


def entity_id(endpoint):
    return ((endpoint.get("legacyIdentifiers") or {}).get("chrsIdentifier") or {}).get("entityId")


def rows_with_pagination(container, key, required, label):
    rows = list_of_objects(container.get(key), required, label)
    page = container.get("paginationInfo")
    if not isinstance(page, dict) or page.get("nextToken") or page.get("totalCount") != len(rows):
        raise Problem(f"Amazon did not return the complete {label}.")
    return rows


def device_category(endpoint):
    return ((endpoint.get("displayCategories") or {}).get("primary") or {}).get("value")


def smart_endpoint(endpoint):
    metadata = endpoint.get("alexaEnabledMetadata") or {}
    return (metadata.get("category") != "APP" and metadata.get("isVisible") is not False
            and device_category(endpoint) not in ("APPLICATION", "SCENE", "GROUP")
            and bool(text_field(endpoint, "friendlyNameObject")))


class SmartHome:
    def __init__(self, http, api):
        self.http = http
        self.api = api
        self.root = api._session_state_data.alexa_website_url
        self.load_cookies()

    def load_cookies(self):
        cookies = self.api._http_wrapper._load_website_cookies(self.api._session_state_data.language)
        self.http.cookie_jar.update_cookies(cookies, response_url=self.root)

    async def csrf_token(self, url):
        await self.request("GET", "/api/language", response_json=False)
        csrf = self.http.cookie_jar.filter_cookies(url).get("csrf")
        if csrf is None or not csrf.value:
            raise Problem("Amazon did not authorize Alexa changes for this session. Run `alexa login` again.")
        return csrf.value

    async def request(self, method, path, *, body=None, write=False, response_json=True, headers=None):
        url = self.root.join(URL(path))
        if url.origin() != self.root.origin():
            raise Problem("The Alexa request must stay on the signed-in Amazon site.")
        headers = {"Accept": "application/json", **(headers or {})}
        if write:
            headers["csrf"] = await self.csrf_token(url)
        # GraphQL queries use POST. Mark only reads so the transport can retry safely.
        context = READ_REQUEST.set(not write)
        try:
            return await self._send(method, url, body, headers, response_json)
        finally:
            READ_REQUEST.reset(context)

    async def _send(self, method, url, body, headers, response_json):
        async with self.http.request(method, url, json=body, headers=headers, allow_redirects=False) as reply:
            if reply.status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
                raise CannotAuthenticate
            if 300 <= reply.status < 400 and URL(reply.headers.get("Location", "")).path == "/ap/signin":
                raise CannotAuthenticate
            if not (200 <= reply.status < 300) or reply.status == 299:
                raise Problem(f"Amazon did not accept the Alexa request (HTTP {reply.status}).", reply.status)
            if not response_json:
                return None
            try:
                data = await reply.json(content_type=None)
            except (ValueError, UnicodeError):
                raise Problem("Amazon returned an unreadable smart-home response.") from None
            if isinstance(data, dict) and data.get("errors"):
                raise GraphQLProblem(data["errors"])
            return data

    async def entities(self):
        rows = list_of_objects(await self.request("GET", ENTITIES),
                               {"id": str, "displayName": str, "providerData": dict}, "smart-home device list")
        if any(not isinstance(row["providerData"].get("categoryType"), str)
               or (row.get("description") is not None and not isinstance(row["description"], str)) for row in rows):
            raise Problem("Amazon returned an unexpected smart-home device category or description.")
        return [row for row in rows if row["providerData"]["categoryType"] == "APPLIANCE"]

    async def endpoints(self):
        result = await self.request("POST", GRAPHQL, body={"query": QUERY_DEVICE_DATA})
        try:
            return list_of_objects(result["data"]["listEndpoints"]["endpoints"], {"endpointId": str}, "endpoint list")
        except (KeyError, TypeError):
            raise Problem("Amazon returned an unexpected endpoint list.") from None

    async def groups(self):
        data = await self.request("POST", GRAPHQL, body={"query": DEVICE_GROUPS})
        try:
            result = data["data"]["listDeviceGroups"]
            if result.get("completeResult") is not True:
                raise Problem("Amazon did not return every Alexa group.")
            groups = rows_with_pagination(result, "deviceGroups", {"id": str, "friendlyName": dict, "memberDevices": dict}, "Alexa group list")
            return [{"id": group["id"], "name": text_field(group, "friendlyName") or "(unnamed group)",
                     "children": [row["id"] for row in list_of_objects(
                         group.get("childDeviceGroups") or [], {"id": str}, "Alexa child groups")],
                     "members": [row["id"] for row in rows_with_pagination(
                         group["memberDevices"], "items", {"id": str}, "Alexa group membership")]}
                    for group in groups]
        except (KeyError, TypeError, AttributeError):
            raise Problem("Amazon returned an unexpected Alexa group list.") from None

    async def endpoint_features(self, endpoint_ids):
        if not endpoint_ids:
            return {}
        result = await self.request("POST", GRAPHQL, body=[{
            "operationName": "getEndpointFeatures", "query": QUERY_DEVICE_FEATURES,
            "variables": {"endpointIds": endpoint_ids},
        }])
        try:
            if len(result) != 1 or result[0].get("errors"):
                raise ValueError()
            endpoints = list_of_objects(result[0]["data"]["listEndpoints"]["endpoints"],
                                        {"endpointId": str, "features": list}, "smart-home feature response")
            for row in endpoints:
                for feature in list_of_objects(row["features"], {"name": str}, "smart-home feature list"):
                    properties, operations = feature.get("properties"), feature.get("operations")
                    if properties is not None:
                        list_of_objects(properties, {}, "smart-home feature properties")
                    if operations is not None:
                        list_of_objects(operations, {"name": str}, "smart-home feature operations")
                    if feature.get("instance") is not None and not isinstance(feature["instance"], str):
                        raise ValueError()
            return {row["endpointId"]: row["features"] for row in endpoints}
        except (KeyError, TypeError, AttributeError, ValueError):
            raise Problem("Amazon returned unexpected smart-home device features.") from None

    async def scenes(self):
        return [{"id": row["endpointId"], "name": text_field(row, "friendlyNameObject")}
                for row in await self.endpoints() if device_category(row) == "SCENE"]

    async def activate_scene(self, selection):
        scene = unique(await self.scenes(), selection, lambda row: (row["id"], row["name"]))
        features = (await self.endpoint_features([scene["id"]])).get(scene["id"], [])
        choices = [(feature, op) for feature in features for op in feature.get("operations") or []
                   if op["name"].casefold() in {"activate", "activatescene"}]
        if len(choices) != 1:
            raise Problem("Alexa did not offer one activation control for this scene.")
        feature, operation = choices[0]
        await self.apply_endpoint_operation(scene["id"], feature, operation)
        return {"changed": True}

    async def devices(self, with_reachability=True):
        entities, endpoints = await asyncio.gather(self.entities(), self.endpoints())
        by_entity = {row["id"]: row for row in entities}
        devices = []
        for endpoint in endpoints:
            entity = by_entity.pop(entity_id(endpoint), None)
            if entity is not None or smart_endpoint(endpoint):
                devices.append(device_row(entity, endpoint))
        devices += [device_row(entity, {}) for entity in by_entity.values()]
        if with_reachability:
            ids = [row["id"] for row in devices if row["endpoint"]]
            # Limit each request to 20 devices so large accounts still get reachability.
            for offset in range(0, len(ids), 20):
                features = await self.endpoint_features(ids[offset:offset + 20])
                for row in devices:
                    if row["id"] not in features:
                        continue
                    props = [prop for feature in features[row["id"]]
                             for prop in (feature.get("properties") or []) if not prop.get("error")]
                    reachability = {prop["reachabilityStatusValue"] for prop in props
                                    if prop.get("reachabilityStatusValue") in ("OK", "UNREACHABLE")}
                    if reachability == {"OK"}:
                        row["cloud"] = "online"
                    elif reachability == {"UNREACHABLE"}:
                        row["cloud"] = "offline"
                    power = {prop["powerStateValue"].lower() for prop in props
                             if prop.get("powerStateValue") in ("ON", "OFF")}
                    if len(power) == 1:
                        row["power"] = power.pop()
        return sorted(devices, key=lambda row: (row["name"].casefold(), row["id"]))

    async def snapshot(self, with_reachability=True):
        devices, groups = await asyncio.gather(self.devices(with_reachability), self.groups())
        for device in devices:
            device["groups"] = sorted(group["name"] for group in groups if device["id"] in group["members"])
        return {"devices": devices, "groups": groups}

    async def device_list(self):
        snapshot = await self.snapshot()
        return [public_device(row) for row in snapshot["devices"]]

    async def device_status(self, query):
        rows = await self.device_list()
        return unique(rows, mac_address(query) or query, lambda row: (
            row["id"], row["name"], row["mac"], row["address"],
        ))

    async def feature_target(self, query):
        inventory = await self.devices(with_reachability=False)
        target = unique(inventory, mac_address(query) or query,
                        lambda row: (row["id"], row["name"], row["mac"], row["entityId"]))
        if not target["endpoint"]:
            raise Problem("Alexa did not return an endpoint for this device.")
        return target["id"], (await self.endpoint_features([target["id"]])).get(target["id"], [])

    async def feature_list(self, query):
        from echo_controls import public_media

        _, features = await self.feature_target(query)
        return [{"name": row["name"], "instance": row.get("instance"),
                 "operations": [op["name"] for op in row.get("operations") or []],
                 "properties": public_media(row.get("properties") or [])} for row in features]

    async def apply_feature(self, query, name, operation, instance, raw):
        endpoint, features = await self.feature_target(query)
        found = [feature for feature in features if feature["name"].casefold() == name.casefold()
                 and (not instance or feature.get("instance") == instance)]
        if len(found) != 1:
            raise Problem("Choose one advertised feature and its instance from endpoint features.")
        feature, = found
        offered = unique(feature.get("operations") or [], operation, lambda op: (op["name"],))
        try:
            payload = json.loads(raw)
            if payload is not None and not isinstance(payload, dict):
                raise ValueError()
        except (TypeError, ValueError):
            raise Problem("Use a JSON object for the feature arguments.") from None
        await self.apply_endpoint_operation(endpoint, feature, offered, payload)
        return {"changed": True}

    async def apply_endpoint_operation(self, endpoint, feature, operation, payload=None):
        self.api._http_wrapper._csrf_cookie = await self.csrf_token(self.root.join(URL(GRAPHQL)))
        try:
            if payload is None:
                await self.api._feature_handler.set_feature(endpoint, feature["name"], operation["name"], instance=feature.get("instance"))
            else:
                await self.api._feature_handler.set_feature(endpoint, feature["name"], operation["name"],
                                                            command_payload=payload, instance=feature.get("instance"))
        except CannotSetFeature as error:
            reason = str(error).split(": ", 1)[1] if ": " in str(error) else ""
            raise Problem("Amazon rejected the requested device control"
                          + (f": {reason}" if reason and "Malformed" not in str(error) else ".")) from None

    async def set_power(self, query, on):
        devices = await self.devices(with_reachability=False)
        target = unique(devices, mac_address(query) or query, lambda row: (
            row["id"], row["name"], row["mac"], row["entityId"],
        ))
        if not target["endpoint"]:
            raise Problem("Amazon did not provide a device ID for power control.")
        features = (await self.endpoint_features([target["id"]])).get(target["id"], [])
        operation = "turnOn" if on else "turnOff"
        matches = [(feature, item) for feature in features if feature.get("name", "").casefold() == "power"
                   for item in (feature.get("operations") or [])
                   if item.get("name", "").casefold() == operation.casefold()]
        if len(matches) != 1:
            raise Problem("Alexa did not report one matching power control for this device.")
        feature, selected = matches[0]
        await self.apply_endpoint_operation(target["id"], feature, selected)
        return {"changed": True}

    async def change_group(self, group_query, device_query, add):
        groups, devices = await asyncio.gather(self.groups(), self.devices(with_reachability=False))
        group = unique(groups, group_query, lambda row: (row["id"], row["name"]))
        device = unique(devices, mac_address(device_query) or device_query, lambda row: (row["id"], row["name"], row["mac"]))
        if not device["endpoint"]:
            raise Problem("Amazon did not provide the ID needed to change this device's groups.")
        current = group["members"]
        member = device["id"]
        if (member in current) == add:
            return {"changed": False, "group": group["name"], "device": device["name"]}
        expected = current + [member] if add else [id for id in current if id != member]
        result = await self.request("POST", GRAPHQL, body={"query": GROUP_MEMBERS, "variables": {
            "deviceGroupId": group["id"], "memberDeviceIds": expected,
        }}, write=True)
        try:
            if result["data"]["updateDeviceGroup"]["deviceGroup"]["id"] != group["id"]:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise Problem("Amazon did not confirm the group change.") from None
        for delay in (0, 1, 2):
            if delay:
                await asyncio.sleep(delay)
            updated = await self.groups()
            if any(row["id"] == group["id"] and set(row["members"]) == set(expected) for row in updated):
                return {"changed": True, "group": group["name"], "device": device["name"]}
        raise Problem("Amazon accepted the group change, but the full membership could not be verified.")

    async def edit_group(self, query, action, name=None):
        groups = await self.groups()
        if action == "create":
            name = query
            if any(group["name"].casefold() == name.casefold() for group in groups):
                raise Problem("Alexa already has a group with that name. Choose a different name.")
            operation, input_type, result_field = "createDeviceGroup", "CreateDeviceGroupInput!", "deviceGroup { id }"
            values = {"friendlyName": name, "memberDeviceIds": []}
        else:
            target = unique(groups, query, lambda row: (row["name"], row["id"]))
            id = target["id"]
            values = {"deviceGroupId": id}
            if action == "delete":
                if (target["members"] or target["children"] or any(id in row["children"] for row in groups)
                        or await self.referenced_by_routine(target)):
                    raise Problem("Detach this group from its members, parent groups and routines first.")
                operation, input_type, result_field = "deleteDeviceGroup", "DeleteDeviceGroupInput!", "deviceGroupId"
            else:
                if name == target["name"]:
                    return {"changed": False}
                if any(row["id"] != id and row["name"].casefold() == name.casefold() for row in groups):
                    raise Problem("Another Alexa group already uses that name.")
                operation, input_type, result_field = "updateDeviceGroup", "UpdateDeviceGroupInput!", "deviceGroup { id }"
                values["friendlyName"] = name
        reply = await self.request("POST", GRAPHQL, write=True, body={
            "query": f"mutation Group($input: {input_type}) {{ {operation}({operation}Input: $input) {{ {result_field} }} }}",
            "variables": {"input": values},
        })
        try:
            result = reply["data"][operation]
            confirmed = result["deviceGroupId"] if action == "delete" else result["deviceGroup"]["id"]
            if not isinstance(confirmed, str) or not confirmed or (action != "create" and confirmed != id):
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise Problem("Amazon did not confirm the requested Alexa group change.") from None
        for delay in (0, 1, 2):
            if delay:
                await asyncio.sleep(delay)
            current = [row for row in await self.groups() if row["id"] == confirmed]
            if action == "delete" and not current:
                return {"changed": True}
            if action != "delete" and len(current) == 1 and current[0]["name"] == name:
                return {"changed": True}
        raise Problem("Alexa accepted the group change, but the group list has not confirmed it yet.")

    async def discover(self):
        await self.request("POST", "/api/phoenix/discovery", write=True, response_json=False)
        return {"started": True}

    async def forget_stale(self, id, mac):
        inventory = await self.snapshot()
        devices = [row for row in inventory["devices"] if row["mac"] == mac and mac_address(mac) == mac]
        stale = next((row for row in devices if row["id"] == id), None)
        active = [row for row in devices if row["cloud"] == "online"]
        if not stale or not stale["endpoint"] or stale["cloud"] != "offline" or len(active) != 1 or stale["groups"]:
            return {"changed": False, "detail": "The entry no longer meets the conditions for safe duplicate removal."}
        if await self.referenced_by_routine(stale):
            return {"changed": False, "detail": "An Alexa routine refers to this device. Review it before removing the duplicate."}
        await self.forget_endpoint(id)
        return {"changed": True}

    async def referenced_by_routine(self, target):
        routines = await self.request("GET", "/api/behaviors/v2/automations")
        list_of_objects(routines, {"automationId": str}, "Alexa routine list")
        references = json.dumps(routines).casefold()
        keys = (target["id"], target.get("entityId"), target.get("applianceId"),
                target["id"].removeprefix("amzn1.alexa.endpoint."))
        return any(key and key.casefold() in references for key in keys)

    async def forget_endpoint(self, id):
        result = await self.request("POST", GRAPHQL, body={"query": FORGET, "variables": {
            "input": {"endpointId": id},
        }}, write=True)
        try:
            if result["data"]["forgetEndpoint"]["endpointId"] != id:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise Problem("Amazon did not confirm device removal.") from None

    async def remove_device(self, query):
        snapshot = await self.snapshot(with_reachability=False)
        target = unique(snapshot["devices"], mac_address(query) or query, lambda row: (row["id"], row["mac"]))
        if not target["endpoint"] or not (target["applianceId"] or target["linkedAppliance"]):
            raise Problem("Alexa did not identify this as a removable smart-home device.")
        if target["groups"] or await self.referenced_by_routine(target):
            raise Problem("Remove this device from its Alexa groups and routines first.")
        await self.forget_endpoint(target["id"])
        for delay in (0, 1, 2):
            if delay:
                await asyncio.sleep(delay)
            if not any(row["endpointId"] == target["id"] for row in await self.endpoints()):
                return {"changed": True}
        raise Problem("Amazon accepted removal, but the device still appears in Alexa.")

    async def set_enablement(self, query, enabled):
        devices = await self.devices(with_reachability=False)
        target = unique(devices, mac_address(query) or query, lambda row: (row["id"], row["name"], row["mac"]))
        if not target["endpoint"]:
            raise Problem("Alexa did not provide the ID needed to change device enablement.")
        state = "ENABLED" if enabled else "DISABLED_BY_CUSTOMER"
        if target.get("enablement") == state:
            return {"changed": False}
        result = await self.request("POST", GRAPHQL, write=True, body={
            "query": "mutation AlexaEnablement($input: SetEndpointEnablementInput!) { "
                     "setEndpointEnablement(input: $input) { endpoint { id enablement } error { __typename } } }",
            "variables": {"input": {"endpointId": target["id"], "enablement": state}},
        })
        try:
            current = result["data"]["setEndpointEnablement"]
            if current.get("error") or current["endpoint"]["id"] != target["id"] or current["endpoint"]["enablement"] != state:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise Problem("Amazon did not confirm the requested device enablement.") from None
        return {"changed": True}


    async def rename(self, query, name):
        devices = await self.devices(with_reachability=False)
        target = unique(devices, mac_address(query) or query, lambda row: (
            row["id"], row["name"], row["mac"], row["entityId"],
        ))
        if not target["endpoint"]:
            raise Problem("Alexa did not provide the ID needed to rename that device.")
        endpoint_id = target["id"]
        if target["name"] == name:
            return {"changed": False, "name": name, "mac": target["mac"]}
        data = await self.request("POST", GRAPHQL, body={"query": RENAME, "variables": {
            "input": {"endpointId": endpoint_id, "friendlyName": name},
        }}, write=True)
        try:
            renamed = data["data"]["setEndpointFriendlyName"]["endpoint"]
            if renamed["id"] != endpoint_id or renamed["friendlyName"] != name:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise Problem("Amazon did not confirm the new name.") from None
        for delay in (0, 1, 2):
            if delay:
                await asyncio.sleep(delay)
            current = await self.endpoints()
            if any(row["endpointId"] == endpoint_id and text_field(row, "friendlyNameObject") == name for row in current):
                return {"changed": True, "name": name, "mac": target["mac"]}
        raise Problem("Amazon accepted the rename, but the device list has not confirmed it yet.")


def device_row(entity, endpoint):
    entity = entity or {}
    availability = entity.get("availability")
    serial = text_field(endpoint, "serialNumber")
    manufacturer = text_field(endpoint, "manufacturer")
    model = text_field(endpoint, "model")
    hardware_key = ""
    if isinstance(serial, str) and re.fullmatch(r"[a-zA-Z0-9_.:-]{8,128}", serial) and manufacturer and model:
        hardware_key = json.dumps([manufacturer.casefold(), model.casefold(), serial.casefold()])
    return {
        "id": endpoint.get("endpointId") or entity["id"],
        "entityId": entity.get("id") or entity_id(endpoint) or "",
        "endpoint": bool(endpoint),
        "enablement": endpoint.get("enablement"),
        "name": text_field(endpoint, "friendlyNameObject") or entity.get("displayName") or "(unnamed device)",
        "mac": mac_from_entity(entity),
        "model": model,
        "category": device_category(endpoint),
        "hardwareKey": hardware_key,
        "applianceId": (endpoint.get("legacyAppliance") or {}).get("applianceId"),
        "linkedAppliance": bool(entity),
        "cloud": "unknown",
        "availability": availability if availability in ("AVAILABLE", "UNAVAILABLE") else "UNKNOWN",
    }


def public_device(row):
    result = {key: row[key] for key in ("id", "name", "cloud", "availability", "model", "groups")}
    result["category"] = row.get("category")
    result.update(mac=row["mac"] or None, local="unknown", address=None, network=None, lastSeen=None)
    if "power" in row:
        result["power"] = row["power"]
    return result
