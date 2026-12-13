import tempfile
import unittest
from datetime import time
from pathlib import Path

import yaml

from panel_core import load_settings, is_night, normalize_state, pin_matches


class PanelCoreTests(unittest.TestCase):
    def test_pin_preserves_leading_zero(self):
        self.assertTrue(pin_matches("0123", "0123"))
        self.assertFalse(pin_matches("0123", "123"))
        self.assertFalse(pin_matches("0123", "0124"))

    def test_state(self):
        self.assertEqual(normalize_state("ARMED HOME"), "armed_home")
        self.assertEqual(normalize_state("pending"), "pending")
        self.assertIsNone(normalize_state("not a state"))

    def test_day_night_boundaries(self):
        day, night = time(6, 30), time(22)
        self.assertTrue(is_night(time(1), day, night))
        self.assertFalse(is_night(day, day, night))
        self.assertTrue(is_night(night, day, night))
        self.assertFalse(is_night(time(12), day, night))
        self.assertTrue(is_night(time(12), time(22), time(6)))
        self.assertFalse(is_night(time(23), time(22), time(6)))

    def test_settings(self):
        example = Path(__file__).resolve().parents[1] / "settings.example.yaml"
        data = yaml.safe_load(example.read_text())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.yaml"

            def save():
                path.write_text(yaml.safe_dump(data))

            save()
            with self.assertRaises(ValueError):
                load_settings(path)
            data["alarm"]["code"] = "0123"
            data["mqtt"]["username"] = "test-user"
            data["mqtt"]["pass"] = "test-only-password"
            save()
            self.assertEqual(load_settings(path)["alarm"]["code"], "0123")
            data["dimmer"]["day_value"] = 200
            save()
            with self.assertRaises(ValueError):
                load_settings(path)
            data["dimmer"]["day_value"] = 80
            data["mqtt"]["com_topic"] = data["mqtt"]["state_topic"]
            save()
            with self.assertRaises(ValueError):
                load_settings(path)


if __name__ == "__main__":
    unittest.main()
