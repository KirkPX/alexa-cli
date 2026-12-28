"""Read linked calendars and manage versioned custom Alexa lists."""

from datetime import datetime
import json

from aioamazondevices.const.http import REFRESH_ACCESS_TOKEN
from yarl import URL

from echo_controls import field, path_part, public_media, query
from routines import timestamp
from smart_home import READ_REQUEST, Problem, list_of_objects, unique

MARKETS = {
    "com": "ATVPDKIKX0DER", "co.uk": "A1F83G8C2ARO7P", "de": "A1PA6795UKMFR9",
    "in": "A21TJRUUN4KGV", "co.jp": "A1VC38T7YXB528", "com.au": "A39IBJ37TRP1C6",
    "ca": "A2EUQ1WTGCTBG2", "fr": "A13V1IB3VIYZZH", "it": "APJ6JRA9NG5V4",
    "es": "A1RKKUPIHCS9HS", "com.mx": "A1AM78C64UM0Y8", "com.br": "A2Q3Y263D00KWC",
}


class Calendars:
    def __init__(self, home):
        self.home = home

    async def read(self, action, *values):
        rq = self.home.request
        if action == "accounts":
            identity = field(await rq("GET", "/api/users/me"), "id", str)
            rows = await rq("GET", query("/api/calendar/accounts", customerId=identity, personalized="true",
                                         thirdPartyRefreshRequired="false", writePreferencesRequired="true"))
            return public_media(list_of_objects(field(rows, "accountList", list), {}, "calendar accounts"))
        start, end = (datetime.fromisoformat(timestamp(value)) for value in values)
        if end <= start:
            raise Problem("The calendar end date must be after the start date.")
        params = {"pagingBackward": "false", "pageSize": "250"}
        if action == "events":
            id = field(await rq("GET", "/api/users/me"), "id", str)
            path, key = f"/api/calendar/events/getEvents/{path_part(id)}", "events"
            params.update({"startDateTime": int(start.timestamp() * 1000), "endDateTime": int(end.timestamp() * 1000),
                           "includeMetadata": "true"})
        elif action == "schedule":
            path, key = "/api/calendar/events/getSchedule", "scheduleItemList"
            params.update({"startDateTime": start.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                           "endDateTime": end.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                           "includeAccountMetadata": "true", "maxTimeOffsetFromRealTimeData": "1800"})
        else:
            raise Problem("Unknown calendar read.")
        values, seen = [], set()
        for _ in range(20):
            result = await rq("GET", query(path, **params))
            values.extend(list_of_objects(field(result, key, list), {}, "calendar events"))
            cursor = result.get("paginationToken")
            if cursor in ("", None):
                return public_media(values)
            if not isinstance(cursor, str) or cursor in seen:
                break
            seen.add(cursor)
            params["paginationToken"] = cursor
        raise Problem("Amazon did not return every page of the calendar.")


class Lists:
    def __init__(self, home):
        self.home = home
        self.token = None

    async def request(self, method, path, data=None, *, response_json=True):
        api = self.home.api
        state = api._session_state_data
        market = MARKETS.get(state.domain)
        if not market:
            raise Problem("The Alexa list API does not have a known marketplace for this account.")
        if self.token is None:
            ok, result = await api._http_wrapper.refresh_data(REFRESH_ACCESS_TOKEN)
            self.token = field(result, "access_token", str) if ok else None
            if not self.token:
                raise Problem("Amazon did not authorize Alexa lists.")
        url = state.retail_site_url.join(URL("/alexashoppinglists/api/v2/lists" + path))
        locale = state.language.replace("-", "_")
        headers = {"Accept": "application/json", "x-amz-access-token": self.token, "x-amzn-as-metadata": json.dumps({
            "requestType": "ALEXA_APP", "applicationName": "AlexaApp",
            "localeInfo": {"marketplaceId": locale.split("_")[-1], "localeId": locale, "marketplaceObfuscatedId": market},
        })}
        scope = READ_REQUEST.set(path.endswith("/fetch"))
        try:
            return await self.home._send(method, url, data, headers, response_json)
        finally:
            READ_REQUEST.reset(scope)

    async def change(self, target, action, name=None):
        if action == "create":
            result = await self.request("POST", "", {"listName": target,
                                        "listAttributesToAggregate": [{"type": "totalActiveItemsCount"}]})
            id = field(field(result, "listInfo", dict), "listId", str)
            return {"changed": True, "id": id}
        result = await self.request("POST", "/fetch", {"listOwnershipType": "OWNED_AND_SHARED_LISTS"})
        rows = list_of_objects(field(result, "listInfoList", list), {"listId": str, "listType": str}, "Alexa lists")
        selected = unique(rows, target, lambda row: (row["listId"], row.get("listName")))
        if selected["listType"] != "CUSTOM":
            raise Problem("Choose a custom Alexa list. This command protects built-in shopping and to-do lists.")
        base = f"/{path_part(selected['listId'])}"
        current = field(await self.request("POST", f"{base}/fetch", {}), "listInfo", dict)
        version = current.get("version")
        if type(version) not in {int, str} or version == "" or current.get("listId") != selected["listId"]:
            raise Problem("Alexa did not return a current version for the selected list.")
        versioned = query(base, version=version)
        if action == "delete":
            await self.request("DELETE", versioned, response_json=False)
        else:
            key, value = ("listName", name) if action == "rename" else ("listStatus", "ARCHIVED" if action == "archive" else "ACTIVE")
            if current.get(key) == value:
                return {"changed": False}
            await self.request("PUT", versioned, {"listAttributesToUpdate": [{"type": key, "value": value}]}, response_json=False)
        return {"changed": True}
