"""Publish made-up CSI packets to an MQTT broker, to test a hub without boards.

Every packet carries the reserved aa:bb:cc:dd MAC prefix, so the backend and
the dashboard label the result SIMULATED. Nothing is retained on the broker,
and the backend clears the readings 5 seconds after this stops.

    python -m tools.csi_simulator --host <hub> --seconds 60

A broker login comes from CSI_MQTT_USERNAME and CSI_MQTT_PASSWORD.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import sys
import time

import paho.mqtt.client as mqtt

from backend.main import CSI_SAMPLE_RATE, SIMULATED_MAC_PREFIX, SyntheticCSIGenerator


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=1883)
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--floor", type=int, default=1, choices=(1, 2, 3))
    parser.add_argument("--receivers", type=int, default=3, help="boards to imitate")
    args = parser.parse_args()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="csi-simulator")
    if username := os.environ.get("CSI_MQTT_USERNAME"):
        client.username_pw_set(username, os.environ.get("CSI_MQTT_PASSWORD"))
    refused: list[str] = []
    client.on_connect = lambda c, u, f, rc, p: refused.append(str(rc)) if rc != 0 else None
    client.connect(args.host, args.port)
    client.loop_start()
    deadline = time.monotonic() + 5
    while not client.is_connected() and not refused and time.monotonic() < deadline:
        time.sleep(0.05)
    if not client.is_connected():
        print(f"Broker refused the connection: {refused or 'timeout'}", file=sys.stderr)
        return 1

    boards = [
        (f"{SIMULATED_MAC_PREFIX}{args.floor:02x}:{i:02x}",
         SyntheticCSIGenerator(floor_id=args.floor, seed=i))
        for i in range(1, args.receivers + 1)
    ]
    start = time.monotonic()
    sent = 0
    try:
        while (elapsed := time.monotonic() - start) < args.seconds:
            for mac, generator in boards:
                packet = dataclasses.replace(generator.generate(), rx_mac=mac)
                client.publish(f"csi/{args.floor}/{mac}", packet.to_bytes(), qos=0)
                sent += 1
            next_tick = (sent // len(boards)) / CSI_SAMPLE_RATE
            time.sleep(max(0.0, next_tick - elapsed))
    except KeyboardInterrupt:
        pass
    client.disconnect()
    client.loop_stop()
    print(f"Sent {sent} simulated packets in {time.monotonic() - start:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
