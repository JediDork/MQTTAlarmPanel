"""Touchscreen MQTT alarm client. Home Assistant remains the alarm authority."""
import io
import logging
import os
import socket
import threading
from datetime import datetime, time
from pathlib import Path
from time import monotonic
from urllib.request import urlopen
from uuid import uuid4

import paho.mqtt.client as mqtt
from kivy.config import Config

from panel_core import COMMANDS, load_settings, normalize_state, pin_matches, is_night

BASE = Path(__file__).resolve().parent
LOG = logging.getLogger(__name__)

from kivy.app import App
from kivy.clock import Clock, mainthread
from kivy.core.image import Image as CoreImage
from kivy.lang import Builder
from kivy.properties import ObjectProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.popup import Popup


class AlarmGridLayout(GridLayout):
    display = ObjectProperty(None)

    def processBtn(self, digit):
        if len(self.display.text) < 32:
            self.display.text += digit
        App.get_running_app().beep(0.12)

    def checkCode(self, code, mode):
        self.display.text = ""
        App.get_running_app().handle_action(code, mode)


class CameraView:
    """Read MJPEG or a JPEG response off the UI thread; render only on Kivy's thread."""

    def __init__(self, url):
        self.url = url
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.frame = None
        self.image = Image()
        self.label = Label(text="Connecting to camera…", size_hint_y=0.12)
        layout = BoxLayout(orientation="vertical")
        layout.add_widget(self.image)
        layout.add_widget(self.label)
        self.popup = Popup(title="Camera view", content=layout, size_hint=(0.95, 0.95))
        self.popup.bind(on_dismiss=self.stop)
        self.update = Clock.schedule_interval(self.render, 0.2)
        threading.Thread(target=self.read, daemon=True).start()
        self.popup.open()

    def read(self):
        try:
            with urlopen(self.url, timeout=5) as response:
                buffer = bytearray()
                while not self.closed.is_set():
                    chunk = response.read1(8192) if hasattr(response, "read1") else response.read(8192)
                    if not chunk:
                        break
                    buffer.extend(chunk)
                    while True:
                        start = buffer.find(b"\xff\xd8")
                        if start < 0:
                            del buffer[:-1]
                            break
                        end = buffer.find(b"\xff\xd9", start + 2)
                        if end < 0:
                            del buffer[:start]
                            break
                        with self.lock:
                            self.frame = bytes(buffer[start:end + 2])
                        del buffer[:end + 2]
                    if len(buffer) > 4 * 1024 * 1024:
                        raise ValueError("Camera frame exceeds limit")
        except Exception:
            self.failed()

    @mainthread
    def failed(self):
        if not self.closed.is_set():
            self.label.text = "Camera unavailable"

    def render(self, _dt):
        with self.lock:
            frame, self.frame = self.frame, None
        if frame:
            try:
                self.image.texture = CoreImage(io.BytesIO(frame), ext="jpeg",
                                               nocache=True).texture
                self.label.text = ""
            except Exception:
                self.label.text = "Invalid camera frame"

    def stop(self, *_args):
        self.closed.set()
        self.update.cancel()


class MQTTPanelApp(App):
    def __init__(self, settings, **kwargs):
        super().__init__(**kwargs)
        self.settings = settings
        self.mqtt_settings = settings["mqtt"]
        self.connected = False
        self.available = not bool(self.mqtt_settings.get("availability_topic"))
        self.state = None
        self.feedback = ""
        self.request = None
        self.pending_since = None
        self.failed_pins = 0
        self.locked_until = 0
        self.buzzer = None
        self.backlight = None
        self.beep_event = None
        self.last_brightness = None
        self.dimmer_mode = None
        self.camera = None
        self.events = []
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"alarm-panel-{socket.gethostname()}-{uuid4().hex[:8]}",
        )
        self.client.username_pw_set(self.mqtt_settings["username"], self.mqtt_settings["pass"])
        if self.mqtt_settings.get("tls", True):
            self.client.tls_set(ca_certs=self.mqtt_settings.get("ca_certs") or None)
        self.client.reconnect_delay_set(1, 30)
        self.client.on_connect = self.on_mqtt_connect
        self.client.on_disconnect = self.on_mqtt_disconnect
        self.client.on_message = self.on_mqtt_message
        self.client.on_subscribe = self.on_mqtt_subscribe

    def build(self):
        from kivy.core.window import Window
        Window.size = (int(self.settings["screen"]["x"]), int(self.settings["screen"]["y"]))
        Builder.load_file(str(BASE / "mqttpanel.kv"))
        return AlarmGridLayout()

    def load_kv(self, filename=None):
        # Load our layout explicitly in build(), exactly once.
        return False

    def on_start(self):
        self.setup_hardware()
        self.render_status()
        self.tick(0)
        self.events.append(Clock.schedule_interval(self.tick, 0.25))
        self.events.append(Clock.schedule_interval(self.update_dimmer, 30))
        self.update_dimmer(0)
        self.client.connect_async(self.mqtt_settings["broker"],
                                  int(self.mqtt_settings["port"]), keepalive=20)
        self.client.loop_start()

    def setup_hardware(self):
        if self.settings.get("piezo", {}).get("enabled", True):
            try:
                from gpiozero import Buzzer
                self.buzzer = Buzzer(int(self.settings["piezo"]["pin"]))
            except Exception:
                LOG.warning("GPIO buzzer unavailable; continuing without sound")
        if self.settings["dimmer"].get("enabled", True):
            try:
                from rpi_backlight import Backlight
                self.backlight = Backlight()
            except Exception:
                LOG.warning("Backlight unavailable; continuing without dimming")

    def beep(self, duration):
        if not self.buzzer or self.pending_since is not None:
            return
        if self.beep_event:
            self.beep_event.cancel()
        self.set_buzzer(True)
        self.beep_event = Clock.schedule_once(lambda _dt: self.set_buzzer(False), duration)

    def set_buzzer(self, enabled):
        if self.buzzer:
            try:
                self.buzzer.on() if enabled else self.buzzer.off()
            except Exception:
                LOG.warning("Buzzer operation failed")

    def set_brightness(self, value):
        if self.backlight and value != self.last_brightness:
            try:
                self.backlight.brightness = value
                self.last_brightness = value
            except Exception:
                LOG.warning("Backlight operation failed")

    def update_dimmer(self, _dt):
        d = self.settings["dimmer"]
        day = time(int(d["day_hour"]), int(d["day_min"]), int(d.get("day_sec", 0)))
        night = time(int(d["night_hour"]), int(d["night_min"]), int(d.get("night_sec", 0)))
        mode = "night" if is_night(datetime.now().time(), day, night) else "day"
        if mode != self.dimmer_mode:
            self.dimmer_mode = mode
            self.set_brightness(int(d[mode + "_value"]))

    def on_mqtt_connect(self, client, _userdata, _flags, reason_code, _properties):
        if reason_code.is_failure:
            self.connection_changed(False)
            return
        topics = [(self.mqtt_settings["state_topic"], 0)]
        for key in ("availability_topic", "backlight_topic"):
            if self.mqtt_settings.get(key):
                topics.append((self.mqtt_settings[key], 0))
        result, _mid = client.subscribe(topics)
        if result != mqtt.MQTT_ERR_SUCCESS:
            self.connection_changed(False)

    def on_mqtt_subscribe(self, _client, _userdata, _mid, reason_codes, _properties):
        self.connection_changed(bool(reason_codes) and not any(code.is_failure for code in reason_codes))

    def on_mqtt_disconnect(self, _client, _userdata, _flags, _reason_code, _properties):
        self.connection_changed(False)

    @mainthread
    def connection_changed(self, connected):
        self.connected = connected
        self.available = not bool(self.mqtt_settings.get("availability_topic"))
        self.state = None
        self.request = None
        self.feedback = ""
        self.clear_pending()
        self.render_status()

    def on_mqtt_message(self, _client, _userdata, message):
        try:
            payload = message.payload.decode("utf-8")
        except UnicodeDecodeError:
            return
        self.apply_message(message.topic, payload)

    @mainthread
    def apply_message(self, topic, payload):
        if not self.connected:
            return
        if topic == self.mqtt_settings["state_topic"]:
            state = normalize_state(payload)
            if state is None:
                self.state = None
                self.clear_pending()
                self.feedback = "Unrecognised alarm state"
                self.render_status()
                return
            previous = self.state
            self.state = state
            if self.request and (state == self.request[0] or
                                 (state in ("pending", "arming", "disarming") and state != previous)):
                self.request = None
                self.feedback = ""
            elif not self.request:
                self.feedback = ""
            if state == "pending":
                if previous != "pending":
                    self.pending_since = monotonic()
                    if self.beep_event:
                        self.beep_event.cancel()
                    self.set_buzzer(True)
            else:
                self.clear_pending()
        elif topic == self.mqtt_settings.get("availability_topic"):
            self.available = payload.strip().lower() == "online"
            if not self.available:
                self.state = None
                self.request = None
                self.clear_pending()
        elif topic == self.mqtt_settings.get("backlight_topic"):
            try:
                value = int(payload)
                if 1 <= value <= 100:
                    self.set_brightness(value)
            except ValueError:
                pass
        self.render_status()

    def clear_pending(self):
        self.pending_since = None
        self.root.ids.bar.value = 0
        self.set_buzzer(False)

    def render_status(self):
        if not self.connected:
            status = "MQTT OFFLINE"
        elif not self.available:
            status = "ALARM UNAVAILABLE"
        else:
            status = self.state.replace("_", " ").upper() if self.state else "STATE UNKNOWN"
        self.root.ids.status.text = status + ("\n" + self.feedback if self.feedback else "")

    def handle_action(self, code, mode):
        if not code:
            return
        now = monotonic()
        if now < self.locked_until:
            self.feedback = "PIN retry temporarily locked"
        elif not pin_matches(self.settings["alarm"]["code"], code):
            self.failed_pins += 1
            self.feedback = "Incorrect PIN"
            if self.failed_pins >= 5:
                self.locked_until = now + 30
                self.failed_pins = 0
        else:
            self.failed_pins = 0
            self.feedback = ""
            if mode in COMMANDS:
                self.send_command(mode)
            elif mode == "SETTINGS":
                Popup(title="Panel settings", size_hint=(0.9, 0.6),
                      content=Label(text="Edit the local settings.yaml file.\nRestart the panel to apply changes.")).open()
            elif mode == "SCREENSAVER":
                url = self.settings.get("camera", {}).get("url")
                if url:
                    self.camera = CameraView(url)
                else:
                    self.feedback = "Camera not configured"
        self.beep(0.2)
        self.render_status()

    def send_command(self, mode):
        if not self.connected or not self.available or not self.client.is_connected():
            self.feedback = "Not sent: alarm offline"
            return
        # Use non-retained QoS 0 to minimise stale command replay on reconnect.
        # The state topic, not publish(), reports the result.
        result = self.client.publish(self.mqtt_settings["com_topic"], mode,
                                     qos=0, retain=False)
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            self.feedback = "Not sent: MQTT error"
            return
        self.request = (COMMANDS[mode], monotonic() + 15)
        self.feedback = "Awaiting alarm state"

    def tick(self, _dt):
        self.root.ids.dtime.text = datetime.now().strftime("%a %d %b %H:%M:%S")
        now = monotonic()
        if self.request and now >= self.request[1]:
            self.request = None
            self.feedback = "Command not confirmed"
            self.render_status()
        if self.pending_since is not None:
            duration = float(self.settings["alarm"].get("pending_seconds", 60))
            elapsed = min(now - self.pending_since, duration)
            self.root.ids.bar.value = 60 * elapsed / duration
            if elapsed >= duration:
                self.set_buzzer(False)

    def on_stop(self):
        for event in self.events:
            event.cancel()
        if self.camera:
            self.camera.stop()
        if self.beep_event:
            self.beep_event.cancel()
        self.set_buzzer(False)
        if self.buzzer:
            self.buzzer.close()
        self.client.disconnect()
        self.client.loop_stop()


def main():
    logging.basicConfig(level=logging.INFO)
    try:
        settings = load_settings(os.environ.get("ALARM_PANEL_CONFIG", BASE / "settings.yaml"))
        Config.set("graphics", "width", str(settings["screen"]["x"]))
        Config.set("graphics", "height", str(settings["screen"]["y"]))
        os.chdir(BASE)
        MQTTPanelApp(settings).run()
    except (OSError, KeyError, TypeError, ValueError) as exc:
        # Do not log YAML content or arbitrary values that may contain secrets.
        LOG.error("Panel startup failed (%s). Check the local settings and hardware.", type(exc).__name__)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
