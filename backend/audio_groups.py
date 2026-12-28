"""Manage Amazon multiroom music groups."""

import asyncio

from echo_controls import field, path_part
from smart_home import Problem, list_of_objects, unique

MUSIC_GROUP = "A3C9PE6TNYLTCH"
GROUPS = "/api/wholeHomeAudio/v1/groups"
EDIT_GROUPS = "/api/wholeHomeAudio/v2/groups"


def public_group(row):
    members = list_of_objects(field(row, "members", list), {"dsn": str, "deviceType": str}, "speaker group members")
    return {"id": row["id"], "name": row["name"], "spaceId": row.get("spaceId"), "members": [
        {"id": member["dsn"], "type": member["deviceType"], "channel": member.get("speakerChannel")}
        for member in members]}


def member_ids(row):
    return {item["id"] for item in public_group(row)["members"]}


class AudioGroups:
    def __init__(self, home):
        self.home = home

    async def groups(self):
        value = field(await self.home.request("GET", GROUPS), "groups", list)
        groups = list_of_objects(value, {"id": str, "name": str, "clusterType": str}, "audio group list")
        return [row for row in groups if row["clusterType"] == MUSIC_GROUP]

    async def speakers(self):
        data = await self.home.request("GET", "/api/wholeHomeAudio/v1/devices?showTuple=true&clusterType=cluster")
        return list_of_objects(field(data, "deviceList", list), {"dsn": str, "deviceType": str, "name": str}, "speaker group candidates")

    async def read(self, action):
        if action == "list":
            return [public_group(row) for row in await self.groups()]
        return [{"id": row["dsn"], "name": row["name"], "type": row["deviceType"]} for row in await self.speakers()]

    async def members(self, values):
        available = await self.speakers()
        rows = [unique(available, value, lambda row: (row["name"], row["dsn"])) for value in values]
        if not 2 <= len(rows) <= 10 or len({row["dsn"] for row in rows}) != len(rows):
            raise Problem("Choose two to ten different compatible speakers.")
        return [{"dsn": row["dsn"], "deviceType": row["deviceType"], "speakerChannel": "ALL"} for row in rows]

    async def change(self, selection, action, *values):
        existing = await self.groups()
        selected = None if action == "create" else unique(existing, selection, lambda row: (row["name"], row["id"]))
        if selected and selected["id"] == "new-group-draft":
            raise Problem("That group is still a draft. Choose a saved audio group.")
        if action == "delete":
            id = selected["id"]
            public_group(selected)
            await self.home.request("DELETE", f"/api/lemur/tail/{path_part(id)}", write=True, response_json=False, body={
                **{key: selected[key] for key in ("id", "name", "members", "clusterType")},
                "requestContext": {"platform": "APP", "category": None, "ingressMetadata": {}},
            })
            return await self.confirm(action, id, None, set())
        if action == "create":
            name, id = selection, None
            room_name, *devices = values
            room = unique(await self.home.groups(), room_name, lambda row: (row["name"], row["id"]))
            space = room["id"].rsplit(".", 1)[-1]
            if not room["id"].startswith("amzn1.alexa.endpointGroup.") or not 1 <= len(space) <= 50:
                raise Problem("Alexa did not provide the room ID needed by the audio service.")
            members = await self.members(devices)
        else:
            id, space = selected["id"], selected.get("spaceId")
            if not isinstance(space, str) or not space:
                raise Problem("Alexa did not report the room for this audio group.")
            name = values[0] if action == "rename" else selected["name"]
            public_group(selected)
            members = selected["members"] if action == "rename" else await self.members(values)
            if name == selected["name"] and {row["dsn"] for row in members} == member_ids(selected):
                return {"changed": False}
        if any(row["id"] != id and row["name"].casefold() == name.casefold() for row in existing):
            raise Problem("Another Alexa speaker group already uses that name.")
        payload = {"groupType": MUSIC_GROUP, "groupId": id, "name": name, "spaceId": space,
                   "device3PDASelected": False, "members": members}
        method = "POST" if not id else "PUT"
        path = EDIT_GROUPS if not id else f"{EDIT_GROUPS}/{path_part(id)}"
        await self.home.request(method, path, body=payload, write=True, response_json=False)
        return await self.confirm(action, id, name, {row["dsn"] for row in members}, {row["id"] for row in existing})

    async def confirm(self, action, id, name, members, prior=None):
        for delay in (0, 1, 2):
            if delay:
                await asyncio.sleep(delay)
            current = await self.groups()
            if action == "delete" and all(row["id"] != id for row in current):
                return {"changed": True}
            rows = [row for row in current if row["name"] == name and
                    (row["id"] == id if id else row["id"] not in (prior or set()))]
            if len(rows) == 1 and member_ids(rows[0]) == members:
                return {"changed": True, "id": rows[0]["id"]}
        raise Problem("Alexa accepted the speaker group change, but the list has not confirmed it yet.")
