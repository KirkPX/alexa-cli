"""Read Alexa media catalogs and manage specific media services."""

import base64
from datetime import datetime, timedelta, timezone
import json
import re

from aiohttp import ClientSession, ClientTimeout, DummyCookieJar
from aioamazondevices.const.http import CSRF_A2Z
from yarl import URL

from amazon_api import AmazonGateway
from echo_controls import EchoControls, field, integer, path_part, public_media, query
from smart_home import READ_REQUEST, Problem, list_of_objects, unique


class MediaTools:
    def __init__(self, home):
        self.home = home

    async def read(self, action, *args):
        rq = self.home.request
        if action == "providers":
            data = await rq("GET", "/api/behaviors/entities?skillId=amzn1.ask.1p.music")
            rows = list_of_objects(data, {"id": str, "displayName": str}, "Alexa music providers")
            return [{"id": row["id"], "name": row["displayName"], "availability": row.get("availability")} for row in rows]
        if action == "skills":
            data = await rq("GET", "/api/behaviors/v2/skills")
            rows = list_of_objects(data, {"id": str, "friendlyName": str, "enabled": bool}, "Alexa skills")
            return [{"id": row["id"], "name": row["friendlyName"], "enabled": row["enabled"],
                     "requiresAccountLinking": row.get("requiresAccountLinking")} for row in rows]
        if action == "iheart-search":
            phrase, = args
            data = await self.public_directory("https://us.api.iheart.com/api/v3/search/all", {"keywords": phrase}, "iHeartRadio")
            rows = list_of_objects(field(field(data, "results", dict), "stations", list), {"name": str}, "iHeartRadio stations")
            return [{"id": row["id"], "name": row["name"]} for row in rows if type(row.get("id")) in (str, int)]
        if action == "radio-search":
            phrase, = args
            user = await rq("GET", "/api/users/me")
            if not isinstance(user, dict) or not isinstance(user.get("id"), str) or not user["id"]:
                raise Problem("Amazon did not report the music owner for radio search.")
            path = query("/api/tunein/search", query=phrase, mediaOwnerCustomerId=user["id"]).replace("&", ";")
            try:
                result = await rq("GET", path)
            except Problem as error:
                if error.status != 404:
                    raise
                return await self.tunein_directory(phrase)
            if not isinstance(result, (list, dict)):
                raise Problem("Amazon returned unexpected radio search results.")
            return public_media(result)
        raise Problem("Unknown Alexa media read.")

    @staticmethod
    async def public_directory(url, params, name):
        # The public radio catalog works without Amazon cookies or an account token.
        async with ClientSession(timeout=ClientTimeout(total=8), cookie_jar=DummyCookieJar()) as http:
            async with http.get(url, params=params, allow_redirects=False) as reply:
                if reply.status != 200:
                    raise Problem(f"{name} could not search its public radio catalog.", reply.status)
                try:
                    return await reply.json(content_type=None)
                except (TypeError, ValueError):
                    raise Problem(f"{name} returned an unreadable station list.") from None

    async def tunein_directory(self, phrase):
        result = await self.public_directory("https://opml.radiotime.com/Search.ashx", {"query": phrase, "render": "json"}, "TuneIn")
        if field(field(result, "head", dict), "status", str) != "200":
            raise Problem("TuneIn did not return a radio station list.")
        rows = list_of_objects(field(result, "body", list), {}, "TuneIn results")
        return [{"id": row["guide_id"], "name": row["text"], "kind": "show" if row["guide_id"].startswith("p") else "station"}
                for row in rows if isinstance(row.get("guide_id"), str) and re.fullmatch(r"[sp][0-9]+", row["guide_id"])
                and isinstance(row.get("text"), str)]

    async def radio(self, device, kind, station):
        target = await EchoControls(self.home).target(device)
        if kind not in {"station", "show"} or not station.strip():
            raise Problem("Choose a station or show ID from radio search.")
        encoded = json.dumps([f"music/tuneIn/{kind}Id", station], separators=(",", ":")) + '|{"previousPageId":"TuneIn_SEARCH"}'
        token = base64.b64encode(base64.b64encode(encoded.encode())).decode()
        route = query("/api/entertainment/v1/player/queue", deviceSerialNumber=target["serialNumber"],
                      deviceType=target["deviceType"])
        await self.home.request("PUT", route, body={"contentToken": f"music:{token}"}, write=True, response_json=False)
        return {"changed": True}

    async def audiobook(self, device, phrase):
        row = await EchoControls(self.home).target(device)
        operation = {"type": "Alexa.Audible.Read", "operationPayload": json.dumps({
            "deviceType": row["deviceType"], "deviceSerialNumber": row["serialNumber"],
            "locale": self.home.api._session_state_data.language,
            "customerId": field(row, "deviceOwnerCustomerId", str), "searchPhrase": phrase,
        })}
        approved = await self.home.request("POST", "/api/behaviors/operation/validate", body=operation)
        if field(approved, "result", str) != "VALID" or not isinstance(approved.get("operationPayload"), (str, dict)):
            raise Problem("Amazon could not validate the requested audiobook.")
        sequence = {"@type": "com.amazon.alexa.behaviors.model.Sequence", "startNode": {
            "@type": "com.amazon.alexa.behaviors.model.OpaquePayloadOperationNode", "type": operation["type"],
            "operationPayload": approved["operationPayload"], "skillId": "amzn1.ask.skill.3b150b52-cedb-4792-a4b2-f656523a06f5",
        }}
        await self.home.request("POST", "/api/behaviors/preview", body={
            "behaviorId": "PREVIEW", "status": "ENABLED", "sequenceJson": json.dumps(sequence),
        }, write=True, response_json=False)
        return {"changed": True}

    async def skill(self, selection, state, stage):
        if stage not in {"live", "development"}:
            raise Problem("Choose the live or development skill stage.")
        catalog = await self.read("skills")
        matches = [row for row in catalog if selection.casefold() in {row["id"].casefold(), row["name"].casefold()}]
        if matches:
            target = unique(matches, selection, lambda row: (row["id"], row["name"]))
            if stage == "live" and target["enabled"] == state:
                return {"changed": False}
            if state and target["requiresAccountLinking"]:
                raise Problem("Link this skill to its provider account in Alexa before enabling it.")
            id = target["id"]
        elif re.fullmatch(r"amzn1\.ask\.skill\.[a-zA-Z0-9-]+", selection):
            id = selection
        else:
            raise Problem("Use a skill ID or exact name from alexa skill list.")
        path = query(f"/api/v1/skills/{path_part(id)}/stages/{stage}/enablement", caller="ecss", deviceType="app")
        await AmazonGateway(self.home).request("POST" if state else "DELETE", path, response_json=False)
        return {"changed": True}

    async def history(self, days, count):
        days = integer(days, 1, 30, "History days")
        count = integer(count, 1, 200, "History limit")
        api = self.home.api
        await api._history_handler._update_vocal_history_token()
        now = datetime.now(timezone.utc)
        url = api._session_state_data.retail_site_url.join(URL("/alexa-privacy/apd/rvh/customer-history-records-v2"))
        url = url.with_query(startTime=int((now - timedelta(days=days)).timestamp() * 1000), endTime=int(now.timestamp() * 1000))
        rows, cursor, seen = [], None, set()
        while len(rows) < count:
            scope = READ_REQUEST.set(True)
            try:
                _, reply = await api._http_wrapper.session_request(
                    "POST", url, {"previousRequestToken": cursor}, json_data=True,
                    extended_headers={CSRF_A2Z: api._history_handler._csrf_a2z_token},
                )
            finally:
                READ_REQUEST.reset(scope)
            data = await api._http_wrapper.response_to_json(reply, "voice history")
            for record in list_of_objects(field(data, "customerHistoryRecords", list), {"timestamp": int}, "voice history"):
                rows.append(public_media({key: record[key] for key in ("timestamp", "recordType", "activityStatus",
                                                                      "utteranceType", "voiceHistoryRecordItems") if key in record}))
            cursor = data.get("nextRequestToken")
            if cursor is None:
                break
            if not isinstance(cursor, str) or cursor in seen or len(seen) == 30:
                raise Problem("Amazon did not return a complete page of voice history.")
            seen.add(cursor)
        return rows[:count]
