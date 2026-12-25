"""
Publishes Home Assistant MQTT discovery messages, and remembers them so that
entities can be removed again when their device is gone from the hub.
"""
import json

AVAILABILITY_TOPIC = "futurehome2mqtt/availability"


class Publisher:
    def __init__(self, mqtt, store):
        self._mqtt = mqtt
        self._store = store
        self._current = set()

    def publish(self, topic, payload, **kwargs):
        self._mqtt.publish(topic, payload, **kwargs)

    def publish_config(self, domain, identifier, component):
        component = dict(component)
        # 'object_id' is deprecated in Home Assistant
        component.pop("object_id", None)
        component["default_entity_id"] = f"{domain}.{identifier}"
        component.setdefault("availability_topic", AVAILABILITY_TOPIC)

        topic = f"homeassistant/{domain}/{identifier}/config"
        self._current.add(topic)
        self.publish(topic, json.dumps(component))

    def begin(self):
        self._current = set()

    def finish(self):
        """
        Remove entities that have been missing from two device lists in a row.
        One incomplete answer from the hub must not remove anything.
        """
        known = self._store.get("configs", {})
        updated = {topic: 0 for topic in self._current}
        removed = []
        for topic, missed in known.items():
            if topic in self._current:
                continue
            if missed >= 1:
                self.publish(topic, "")
                removed.append(topic)
            else:
                updated[topic] = missed + 1
        self._store.set("configs", updated)
        return removed
