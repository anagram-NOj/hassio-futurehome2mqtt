import json
import os
import queue
import threading
import time

from dotenv import load_dotenv

import paho.mqtt.client as mqtt
import pyfimptoha.homeassistant as homeassistant
import pyfimptoha.pairing as pairing
from pyfimptoha.publisher import AVAILABILITY_TOPIC, Publisher
from pyfimptoha.store import Store
from pyfimptoha.thingsplex import Thingsplex

HEARTBEAT_SECONDS = 60
# Unavailable after this long without an answer from the hub
HUB_TIMEOUT_SECONDS = 200


def env(name, default=""):
    value = os.environ.get(name)
    # bashio returns 'null' for optional settings that are not set
    return default if value in (None, "", "null") else value


def env_bool(name):
    return env(name, "false").lower() == "true"


class Client:
    def __init__(self):
        load_dotenv()

        self.connected: bool = False
        self._server: str = env('FIMP_SERVER')
        self._username: str = env('FIMP_USERNAME')
        self._password: str = env('FIMP_PASSWORD')
        self._port: int = int(env('FIMP_PORT', '1884'))
        self._client_id: str = env('CLIENT_ID', 'fimp2mqtt')
        self._debug: bool = env_bool('DEBUG')
        self._selected_devices_mode: str = env('SELECTED_DEVICES_MODE', 'default')
        self._selected_devices: list = [d.strip() for d in env('SELECTED_DEVICES').split(',') if d.strip()]
        self._include_mode: bool = env_bool('INCLUDE_MODE')
        self._include_shortcuts: bool = env_bool('INCLUDE_SHORTCUTS')
        thingsplex_host: str = env('THINGSPLEX_HOST')
        thingsplex_username: str = env('THINGSPLEX_USERNAME')
        thingsplex_password: str = env('THINGSPLEX_PASSWORD')
        self._topic_discover: str = "pt:j1/mt:rsp/rt:app/rn:homeassistant/ad:flow1"

        self._include_pairing: bool = bool(thingsplex_host and thingsplex_username and thingsplex_password)
        self._store = Store(env('STATE_FILE', '/data/state.json'))
        self._devices: dict = {}
        self._hub_online: bool = False
        self._refreshing: bool = False
        self._last_answer: float = 0
        self._work: queue.Queue = queue.Queue()

        print('Connecting to: ' + self._server)
        print('Username: ', self._username)
        print('Port: ', self._port)
        print('Client id: ', self._client_id)
        print('Debug: ', self._debug)
        print('Selected devices mode: ', self._selected_devices_mode)
        print('Selected devices: ', self._selected_devices)
        print('Include mode: ', self._include_mode)
        print('Include shortcuts: ', self._include_shortcuts)
        print('Add/remove devices: ', self._include_pairing)

        self.client = mqtt.Client(self._client_id)
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message
        self.client.username_pw_set(self._username, self._password)
        # The broker publishes this if the add-on stops or loses the connection
        self.client.will_set(AVAILABILITY_TOPIC, "offline", qos=1, retain=True)

        self._publisher = Publisher(self.client, self._store)
        self._pairing = None
        if self._include_pairing:
            self._pairing = pairing.Pairing(
                publish=self.client.publish,
                thingsplex=Thingsplex(thingsplex_host, thingsplex_username, thingsplex_password),
                request_devices=self.send_discovery_request,
            )

        threading.Thread(target=self._worker, daemon=True).start()
        self.do_connect()


    def do_connect(self):
        """
        Paho reconnects by itself after the first successful connection
        """
        while True:
            try:
                self.client.connect(self._server, self._port, 60)
                break
            except OSError as e:
                print(f"MQTT client: Could not connect: {e}. Trying again in 10 seconds")
                time.sleep(10)
        self.client.loop_start()


    def on_connect(self, client, userdata, flags, rc):
        """
        The callback for when the client receives a CONNACK response from the server.
        """
        if rc != 0:
            print(f"MQTT client: Connection refused: {mqtt.connack_string(rc)}")
            return

        self.connected = True
        self._hub_online = False
        print("MQTT client: Connected successfully")

        # Subscribe to Home Assistant status where Home Assistant announces restarts
        self.client.subscribe("homeassistant/status")
        self.client.subscribe(self._topic_discover)
        self.client.subscribe(pairing.COMMAND_TOPIC)
        if self._pairing:
            for topic in pairing.EVENT_TOPICS:
                self.client.subscribe(topic)
            self._pairing.connected()

        # Request FIMP devices
        self.send_discovery_request()


    def send_discovery_request(self, components=None):
        """
        Load FIMP devices from MQTT broker
        """
        path = os.path.join(os.path.dirname(__file__), "data", "fimp_discover.json")
        topic = "pt:j1/mt:cmd/rt:app/rn:vinculum/ad:1"
        with open(path) as json_file:
            data = json.load(json_file)

        if components:
            data["val"]["param"]["components"] = components
        else:
            print('Asking FIMP to expose all devices, shortcuts, rooms and mode...')
        self.client.publish(topic, json.dumps(data))


    def heartbeat(self):
        """
        Asks the hub for a small answer, on the same topics as the device list.
        This also notices a missing hub when the broker is not the hub itself.
        """
        if not self.connected:
            return
        if self._hub_online and time.monotonic() - self._last_answer > HUB_TIMEOUT_SECONDS:
            self._hub_online = False
            print("The hub does not answer. Marking entities as unavailable")
            self.client.publish(AVAILABILITY_TOPIC, "offline", qos=1, retain=True)
        self.send_discovery_request(components=["house"])


    def on_message(self, client, userdata, msg):
        """
        The callback for when a message is received from the server.
        """
        try:
            payload = msg.payload.decode("utf-8")
            if msg.topic == "homeassistant/status":
                if payload == "online":
                    # Home Assistant was restarted - Push everything again
                    self.send_discovery_request()
            elif msg.topic == pairing.COMMAND_TOPIC:
                if msg.retain:
                    return
                if payload == "refresh":
                    self.send_discovery_request()
                elif self._pairing:
                    self._pairing.command(payload, self._devices)
            elif msg.topic in pairing.EVENT_TOPICS:
                self._pairing.event(json.loads(payload))
            elif msg.topic == self._topic_discover:
                param = json.loads(payload)["val"]["param"]
                self._last_answer = time.monotonic()
                if param.get("device"):
                    self._refreshing = True
                    self._work.put(param)
                elif not self._hub_online and self._devices and not self._refreshing:
                    # The hub is back. Statuses may have changed in the meantime
                    self.send_discovery_request()
        except Exception as e:
            print(f"Could not handle message on {msg.topic}: {e!r}")


    def _worker(self):
        """
        Creates components outside of the MQTT thread, which has to stay free to send them
        """
        while True:
            param = self._work.get()
            try:
                self._create_components(param)
            except Exception as e:
                print(f"Could not create components: {e!r}")
            self._refreshing = not self._work.empty()


    def _create_components(self, param):
        devices = {str(d["id"]): homeassistant.get_device_name(d) for d in param["device"]}

        # Devices without a room are ignored, but a device that was just added has no room yet
        added = set(self._store.get("added_devices", []))
        if self._pairing:
            added |= self._pairing.devices_received(devices)
        added &= set(devices)
        self._store.set("added_devices", sorted(added))
        self._devices = devices

        self._publisher.begin()
        pairing.create(self._publisher, self._include_pairing)
        statuses = homeassistant.create_components(
            devices=param["device"],
            rooms=param.get("room") or [],
            shortcuts=param.get("shortcut") or [],
            mode=(param.get("house") or {}).get("mode"),
            mqtt=self._publisher,
            selected_devices_mode=self._selected_devices_mode,
            selected_devices=self._selected_devices,
            debug=self._debug,
            include_mode=self._include_mode,
            include_shortcuts=self._include_shortcuts,
            added_devices=added
        )
        for topic in self._publisher.finish():
            print(f"Removed {topic}")

        # Let Home Assistant create the entities before they get a status
        time.sleep(2)
        if not self._hub_online:
            self._hub_online = True
            self.client.publish(AVAILABILITY_TOPIC, "online", qos=1, retain=True)
        homeassistant.publish_statuses(self._publisher, statuses, self._debug)


    def on_disconnect(self, client, userdata, rc):
        """
        The callback for when the client disconnects from the server.
        """
        self.connected = False
        print(f"MQTT client: Disconnected... Result code: {rc}. Reconnecting")
