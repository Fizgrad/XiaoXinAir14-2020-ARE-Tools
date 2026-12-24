import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from xiaoxin_tools import i18n
from xiaoxin_tools import gui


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

    def test_cpu_card_keeps_tctl_and_shows_cores_in_detail(self):
        metrics = {"temperatures": [
            {"kind": "cpu_core", "name": "CPU Core 0", "celsius": 52.25,
             "clock_mhz": 1400, "power_w": 0.54},
            {"kind": "cpu", "name": "CPU (Tdie)", "celsius": 60.5},
            {"kind": "cpu", "name": "CPU (Tctl)", "celsius": 70.5},
        ]}
        self.assertEqual(gui.cpu_summary(metrics), "70.5 °C")
        self.assertIn("CPU (Tctl) · 70.5 °C", gui.cpu_detail(metrics))
        self.assertIn("CPU Core 0 · 52.25 °C · 1400 MHz · 0.540 W", gui.cpu_detail(metrics))
        self.assertEqual(gui.cpu_summary({"temperatures": metrics["temperatures"][:1]}),
                         gui.tr("核心最高 52.2 °C", "Core max 52.2 °C"))

    def test_gpu_memory_cpu_and_battery_details_are_formatted(self):
        metrics = {
            "cpu_model": "Test CPU",
            "cpu_governor": "schedutil",
            "cpu_scaling_driver": "acpi-cpufreq",
            "cpu_min_mhz": 1400,
            "cpu_max_mhz": 2100,
            "cpu_load": [0.1, 0.2, 0.3],
            "cpu_mhz": 1614.4,
            "temperatures": [{"name": "CPU (Tctl)", "celsius": 68.4, "kind": "cpu"}],
            "memory_used_gib": 6.0,
            "memory_total_gib": 8.0,
            "swap_total_gib": 2.0,
            "swap_used_gib": 0.5,
            "gpu_driver": "amdgpu",
            "gpu_percent": 14.0,
            "gpu_temp_celsius": 48.0,
            "gpu_power_w": 21.0,
            "gpu_sclk_mhz": 1500.0,
            "gpu_mclk_mhz": 1333.0,
            "gpu_vram_used_gib": 0.24,
            "gpu_vram_total_gib": 0.25,
            "gpu_gtt_used_gib": 1.14,
            "gpu_gtt_total_gib": 7.62,
        }
        self.assertEqual(gui.cpu_summary(metrics), "68.4 °C · 1614 MHz · schedutil")
        self.assertEqual(gui.cpu_summary(metrics, include_clock=False), "68.4 °C · schedutil")
        detail = gui.cpu_detail(metrics)
        self.assertIn("Test CPU", detail)
        self.assertIn("1614 MHz", detail)
        self.assertIn(gui.tr("调频策略：schedutil", "Governor: schedutil"), detail)
        self.assertIn("1400–2100 MHz", detail)
        self.assertIn(gui.tr("负载：0.10 / 0.20 / 0.30", "Load: 0.10 / 0.20 / 0.30"), detail)
        self.assertEqual(gui.gpu_summary(metrics), "48.0 °C · 21.0 W · 1500 MHz")
        self.assertEqual(gui.gpu_summary(metrics, include_clock=False), "48.0 °C · 21.0 W")
        gpu = gui.gpu_detail(metrics)
        self.assertIn("amdgpu", gpu)
        self.assertIn(gui.tr("显存 0.24 / 0.25 GiB", "VRAM 0.24 / 0.25 GiB"), gpu)
        self.assertIn("GTT 1.14 / 7.62 GiB", gpu)
        self.assertIn(gui.tr("显存频率 1333 MHz", "VRAM clock 1333 MHz"), gpu)
        self.assertEqual(gui.memory_summary(metrics),
                         "6.0 GiB / 8.0 GiB" + gui.tr(" · 交换 0.5/2.0 GiB",
                                                      " · Swap 0.5/2.0 GiB"))
        self.assertIn(gui.tr("交换空间 0.5 / 2.0 GiB", "Swap 0.5 / 2.0 GiB"),
                      gui.memory_detail(metrics))
        self.assertEqual(gui.battery_extra(
            {"technology": "Li-ion", "voltage_v": 12.95, "temperature_c": 31.5}),
            "Li-ion · 12.95 V · 31.5 °C")
        self.assertEqual(gui.battery_extra({}), "")

    def test_inventory_tree_groups_devices_and_exposes_field_rows(self):
        tree = gui.inventory_tree([
            {"category": "网络", "name": "wlo1", "summary": "已连接 · -45 dBm (93%)",
             "details": "AA:BB · 已连接 · 信号 -45 dBm (93%)",
             "fields": [{"label": "MAC 地址", "value": "AA:BB"},
                        {"label": "信号", "value": "-45 dBm (93%)"}]},
            {"category": "网络", "name": "eth0", "summary": "未连接", "details": "未连接",
             "fields": [{"label": "状态", "value": "未连接"}]},
            {"category": "存储", "name": "nvme0n1", "details": "Example NVMe · 512.0 GB"},
        ])
        self.assertEqual([category["title"] for category in tree], ["网络", "存储"])
        self.assertEqual([device["name"] for device in tree[0]["devices"]], ["wlo1", "eth0"])
        self.assertEqual(tree[0]["devices"][0]["fields"][0],
                         {"label": "MAC 地址", "value": "AA:BB"})
        self.assertEqual(tree[0]["devices"][0]["summary"], "已连接 · -45 dBm (93%)")
        self.assertEqual(tree[1]["devices"][0]["fields"], [
            {"label": "Example NVMe", "value": ""},
            {"label": "512.0 GB", "value": ""},
        ])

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


class TemperatureChartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not gui.Gtk.init_check()[0]:
            raise unittest.SkipTest("GTK display unavailable")

    def setUp(self):
        self.chart = gui.TemperatureChart()
        self.addCleanup(self.chart.destroy)
        self.chart.show_all()
        self.tctl = {"name": "CPU (Tctl)", "kind": "cpu", "celsius": 68.5}
        self.core = {"name": "CPU Core 0", "kind": "cpu_core", "celsius": 51.25}

    def test_switch_keeps_sampling_hidden_history_and_handles_gaps(self):
        chart = self.chart
        with patch("xiaoxin_tools.trends.sample_time", return_value=0) as clock:
            chart.add([self.tctl])
            self.assertFalse(chart.selector.get_visible())
            self.assertEqual(chart.summary.get_text(), "")
            clock.return_value = 2
            chart.add([self.tctl, self.core])
            self.assertTrue(chart.selector.get_visible())
            self.assertEqual(chart.stack.get_visible_child_name(), "devices")
            self.assertIn("51.2 °C", chart.summary.get_text())
            self.assertNotIn("CPU Core 0", chart.devices.legend_labels)
            chart.selector.set_active_id("cores")
            self.assertEqual(chart.stack.get_visible_child_name(), "cores")
            clock.return_value = 4
            chart.add([self.tctl])
            chip, reading = chart.cores.legend_labels["CPU Core 0"]
            self.assertEqual(reading.get_text(), gui.tr("暂无数据", "No data"))
            self.assertIsNone(chip.get_tooltip_text())
            self.assertNotIn("51.2", chart.summary.get_text())
            clock.return_value = 6
            chart.add([self.tctl, self.core])
            self.assertEqual(chart.cores.history.series()["CPU Core 0"],
                             [[(2, 51.25)], [(6, 51.25)]])
            self.assertEqual(len(chart.devices.history.series()["CPU (Tctl)"][0]), 4)
            clock.return_value = 307
            chart.add([self.tctl])
            self.assertFalse(chart.selector.get_visible())
            self.assertEqual(chart.stack.get_visible_child_name(), "devices")

    def test_cores_without_hwmon_are_visible_immediately(self):
        self.chart.add([self.core])
        self.assertFalse(self.chart.selector.get_visible())
        self.assertEqual(self.chart.stack.get_visible_child_name(), "cores")

    def test_frequency_views_preserve_history_and_clear_missing_samples(self):
        chart = self.chart
        metrics = {"cpu_mhz": 2700, "cpu_core_mhz": [1400, 4000, None],
                   "gpu_sclk_mhz": 1500, "gpu_mclk_mhz": 800}
        with patch("xiaoxin_tools.trends.sample_time", return_value=0) as clock:
            chart.add([self.tctl, self.core], metrics)
            clock.return_value = 2
            chart.add([self.tctl, self.core], metrics)
            chart.mode.set_active_id("frequency")
            self.assertEqual(chart.stack.get_visible_child(), chart.frequencies)
            self.assertTrue(chart.selector.get_visible())
            self.assertEqual(chart.frequencies.history.latest(), {
                gui.tr("CPU 平均", "CPU average"): 2700,
                gui.tr("GPU 核心", "GPU core"): 1500,
                gui.tr("GPU 显存", "GPU memory"): 800,
            })
            self.assertIn("4000 MHz", chart.summary.get_text())
            self.assertIn("2700 MHz", chart.summary.get_text())
            chart.selector.set_active_id("cores")
            self.assertEqual(chart.stack.get_visible_child(), chart.core_frequencies)
            name = gui.tr("CPU 核心 1", "CPU Core 1")
            self.assertEqual(len(chart.core_frequencies.legend_labels), 2)
            _, reading = chart.core_frequencies.legend_labels[name]
            self.assertEqual(reading.get_text(), "4000 MHz")
            clock.return_value = 4
            chart.add([self.tctl])
            self.assertEqual(reading.get_text(), gui.tr("暂无数据", "No data"))
            self.assertNotIn("4000", chart.summary.get_text())
            clock.return_value = 6
            chart.add([self.tctl, self.core], metrics)
            self.assertEqual(chart.core_frequencies.history.series()[name],
                             [[(0, 4000), (2, 4000)], [(6, 4000)]])
            chart.mode.set_active_id("temperature")
            self.assertEqual(chart.stack.get_visible_child(), chart.cores)
            self.assertIn("51.2 °C", chart.summary.get_text())
            self.assertEqual(len(chart.devices.history.series()["CPU (Tctl)"][0]), 4)
            clock.return_value = 307
            chart.add([self.tctl], {"gpu_sclk_mhz": 921})
            chart.mode.set_active_id("frequency")
            self.assertFalse(chart.selector.get_visible())
            self.assertEqual(chart.stack.get_visible_child(), chart.frequencies)
            self.assertEqual(chart.summary.get_text(), "")

    def test_frequency_tile_is_independent_of_utilization_and_clears_on_error(self):
        tile = gui.ResourceChart("GPU", "#ab65d9", "GPU clock")
        self.addCleanup(tile.destroy)
        tile.add([], 1361.8)
        self.assertEqual(tile.value_label.get_text(), "—")
        self.assertEqual(tile.clock_label.get_text(), "1362 MHz")
        tile.add([])
        self.assertEqual(tile.clock_label.get_text(), "— MHz")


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
            "from xiaoxin_tools import APP_NAME\n"
            "from xiaoxin_tools.i18n import tr\n"
            "from xiaoxin_tools import gui\n"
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
