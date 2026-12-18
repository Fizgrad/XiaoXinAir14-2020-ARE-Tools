import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from fancontroller import i18n
from fancontroller import gui


class GuiHelpersTests(unittest.TestCase):
    def test_cpu_card_summary_shows_temperature_and_frequency(self):
        metrics = {
            "cpu_mhz": 1614.4,
            "temperatures": [
                {"name": "GPU (edge)", "celsius": 48.0, "kind": "gpu"},
                {"name": "CPU (Tctl)", "celsius": 68.4, "kind": "cpu"},
            ],
        }
        self.assertEqual(gui.cpu_summary(metrics), "68.4 °C · 1614 MHz")
        self.assertEqual(gui.cpu_summary({"cpu_mhz": 2400, "temperatures": []}), "2400 MHz")
        self.assertEqual(gui.cpu_summary({
            "cpu_mhz": None,
            "temperatures": [{"name": "CPU (Tctl)", "celsius": 44.9, "kind": "cpu"}],
        }), "44.9 °C")
        self.assertEqual(gui.cpu_summary({"temperatures": [
            {"name": "GPU (edge)", "celsius": 48.0, "kind": "gpu"}]}),
            gui.tr("暂无数据", "No data"))

    def test_control_and_status_helpers_follow_active_language(self):
        cases = (
            (True, "Fn+Q 散热模式", "充电中", "正常", "开启"),
            (False, "Fn+Q thermal mode", "Charging", "OK", "On"),
        )
        for chinese, profile_label, charging, health_ok, on in cases:
            with self.subTest(chinese=chinese), patch.object(i18n, "IS_CHINESE", chinese):
                self.assertEqual(gui.control_label("profile"), profile_label)
                self.assertEqual(gui.battery_status("Charging")[0], charging)
                self.assertEqual(gui.health_mark("ok")[0], health_ok)
                self.assertEqual(gui.control_value("conservation", "1"), on)


class LocaleImportTests(unittest.TestCase):
    def load_in_locale(self, language):
        linux_dir = Path(__file__).resolve().parents[1]
        env = os.environ.copy()
        for key in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
            env.pop(key, None)
        env["LANG"] = language
        env["PYTHONPATH"] = str(linux_dir)
        script = (
            "import json\n"
            "from fancontroller import APP_NAME\n"
            "from fancontroller.i18n import tr\n"
            "from fancontroller import gui\n"
            "print(json.dumps({"
            "'app_name': APP_NAME,"
            "'translated': tr('中文', 'English'),"
            "'profile_label': gui.control_label('profile'),"
            "'charging': gui.battery_status('Charging')[0],"
            "'cpu_summary': gui.cpu_summary({'cpu_mhz': 1614, 'temperatures': ["
            "{'name': 'CPU (Tctl)', 'celsius': 68.4, 'kind': 'cpu'}]})"
            "}, ensure_ascii=False))\n"
        )
        output = subprocess.check_output([sys.executable, "-c", script],
                                         env=env, text=True)
        return json.loads(output)

    def test_chinese_locale_localizes_application_ui(self):
        data = self.load_in_locale("zh_CN.UTF-8")
        self.assertEqual(data["app_name"], "小新控制中心")
        self.assertEqual(data["translated"], "中文")
        self.assertEqual(data["profile_label"], "Fn+Q 散热模式")
        self.assertEqual(data["charging"], "充电中")
        self.assertEqual(data["cpu_summary"], "68.4 °C · 1614 MHz")

    def test_english_locale_localizes_application_ui(self):
        data = self.load_in_locale("en_US.UTF-8")
        self.assertEqual(data["app_name"], "XiaoXin Control Center")
        self.assertEqual(data["translated"], "English")
        self.assertEqual(data["profile_label"], "Fn+Q thermal mode")
        self.assertEqual(data["charging"], "Charging")
        self.assertEqual(data["cpu_summary"], "68.4 °C · 1614 MHz")


if __name__ == "__main__":
    unittest.main()
