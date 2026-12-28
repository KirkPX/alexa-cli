"""Use a short-lived access token on the account's Alexa API host."""

from aioamazondevices.const.http import REFRESH_ACCESS_TOKEN
from yarl import URL

from echo_controls import field
from smart_home import Problem

GATEWAY_HOSTS = {"api.amazonalexa.com", "api.eu.amazonalexa.com", "api.fe.amazonalexa.com"}


class AmazonGateway:
    def __init__(self, home):
        self.home = home
        self.root = None
        self.token = None

    async def request(self, method, path, body=None, *, response_json=True):
        if self.root is None:
            endpoints = await self.home.request("GET", "/api/endpoints")
            root = URL(field(endpoints, "alexaApiUrl", str))
            if (root.scheme != "https" or root.host not in GATEWAY_HOSTS or root.port != 443 or root.user is not None
                    or root.path not in ("", "/") or root.query or root.fragment):
                raise Problem("Amazon returned an unexpected alarms service address." if path.startswith("/v1/alerts/")
                              else "Amazon returned an unexpected Alexa API address.")
            valid, data = await self.home.api._http_wrapper.refresh_data(REFRESH_ACCESS_TOKEN)
            token = data.get("access_token") if valid and isinstance(data, dict) else None
            if not isinstance(token, str) or not token:
                raise Problem("Amazon did not authorize the Alexa API request.")
            self.root, self.token = root, token
        url = self.root.join(URL(path))
        if url.origin() != self.root.origin():
            raise Problem("The Alexa API request must stay on the signed-in Amazon host.")
        return await self.home._send(method, url, body, {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}, response_json)
