# MQTT Alarm Panel

A lightweight, touch-friendly Python/Kivy alarm keypad for a Raspberry Pi. Home Assistant owns the alarm state and automation; the panel sends commands and displays the state received via MQTT.

Originally created in 2018 for the official 800 × 480 Raspberry Pi touchscreen. This refresh preserves the original keypad and local-first approach while updating the runtime and connection handling.

![Original keypad](Screenshot.png) ![Original settings screen (2018)](Screenshot2.png)

## Features

- Arm home, arm away and disarm using a masked local PIN.
- Live MQTT alarm state, reconnect handling and explicit offline/unknown-state indicators.
- Pending-state countdown estimate and optional GPIO buzzer.
- Scheduled day/night brightness and optional MQTT brightness control.
- Optional JPEG/MJPEG camera view.
- Configurable screen size, broker, topics and GPIO pin.
- No cloud service or AI required.

## Installation

Use Python 3.11 (the target for automated checks). Install any OS-level Kivy graphics dependencies required for your display environment; see the [Kivy installation documentation](https://kivy.org/doc/stable/gettingstarted/installation.html).

```sh
git clone https://github.com/JediDork/MQTTAlarmPanel.git
cd MQTTAlarmPanel
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

On Raspberry Pi, install the optional hardware dependencies instead:

```sh
python -m pip install -r requirements-pi.txt
```

GPIO and backlight are optional. If unavailable, the keypad still runs. Configure the appropriate GPIO permissions and display/backlight permissions for your OS; do not run the entire GUI as root. A supported graphics/display backend is required. Booting directly to a kiosk without a desktop is an intended deployment option, but the exact setup depends on Raspberry Pi OS and hardware and has not yet been validated for this refresh.

## Configuration

```sh
umask 077
cp settings.example.yaml settings.yaml
chmod 600 settings.yaml
```

Edit the local file with your own values. Set a quoted PIN of 4–32 digits, a dedicated MQTT account, host and topics. Do not commit real credentials or camera URLs. Set `ALARM_PANEL_CONFIG` to use a configuration file outside the checkout.

| Setting | Purpose |
| --- | --- |
| `alarm.code` | Local keypad PIN; quote to preserve leading zeros |
| `alarm.pending_seconds` | Estimated pending duration in seconds |
| `mqtt.broker`, `port` | MQTT broker address and port |
| `mqtt.username`, `pass` | Dedicated restricted broker account |
| `mqtt.tls`, `ca_certs` | TLS enabled by default; optional CA certificate |
| `mqtt.state_topic`, `com_topic` | Home Assistant state and command topics |
| `mqtt.availability_topic` | Optional alarm availability topic with online/offline messages |
| `mqtt.backlight_topic` | Optional dedicated brightness topic, values 1–100 |
| `screen.x`, `y` | Display resolution |
| `piezo.enabled`, `pin` | Optional GPIO buzzer, BCM numbering |
| `dimmer` | Day/night times and brightness (1–100 percent) |
| `camera.url` | Optional local JPEG or MJPEG endpoint |

### Home Assistant

Use the [Manual MQTT alarm control panel](https://www.home-assistant.io/integrations/manual_mqtt/) integration, or a compatible backend with the same MQTT contract. Example (merge into your existing configuration, do not replace your alarm or automations):

```yaml
alarm_control_panel:
  - platform: manual_mqtt
    state_topic: home/alarm
    command_topic: home/alarm/set
    pending_time: 60
```

The panel publishes ARM_HOME, ARM_AWAY and DISARM; it receives states such as disarmed, armed_home, armed_away, pending and triggered. Configure matching topics, a reliable initial state publication, and the same pending duration. If no initial state is supplied, the panel shows STATE UNKNOWN until the backend publishes a state. An explicit PIN-authorised command may still be sent when MQTT is connected and availability (if configured) is online.

### Security and limitations

- The PIN protects the **local keypad**, not the MQTT command endpoint. Home Assistant's legacy manual_mqtt integration does not require a PIN on MQTT commands. Restrict the panel account to publishing on its command topic and subscribing to the required state/availability/backlight topics. Do not expose the broker or command topics publicly.
- Use TLS with certificate validation. Only set tls to false for an intentionally isolated trusted network, and understand that credentials and commands then travel unencrypted.
- Keep the local configuration readable only by the panel service account. Five incorrect PIN attempts cause a 30-second local lockout; keep another independent way to operate the alarm.
- Commands are non-retained QoS 0 and the panel does not optimistically change the alarm state. It reports an unconfirmed request after 15 seconds without an expected state or transition. MQTT state messages are not correlated transaction acknowledgements; retained messages may be stale.
- The pending progress bar is a local estimate, not the alarm's authoritative countdown. Broker connectivity is not proof that Home Assistant is healthy. Configure availability and initial state publication where possible.
- Test the panel with a non-production broker/alarm before relying on it. The refresh has not been hardware-tested and is not a certified security system.

## Run

```sh
. .venv/bin/activate
python main.py
```

Enter the PIN and choose the corresponding keypad icon. The settings icon explains how to edit the local configuration; configuration changes require restarting the application. The CCTV icon opens the configured camera. The clear button erases the PIN entry.

## Upgrading from the 2018 version

Back up the existing settings file outside the repository **before** pulling changes: the previously tracked settings.yaml is removed in this refresh. Create a new private configuration from settings.example.yaml and copy across relevant non-secret settings.

- Enter fresh broker credentials and PIN, and explicitly configure TLS and port.
- Convert old brightness values on the 0–255 scale to percentages (old value × 100 / 255, rounded and at least 1).
- Configure a camera URL explicitly if used; the old hardcoded endpoint is removed.
- The original on-screen settings editor is replaced with file-based administration. No system reboot or root-level restart is required.
- Historical Git commits may still contain old settings and camera credentials. Rotate anything that was real; removing files from the current branch does not erase Git history.

## Development

| File | Responsibility |
| --- | --- |
| main.py | Kivy lifecycle, MQTT client, camera view and optional hardware |
| panel_core.py | Configuration validation and pure alarm/display helpers |
| mqttpanel.kv | Original touch keypad layout and visual assets |
| settings.example.yaml | Public configuration template |
| tests/ | Hardware-independent unit tests |

```sh
python -m unittest discover -s tests -v
python -m compileall -q main.py panel_core.py tests
```

GitHub Actions runs the same unit tests and syntax checks. They do not exercise the live MQTT connection, graphics stack or GPIO hardware.

## License

GNU General Public License v3. See [LICENSE](LICENSE).
