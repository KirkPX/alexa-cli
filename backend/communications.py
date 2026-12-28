"""Manage Alexa communications for the signed-in account."""

from datetime import datetime, timezone
from uuid import uuid4

from yarl import URL

from echo_controls import field, path_part, query
from smart_home import Problem, list_of_objects, unique


class Communications:
    def __init__(self, home):
        self.home = home
        self.root = URL.build(scheme="https", host=f"alexa-comms-mobile-service.amazon.{home.api._session_state_data.domain}")

    async def request(self, method, path, body=None, *, write=False):
        api = self.home.api
        cookies = api._http_wrapper._load_website_cookies(api._session_state_data.language)
        self.home.http.cookie_jar.update_cookies(cookies, response_url=self.root)
        url = self.root.join(URL(path))
        if url.origin() != self.root.origin():
            raise Problem("The communications request must stay on the Amazon account host.")
        headers = {"Accept": "application/json"}
        if write:
            headers["csrf"] = await self.home.csrf_token(self.home.root)
        return await self.home._send(method, url, body, headers, not write)

    async def identities(self):
        rows = list_of_objects(await self.request("GET", "/accounts"), {"commsId": str}, "communications identities")
        return rows

    async def account(self, selected):
        rows = await self.identities()
        if selected:
            return unique(rows, selected, lambda row: (row["commsId"], row.get("displayName")))["commsId"]
        if len(rows) != 1:
            raise Problem("Use --identity with an ID from alexa comms identities.")
        return rows[0]["commsId"]

    async def conversations(self, owner):
        path = query(f"/users/{path_part(owner)}/conversations", latest="true", includeHomegroup="true",
                     unread="false", includeUserName="true", modifiedSinceDate="1970-01-01T00:00:00.000Z")
        data = await self.request("GET", path)
        records = data.get("conversations") if isinstance(data, dict) else data
        return list_of_objects(records, {"conversationId": str}, "Alexa conversations")

    async def contacts(self, owner):
        path = f"/users/{path_part(owner)}/contacts"
        data = await self.request("GET", path)
        rows = data.get("contacts") if isinstance(data, dict) else data
        return list_of_objects(rows, {}, "Alexa contacts")

    @staticmethod
    def contact_name(row):
        for key in ("name", "displayName", "fullName"):
            if isinstance(row.get(key), str) and row[key].strip():
                return row[key].strip()
        return " ".join(row[key].strip() for key in ("firstName", "lastName") if isinstance(row.get(key), str)).strip()

    async def read(self, action, selected=""):
        if action == "household":
            body = await self.home.request("GET", "/api/household")
            rows = list_of_objects(field(body, "accounts", list), {"id": str, "firstName": str}, "Alexa household")
            return [{"id": row["id"], "name": row["firstName"], "role": row.get("role")} for row in rows]
        if action == "identities":
            return [{"id": row["commsId"], "name": row.get("displayName")} for row in await self.identities()]
        owner = await self.account(selected)
        if action == "contacts":
            return [{"id": row.get("contactId", row.get("id")), "name": self.contact_name(row)}
                    for row in await self.contacts(owner)]
        if action == "conversations":
            return [{"id": row["conversationId"], "name": row.get("name"), "lastMessageId": row.get("lastMessageId")}
                    for row in await self.conversations(owner)]
        raise Problem("Unknown Alexa communications read.")

    async def change(self, target, action, selected, text=""):
        owner = await self.account(selected)
        row = unique(await self.conversations(owner), target, lambda item: (item["conversationId"],))
        id = row["conversationId"]
        path = f"/users/{path_part(owner)}/conversations/{path_part(id)}"
        if action == "send":
            if not text.strip():
                raise Problem("Enter a message to send.")
            payload = [{"conversationId": id, "clientMessageId": str(uuid4()), "messageId": 0.001,
                        "time": datetime.now(timezone.utc).isoformat(), "sender": owner, "type": "message/text",
                        "payload": {"text": text}, "status": 1}]
            await self.request("POST", f"{path}/messages", payload, write=True)
        elif action == "delete":
            last_id = row.get("lastMessageId")
            if last_id is None and isinstance(row.get("lastMessage"), dict):
                last_id = row["lastMessage"].get("messageId")
            if type(last_id) not in {str, int, float} or last_id == "":
                raise Problem("Alexa did not provide the latest message ID for this conversation.")
            await self.request("DELETE", query(path, lastMessageId=last_id), write=True)
        else:
            raise Problem("Unknown Alexa communications change.")
        return {"changed": True}
