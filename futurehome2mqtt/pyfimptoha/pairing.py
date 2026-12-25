"""
Adds devices to and removes devices from the hub (inclusion / exclusion),
controlled by buttons on the "Futurehome Smarthub" device in Home Assistant.
"""
import threading

from pyfimptoha.thingsplex import ThingsplexError

COMMAND_TOPIC = "futurehome2mqtt/pairing/command"
STATUS_TOPIC = "futurehome2mqtt/pairing/status"
# Adapters report progress here, if the broker receives these topics from the hub
EVENT_TOPICS = [
    "pt:j1/mt:evt/rt:ad/rn:zw/ad:1",
    "pt:j1/mt:evt/rt:ad/rn:zigbee/ad:1",
]

# command: (technology, FIMP command)
START_COMMANDS = {
    "add_zwave": ("zwave", "cmd.thing.inclusion"),
    "add_zigbee": ("zigbee", "cmd.thing.inclusion"),
    "remove_zwave": ("zwave", "cmd.thing.exclusion"),
}
BUTTONS = {
    "add_zwave": ("Legg til Z-Wave-enhet", "mdi:z-wave"),
    "add_zigbee": ("Legg til Zigbee-enhet", "mdi:zigbee"),
    "remove_zwave": ("Fjern Z-Wave-enhet", "mdi:link-off"),
    "stop": ("Stopp paring", "mdi:cancel"),
}
FAILED = ["NET_NODE_INCL_CTRL_OP_FAILED", "NET_NODE_REMOVE_FAILED"]
POLL_SECONDS = 10
TIMEOUT_SECONDS = 120


def create(mqtt, include_pairing):
    """
    Creates the buttons. "Oppdater enheter" does not need Thingsplex.
    """
    device = {
        "identifiers": "futurehome_smarthub",
        "name": "Futurehome Smarthub",
        "manufacturer": "Futurehome"
    }
    buttons = {"refresh": ("Oppdater enheter", "mdi:refresh")}
    if include_pairing:
        buttons.update(BUTTONS)
        identifier = "fh_pairing_status"
        mqtt.publish_config("sensor", identifier, {
            "name": "Paring",
            "unique_id": identifier,
            "device": device,
            "icon": "mdi:connection",
            "entity_category": "diagnostic",
            "state_topic": STATUS_TOPIC,
        })

    for command, (name, icon) in buttons.items():
        identifier = f"fh_pairing_{command}"
        mqtt.publish_config("button", identifier, {
            "name": name,
            "unique_id": identifier,
            "device": device,
            "icon": icon,
            "entity_category": "config",
            "command_topic": COMMAND_TOPIC,
            "payload_press": command,
        })


class Pairing:
    """
    The result is found by comparing the device lists from before and after, since the
    adapter events are not available on every setup (e.g. when the hub is bridged).
    """
    def __init__(self, publish, thingsplex, request_devices,
                 poll_seconds=POLL_SECONDS, timeout_seconds=TIMEOUT_SECONDS):
        self._publish = publish
        self._thingsplex = thingsplex
        self._request_devices = request_devices
        self._poll_seconds = poll_seconds
        self._timeout_seconds = timeout_seconds
        self._lock = threading.Lock()
        self._active = None
        self._before = None
        self._finished = None
        self._result = None

    def status(self, text):
        print(f"Pairing: {text}")
        self._publish(STATUS_TOPIC, text, retain=True)

    def connected(self):
        """ Clears what an interrupted add-on may have left as the retained status """
        if not self._active:
            self.status("Klar")

    def command(self, command, devices):
        """
        devices: the last known devices on the hub, as {id: name}
        """
        if command == "stop":
            with self._lock:
                finished = self._finished if self._active else None
            if finished:
                finished.set()
            else:
                threading.Thread(target=self._stop_unknown, daemon=True).start()
            return
        if command not in START_COMMANDS:
            print(f"Pairing: ignoring unknown command '{command}'")
            return
        if not devices:
            self.status("Feil: har ikke mottatt enheter fra huben ennå")
            return
        with self._lock:
            if self._active:
                return
            self._active = command
            self._before = dict(devices)
            self._finished = threading.Event()
            self._result = "Stoppet"
        threading.Thread(target=self._run, args=(command,), daemon=True).start()

    def event(self, message):
        """ Progress from the adapter """
        if self._active and message.get("val") in FAILED:
            self._finish("Feil: huben kunne ikke fullføre")

    def devices_received(self, devices):
        """
        Returns the ids of devices added by a running inclusion
        """
        with self._lock:
            if not self._active:
                return set()
            command, before = self._active, self._before
        if command == "remove_zwave":
            gone = [name for id, name in before.items() if id not in devices]
            if gone:
                self._finish(f"Fjernet: {', '.join(sorted(set(gone)))}")
            return set()
        added = {id: name for id, name in devices.items() if id not in before}
        if added:
            self._finish(f"Lagt til: {', '.join(sorted(set(added.values())))}")
        return set(added)

    def _finish(self, result):
        with self._lock:
            if self._active and not self._finished.is_set():
                self._result = result
                self._finished.set()

    def _run(self, command):
        technology, fimp_command = START_COMMANDS[command]
        try:
            self.status("Starter")
            self._thingsplex.send([(technology, fimp_command, True)])
            self.status("Søker – sett enheten i paringsmodus")
            for _ in range(max(1, int(self._timeout_seconds / self._poll_seconds))):
                if self._finished.wait(self._poll_seconds):
                    break
                self._request_devices()
            else:
                self._finish("Tidsavbrudd: fant ingen endring")
        except ThingsplexError as e:
            self._finish(f"Feil: Thingsplex: {e}")
        finally:
            # Never leave the hub in inclusion or exclusion mode
            result = self._result
            try:
                self._thingsplex.send([(technology, fimp_command, False)])
            except ThingsplexError as e:
                if not result.startswith("Feil"):
                    result = f"{result} (Feil: kunne ikke stoppe paring: {e})"
            with self._lock:
                self._active = None
            self.status(result[:255])
            # Picks up all channels of a new device, and lets a removed one be cleaned up
            for _ in range(2):
                self._request_devices()
                threading.Event().wait(self._poll_seconds)

    def _stop_unknown(self):
        """ E.g. after the add-on was restarted during pairing """
        try:
            self._thingsplex.send([(t, c, False) for t, c in START_COMMANDS.values()])
            self.status("Stoppet")
        except ThingsplexError as e:
            self.status(f"Feil: Thingsplex: {e}"[:255])
