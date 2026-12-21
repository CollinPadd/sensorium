# Deploying on the AYN Thor

The Thor is an Android 13 handheld built for emulation: Snapdragon 8 Gen 2, 8–16 GB LPDDR5X, a
6" 1080p 120 Hz AMOLED on top and a 3.92" touch AMOLED below, USB 3.1 Type-C with host mode,
Wi-Fi 7, Bluetooth 5.3, an array microphone, gyro/accelerometer/magnetometer/light/proximity/Hall
sensors, a 6000 mAh battery, active cooling, and a micro-SD slot. **No camera. GPS not
confirmed; assume absent.**

That makes it an unusually good body for this harness: a radio-and-motion instrument with a
battery that lasts a day under load, a fan so it can run a demodulator without throttling, and a
second screen that wants to be a status/dialog surface. These notes are what you need to run the
Python harness on it unrooted. The Kotlin shell for the bottom screen is roadmap.

## 1. Termux

Install Termux and Termux:API from F-Droid (the Play Store builds are stale and can't talk to
each other).

```sh
pkg update && pkg upgrade
pkg install python git termux-api termux-services
termux-setup-storage
```

Then:

```sh
git clone <this repo> ~/sensorium && cd ~/sensorium
pip install -e ".[dev]"
```

`bleak`, `zeroconf`, and `paho-mqtt` are pure Python or have Termux wheels; install the extras
you want (`pip install -e ".[ble,mdns,mqtt]"`). `pyusb` isn't needed — the `usb` transport falls
back to `/sys/bus/usb/devices`, which is readable unrooted.

## 2. Credentials

```sh
echo 'export ANTHROPIC_API_KEY=sk-ant-...' >> ~/.bashrc
```

(Or `ant auth login` if the CLI is available on your build; the SDK picks up the profile.)

## 3. Keeping the loop alive

Android 13 aggressively kills background processes. Three things, all needed:

1. **Battery optimization exemption** for Termux: Settings → Apps → Termux → Battery →
   Unrestricted.
2. **Wake lock**: `termux-wake-lock` at the start of your service script.
3. **A service** via `termux-services`, so the loop restarts if it dies:

   ```sh
   mkdir -p $PREFIX/var/service/sensorium
   cat > $PREFIX/var/service/sensorium/run <<'EOF'
   #!/data/data/com.termux/files/usr/bin/sh
   termux-wake-lock
   cd /data/data/com.termux/files/home/sensorium
   exec python -m sensorium.cli --root /data/data/com.termux/files/home/sensorium-var run --poll 60
   EOF
   chmod +x $PREFIX/var/service/sensorium/run
   sv-enable sensorium
   sv up sensorium
   ```

Keep `--poll` generous. The loop sleeps until the next wake is due; polling is only a safety net
for the case where the clock jumps.

## 4. What the device can sense without extra hardware

The `PhysiologySensor` already reads battery via `termux-battery-status` and thermal zones via
`/sys/class/thermal`. First-class `termux-api` transports are on the roadmap; today, the
fastest way to get Android sensors into the observation store is an MQTT bridge:

```sh
# one-liner publisher, e.g. in another service
while true; do
  termux-sensor -s "Accelerometer" -n 1 | mosquitto_pub -t thor/sensor/accel -l
  termux-wifi-scaninfo | mosquitto_pub -t thor/wifi/scan -l
  sleep 30
done
```

With `SENSORIUM_MQTT_URL=mqtt://localhost:1883` and a local broker (`pkg install mosquitto`),
the agent will discover `thor/sensor/accel` and `thor/wifi/scan` as endpoints, probe them, and
write adapters for them on its own. This is intentionally the same path as any other sensor.

## 5. Radios

For an RTL-SDR on the Thor:

- Use a **powered OTG hub**. An RTL-SDR draws ~300 mA and runs hot; the Thor can source it, but
  you'll want the margin and you'll want to charge at the same time.
- The harness's `usb` transport will see the dongle (`0bda:2838`) on the bus. That's all it
  does. An IQ device isn't parsed, it's demodulated; run a decoder as a process and have it
  publish to MQTT:
  - AIS: `rtl_ais` → NMEA → MQTT, or the AIS Share app → UDP → a tiny relay.
  - ADS-B: `dump1090` (Android builds exist) → its JSON endpoint on the LAN → the `mdns`/HTTP
    path, or publish to MQTT.
- The agent's arrival check for the dongle is `{"transport": "usb", "match": {"vid": "0bda",
  "pid": "2838"}}`. Once it fires, expect the agent to file a follow-up `software` request for
  the decoder — that's the intended loop, not a gap.

## 6. The bottom screen (roadmap)

The Thor's 3.92" touchscreen is a natural place for an RF-scanner-style guided dialog: one
prompt at a time, big touch targets, confirm/advance. The plan is a small Kotlin activity that
reads the SQLite file the harness writes (requests, pending wakes, latest observations) and
renders: open requests with approve/deny, the next wake and its intent, and a scrolling
observation tail on the top screen. The harness already exposes everything it needs; the
activity is a view.

## 7. Pulling state off the device

```sh
adb pull /data/data/com.termux/files/home/sensorium-var ./thor-var
sqlite3 ./thor-var/sensorium.sqlite 'select kind, count(*) from observations group by 1'
cat ./thor-var/memory/semantic.md
```

Everything the agent is, is in that directory.
