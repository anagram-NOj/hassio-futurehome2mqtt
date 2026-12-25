"""
Sends commands through Thingsplex on the hub.

The local API (MQTT on port 1884) does not accept inclusion and exclusion
commands, so these must go through "Thingsplex Advanced UI" (port 8081).

Based on the approach in https://github.com/adrianjagielak/home-assistant-futurehome
"""
import http.client
import json
import re
import urllib.parse
import uuid

import websocket

PORT = 8081
TIMEOUT = 15
ADAPTERS = {
    "zwave": ("pt:j1/mt:cmd/rt:ad/rn:zw/ad:1", "zwave-ad"),
    "zigbee": ("pt:j1/mt:cmd/rt:ad/rn:zigbee/ad:1", "zigbee"),
}


class ThingsplexError(Exception):
    pass


class Thingsplex:
    def __init__(self, host, username, password, port=PORT):
        self._host = host
        self._username = username
        self._password = password
        self._port = port

    def _login(self):
        body = urllib.parse.urlencode({"username": self._username, "password": self._password})
        connection = http.client.HTTPConnection(self._host, self._port, timeout=TIMEOUT)
        try:
            connection.request(
                "POST", "/fimp/login", body,
                {"Content-Type": "application/x-www-form-urlencoded"}
            )
            response = connection.getresponse()
            cookies = response.headers.get_all("Set-Cookie") or []
        finally:
            connection.close()

        for cookie in cookies:
            match = re.match(r"tplex=([^;]+)", cookie)
            if match:
                return match.group(1)
        raise ThingsplexError("login was rejected")

    def send(self, commands):
        """
        commands: list of (technology, command, enable), e.g. ("zwave", "cmd.thing.inclusion", True)
        """
        try:
            ws = websocket.create_connection(
                f"ws://{self._host}:{self._port}/ws-bridge",
                timeout=TIMEOUT,
                cookie=f"tplex={self._login()}",
            )
            try:
                for technology, command, enable in commands:
                    topic, service = ADAPTERS[technology]
                    ws.send(json.dumps({
                        "serv": service,
                        "type": command,
                        "val_t": "bool",
                        "val": enable,
                        "tags": None,
                        "resp_to": "pt:j1/mt:rsp/rt:app/rn:tplex-ui/ad:1",
                        "src": "tplex-ui",
                        "ver": "1",
                        "uid": str(uuid.uuid4()),
                        "topic": topic,
                    }))
            finally:
                ws.close()
        except (OSError, http.client.HTTPException, websocket.WebSocketException) as e:
            raise ThingsplexError(str(e)) from e
