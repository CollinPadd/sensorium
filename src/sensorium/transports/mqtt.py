"""MQTT via ``paho-mqtt`` (``pip install sensorium[mqtt]``).

MQTT is how most hobby sensors (ESPHome, Tasmota, Zigbee2MQTT bridges) already
publish. "Discovery" here means subscribing to ``#`` for a few seconds and
recording every topic that spoke, with a sample of what it said. The agent
then treats each topic as an endpoint.

The transport subscribes only. It has no publish method, so a synthesized
adapter cannot be coaxed into actuating something over MQTT.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import defaultdict
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

if TYPE_CHECKING:
    from sensorium.transports import Endpoint


class MqttTransport:
    name = "mqtt"

    def __init__(self, url: str | None = None) -> None:
        self._url = url or os.getenv("SENSORIUM_MQTT_URL")

    def available(self) -> tuple[bool, str]:
        try:
            import paho.mqtt.client  # noqa: F401
        except ImportError:
            return False, "paho-mqtt not installed; pip install sensorium[mqtt]"
        if not self._url:
            return False, "no broker configured; set SENSORIUM_MQTT_URL=mqtt://host:1883"
        return True, ""

    def discover(self, timeout: float = 5.0) -> list[Endpoint]:
        from sensorium.transports import Endpoint

        samples = self._collect("#", timeout, max_per_topic=3)
        now = time.time()
        return [
            Endpoint(
                transport="mqtt",
                address=topic,
                descriptor={
                    "medium": "mqtt",
                    "broker": self._url,
                    "topic": topic,
                    "samples": msgs,
                    "retained": any(m.get("retain") for m in msgs),
                },
                seen_at=now,
            )
            for topic, msgs in sorted(samples.items())
        ]

    def probe(self, endpoint: Endpoint, timeout: float = 10.0) -> dict[str, Any]:
        samples = self._collect(endpoint.address, timeout, max_per_topic=10)
        return {**endpoint.descriptor, "samples": samples.get(endpoint.address, [])}

    def read(self, endpoint: Endpoint, params: dict[str, Any], timeout: float = 5.0) -> Any:
        samples = self._collect(endpoint.address, timeout, max_per_topic=1)
        msgs = samples.get(endpoint.address, [])
        if not msgs:
            raise TimeoutError(f"no message on {endpoint.address} within {timeout}s")
        return msgs[-1]

    # ---- internals ---------------------------------------------------------

    def _collect(
        self, topic_filter: str, timeout: float, *, max_per_topic: int
    ) -> dict[str, list[dict[str, Any]]]:
        import paho.mqtt.client as mqtt

        parsed = urlparse(self._url or "")
        host, port = parsed.hostname or "localhost", parsed.port or 1883
        got: dict[str, list[dict[str, Any]]] = defaultdict(list)
        done = threading.Event()

        def on_message(_client, _userdata, msg):  # type: ignore[no-untyped-def]
            if len(got[msg.topic]) >= max_per_topic:
                return
            got[msg.topic].append(
                {
                    "ts": time.time(),
                    "payload": _decode(msg.payload),
                    "retain": msg.retain,
                    "qos": msg.qos,
                }
            )

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        if parsed.username:
            client.username_pw_set(parsed.username, parsed.password)
        client.on_message = on_message
        client.connect(host, port, keepalive=30)
        client.subscribe(topic_filter, qos=0)
        client.loop_start()
        try:
            done.wait(timeout)
        finally:
            client.loop_stop()
            client.disconnect()
        return dict(got)


def _decode(payload: bytes) -> Any:
    try:
        return json.loads(payload)
    except ValueError:
        try:
            return payload.decode("utf-8")
        except UnicodeDecodeError:
            return {"hex": payload.hex()}
