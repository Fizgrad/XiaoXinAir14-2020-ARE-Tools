from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from xiaoxin_tools import i18n
from xiaoxin_tools.backend import Backend
from xiaoxin_tools.core_temperatures import core_detail, core_summary, decode_core_temperatures
from xiaoxin_tools.i18n import tr


# Ryzen 5 4600U, Linux 6.8. Slots 2 and 7 report 42.75 and 44.50 °C
# even though the six enabled cores occupy slots 0, 1, 3, 4, 5 and 6.
RENOIR = bytes.fromhex("""
    80 00 02 02 62 11 f8 11 2a 12 3d 13 b3 10 1e 14
    37 14 f2 12 7c 15 62 11 f2 12 37 14 b5 0a 00 00
    85 cf af ff a8 07 00 00 15 00 39 42 82 04 ff ff
    a5 09 44 09 00 00 ed 08 e3 06 25 04 3b 0f 00 00
    3f 04 ed 01 ff ff d9 03 90 01 ff ff dc 05 bd 01
    06 00 20 03 90 01 90 01 a0 0f a0 0f 00 00 a0 0f
    f1 06 a0 0f a0 0f 00 00 a0 0f a0 0f 00 00 00 00
    f4 75 ff ff ff ff ff ff 00 00 00 00 00 00 00 00
""")


class CoreTemperatureTests(unittest.TestCase):
    def test_six_physical_cores_from_eight_slots(self):
        sensors = decode_core_temperatures(RENOIR, 6)
        self.assertEqual([s["core"] for s in sensors], list(range(6)))
        self.assertEqual([s["celsius"] for s in sensors], [46.5, 49.25, 51.5, 51.75, 48.5, 55.0])
        self.assertEqual(sensors[3], {
            "kind": "cpu_core", "name": tr("CPU 核心 3", "CPU Core 3"), "core": 3,
            "celsius": 51.75, "clock_mhz": 1777, "power_w": 1.763})

    def test_core_mapping_follows_the_active_slots(self):
        table = bytearray(RENOIR)
        struct.pack_into("<8H", table, 48, 12, 0, 0, 24, 0, 0, 0xffff, 128)
        struct.pack_into("<8H", table, 88, 0, 0, 1700, 2000, 0, 0, 0xffff, 1200)
        sensors = decode_core_temperatures(table, 4)
        self.assertEqual([s["celsius"] for s in sensors], [46.5, 42.75, 51.5, 44.5])
        self.assertIsNone(sensors[0]["clock_mhz"])
        self.assertEqual(sensors[1]["power_w"], 0)
        struct.pack_into("<8H", table, 88, *([2000] * 8))
        sensors = decode_core_temperatures(table, 8)
        self.assertEqual(len(sensors), 8)
        self.assertIsNone(sensors[6]["power_w"])
        self.assertNotIn(" W", core_detail(sensors[6]))

    def test_invalid_temperature_does_not_shift_later_core_numbers(self):
        table = bytearray(RENOIR)
        struct.pack_into("<4H", table, 8, 0, 0xffff, 5200, 15001)
        sensors = decode_core_temperatures(table, 6)
        self.assertEqual([s["core"] for s in sensors], [3, 4, 5])
        self.assertEqual(sensors[0]["celsius"], 51.75)

    def test_rejects_wrong_size_revision_or_physical_core_count(self):
        for data in (b"", RENOIR[:24], RENOIR[:-1], RENOIR + b"\x00",
                     b"\x78" + RENOIR[1:], b"\x80\x00\x01\x02" + RENOIR[4:],
                     b"\x80\x00\x02\x03" + RENOIR[4:], RENOIR[:4] + bytes(124)):
            with self.subTest(size=len(data), header=data[:4]):
                self.assertEqual(decode_core_temperatures(data, 6), [])
        for count in (0, 5, 8, 12):
            self.assertEqual(decode_core_temperatures(RENOIR, count), [])

    def test_summary_and_detail_are_localized_and_use_only_valid_cores(self):
        self.assertEqual(core_summary([]), "")
        for chinese, name, summary in (
                (True, "CPU 核心 3", "最高 55.0 °C（CPU 核心 5）· 平均 50.4 °C"),
                (False, "CPU Core 3", "Max 55.0 °C (CPU Core 5) · Avg 50.4 °C")):
            with self.subTest(chinese=chinese), patch.object(i18n, "IS_CHINESE", chinese):
                sensors = decode_core_temperatures(RENOIR, 6)
                self.assertEqual(core_detail(sensors[3]), name + " · 51.75 °C · 1777 MHz · 1.763 W")
                self.assertEqual(core_summary(sensors), summary)


class ApuBackendTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.backend = Backend(self.root)
        self.cpuinfo = self.root / "proc/cpuinfo"
        self.cpuinfo.parent.mkdir()
        self.cpuinfo.write_text("siblings : 12\ncpu cores : 6\n")
        self.gpu = self.root / "sys/class/drm/card12/device"
        self.gpu.mkdir(parents=True)
        driver = self.root / "sys/bus/pci/drivers/amdgpu"
        driver.mkdir(parents=True)
        (self.gpu / "driver").symlink_to(driver)
        self.table = self.gpu / "gpu_metrics"
        self.table.write_bytes(RENOIR)
        tctl = self.root / "sys/class/hwmon/hwmon2"
        tctl.mkdir(parents=True)
        (tctl / "name").write_text("k10temp")
        (tctl / "temp1_label").write_text("Tctl")
        (tctl / "temp1_input").write_text("58500")
        self.tctl = {"name": "CPU (Tctl)", "kind": "cpu", "celsius": 58.5}

    def test_apu_discovery_is_independent_of_selected_gpu_and_connectors(self):
        first = self.root / "sys/class/drm/card0/device"
        first.mkdir(parents=True)
        (first / "gpu_busy_percent").write_text("17")
        (first / "driver").symlink_to(self.gpu / "driver")
        (first / "gpu_metrics").write_bytes(b"unknown")
        connector = self.root / "sys/class/drm/card0-eDP-1/device"
        connector.mkdir(parents=True)
        (connector / "driver").symlink_to(self.gpu / "driver")
        (connector / "gpu_metrics").write_bytes(RENOIR[:8] + b"\x01\x10" + RENOIR[10:])
        metrics = self.backend.metrics()
        self.assertEqual(metrics["gpu_percent"], 17)
        self.assertIsNone(metrics["gpu_sclk_mhz"])
        self.assertEqual(metrics["cpu_core_mhz"], [4000, 4000, 4000, 1777, 4000, 4000])
        self.assertEqual(metrics["temperatures"], [self.tctl] + decode_core_temperatures(RENOIR, 6))
        self.assertEqual(self.table.read_bytes(), RENOIR)
        self.assertEqual(self.backend.health(metrics, [])[1]["level"], "ok")

    def test_clocks_survive_invalid_temperatures_and_ignore_disabled_slots(self):
        table = bytearray(RENOIR)
        struct.pack_into("<8H", table, 8, *([0xffff] * 8))
        self.table.write_bytes(table)
        self.cpuinfo.write_text("cpu cores : 6\ncpu MHz : 1410\ncpu MHz : 1600\n")
        metrics = self.backend.metrics()
        self.assertEqual(metrics["temperatures"], [self.tctl])
        self.assertEqual(metrics["cpu_core_mhz"], [4000, 4000, 4000, 1777, 4000, 4000])
        self.assertEqual(metrics["cpu_mhz"], 3629.5)
        self.assertEqual(metrics["gpu_sclk_mhz"], 1500)
        self.assertIsNone(metrics["gpu_mclk_mhz"])
        struct.pack_into("<H", table, 88, 0xffff)
        struct.pack_into("<H", table, 76, 0xffff)
        self.table.write_bytes(table)
        metrics = self.backend.metrics()
        self.assertEqual(metrics["cpu_core_mhz"], [None, 4000, 4000, 1777, 4000, 4000])
        self.assertEqual(metrics["cpu_mhz"], 3555.4)
        self.assertIsNone(metrics["gpu_sclk_mhz"])

    def test_unsupported_metrics_do_not_supply_stale_or_guessed_clocks(self):
        self.cpuinfo.write_text("cpu cores : 4\ncpu MHz : 1925\n")
        metrics = self.backend.metrics()
        self.assertEqual(metrics["cpu_core_mhz"], [])
        self.assertEqual(metrics["cpu_mhz"], 1925)
        self.assertEqual(metrics["gpu_sclk_mhz"], 1500)
        self.table.write_bytes(RENOIR[:3] + b"\x03" + RENOIR[4:])
        metrics = self.backend.metrics()
        self.assertIsNone(metrics["gpu_sclk_mhz"])
        self.assertEqual(metrics["cpu_core_mhz"], [])

    def test_transient_failure_retains_hwmon_and_retries_without_stale_data(self):
        self.assertEqual(len(self.backend.metrics()["temperatures"]), 7)
        self.table.unlink()
        self.assertEqual(self.backend.metrics()["temperatures"], [self.tctl])
        self.table.write_bytes(RENOIR[:80])
        self.assertEqual(self.backend.metrics()["temperatures"], [self.tctl])
        hot = bytearray(RENOIR)
        struct.pack_into("<H", hot, 14, 9100)
        self.table.write_bytes(hot)
        snapshot = self.backend.snapshot()
        self.assertEqual(len(snapshot["metrics"]["temperatures"]), 7)
        warning = snapshot["health"][1]
        self.assertEqual(warning["level"], "warning")
        self.assertIn(tr("CPU 核心 2", "CPU Core 2"), warning["detail"])

    def test_missing_topology_or_untrusted_table_falls_back_to_hwmon(self):
        self.cpuinfo.write_text("cpu cores : unknown\n")
        self.assertEqual(self.backend.metrics()["temperatures"], [self.tctl])
        self.cpuinfo.write_text("cpu cores : 6\n")
        outside = self.root / "outside-sysfs"
        self.table.rename(outside)
        self.table.symlink_to(outside)
        self.assertEqual(self.backend.metrics()["temperatures"], [self.tctl])
