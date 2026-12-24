import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from xiaoxin_tools.backend import Backend
from xiaoxin_tools.i18n import tr


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.backend = Backend(self.root)

    def write(self, name, value):
        path = self.root / name.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(value) + "\n", encoding="utf-8")
        return path

    def battery(self, **values):
        values.setdefault("type", "Battery")
        for name, value in values.items():
            self.write(f"/sys/class/power_supply/BAT1/{name}", value)

    def controls(self):
        self.write("/sys/firmware/acpi/platform_profile", "balanced")
        self.write("/sys/firmware/acpi/platform_profile_choices", "low-power balanced performance")
        self.write("/sys/bus/platform/drivers/ideapad_acpi/VPC2004:00/conservation_mode", "0")
        self.write("/sys/bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock", "1")
        self.write("/sys/bus/platform/drivers/ideapad_acpi/VPC2004:00/usb_charging", "0")
        self.write("/sys/class/leds/platform::kbd_backlight/brightness", "0")
        self.write("/sys/class/leds/platform::kbd_backlight/max_brightness", "2")

    def test_missing_hardware_stays_unknown_and_json_serializable(self):
        snapshot = self.backend.snapshot()
        self.assertEqual(snapshot["batteries"], [])
        self.assertIsNone(snapshot["metrics"]["cpu_percent"])
        self.assertIsNone(snapshot["metrics"]["memory_percent"])
        self.assertFalse(any(control["available"] for control in snapshot["controls"].values()))
        self.assertEqual(snapshot["inventory"], [])
        self.assertTrue(any(check["level"] == "unknown" for check in snapshot["health"]))
        json.dumps(snapshot, allow_nan=False)

    def test_cpu_interval_excludes_guest_and_detects_reset(self):
        self.write("/proc/stat", "cpu 100 0 100 800 0 0 0 0 100 0")
        self.assertIsNone(self.backend.metrics()["cpu_percent"])
        self.write("/proc/stat", "cpu 150 0 100 850 0 0 0 0 150 0")
        self.assertEqual(self.backend.metrics()["cpu_percent"], 50)
        self.write("/proc/stat", "cpu 1 0 0 10 0 0 0 0 0 0")
        self.assertIsNone(self.backend.metrics()["cpu_percent"])

    def test_memory_and_sensor_units_ignore_invalid_sensors(self):
        self.write("/proc/meminfo", "MemTotal: 8388608 kB\nMemAvailable: 2097152 kB")
        self.write("/proc/cpuinfo", "cpu MHz : 2000.0\ncpu MHz : 3000.0\ncpu MHz : nan")
        self.write("/sys/class/hwmon/hwmon0/name", "k10temp")
        self.write("/sys/class/hwmon/hwmon0/temp1_input", "45625")
        self.write("/sys/class/hwmon/hwmon0/temp1_label", "Tctl")
        self.write("/sys/class/hwmon/hwmon0/temp2_input", "2147483647")
        self.write("/sys/class/hwmon/hwmon0/fan1_input", "2000")
        self.write("/sys/class/drm/card0/device/gpu_busy_percent", "14")
        metrics = self.backend.metrics()
        self.assertEqual(metrics["memory_percent"], 75)
        self.assertEqual(metrics["memory_total_gib"], 8)
        self.assertEqual(metrics["memory_used_gib"], 6)
        self.assertEqual(metrics["cpu_mhz"], 2500)
        self.assertEqual(metrics["temperatures"], [
            {"name": "CPU (Tctl)", "celsius": 45.6, "kind": "cpu"}])
        self.assertEqual(metrics["fans"][0]["rpm"], 2000)
        self.assertEqual(metrics["gpu_percent"], 14)

    def test_common_hwmon_sensors_have_friendly_names_and_kinds(self):
        sensors = {
            "hwmon0": ("amdgpu", "temp1", "edge", "44000"),
            "hwmon1": ("nvme", "temp1", "Composite", "40850"),
            "hwmon2": ("iwlwifi_1", "temp1", None, "46000"),
            "hwmon3": ("acpitz", "temp1", None, "44000"),
            "hwmon4": ("custom_driver", "temp1", "Board", "35000"),
        }
        for device, (driver, sensor, label, reading) in sensors.items():
            self.write(f"/sys/class/hwmon/{device}/name", driver)
            self.write(f"/sys/class/hwmon/{device}/{sensor}_input", reading)
            if label is not None:
                self.write(f"/sys/class/hwmon/{device}/{sensor}_label", label)
        temperatures = self.backend.metrics()["temperatures"]
        self.assertEqual(
            [(item["name"], item["kind"]) for item in temperatures],
            [("GPU (edge)", "gpu"), ("NVMe (Composite)", "storage"),
             ("Wi-Fi", "wifi"), ("ACPI", "acpi"), ("custom_driver / Board", "other")])

    def test_gpu_missing_zero_full_and_invalid_readings(self):
        self.assertIsNone(self.backend.metrics()["gpu_percent"])
        for value in (0, 100):
            with self.subTest(value=value):
                self.write("/sys/class/drm/card0/device/gpu_busy_percent", value)
                self.assertEqual(self.backend.metrics()["gpu_percent"], value)
        for value in (-1, 101, "nan", "inf", "invalid", ""):
            with self.subTest(value=value):
                self.write("/sys/class/drm/card0/device/gpu_busy_percent", value)
                self.assertIsNone(self.backend.metrics()["gpu_percent"])

    def test_gpu_skips_unavailable_cards_and_connector_metadata(self):
        self.write("/sys/class/drm/card0/device/gpu_busy_percent", "unavailable")
        self.write("/sys/class/drm/card0-eDP-1/status", "connected")
        self.write("/sys/class/drm/card0-eDP-1/modes", "1920x1080")
        self.write("/sys/class/drm/card1/device/gpu_busy_percent", 32)
        self.assertEqual(self.backend.metrics()["gpu_percent"], 32)

    def test_battery_energy_units_and_online_state(self):
        self.battery(energy_now=20000000, energy_full=40000000, energy_full_design=50000000,
                     power_now=10000000, capacity=50, cycle_count=66, status="Discharging")
        self.write("/sys/class/power_supply/AC/type", "Mains")
        self.write("/sys/class/power_supply/AC/online", "0")
        battery = self.backend.batteries()[0]
        self.assertEqual(battery["energy_now_wh"], 20)
        self.assertEqual(battery["energy_full_wh"], 40)
        self.assertEqual(battery["energy_design_wh"], 50)
        self.assertEqual(battery["health_percent"], 80)
        self.assertEqual(battery["power_w"], 10)
        self.assertEqual(battery["cycles"], 66)
        self.assertFalse(battery["online"])

    def test_battery_charge_conversion_uses_nominal_voltage(self):
        self.battery(charge_now=1000000, charge_full=2000000, charge_full_design=2500000,
                     voltage_min_design=10000000, voltage_now=12000000,
                     current_now=-1000000, status="Discharging")
        battery = self.backend.batteries()[0]
        self.assertEqual(battery["energy_now_wh"], 10)
        self.assertEqual(battery["energy_full_wh"], 20)
        self.assertEqual(battery["percent"], 50)
        self.assertEqual(battery["health_percent"], 80)
        self.assertEqual(battery["power_w"], 12)
        self.assertIsNone(battery["online"])

    def test_peripheral_or_absent_batteries_are_excluded(self):
        self.battery(scope="Device", capacity=50)
        self.assertEqual(self.backend.batteries(), [])
        self.battery(scope="System", present=0)
        self.assertEqual(self.backend.batteries(), [])

    def test_unknown_battery_values_stay_none(self):
        self.battery(energy_full="nan", energy_full_design=0, capacity="invalid", cycle_count=-1)
        battery = self.backend.batteries()[0]
        self.assertIsNone(battery["health_percent"])
        self.assertIsNone(battery["percent"])
        self.assertIsNone(battery["cycles"])
        self.assertIsNone(battery["power_w"])
        self.assertIsNone(battery["voltage_v"])
        self.assertIsNone(battery["technology"])
        self.assertIsNone(battery["temperature_c"])

    def test_zero_full_capacity_is_unknown_but_zero_power_and_cycles_are_valid(self):
        self.battery(energy_now=0, energy_full=0, energy_full_design=50000000,
                     power_now=0, cycle_count=0, capacity=0)
        battery = self.backend.batteries()[0]
        self.assertIsNone(battery["health_percent"])
        self.assertEqual(battery["percent"], 0)
        self.assertEqual(battery["power_w"], 0)
        self.assertEqual(battery["cycles"], 0)
        health = self.backend.health(batteries=[battery])
        self.assertTrue(any(item["level"] == "unknown" and tr("电池容量", "battery capacity") in item["name"]
                            for item in health))

    def test_allowlisted_control_write_and_readback(self):
        self.controls()
        self.assertEqual(self.backend.set_control("profile", "performance"), "performance")
        self.assertEqual(self.backend.set_control("conservation", "1"), "1")
        self.assertEqual(self.backend.set_control("keyboard_backlight", "2"), "2")
        self.assertEqual(self.backend.controls()["profile"]["value"], "performance")
        self.assertFalse(self.backend.controls()["fan_dust"]["available"])

    def test_invalid_names_values_and_fan_are_rejected_before_write(self):
        self.controls()
        for name, value in (("../../etc/passwd", "x"), ("profile", "balanced\nperformance"),
                            ("profile", "turbo"), ("conservation", "true"),
                            ("conservation", 1), ("keyboard_backlight", "3"), ("fan_dust", "2")):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                self.backend.set_control(name, value)
        self.assertEqual(self.backend.controls()["profile"]["value"], "balanced")
        self.assertEqual(self.backend.controls()["conservation"]["value"], "0")

    def test_unknown_hardware_state_disables_controls(self):
        self.controls()
        self.write("/sys/bus/platform/drivers/ideapad_acpi/VPC2004:00/fn_lock", "133")
        self.assertFalse(self.backend.controls()["fn_lock"]["available"])
        with self.assertRaises(ValueError):
            self.backend.set_control("fn_lock", "1")

    def test_sysfs_symlink_cannot_target_another_filesystem_tree(self):
        self.controls()
        victim = self.write("/etc/victim", "balanced")
        profile = self.root / "sys/firmware/acpi/platform_profile"
        profile.unlink()
        profile.symlink_to(victim)
        with self.assertRaises(ValueError):
            self.backend.set_control("profile", "performance")
        self.assertEqual(victim.read_text(), "balanced\n")

    def test_fixture_symlink_cannot_escape_fixture_root(self):
        self.controls()
        profile = self.root / "sys/firmware/acpi/platform_profile"
        profile.unlink()
        profile.symlink_to("/sys/firmware/acpi/platform_profile")
        with self.assertRaises(ValueError):
            self.backend.set_control("profile", "performance")

    def test_sysfs_class_symlinks_within_sys_are_supported(self):
        target = self.write("/sys/devices/platform/lenovo/leds/platform::fnlock/brightness", "1")
        link = self.root / "sys/class/leds/platform::fnlock"
        link.parent.mkdir(parents=True)
        link.symlink_to(target.parent)
        self.assertEqual(self.backend.set_control("fn_lock", "0"), "0")
        self.assertEqual(target.read_text(), "0\n")

    def test_metrics_include_cpu_clocks_load_gpu_memory_and_swap(self):
        self.write("/proc/cpuinfo",
                   "model name : Test Ryzen\nprocessor : 0\ncpu MHz : 2000.0\n"
                   "processor : 1\ncpu MHz : 3000.0")
        self.write("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor", "schedutil")
        self.write("/sys/devices/system/cpu/cpu0/cpufreq/scaling_driver", "acpi-cpufreq")
        self.write("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_min_freq", 1400000)
        self.write("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq", 2100000)
        self.write("/proc/loadavg", "0.25 0.50 0.75 1/100 1234")
        self.write("/proc/meminfo",
                   "MemTotal: 8388608 kB\nMemAvailable: 2097152 kB\n"
                   "SwapTotal: 2097152 kB\nSwapFree: 1572864 kB")
        self.write("/sys/class/hwmon/hwmon0/name", "amdgpu")
        self.write("/sys/class/hwmon/hwmon0/temp1_label", "edge")
        self.write("/sys/class/hwmon/hwmon0/temp1_input", 48000)
        self.write("/sys/class/hwmon/hwmon0/power1_input", 21000000)
        self.write("/sys/class/drm/card1/device/gpu_busy_percent", 14)
        self.write("/sys/class/drm/card1/device/mem_info_vram_total", 268435456)
        self.write("/sys/class/drm/card1/device/mem_info_vram_used", 256675840)
        self.write("/sys/class/drm/card1/device/mem_info_gtt_total", 8182898688)
        self.write("/sys/class/drm/card1/device/mem_info_gtt_used", 1219878912)
        self.write("/sys/class/drm/card1/device/pp_dpm_sclk",
                   "0: 200Mhz \n1: 1500Mhz *\n2: 2100Mhz ")
        self.write("/sys/class/drm/card1/device/pp_dpm_mclk",
                   "0: 400Mhz \n1: 1333Mhz *")
        driver = self.root / "sys/bus/pci/drivers/amdgpu"
        driver.mkdir(parents=True)
        (self.root / "sys/class/drm/card1/device/driver").symlink_to(driver)

        metrics = self.backend.metrics()
        self.assertEqual(metrics["cpu_model"], "Test Ryzen")
        self.assertEqual(metrics["cpu_mhz"], 2500)
        self.assertEqual(metrics["cpu_governor"], "schedutil")
        self.assertEqual(metrics["cpu_scaling_driver"], "acpi-cpufreq")
        self.assertEqual(metrics["cpu_min_mhz"], 1400)
        self.assertEqual(metrics["cpu_max_mhz"], 2100)
        self.assertEqual(metrics["cpu_load"], [0.25, 0.5, 0.75])
        self.assertEqual(metrics["memory_percent"], 75)
        self.assertEqual(metrics["swap_total_gib"], 2)
        self.assertEqual(metrics["swap_used_gib"], 0.5)
        self.assertEqual(metrics["swap_percent"], 25)
        self.assertEqual(metrics["gpu_driver"], "amdgpu")
        self.assertEqual(metrics["gpu_temp_celsius"], 48.0)
        self.assertEqual(metrics["gpu_power_w"], 21.0)
        self.assertEqual(metrics["gpu_vram_used_gib"], 0.24)
        self.assertEqual(metrics["gpu_vram_total_gib"], 0.25)
        self.assertEqual(metrics["gpu_gtt_used_gib"], 1.14)
        self.assertEqual(metrics["gpu_gtt_total_gib"], 7.62)
        self.assertEqual(metrics["gpu_sclk_mhz"], 1500)
        self.assertEqual(metrics["gpu_mclk_mhz"], 1333)

    def test_cpu_clock_falls_back_to_current_policies_in_khz(self):
        cpu = "/sys/devices/system/cpu"
        self.write("/proc/cpuinfo", "cpu MHz : nan\ncpu MHz : -1000")
        self.write(f"{cpu}/cpu0/cpufreq/cpuinfo_max_freq", 2100000)
        self.assertIsNone(self.backend.metrics()["cpu_mhz"])
        self.write(f"{cpu}/cpu0/cpufreq/scaling_cur_freq", 1467890)
        self.assertEqual(self.backend.metrics()["cpu_mhz"], 1467.9)
        for index, value in enumerate((1800000, 4000000, 0, "nan", -1)):
            self.write(f"{cpu}/cpufreq/policy{index}/scaling_cur_freq", value)
        metrics = self.backend.metrics()
        self.assertEqual(metrics["cpu_mhz"], 2900)
        self.assertEqual(metrics["cpu_core_mhz"], [])
        self.write("/proc/cpuinfo", "cpu MHz : 3100")
        self.assertEqual(self.backend.metrics()["cpu_mhz"], 3100)

    def test_gpu_clock_without_busy_counter_uses_active_dpm_then_amdgpu_hwmon(self):
        gpu = "/sys/class/drm/card2/device"
        driver = self.root / "sys/bus/pci/drivers/amdgpu"
        driver.mkdir(parents=True)
        self.write(f"{gpu}/hwmon/hwmon8/freq1_input", 1212000000)
        self.write(f"{gpu}/hwmon/hwmon8/freq2_input", 800000000)
        (self.root / gpu.lstrip("/") / "driver").symlink_to(driver)
        self.write(f"{gpu}/pp_dpm_sclk", "0: 200Mhz\n 1: 1346.5 MHz *\n2: 1500MHz")
        self.write(f"{gpu}/pp_dpm_mclk", "0: 300Mhz\n1: 1200Mhz")
        metrics = self.backend.metrics()
        self.assertIsNone(metrics["gpu_percent"])
        self.assertEqual(metrics["gpu_sclk_mhz"], 1346.5)
        self.assertEqual(metrics["gpu_mclk_mhz"], 800)
        self.write(f"{gpu}/pp_dpm_sclk", "1: -123 MHz *")
        self.write(f"{gpu}/hwmon/hwmon8/freq2_input", -1)
        metrics = self.backend.metrics()
        self.assertEqual(metrics["gpu_sclk_mhz"], 1212)
        self.assertIsNone(metrics["gpu_mclk_mhz"])

    def test_gpu_clock_and_busy_readings_are_from_the_same_card(self):
        self.write("/sys/class/drm/card0-eDP-1/device/pp_dpm_sclk", "0: 900MHz *")
        self.write("/sys/class/drm/card0/device/pp_dpm_mclk", "1: 800MHz *")
        self.write("/sys/class/drm/card1/device/gpu_busy_percent", 0)
        self.write("/sys/class/drm/card1/device/pp_dpm_sclk", "0: 1500MHz *")
        metrics = self.backend.metrics()
        self.assertEqual(metrics["gpu_percent"], 0)
        self.assertEqual(metrics["gpu_sclk_mhz"], 1500)
        self.assertIsNone(metrics["gpu_mclk_mhz"])

    def test_battery_reports_voltage_technology_and_temperature(self):
        self.battery(voltage_now=12953000, technology="Li-ion", temp=315)
        battery = self.backend.batteries()[0]
        self.assertEqual(battery["voltage_v"], 12.95)
        self.assertEqual(battery["technology"], "Li-ion")
        self.assertEqual(battery["temperature_c"], 31.5)

        self.battery(temp=12345)
        self.assertIsNone(self.backend.batteries()[0]["temperature_c"])

    def test_inventory_enriches_status_network_nvme_and_usb(self):
        self.write("/proc/cpuinfo", "model name : Test CPU\ncpu MHz : 2000\n")
        self.write("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor", "schedutil")
        self.write("/sys/devices/system/cpu/cpu0/cpufreq/scaling_driver", "acpi-cpufreq")
        self.write("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_min_freq", 1400000)
        self.write("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq", 2100000)
        self.write("/proc/loadavg", "0.10 0.20 0.30 1/100 1234")
        self.write("/sys/class/hwmon/hwmon0/name", "amdgpu")
        self.write("/sys/class/hwmon/hwmon0/temp1_input", 48000)
        self.write("/sys/class/hwmon/hwmon0/power1_input", 21000000)
        self.write("/sys/class/drm/card0/device/gpu_busy_percent", 14)
        self.write("/sys/class/drm/card0/device/mem_info_vram_total", 268435456)
        self.write("/sys/class/drm/card0/device/mem_info_vram_used", 256675840)
        self.write("/sys/class/drm/card0/device/pp_dpm_sclk", "0: 1500Mhz *")
        gpu_driver = self.root / "sys/bus/pci/drivers/amdgpu"
        gpu_driver.mkdir(parents=True)
        (self.root / "sys/class/drm/card0/device/driver").symlink_to(gpu_driver)

        self.write("/sys/class/net/wlo1/address", "30:05:05:47:f6:58")
        self.write("/sys/class/net/wlo1/operstate", "up")
        self.write("/sys/class/net/wlo1/speed", 1000)
        net_driver = self.root / "sys/bus/pci/drivers/iwlwifi"
        net_driver.mkdir(parents=True)
        net_device = self.root / "sys/class/net/wlo1/device"
        net_device.mkdir(parents=True, exist_ok=True)
        (net_device / "driver").symlink_to(net_driver)
        self.write("/proc/net/wireless",
                   "Inter-| sta-|   Quality        |\n"
                   " face | tus | link level noise |\n"
                   "  wlo1: 0000   68.  -42.  -256        0\n")

        self.write("/sys/class/block/nvme0n1/size", 1000000000)
        self.write("/sys/class/block/nvme0n1/device/model", "Example NVMe")
        self.write("/sys/class/block/nvme0n1/device/firmware_rev", "1.2.3")
        self.write("/sys/class/block/nvme0n1/device/state", "live")
        self.write("/sys/class/block/nvme0n1/device/transport", "pcie")
        self.write("/sys/class/block/nvme0n1/device/hwmon0/temp1_input", 45900)
        self.write("/sys/class/block/nvme0n1/device/device/current_link_speed", "8.0 GT/s PCIe")
        self.write("/sys/class/block/nvme0n1/device/device/current_link_width", 4)

        self.write("/sys/bus/usb/devices/1-1/idVendor", "1234")
        self.write("/sys/bus/usb/devices/1-1/idProduct", "5678")
        self.write("/sys/bus/usb/devices/1-1/product", "USB camera")
        self.write("/sys/bus/usb/devices/1-1/manufacturer", "Example")
        self.write("/sys/bus/usb/devices/1-1/version", " 2.01")
        self.write("/sys/bus/usb/devices/1-1/speed", 480)
        usb_driver = self.root / "sys/bus/usb/drivers/uvcvideo"
        usb_driver.mkdir(parents=True)
        interface = self.root / "sys/bus/usb/devices/1-1:1.0"
        interface.mkdir(parents=True)
        (interface / "driver").symlink_to(usb_driver)

        devices = self.backend.inventory()
        details = {(item["category"], item["name"]): item["details"] for item in devices}
        items = {(item["category"], item["name"]): item for item in devices}
        cpu_item = items[(tr("处理器", "CPU"), "CPU")]
        cpu_fields = {field["label"]: field["value"] for field in cpu_item["fields"]}
        self.assertEqual(cpu_item["summary"], "Test CPU")
        self.assertEqual(cpu_fields[tr("型号", "Model")], "Test CPU")
        self.assertEqual(cpu_fields[tr("平均频率", "Average clock")], "2000 MHz")
        self.assertEqual(cpu_fields[tr("调频策略", "Governor")], "schedutil")
        self.assertEqual(cpu_fields[tr("频率范围", "Frequency range")], "1400–2100 MHz")
        self.assertEqual(cpu_fields[tr("调频驱动", "Scaling driver")], "acpi-cpufreq")
        self.assertEqual(cpu_fields[tr("系统负载", "Load average")], "0.10 / 0.20 / 0.30")
        gpu_fields = {field["label"]: field["value"]
                      for field in items[(tr("显卡", "GPU"), "amdgpu")]["fields"]}
        self.assertEqual(gpu_fields[tr("显存", "VRAM")], "0.24 / 0.25 GiB")
        self.assertEqual(gpu_fields[tr("核心频率", "Core clock")], "1500 MHz")
        network_fields = {field["label"]: field["value"]
                          for field in items[(tr("网络", "Network"), "wlo1")]["fields"]}
        self.assertEqual(network_fields[tr("状态", "State")], tr("已连接", "up"))
        self.assertEqual(network_fields[tr("信号", "Signal")], "-42 dBm (97%)")
        self.assertEqual(network_fields[tr("驱动", "Driver")], "iwlwifi")
        storage = details[(tr("存储", "Storage"), "nvme0n1")]
        self.assertIn("Example NVMe", storage)
        self.assertIn("512.0 GB", storage)
        self.assertIn(tr("固件：1.2.3", "Firmware: 1.2.3"), storage)
        self.assertIn(tr("状态：在线", "State: live"), storage)
        self.assertIn(tr("接口 PCIe", "Transport PCIe"), storage)
        self.assertIn(tr("温度 45.9 °C", "Temp 45.9 °C"), storage)
        self.assertIn("8.0 GT/s x4", storage)
        storage_fields = {field["label"]: field["value"]
                          for field in items[(tr("存储", "Storage"), "nvme0n1")]["fields"]}
        self.assertEqual(storage_fields[tr("固件", "Firmware")], "1.2.3")
        self.assertEqual(storage_fields[tr("传输接口", "Transport")], "PCIe")
        self.assertEqual(storage_fields[tr("PCIe 链路", "PCIe link")], "8.0 GT/s x4")

        usb = details[("USB", "USB camera")]
        self.assertIn("1-1", usb)
        self.assertIn("1234:5678", usb)
        self.assertIn("Example", usb)
        self.assertIn("USB 2.01", usb)
        self.assertIn("480 Mbps", usb)
        self.assertIn(tr("驱动：uvcvideo", "Driver: uvcvideo"), usb)
        usb_fields = {field["label"]: field["value"]
                      for field in items[("USB", "USB camera")]["fields"]}
        self.assertEqual(usb_fields[tr("USB 版本", "USB version")], "2.01")
        self.assertEqual(usb_fields[tr("速率", "Speed")], "480 Mbps")
        self.assertEqual(usb_fields[tr("驱动", "Driver")], "uvcvideo")

    def test_inventory_detects_disk_and_not_partitions(self):
        self.write("/sys/class/block/nvme0n1/size", 1000000000)
        self.write("/sys/class/block/nvme0n1/device/model", "Example SSD")
        self.write("/sys/class/block/nvme0n1p1/partition", 1)
        self.write("/sys/class/block/nvme0n1p1/size", 1000000)
        self.write("/sys/bus/usb/devices/1-1/idVendor", "1234")
        self.write("/sys/bus/usb/devices/1-1/idProduct", "5678")
        self.write("/sys/bus/usb/devices/1-1/product", "USB camera")
        devices = self.backend.inventory()
        storage = [device for device in devices if device["category"] == tr("存储", "Storage")]
        self.assertEqual(len(storage), 1)
        self.assertIn("512.0 GB", storage[0]["details"])
        self.assertTrue(any(device["name"] == "USB camera" for device in devices))

    def test_pci_inventory_explains_platform_devices_and_functional_drivers(self):
        def pci(name, vendor, product, device_class):
            base = f"/sys/bus/pci/devices/{name}"
            self.write(f"{base}/vendor", vendor)
            self.write(f"{base}/device", product)
            self.write(f"{base}/class", device_class)
            return self.root / base.lstrip("/")

        host = pci("0000:00:00.0", "0x1022", "0x1630", "0x060000")
        iommu = pci("0000:00:00.2", "0x1022", "0x1631", "0x080600")
        isa = pci("0000:00:14.3", "0x1022", "0x790e", "0x060100")
        nvme = pci("0000:01:00.0", "0x15b7", "0x5006", "0x010802")
        usb = pci("0000:04:00.3", "0x1022", "0x1639", "0x0c0330")
        self.write("sys/bus/pci/devices/0000:01:00.0/current_link_speed", "8.0 GT/s PCIe")
        self.write("sys/bus/pci/devices/0000:01:00.0/current_link_width", "4")
        driver = self.root / "sys/bus/pci/drivers/nvme"
        driver.mkdir(parents=True)
        (nvme / "driver").symlink_to(driver)

        details = {item["name"]: item["details"] for item in self.backend.inventory()
                   if item["category"] == "PCI"}
        self.assertIn("AMD 1022:1630", details[host.name])
        self.assertIn(tr("主机桥", "Host bridge"), details[host.name])
        self.assertIn(tr("平台内部设备（无需驱动）",
                         "Platform device (no driver needed)"), details[host.name])
        self.assertIn("IOMMU", details[iommu.name])
        self.assertIn(tr("平台内部设备（无需驱动）",
                         "Platform device (no driver needed)"), details[iommu.name])
        self.assertIn(tr("ISA 桥", "ISA bridge"), details[isa.name])
        self.assertIn(tr("平台内部设备（无需驱动）",
                         "Platform device (no driver needed)"), details[isa.name])
        self.assertIn(tr("NVMe 控制器", "NVMe controller"), details[nvme.name])
        self.assertIn(tr("驱动：nvme", "Driver: nvme"), details[nvme.name])
        self.assertIn("8.0 GT/s x4", details[nvme.name])
        self.assertIn(tr("未绑定驱动", "No driver bound"), details[usb.name])

    def test_readback_mismatch_is_an_error(self):
        self.controls()
        real_read = self.backend._read
        reads = 0

        def read(path, default=None):
            nonlocal reads
            if path.name == "conservation_mode":
                reads += 1
                # Initial discovery says disabled; final read still disabled.
                return "0"
            return real_read(path, default)

        with patch.object(self.backend, "_read", side_effect=read):
            with self.assertRaisesRegex(OSError, tr("回读不匹配", "readback mismatch")):
                self.backend.set_control("conservation", "1")
        self.assertEqual(reads, 2)

    def test_led_fnlock_fallback(self):
        self.write("/sys/class/leds/platform::fnlock/brightness", "1")
        self.assertTrue(self.backend.controls()["fn_lock"]["available"])
        self.assertEqual(self.backend.set_control("fn_lock", "0"), "0")

    def test_health_does_not_assume_smart_success(self):
        self.battery(energy_full=30000000, energy_full_design=50000000)
        health = self.backend.health()
        self.assertTrue(any(item["level"] == "warning" and tr("电池容量", "battery capacity") in item["name"]
                            for item in health))
        self.assertTrue(any(item["level"] == "unknown" and "SMART" in item["name"] for item in health))


if __name__ == "__main__":
    unittest.main()
