import time

from pyfimptoha.pairing import Pairing, STATUS_TOPIC
from pyfimptoha.thingsplex import ThingsplexError

BEFORE = {"1": "Lampe", "2": "Sensor"}


class FakeThingsplex:
    def __init__(self, error=None):
        self.sent = []
        self.error = error

    def send(self, commands):
        self.sent += commands
        if self.error:
            raise ThingsplexError(self.error)


def run(command, after=None, stop=False, event=None, error=None, timeout=0.3):
    log, thingsplex, added = [], FakeThingsplex(error), set()
    pairing = Pairing(
        publish=lambda topic, text, retain: log.append(text) if topic == STATUS_TOPIC else None,
        thingsplex=thingsplex,
        request_devices=lambda: added.update(pairing.devices_received(after or BEFORE)),
        poll_seconds=0.03, timeout_seconds=timeout)
    pairing.command(command, BEFORE)
    if stop:
        pairing.command("stop", BEFORE)
    if event:
        pairing.event({"val": event})
    deadline = time.time() + 3
    while pairing._active and time.time() < deadline:
        time.sleep(0.01)
    time.sleep(0.02)
    assert not pairing._active
    return log, thingsplex.sent, added


def test_add():
    log, sent, added = run("add_zwave", {**BEFORE, "3": "Ny lampe"})
    assert added == {"3"} and log[-1] == "Lagt til: Ny lampe"
    assert sent == [("zwave", "cmd.thing.inclusion", True), ("zwave", "cmd.thing.inclusion", False)]


def test_remove():
    log, sent, _ = run("remove_zwave", {"1": "Lampe"})
    assert log[-1] == "Fjernet: Sensor"
    assert sent[-1] == ("zwave", "cmd.thing.exclusion", False)


def test_timeout_stops_the_hub():
    log, sent, _ = run("add_zigbee")
    assert log[-1].startswith("Tidsavbrudd")
    assert sent[-1] == ("zigbee", "cmd.thing.inclusion", False)


def test_stop_button():
    log, sent, _ = run("add_zwave", stop=True, timeout=2)
    assert log[-1] == "Stoppet" and sent[-1][2] is False


def test_hub_failure():
    assert run("add_zwave", event="NET_NODE_INCL_CTRL_OP_FAILED", timeout=2)[0][-1].startswith("Feil")


def test_login_failure():
    assert run("add_zwave", error="login was rejected")[0][-1] == "Feil: Thingsplex: login was rejected"


def test_unknown_command_is_ignored():
    log, sent, _ = run("rm -rf")
    assert not log and not sent
