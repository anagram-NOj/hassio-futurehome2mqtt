import copy
import json
import os

import pyfimptoha.homeassistant as homeassistant
from pyfimptoha.publisher import AVAILABILITY_TOPIC, Publisher
from pyfimptoha.store import Store

PATH = os.path.join(os.path.dirname(__file__), "discovery_all.json")


class FakeMqtt:
    def __init__(self):
        self.messages = []

    def publish(self, topic, payload, **kwargs):
        self.messages.append((topic, payload))


def load():
    with open(PATH) as f:
        return json.load(f)["val"]["param"]["device"]


def create(devices, mqtt, publisher, added=()):
    mqtt.messages.clear()
    publisher.begin()
    statuses = homeassistant.create_components(
        devices=copy.deepcopy(devices),
        rooms=[{"id": d["room"], "alias": f"Rom {d['room']}"} for d in devices if d["room"]],
        shortcuts=[], mode="home", mqtt=publisher, selected_devices_mode="default",
        selected_devices=[], debug=False, include_mode=True, include_shortcuts=True, added_devices=added)
    removed = publisher.finish()
    configs = {t: json.loads(p) for t, p in mqtt.messages if p}
    return configs, statuses, removed


def setup(tmp_path):
    mqtt = FakeMqtt()
    return mqtt, Publisher(mqtt, Store(str(tmp_path / "state.json")))


def eye():
    return next(d for d in load() if "sensor_presence" in d["services"] and d["param"].get("presence") is False)


def test_config(tmp_path):
    configs, _, _ = create(load(), *setup(tmp_path))
    assert len(configs) > 50
    for topic, config in configs.items():
        _, domain, identifier, _ = topic.split("/")
        assert "object_id" not in config
        assert config["default_entity_id"] == f"{domain}.{identifier}"
        assert config["unique_id"] == identifier
        assert config["availability_topic"] == AVAILABILITY_TOPIC


def test_zero_and_false_are_published(tmp_path):
    device = eye()
    device["param"].update(temperature=0, illuminance=0, batteryPercentage=0)
    _, statuses, _ = create([device], *setup(tmp_path))
    values = {json.loads(p)["serv"]: json.loads(p).get("val") for _, p in statuses}
    assert values["sensor_presence"] is False
    assert values["sensor_temp"] == values["sensor_lumin"] == values["battery"] == 0


def test_missing_value_is_not_published(tmp_path):
    device = eye()
    del device["param"]["presence"]
    _, statuses, _ = create([device], *setup(tmp_path))
    assert "sensor_presence" not in [json.loads(p)["serv"] for _, p in statuses]


def test_device_without_room(tmp_path):
    device = eye()
    device["room"] = None
    mqtt, publisher = setup(tmp_path)
    hub_only, _, _ = create([device], mqtt, publisher)
    assert not [t for t in hub_only if "sensor" in t]
    added, _, _ = create([device], mqtt, publisher, added={str(device["id"])})
    sensors = [c for t, c in added.items() if "sensor" in t]
    assert sensors and all("suggested_area" not in c["device"] for c in sensors)


def test_removed_after_two_lists(tmp_path):
    devices = load()
    mqtt, publisher = setup(tmp_path)
    create(devices, mqtt, publisher)
    gone = f"_{devices[0]['id']}_"
    assert create(devices[1:], mqtt, publisher)[2] == []
    # Still remembered after a restart
    publisher = Publisher(mqtt, Store(str(tmp_path / "state.json")))
    removed = create(devices[1:], mqtt, publisher)[2]
    assert removed and all(f"fh{gone}" in t for t in removed)
    assert all((t, "") in mqtt.messages for t in removed)
    assert create(devices[1:], mqtt, publisher)[2] == []


def test_incomplete_list_removes_nothing(tmp_path):
    devices = load()
    mqtt, publisher = setup(tmp_path)
    create(devices, mqtt, publisher)
    assert create(devices[:1], mqtt, publisher)[2] == []
    assert create(devices, mqtt, publisher)[2] == []
    assert create(devices[:1], mqtt, publisher)[2] == []


def test_channel_names(tmp_path):
    main = eye()
    floor, wall = copy.deepcopy(main), copy.deepcopy(main)
    floor.update(id=901, client={"name": "Gulv"})
    wall.update(id=902, client={"name": "Vegg"})
    temps = lambda c: sorted(v["name"] for t, v in c.items() if t.endswith("sensor_temp/config"))
    assert temps(create([main], *setup(tmp_path))[0]) == ["(temperatur)"]
    assert temps(create([floor, wall], *setup(tmp_path))[0]) == ["Gulv (temperatur)", "Vegg (temperatur)"]
