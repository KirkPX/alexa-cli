"""Collect a bounded sample from the Alexa event connection."""

import asyncio
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from math import ceil
import re

import httpx
from aioamazondevices.exceptions import CannotAuthenticate

from echo_controls import integer
from smart_home import Problem, SessionRejected, retry_delay

EVENT_HOST = re.compile(r"(?:bob-dispatch-prod-[a-z0-9-]+|avs-alexa-(?:na|eu|fe))\.amazon\.com"
                        r"|alexa\.(?:na|eu|fe)\.gateway\.devices\.a2z\.com")


async def check_event_host(request):
    url = request.url
    if url.scheme != "https" or url.port not in (None, 443) or not EVENT_HOST.fullmatch(url.host or ""):
        raise Problem("Amazon returned an unexpected event service address.")


def value(value_):
    if isinstance(value_, Enum):
        return value_.value
    if isinstance(value_, datetime):
        return value_.isoformat()
    if is_dataclass(value_):
        return value(asdict(value_))
    if isinstance(value_, dict):
        return {str(key): value(item) for key, item in value_.items()
                if not re.search(r"token|password|cookie|authorization|secret|credential|url|uri", str(key), re.I)}
    if isinstance(value_, (list, tuple)):
        return [value(item) for item in value_]
    return value_ if isinstance(value_, (str, int, float, bool)) else None


async def collect(api, seconds):
    seconds = integer(seconds, 1, 30, "Event collection time")
    events = []
    dropped = 0
    failure = None

    async def check_response(response):
        nonlocal failure
        if response.status_code == 401:
            failure = SessionRejected(bearer=True)
        elif response.status_code == 403:
            failure = Problem("Amazon refused access to the Alexa event stream.", 403)
        elif response.status_code == 429:
            wait = ceil(retry_delay(response.headers.get("Retry-After")))
            failure = Problem(f"Amazon rate limited the Alexa event stream. Wait at least {wait} seconds before trying again.", 429)
        if failure is not None:
            # The SDK stops the stream on this exception instead of reconnecting.
            raise CannotAuthenticate("Alexa stopped the event stream.")

    async def reject_session():
        raise failure or SessionRejected(bearer=True)

    def listener(name):
        async def on_event(*args):
            nonlocal dropped
            if len(events) == 200:
                dropped += 1
                return
            events.append({"type": name, "receivedAt": datetime.now(timezone.utc).isoformat(),
                           "data": value(args[0]) if args else None})
        return on_event

    streams = {"sensor": api.on_sensor_event, "media": api.on_media_state_event, "volume": api.on_volume_state_event,
               "dnd": api.on_dnd_event, "alert": api.on_notification_event, "list": api.on_todo_event,
               "history": api.on_history_event}
    handlers = [(signal, listener(name)) for name, signal in streams.items()]
    for signal, handle in handlers:
        signal.append(handle)
    try:
        async with httpx.AsyncClient(http2=True, follow_redirects=False, timeout=None,
                                     event_hooks={"request": [check_event_host], "response": [check_response]}) as http:
            try:
                task = await api.start_http2_processing(http, on_reauth_required=reject_session)
                stopped, _ = await asyncio.wait({task}, timeout=seconds)
                if stopped:
                    await task
                connection = api._http2_client
                if not connection or not connection._has_connected:
                    raise Problem("Alexa did not open its event stream during the requested window.")
            finally:
                await api.stop_http2_processing()
    finally:
        for signal, handle in handlers:
            signal.remove(handle)
    return {"events": events, "dropped": dropped}
