# /// script
# requires-python = ">=3.13"
# dependencies = ["aioamazondevices==18.2.0", "filelock==3.20.3"]
# ///
"""Run one authorized Alexa request and return JSON to the CLI."""

import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from copy import deepcopy
import json
import logging
import math
import os
from pathlib import Path
import re
import sys
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from yarl import URL

from filelock import FileLock, Timeout as LockTimeout
from aiohttp import ClientError, ClientSession, ClientTimeout
from aioamazondevices.api import AmazonEchoApi
from aioamazondevices.const.http import REFRESH_ACCESS_TOKEN, REFRESH_AUTH_COOKIES
from aioamazondevices.exceptions import AmazonError, CannotAuthenticate, CannotConnect, CannotRetrieveData, CannotSetFeature, NoOnlineDevicesError
from aioamazondevices.structures import AmazonDropInStatus, AmazonMediaControls, AmazonSaveDataConfig


from smart_home import READ_REQUEST, Problem, SessionRejected, SmartHome, retry_delay
from echo_controls import EchoControls
from routines import Routines
from alerts import Alerts
from audio_groups import AudioGroups
from media_tools import MediaTools
from communications import Communications
from events import collect
from account_tools import Calendars, Lists


COOKIE_RENEWAL_INTERVAL = 4 * 24 * 60 * 60
TOKEN_EXPIRY_MARGIN = 60
AUTH_RETRY_DELAY = 60
READ_OPERATIONS = frozenset({"device", "devices", "features", "routines", "lists", "list-items",
                             "whoami", "groups", "home-snapshot", "smart-devices", "smart-status",
                             "echo-list", "echo-read", "routine-list", "routine-show", "routine-catalog",
                             "alert-list", "alert-device", "speaker-groups-read", "media-read", "comms-state", "comms-read", "voice-history",
                             "endpoint-features", "events", "calendar-read", "scenes"})


@dataclass
class AuthTraffic:
    sign_ins: int = 0
    token_requests: int = 0
    registrations: int = 0
    change_sent: bool = False
    registration: dict | None = None


AUTH_TRAFFIC = ContextVar("alexa_auth_traffic", default=None)


class SignInRequired(Problem):
    pass


class CachedAccessUnavailable(SignInRequired, CannotRetrieveData):
    """Let the SDK skip optional data that needs an access token."""


class SessionSaveFailed(Problem):
    pass


async def check_request(request, handler):
    if request.url.scheme != "https" or not re.fullmatch(
        r"(?:[a-z0-9-]+\.)*amazon\.(?:com(?:\.[a-z]{2})?|co\.[a-z]{2}|[a-z]{2})|api\.(?:(?:eu|fe)\.)?amazonalexa\.com",
        request.url.host or "",
    ):
        raise Problem("Amazon returned an unexpected connection address.")
    if request.url.path == "/ap/signin" and request.url.query.get("language", "en-US") != "en-US":
        raise Problem("Amazon requires an additional sign-in check. Complete it on Amazon before retrying.")
    path = request.url.path
    token = request.url.host == "api.amazon.com" and path == "/auth/token"
    register = request.url.host == "api.amazon.com" and path == "/auth/register"
    sign_in = register or path.startswith("/ap/")
    capabilities = path == "/v1/devices/@self/capabilities"
    read_request = request.method in {"GET", "HEAD"} or READ_REQUEST.get()
    traffic = AUTH_TRAFFIC.get()
    for attempt in range(2):
        if traffic and token:
            traffic.token_requests += 1
        if traffic and sign_in:
            traffic.sign_ins += 1
        if traffic and capabilities:
            traffic.registrations += 1
        response = await handler(request)
        if token and 300 <= response.status < 400:
            response.close()
            raise Problem("Amazon redirected the session renewal request.")
        sign_in_redirect = (not sign_in and 300 <= response.status < 400
                            and urlsplit(response.headers.get("Location", "")).path == "/ap/signin")
        if (response.status == 401 and not sign_in) or (token and response.status == 403) or sign_in_redirect:
            response.close()
            bearer = not token and any(header in request.headers for header in ("Authorization", "x-amz-access-token"))
            raise SessionRejected(bearer, at_refresh=token)
        if token and response.status == 400:
            try:
                rejected = (await response.json(content_type=None)).get("error") in ("invalid_grant", "invalid_token")
            except (AttributeError, TypeError, ValueError):
                rejected = False
            if rejected:
                response.close()
                raise SessionRejected(at_refresh=True)
        if response.status == 403 and not (sign_in or capabilities):
            response.close()
            raise Problem("Amazon refused access to the Alexa request.", 403)
        if traffic and register and response.status == 200:
            try:
                traffic.registration = (await response.json(content_type=None))["response"]["success"]["tokens"]
            except (KeyError, TypeError, ValueError):
                pass
        if traffic and not (read_request or token or sign_in or capabilities) and 200 <= response.status < 300:
            traffic.change_sent = True
        if response.status not in {429, 500, 502, 503, 504}:
            return response
        status = response.status
        wait = retry_delay(response.headers.get("Retry-After"))
        response.close()
        if (not read_request and status != 429) or attempt or wait >= 20:
            message = f"Amazon did not confirm the Alexa request (HTTP {status})."
            if not read_request and status != 429:
                message += " Check Alexa before repeating the request."
            if status == 429 and wait > 0:
                message += f" Wait at least {math.ceil(wait)} seconds before trying again."
            error = Problem(message, status)
            if status == 429:
                error.retry_after = wait
            raise error
        emit({"retry": {"status": status, "delayMs": round(wait * 1000)}})
        await asyncio.sleep(wait)


def emit(value):
    print(json.dumps(value, ensure_ascii=True), flush=True)


def session_data(serialized):
    try:
        data = json.loads(serialized)
        if not isinstance(data["device_info"]["device_serial_number"], str):
            raise ValueError
        return data
    except (KeyError, TypeError, ValueError):
        raise Problem("The saved Amazon session is not valid.") from None


def one(items, query, keys):
    normalized = query.strip().casefold()
    matches = [item for item in items if normalized in {
        value.casefold() for value in keys(item) if isinstance(value, str)
    }]
    if len(matches) != 1:
        raise Problem("The target matched several entries. Use its ID." if matches else
                      "The target was not found. List the entries and use the name or ID shown.")
    return matches[0]


def describe_device(device):
    if not isinstance(device.account_name, str) or not isinstance(device.serial_number, str) or type(device.online) is not bool:
        raise Problem("Alexa returned a device with an unexpected name, serial number or online status.")
    return {"name": device.account_name, "id": device.serial_number, "online": device.online,
            "model": device.model, "family": device.device_family}


async def device_inventory(api):
    try:
        return await api.get_devices_data()
    except NoOnlineDevicesError:
        # The pinned SDK has already read the device list when no device is online.
        return api._device_handler.devices


async def perform(api, request):
    op, args = request["op"], request.get("args", [])
    if op == "devices":
        return [describe_device(item) for item in (await device_inventory(api)).values()]
    if op == "routines":
        await api.update_routines()
        routines = api.routines
        if not isinstance(routines, list) or not all(isinstance(name, str) for name in routines):
            raise Problem("Alexa returned an unexpected routine list.")
        return [{"name": name} for name in routines]
    if op.startswith("list"):
        if op in {"lists", "list-items"}:
            await api._todo_handler.update_lists()
        else:
            await device_inventory(api)
        lists = api.todo_lists
        if op == "lists":
            return [{"name": it.name, "id": it.id, "type": it.list_type} for it in lists]
        selected = one(lists, args[0], lambda it: (it.name, it.id))
        if op == "list-add":
            await api.add_todo_list_item(selected.id, args[1])
            return None
        items = list((await api.get_todo_list_items(selected.id)).values())
        if op == "list-items":
            return [{"name": it.name, "id": it.id, "status": it.status} for it in items]
        item = one(items, args[1], lambda it: (it.name, it.id))
        if op == "list-remove":
            await api.delete_todo_list_item(selected.id, item.id, item.version)
        elif op == "list-rename":
            await api.rename_todo_list_item(selected.id, item.id, args[2], item.version)
        elif op == "list-check":
            checked = args[2] == "done"
            if (item.status == "COMPLETE") == checked:
                return {"changed": False}
            await api.set_todo_list_item_checked_status(selected.id, item.id, checked, item.version)
        else:
            raise Problem("Unknown list action.")
        return None
    if op in {"device", "features"}:
        # These commands use endpoint data, without refreshing routines, lists or media providers.
        handler = api._device_handler
        await handler.update_devices()
        api._sensor_handler.full_sensor_sync(handler.devices, handler.endpoint_states)
        api._sensor_handler.update_device_online_statuses(handler.devices)
        devices = handler.devices.values()
    else:
        devices = (await device_inventory(api)).values()
    device = one(devices, args[0], lambda it: (it.account_name, it.serial_number))
    if op == "device":
        return describe_device(device)
    if op == "features":
        return [
            {"name": name, "instance": instance or None, "operations": fact.supported_operations,
             "minimum": fact.minimum_value, "maximum": fact.maximum_value, "unit": fact.unit_of_measure}
            for name, features in sorted(device.features.items())
            for instance, fact in sorted(features.items())
        ]
    if op == "comms-state":
        settings = device.communication_settings or {}
        return {key: settings.get(key) for key in ("communications", "announcements", "dropin")}
    if not device.online:
        raise Problem("The Alexa device is offline.")
    if op == "feature-set":
        _, feature, operation, instance, body = args
        try:
            await api.call_feature_operation(device, feature, operation, json.loads(body), instance or None)
        except CannotSetFeature:
            raise Problem("Amazon could not apply that feature. Run `alexa features` to check the device’s operations.") from None
        return None
    if op == "media":
        await api.send_media_command(device, AmazonMediaControls[args[1]])
        return None
    if op in {"music-play", "skill-launch", "sound-play", "comms-calling", "comms-dropin", "comms-announcements"}:
        if op == "music-play":
            await api.call_alexa_music(device, args[2], args[1])
        elif op == "skill-launch":
            await api.call_alexa_skill(device, args[1])
        elif op == "sound-play":
            await api.call_alexa_sound(device, args[1])
        elif op == "comms-calling":
            await api.set_communication_status(device, args[1] == "on")
        elif op == "comms-announcements":
            await api.set_announcement_status(device, args[1] == "on")
        else:
            await api.set_dropin_status(device, AmazonDropInStatus(args[1].title()))
        return {"changed": True}
    actions = {
        "ask": api.call_alexa_text_command,
        "speak": api.call_alexa_speak,
        "announce": api.call_alexa_announcement,
        "volume": api.set_device_volume,
        "dnd": api.set_do_not_disturb,
        "restart": api.restart_device,
    }
    if op not in actions:
        raise Problem("Unknown Alexa action.")
    await actions[op](device, *args[1:])
    return None


async def browser_login(http, directory):
    api = AmazonEchoApi(http, "", "", save_data=AmazonSaveDataConfig(directory))
    cache_access_token(api)
    login = api.login
    verifier = login._create_code_verifier()
    url = login._build_oauth_url(verifier, login._build_client_id())
    emit({"browser": str(url)})
    callback = json.loads(await asyncio.to_thread(sys.stdin.readline))
    if not isinstance(callback, str) or len(callback) > 4096:
        raise Problem("Enter the Amazon address shown at the end of sign-in.")
    parsed = urlsplit(callback)
    if (parsed.scheme, parsed.netloc, parsed.path) != ("https", "www.amazon.com", "/ap/maplanding"):
        raise Problem("The address must come from Amazon's final sign-in page.")
    try:
        code = login._extract_code_from_url(URL(callback))
    except CannotAuthenticate:
        raise Problem("Amazon's final address did not contain an authorization code.") from None
    data = await login._register_device({
        "authorization_code": code, "code_verifier": verifier, "domain": "com",
    })
    login._session_state_data.login_stored_data = data
    await login._domain_refresh_auth_cookies()
    await login._register_device_capabilities()
    await login.obtain_account_customer_id()
    data["site"] = str(login._session_state_data.retail_site_url).rstrip("/")
    return data


async def identity(home):
    data = await home.request("GET", "/api/users/me")
    if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"]:
        raise Problem("Amazon did not return an account identity.")
    return {"id": data["id"], "country": data.get("countryOfResidence") or None}


def positive_number(value):
    return type(value) in (int, float) and 0 < value < 253402300800


def expires_in(value, now):
    if isinstance(value, str) and value.isascii() and value.isdigit():
        value = int(value)
    return now + value if positive_number(value) else None


def auth_cookie_expiry(rows, now):
    expiries = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("Name") not in {"session-token", "session-id", "at-main", "at-acbca", "at-acbuk"}:
            continue
        value = row.get("Expires")
        if isinstance(value, str):
            try:
                value = parsedate_to_datetime(value).timestamp()
            except (TypeError, ValueError, OverflowError):
                value = None
        if positive_number(value):
            expiries.append(value)
    return min(expiries, default=now + COOKIE_RENEWAL_INTERVAL)


def save_access_metadata(saved, reply, now):
    saved["access_token"] = reply["access_token"]
    saved["expires"] = expires_in(reply.get("expires_in"), now) or now
    if isinstance(reply.get("refresh_token"), str) and reply["refresh_token"]:
        if reply["refresh_token"] != saved.get("refresh_token"):
            saved.pop("refreshExpiresAt", None)
        saved["refresh_token"] = reply["refresh_token"]
    if deadline := expires_in(reply.get("refresh_token_expires_in"), now):
        saved["refreshExpiresAt"] = deadline


def renewal_due(saved, now):
    expiry = saved.get("cookiesExpiresAt")
    if positive_number(expiry):
        return now + TOKEN_EXPIRY_MARGIN >= expiry
    refreshed = saved.get("cookiesRenewedAt")
    return positive_number(refreshed) and now - refreshed >= COOKIE_RENEWAL_INTERVAL


def renewed_credentials(saved, tokens, domain, now):
    """Accept a new set of cookies only for the session's own Amazon region."""
    try:
        rows = tokens["cookies"][f".{domain}"]
        if not isinstance(rows, list) or not rows:
            raise ValueError
        cookies = {}
        for row in rows:
            name, value = row["Name"], row["Value"]
            if not isinstance(name, str) or not name or not isinstance(value, str) or name in cookies:
                raise ValueError
            cookies[name] = value.replace(r'\"', '"')
        if not cookies.get("session-token"):
            raise ValueError
        updated = {**saved, "website_cookies": cookies, "cookiesRenewedAt": now,
                   "cookiesExpiresAt": auth_cookie_expiry(rows, now),
                   "store_authentication_cookie": {"cookie": cookies["session-token"]}}
        updated.pop("authRetryAfter", None)
        bearer = tokens.get("bearer", {})
        if not isinstance(bearer, dict):
            raise ValueError
        if "access_token" in bearer:
            if not isinstance(bearer["access_token"], str) or not bearer["access_token"]:
                raise ValueError
            save_access_metadata(updated, bearer, now)
        elif "refresh_token" in bearer:
            token = bearer["refresh_token"]
            if not isinstance(token, str) or not token:
                raise ValueError
            if token != updated["refresh_token"]:
                updated.pop("refreshExpiresAt", None)
            updated["refresh_token"] = token
            if deadline := expires_in(bearer.get("refresh_token_expires_in"), now):
                updated["refreshExpiresAt"] = deadline
        return updated
    except (AttributeError, KeyError, TypeError, ValueError):
        raise Problem("Amazon returned incomplete session cookies.") from None


def cache_access_token(api, *, allowed=True, on_refresh=None, on_attempt=None):
    wrapper = api._http_wrapper
    original = wrapper.refresh_data
    attempted = False
    refreshed = False
    refresh_lock = asyncio.Lock()

    async def cached_refresh(data_type):
        nonlocal attempted, refreshed
        saved = api._session_state_data.login_stored_data
        now = time.time()
        if data_type == REFRESH_ACCESS_TOKEN:
            expiry = saved.get("expires")
            token = saved.get("access_token")
            if isinstance(token, str) and token and positive_number(expiry) and now + TOKEN_EXPIRY_MARGIN < expiry:
                return True, {"access_token": token}
        if not allowed:
            raise CachedAccessUnavailable("The Alexa access token needs renewal. Try a regular Alexa command after any renewal wait.")
        if data_type != REFRESH_ACCESS_TOKEN:
            return await original(data_type)
        refresh_expiry = saved.get("refreshExpiresAt")
        if positive_number(refresh_expiry) and now >= refresh_expiry:
            raise SessionRejected(at_refresh=True)
        async with refresh_lock:
            if refreshed:
                return True, {"access_token": saved["access_token"]}
            if attempted:
                raise SignInRequired("Amazon did not renew the Alexa access token.")
            attempted = True
            if on_attempt:
                on_attempt()
            ok, reply = await original(data_type)
            if not ok or not isinstance(reply, dict) or not isinstance(reply.get("access_token"), str) or not reply["access_token"]:
                raise SignInRequired("Amazon did not renew the Alexa access token.")
            save_access_metadata(saved, reply, time.time())
            saved.pop("authRetryAfter", None)
            refreshed = True
            if on_refresh:
                on_refresh(saved)
            return True, reply

    wrapper.refresh_data = cached_refresh


@asynccontextmanager
async def session_api(directory, saved, *, allow_refresh=True, on_access_refresh=None, on_access_attempt=None):
    async with ClientSession(timeout=ClientTimeout(total=20), middlewares=(check_request,)) as http:
        api = AmazonEchoApi(http, "", "", login_data=saved, save_data=AmazonSaveDataConfig(directory))
        cache_access_token(api, allowed=allow_refresh, on_refresh=on_access_refresh, on_attempt=on_access_attempt)
        yield api, http


async def renew_session(directory, saved):
    expires = saved.get("refreshExpiresAt")
    if positive_number(expires) and time.time() >= expires:
        raise SessionRejected(at_refresh=True)
    exchange_session = deepcopy(saved)
    async with session_api(directory, exchange_session) as (api, _http):
        try:
            ok, body = await api._http_wrapper.refresh_data(REFRESH_AUTH_COOKIES)
        except CannotRetrieveData:
            raise Problem("Amazon could not renew the Alexa session.") from None
        if not ok:
            raise Problem("Amazon could not renew the Alexa session.")
        try:
            tokens = body["response"]["tokens"]
        except (KeyError, TypeError):
            raise Problem("Amazon returned an unexpected session renewal response.") from None
        updated = renewed_credentials(saved, tokens, f"amazon.{api._session_state_data.domain}", time.time())

    # Verify with a fresh cookie jar. A successful response from the exchange alone
    # does not prove that the new cookies work on the original Alexa account.
    async with session_api(directory, updated) as (api, http):
        account = await identity(SmartHome(http, api))
        previous = saved.get("account_customer_id")
        if previous and account["id"] != previous:
            raise Problem("Amazon returned a different account when renewing the Alexa session.")
        updated["account_customer_id"] = account["id"]
    return updated


def save_renewal(saved):
    emit({"renewedSession": json.dumps(saved)})
    if sys.stdin.readline().strip() != '"saved"':
        raise Problem("The CLI could not confirm the renewed session was saved.")


async def renew_access(directory, saved):
    updated = {**deepcopy(saved), "expires": 0}
    async with session_api(directory, updated) as (api, _http):
        await api._http_wrapper.refresh_data(REFRESH_ACCESS_TOKEN)
    return updated


async def sign_in(directory, request):
    async with ClientSession(timeout=ClientTimeout(total=20), middlewares=(check_request,)) as http:
        if request["op"] == "browser-login":
            data = await browser_login(http, directory)
        else:
            email, password, otp = request["args"]
            if not re.fullmatch(r"[0-9]{6}", otp):
                raise Problem("Enter the six-digit code from your Amazon authenticator app.")
            api = AmazonEchoApi(http, email, password, save_data=AmazonSaveDataConfig(directory))
            cache_access_token(api)
            data = await api.login.login_mode_interactive(otp)
    now = time.time()
    traffic = AUTH_TRAFFIC.get()
    tokens = traffic.registration if traffic and isinstance(traffic.registration, dict) else {}
    bearer = tokens.get("bearer") or {}
    if isinstance(bearer, dict) and (deadline := expires_in(bearer.get("refresh_token_expires_in"), now)):
        data.setdefault("refreshExpiresAt", deadline)
    data["signedInAt"] = now
    data["cookiesRenewedAt"] = now
    data.setdefault("cookiesExpiresAt", auth_cookie_expiry(tokens.get("website_cookies"), now))
    return data


async def run_saved(directory, request, saved):
    renewal = request.get("renewal", "off")
    reading = request["op"] in READ_OPERATIONS
    refresh_attempted = False
    access_attempted = False
    refresh_rejected = False
    deferred_retry = None

    def persist(updated):
        nonlocal saved
        try:
            save_renewal(updated)
        except Problem as error:
            raise SessionSaveFailed(str(error)) from None
        saved = deepcopy(updated)

    def access_started():
        nonlocal access_attempted
        access_attempted = True

    def cooling_down():
        retry_at = saved.get("authRetryAfter")
        return positive_number(retry_at) and time.time() < retry_at

    async def renew(bearer=False):
        nonlocal refresh_attempted, refresh_rejected
        refresh_attempted = True
        try:
            updated = await (renew_access(directory, saved) if bearer else renew_session(directory, saved))
        except CannotAuthenticate:
            refresh_rejected = True
            raise
        persist(updated)

    async def reauthenticate():
        nonlocal deferred_retry
        account = saved.get("account_customer_id")
        if renewal != "scheduled" or not refresh_rejected or cooling_down() or not account or request.get("canReauth") is not True:
            raise SignInRequired("Amazon did not renew the saved Alexa session.")
        emit({"reauth": True})
        try:
            credentials = json.loads(await asyncio.to_thread(sys.stdin.readline))
        except ValueError:
            raise SignInRequired("Amazon did not renew the saved Alexa session.") from None
        if (not isinstance(credentials, list) or len(credentials) != 3
                or not all(isinstance(value, str) and value for value in credentials)
                or not re.fullmatch(r"[0-9]{6}", credentials[2])):
            raise SignInRequired("Amazon did not renew the saved Alexa session.")
        try:
            updated = await sign_in(directory, {"op": "login", "args": credentials})
        except (Problem, AmazonError, ClientError, TimeoutError):
            raise SignInRequired("Amazon did not accept the replacement sign-in.") from None
        if updated.get("account_customer_id") != account:
            raise SignInRequired("Amazon returned a different account during sign-in.")
        persist(updated)
        deferred_retry = None

    if renewal == "scheduled" and renewal_due(saved, time.time()) and not cooling_down():
        try:
            await renew()
        except SessionSaveFailed:
            raise
        except (CannotAuthenticate, CannotConnect, ClientError, TimeoutError, Problem) as error:
            deferred_retry = time.time() + max(AUTH_RETRY_DELAY, getattr(error, "retry_after", 0))
            emit({"sessionNotice": "Amazon could not renew the Alexa session. Trying the saved session once."})

    async def execute():
        async with session_api(directory, deepcopy(saved), allow_refresh=renewal != "off" and not cooling_down(),
                               on_access_refresh=persist, on_access_attempt=access_started) as (api, http):
            result = await perform_session(api, http, request)
            current = api._session_state_data.login_stored_data
            if request["op"] == "whoami" and isinstance(result, dict) and result.get("id"):
                current["account_customer_id"] = result["id"]
            if renewal == "scheduled" and not current.get("cookiesRenewedAt") and not current.get("cookiesExpiresAt"):
                current["cookiesRenewedAt"] = time.time()
            if deferred_retry is not None:
                current["authRetryAfter"] = deferred_retry
            return result, current if current != saved else None

    try:
        return await execute()
    except CannotAuthenticate as error:
        if renewal == "off":
            raise
        traffic = AUTH_TRAFFIC.get()
        change_sent = bool(traffic and traffic.change_sent and not reading)
        if cooling_down():
            raise SignInRequired("Amazon rejected the saved Alexa session. Wait before trying again.") from None
        refresh_rejected = refresh_rejected or getattr(error, "at_refresh", False)
        bearer = getattr(error, "bearer", False)
        try:
            if refresh_rejected:
                await reauthenticate()
            elif not refresh_attempted and not (bearer and access_attempted):
                try:
                    await renew(bearer)
                except CannotAuthenticate:
                    await reauthenticate()
            else:
                raise SignInRequired("Amazon rejected the Alexa session after renewal.")
        except SessionSaveFailed:
            raise
        except (CannotAuthenticate, CannotConnect, ClientError, TimeoutError, Problem) as recovery_error:
            if renewal == "scheduled":
                retry = time.time() + max(AUTH_RETRY_DELAY, getattr(recovery_error, "retry_after", 0))
                persist({**saved, "authRetryAfter": max(retry, deferred_retry or 0)})
            raise
        if change_sent:
            raise Problem("Amazon accepted an earlier change before rejecting the session. Check Alexa before repeating the command.")
        try:
            return await execute()
        except CannotAuthenticate:
            if renewal == "scheduled":
                persist({**saved, "authRetryAfter": time.time() + AUTH_RETRY_DELAY})
            raise SignInRequired("Amazon rejected the Alexa session after one retry.") from None


async def run(directory, request):
    op = request["op"]
    if op not in {"browser-login", "login"}:
        return await run_saved(directory, request, session_data(request.get("session")))
    return {"saved": True}, await sign_in(directory, request)


async def perform_session(api, http, request):
    op, args = request["op"], request.get("args", [])
    if op == "events":
        if request.get("renewal") == "off":
            raise Problem("The Alexa event stream needs an authenticated subscription. Read-only mode skips that connection.")
        return await collect(api, *args)
    if op in {"calendar-read", "custom-list-change"}:
        home = SmartHome(http, api)
        return await (Calendars(home).read(*args) if op == "calendar-read" else Lists(home).change(*args))
    if op in {"echo-list", "echo-read", "echo-change"}:
        echo = EchoControls(SmartHome(http, api))
        return await {"echo-list": echo.inventory, "echo-read": echo.get, "echo-change": echo.change}[op](*args)
    if op in {"routine-list", "routine-show", "routine-catalog", "routine-change", "routine-save", "run"}:
        routines = Routines(SmartHome(http, api))
        return await {"routine-list": routines.list, "routine-show": routines.show, "run": routines.run,
                      "routine-catalog": routines.catalog, "routine-change": routines.change, "routine-save": routines.save}[op](*args)
    if op in {"alert-list", "alert-change", "alert-device", "alert-set-device", "timer-change"}:
        alerts = Alerts(SmartHome(http, api))
        return await {"alert-list": alerts.list, "alert-change": alerts.change,
                      "alert-device": alerts.device, "alert-set-device": alerts.set_device, "timer-change": alerts.timer}[op](*args)
    if op in {"speaker-groups-read", "speaker-groups-change"}:
        audio = AudioGroups(SmartHome(http, api))
        return await {"speaker-groups-read": audio.read, "speaker-groups-change": audio.change}[op](*args)
    if op in {"media-read", "radio-play", "audible-play", "voice-history", "skill-change"}:
        media = MediaTools(SmartHome(http, api))
        return await {"media-read": media.read, "radio-play": media.radio,
                      "audible-play": media.audiobook, "voice-history": media.history, "skill-change": media.skill}[op](*args)
    if op in {"comms-read", "comms-change", "comms-start"}:
        home = SmartHome(http, api)
        calls = Communications(home)
        if op == "comms-start":
            source, mode, destination, identity_id = args
            devices = await device_inventory(api)
            device = one(devices.values(), source, lambda row: (row.account_name, row.serial_number))
            if mode == "drop-in":
                target = one(devices.values(), destination, lambda row: (row.account_name, row.serial_number))
                if target.serial_number == device.serial_number or not target.online:
                    raise Problem("Choose a different online Echo for Drop In.")
                phrase = f"drop in on {target.account_name}"
            else:
                owner = await calls.account(identity_id)
                contacts = await calls.contacts(owner)
                target = one(contacts, destination, lambda row: (calls.contact_name(row),))
                phrase = f"call {calls.contact_name(target)}"
            if not device.online:
                raise Problem("The source Echo is offline.")
            await api.call_alexa_text_command(device, phrase)
            return {"changed": True}
        return await {"comms-read": calls.read, "comms-change": calls.change}[op](*args)
    if op in {"rename", "home-snapshot", "groups", "group-change", "group-edit", "discover", "forget-stale", "remove-device", "smart-enablement",
              "whoami", "smart-devices", "smart-status", "smart-power", "endpoint-features", "endpoint-apply", "scenes", "scene-activate"}:
        home = SmartHome(http, api)
        actions = {
            "home-snapshot": home.snapshot,
            "groups": lambda: home.snapshot(with_reachability=False),
            "group-change": home.change_group,
            "group-edit": home.edit_group,
            "discover": home.discover,
            "forget-stale": home.forget_stale,
            "remove-device": home.remove_device,
            "smart-enablement": home.set_enablement,
            "rename": home.rename,
            "whoami": lambda: identity(home),
            "smart-devices": home.device_list,
            "smart-status": home.device_status,
            "smart-power": home.set_power,
            "endpoint-features": home.feature_list,
            "endpoint-apply": home.apply_feature,
            "scenes": home.scenes,
            "scene-activate": home.activate_scene,
        }
        return await actions[op](*args)
    if not api._session_state_data.account_customer_id:
        await api.login.obtain_account_customer_id()
    return await perform(api, request)


def main():
    logging.disable(logging.CRITICAL)
    request = {}
    try:
        path = Path(sys.argv[1])
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with FileLock(path, timeout=20, mode=0o600):
            if os.name != "nt":
                path.chmod(0o600)
            emit({"ready": True})
            line = sys.stdin.readline()
            if not line:
                return
            request = json.loads(line)
            traffic = AuthTraffic()
            AUTH_TRAFFIC.set(traffic)
            try:
                result, session = asyncio.run(run(path.parent, request))
            finally:
                if request.get("verbose") is True:
                    emit({"authTrace": {"signIns": traffic.sign_ins, "tokenRequests": traffic.token_requests,
                                        "registrations": traffic.registrations}})
            reply = {"ok": True, "data": result}
            if session:
                reply["session"] = json.dumps(session)
            emit(reply)
            # The parent saves any credential update before closing its end of the pipe.
            sys.stdin.readline()
    except Problem as error:
        failure = {"ok": False, "message": str(error)}
        if error.status:
            failure["status"] = error.status
        if isinstance(error, SignInRequired) or request.get("op") in ("login", "browser-login"):
            failure["login"] = True
        emit(failure)
    except CannotAuthenticate:
        emit({"ok": False, "status": 401, "message": "Amazon refused the Alexa sign-in or session."})
    except LockTimeout:
        emit({"ok": False, "message": "Another Alexa command has the session open. Wait for it to finish."})
    except (TimeoutError, ClientError, CannotConnect):
        emit({"ok": False, "message": "Could not connect to Amazon. Check the connection and try again."})
    except Exception as error:
        emit({"ok": False, "message": f"Amazon did not complete the Alexa request ({type(error).__name__})."})


if __name__ == "__main__":
    main()
