"""Configuration and small, hardware-independent helpers for MQTTAlarmPanel."""
from datetime import time
from hmac import compare_digest
from pathlib import Path

import yaml

COMMANDS = {"ARM_HOME": "armed_home", "ARM_AWAY": "armed_away", "DISARM": "disarmed"}
STATES = frozenset({"disarmed", "armed_home", "armed_away", "armed_night",
                    "armed_vacation", "armed_custom_bypass", "arming",
                    "disarming", "pending", "triggered"})


def load_settings(path):
    with Path(path).open(encoding="utf-8") as stream:
        settings = yaml.safe_load(stream)
    if not isinstance(settings, dict):
        raise ValueError("Settings must be a YAML mapping")
    pin = settings["alarm"]["code"]
    if not isinstance(pin, str) or not pin.isascii() or not pin.isdigit() or len(pin) < 4:
        raise ValueError("alarm.code must be a quoted PIN of at least four digits")
    mqtt = settings["mqtt"]
    for key in ("broker", "state_topic", "com_topic"):
        if not isinstance(mqtt[key], str) or not mqtt[key].strip():
            raise ValueError(f"mqtt.{key} must not be empty")
    topics = [mqtt["state_topic"], mqtt["com_topic"]]
    if mqtt.get("availability_topic"):
        topics.append(mqtt["availability_topic"])
    if mqtt.get("backlight_topic"):
        topics.append(mqtt["backlight_topic"])
    if len(set(topics)) != len(topics) or any(
        any(c in topic for c in ("#", "+", "\x00")) for topic in topics
    ):
        raise ValueError("MQTT topics must be distinct, literal topics")
    port = int(mqtt["port"])
    if not 1 <= port <= 65535:
        raise ValueError("Invalid MQTT port")
    if not mqtt.get("username") or not mqtt.get("pass"):
        raise ValueError("Configure a dedicated MQTT username and password")
    for key in ("x", "y"):
        if int(settings["screen"][key]) <= 0:
            raise ValueError("Screen dimensions must be positive")
    dimmer = settings["dimmer"]
    for key in ("day", "night"):
        time(int(dimmer[key + "_hour"]), int(dimmer[key + "_min"]),
             int(dimmer.get(key + "_sec", 0)))
        if not 1 <= int(dimmer[key + "_value"]) <= 100:
            raise ValueError("Brightness must be 1–100; convert legacy 0–255 values")
    if float(settings["alarm"].get("pending_seconds", 60)) <= 0:
        raise ValueError("pending_seconds must be positive")
    return settings


def pin_matches(expected, entered):
    return compare_digest(expected.encode("utf-8"), entered.encode("utf-8"))


def normalize_state(payload):
    state = payload.strip().lower().replace(" ", "_")
    return state if state in STATES else None


def is_night(now, day, night):
    if day == night:
        return False
    return not (day <= now < night) if day < night else night <= now < day
