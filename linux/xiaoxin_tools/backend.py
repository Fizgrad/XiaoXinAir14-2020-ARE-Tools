"""Linux hardware access using public, kernel-owned sysfs interfaces.

All sampling is read-only. The only write API takes a control name and an
enumerated value, never a path. An alternative filesystem root makes parsing
and error behavior testable without accessing real firmware.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import platform
import re
import shutil
import time

from .core_temperatures import METRICS_SIZE, ApuMetrics, decode_apu_metrics
from .i18n import tr


_PCI_VENDOR_NAMES = {
    "0x1002": "AMD",
    "0x1022": "AMD",
    "0x10de": "NVIDIA",
    "0x8086": "Intel",
    "0x15b7": "SanDisk",
    "0x1217": "O2 Micro",
    "0x10ec": "Realtek",
    "0x14e4": "Broadcom",
    "0x168c": "Qualcomm Atheros",
    "0x17cb": "Qualcomm",
    "0x14c3": "MediaTek",
    "0x1b21": "ASMedia",
    "0x1e0f": "KIOXIA",
    "0x144d": "Samsung",
    "0x1344": "Micron",
    "0x1c5c": "SK hynix",
    "0x2646": "Kingston",
    "0x1cc1": "ADATA",
    "0x1987": "Phison",
    "0x126f": "Silicon Motion",
    "0x1d97": "Longsys",
    "0x1e49": "Yangtze Memory",
}

_PCI_CLASS_NAMES = {
    "0x010000": ("SCSI 控制器", "SCSI controller"),
    "0x010100": ("IDE 控制器", "IDE controller"),
    "0x010400": ("RAID 控制器", "RAID controller"),
    "0x010500": ("SATA 控制器", "SATA controller"),
    "0x010600": ("SAS 控制器", "SAS controller"),
    "0x010700": ("NVMHCI 控制器", "NVMHCI controller"),
    "0x010801": ("NVMHCI 控制器", "NVMHCI controller"),
    "0x010802": ("NVMe 控制器", "NVMe controller"),
    "0x020000": ("以太网控制器", "Ethernet controller"),
    "0x028000": ("网络控制器", "Network controller"),
    "0x030000": ("VGA 控制器", "VGA controller"),
    "0x030001": ("XGA 控制器", "XGA controller"),
    "0x030002": ("3D 控制器", "3D controller"),
    "0x038000": ("显示控制器", "Display controller"),
    "0x040100": ("多媒体音频控制器", "Multimedia audio controller"),
    "0x040300": ("音频设备", "Audio device"),
    "0x048000": ("多媒体控制器", "Multimedia controller"),
    "0x050000": ("内存控制器", "RAM controller"),
    "0x060000": ("主机桥", "Host bridge"),
    "0x060100": ("ISA 桥", "ISA bridge"),
    "0x060200": ("EISA 桥", "EISA bridge"),
    "0x060300": ("微通道桥", "MicroChannel bridge"),
    "0x060400": ("PCI 桥", "PCI bridge"),
    "0x060500": ("PCMCIA 桥", "PCMCIA bridge"),
    "0x060600": ("NuBus 桥", "NuBus bridge"),
    "0x060700": ("CardBus 桥", "CardBus bridge"),
    "0x060800": ("RACEway 桥", "RACEway bridge"),
    "0x060900": ("半透明 PCI 桥", "Semi-transparent PCI bridge"),
    "0x068000": ("桥接设备", "Bridge"),
    "0x070000": ("串行控制器", "Serial controller"),
    "0x070001": ("并行控制器", "Parallel controller"),
    "0x078000": ("通信控制器", "Communication controller"),
    "0x080000": ("可编程中断控制器", "PIC"),
    "0x080001": ("DMA 控制器", "DMA controller"),
    "0x080002": ("定时器", "Timer"),
    "0x080003": ("实时时钟", "RTC"),
    "0x080004": ("PCI 热插拔控制器", "PCI hot-plug controller"),
    "0x080500": ("SD 主机控制器", "SD host controller"),
    "0x080501": ("SD 主机控制器", "SD host controller"),
    "0x080600": ("IOMMU", "IOMMU"),
    "0x088000": ("系统外设", "System peripheral"),
    "0x090000": ("键盘控制器", "Keyboard controller"),
    "0x090100": ("数字化仪", "Digitizer"),
    "0x090200": ("鼠标控制器", "Mouse controller"),
    "0x098000": ("输入设备", "Input device"),
    "0x0c0000": ("FireWire 控制器", "FireWire controller"),
    "0x0c0300": ("USB 控制器 (UHCI)", "USB controller (UHCI)"),
    "0x0c0310": ("USB 控制器 (OHCI)", "USB controller (OHCI)"),
    "0x0c0320": ("USB 控制器 (EHCI)", "USB controller (EHCI)"),
    "0x0c0330": ("USB 控制器 (xHCI)", "USB controller (xHCI)"),
    "0x0c0340": ("USB4 控制器", "USB4 controller"),
    "0x0c0380": ("USB 控制器", "USB controller"),
    "0x0c0500": ("SMBus 控制器", "SMBus controller"),
    "0x0d1100": ("蓝牙控制器", "Bluetooth controller"),
    "0x0d8000": ("无线控制器", "Wireless controller"),
    "0x100000": ("网络与加密控制器", "Network and computing encryption controller"),
    "0x108000": ("加密控制器", "Encryption controller"),
    "0x110000": ("DPIO 模块", "DPIO module"),
    "0x110100": ("性能计数器", "Performance counters"),
    "0x118000": ("信号处理控制器", "Signal processing controller"),
    "0x120000": ("处理加速器", "Processing accelerator"),
    "0x130000": ("非必要仪器", "Non-essential instrumentation"),
}

# These classes are managed directly by the kernel, ACPI or the platform
# firmware. An absent driver symlink is normal, not a missing-driver warning.
_PCI_PLATFORM_CLASSES = frozenset({
    "0x050000", "0x060000", "0x060100", "0x060200", "0x060300",
    "0x080000", "0x080001", "0x080002", "0x080003", "0x080600",
})

_GPU_DRIVER_KEYS = frozenset({"amdgpu", "radeon", "nouveau", "i915", "xe"})

_NETWORK_STATE_NAMES = {
    "up": ("已连接", "up"),
    "down": ("未连接", "down"),
    "unknown": ("未知", "unknown"),
    "dormant": ("休眠", "dormant"),
    "lowerlayerdown": ("下层未连接", "lower layer down"),
    "notpresent": ("未检测到", "not present"),
    "testing": ("测试中", "testing"),
}

_STORAGE_STATE_NAMES = {
    "live": ("在线", "live"),
    "running": ("运行中", "running"),
    "dead": ("失效", "dead"),
    "resetting": ("重置中", "resetting"),
    "connecting": ("连接中", "connecting"),
    "deleting": ("删除中", "deleting"),
    "new": ("新建", "new"),
}


class Backend:
    def __init__(self, root: Path | str = "/"):
        self.root = Path(root).resolve()
        self._previous_cpu: tuple[int, int] | None = None
        self._inventory_cache: list[dict] | None = None
        self._inventory_at = 0.0

    def _path(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def _safe(self, path: Path, *, sysfs: bool = False) -> Path:
        resolved = path.resolve()
        boundary = self._path("/sys") if sysfs else self.root
        if not resolved.is_relative_to(boundary):
            raise ValueError(tr("硬件路径超出受信任的文件系统范围",
                                "Hardware path escapes the trusted filesystem"))
        return resolved

    def _read(self, path: Path, default: str | None = None) -> str | None:
        try:
            return self._safe(path).read_text(encoding="utf-8", errors="replace").strip()
        except (OSError, ValueError, RuntimeError):
            return default

    def _number(self, path: Path, scale: float = 1) -> float | None:
        try:
            value = float(self._read(path) or "") / scale
            return value if math.isfinite(value) else None
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _glob(path: Path, pattern: str) -> list[Path]:
        try:
            return sorted(path.glob(pattern))
        except OSError:
            return []

    @staticmethod
    def _pci_class_name(code: str | None) -> str:
        entry = _PCI_CLASS_NAMES.get((code or "").casefold())
        if entry:
            return tr(*entry)
        if not code or code == "?":
            return tr("未知类别", "Unknown class")
        return tr(f"设备类别 {code}", f"Class {code}")

    @staticmethod
    def _pci_vendor_label(vendor: str | None, product: str | None) -> str:
        vendor_key = (vendor or "").casefold()
        product_key = (product or "").casefold()
        name = _PCI_VENDOR_NAMES.get(vendor_key)
        if vendor_key.startswith("0x") and product_key.startswith("0x"):
            ids = f"{vendor_key[2:]}:{product_key[2:]}"
            return f"{name} {ids}" if name else ids
        return name or vendor or tr("未知厂商", "Unknown vendor")

    def _driver_name(self, device: Path) -> str | None:
        try:
            link = device / "driver"
            if link.exists():
                return link.resolve().name
        except (OSError, RuntimeError):
            pass
        return None

    def _pci_driver_status(self, device: Path, device_class: str | None) -> str:
        driver = self._driver_name(device)
        if driver:
            return tr(f"驱动：{driver}", f"Driver: {driver}")
        if (device_class or "").casefold() in _PCI_PLATFORM_CLASSES:
            return tr("平台内部设备（无需驱动）",
                      "Platform device (no driver needed)")
        return tr("未绑定驱动", "No driver bound")

    def _pci_link(self, device: Path) -> str | None:
        speed = self._read(device / "current_link_speed")
        width = self._read(device / "current_link_width")
        if not speed or not width or "unknown" in speed.casefold():
            return None
        if width.startswith("x") and width[1:].isdigit():
            width = width[1:]
        if not width.isdigit():
            return None
        speed = speed.removesuffix(" PCIe")
        return f"{speed} x{width}"

    @staticmethod
    def _network_state_label(state: str | None) -> str:
        key = (state or "").casefold()
        if key in _NETWORK_STATE_NAMES:
            return tr(*_NETWORK_STATE_NAMES[key])
        return state or tr("未知", "Unknown")

    @staticmethod
    def _storage_state_label(state: str | None) -> str:
        key = (state or "").casefold()
        if key in _STORAGE_STATE_NAMES:
            return tr(*_STORAGE_STATE_NAMES[key])
        return state or tr("未知", "Unknown")

    @staticmethod
    def _rate_label(mbps: float) -> str:
        if mbps >= 1000:
            return f"{mbps / 1000:g} Gbps"
        return f"{mbps:g} Mbps"

    def _wireless_status(self) -> dict:
        result = {}
        for line in (self._read(self._path("/proc/net/wireless"), "") or "").splitlines()[2:]:
            name, separator, tail = line.partition(":")
            if not separator:
                continue
            fields = tail.split()
            if len(fields) < 3:
                continue
            try:
                quality = float(fields[1])
                level = float(fields[2])
            except ValueError:
                continue
            entry = {}
            if math.isfinite(quality) and quality >= 0:
                entry["quality_percent"] = round(min(100, quality * 100 / 70))
            if math.isfinite(level) and -150 <= level <= 30:
                entry["level_dbm"] = int(round(level))
            if entry:
                result[name.strip()] = entry
        return result

    def _dpm_clock(self, path: Path) -> float | None:
        for line in (self._read(path) or "").splitlines():
            match = re.fullmatch(r"\s*(?:\d+:\s*)?(\d+(?:\.\d+)?)\s*MHz\s*\*\s*",
                                 line, re.IGNORECASE)
            if match:
                value = float(match.group(1))
                return value if value < 0xffff else None
        return None

    def _gpu_clocks(self, device: Path, gfx_mhz: int | None):
        sclk = self._dpm_clock(device / "pp_dpm_sclk")
        mclk = self._dpm_clock(device / "pp_dpm_mclk")
        # AMDGPU hwmon reports Hz. Keep both readings on the selected card.
        if (sclk is None or mclk is None) and self._driver_name(device) == "amdgpu":
            for hwmon in self._glob(device / "hwmon", "hwmon*"):
                if sclk is None:
                    value = self._number(hwmon / "freq1_input", 1e6)
                    if value is not None and 0 <= value < 0xffff:
                        sclk = value
                if mclk is None:
                    value = self._number(hwmon / "freq2_input", 1e6)
                    if value is not None and 0 <= value < 0xffff:
                        mclk = value
        # Renoir's current_uclk does not reliably match its memory DPM clock.
        return (sclk if sclk is not None else gfx_mhz), mclk

    def _policy_clocks(self) -> list[float]:
        cpu = self._path("/sys/devices/system/cpu")
        policies = self._glob(cpu / "cpufreq", "policy[0-9]*")
        if not policies:
            policies = self._glob(cpu, "cpu[0-9]*/cpufreq")
        return [mhz for policy in policies
                if (mhz := self._number(policy / "scaling_cur_freq", 1000)) is not None
                and 0 < mhz < 0xffff]

    def _gib(self, path: Path) -> float | None:
        value = self._number(path)
        if value is None or value < 0:
            return None
        return round(value / 1024**3, 2)

    def _cpufreq_dir(self) -> Path:
        for candidate in (self._path("/sys/devices/system/cpu/cpu0/cpufreq"),
                          self._path("/sys/devices/system/cpu/cpufreq/policy0")):
            if candidate.is_dir():
                return candidate
        return self._path("/sys/devices/system/cpu/cpu0/cpufreq")

    def identity(self) -> dict:
        dmi = self._path("/sys/class/dmi/id")
        os_values = {}
        for line in (self._read(self._path("/etc/os-release"), "") or "").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                os_values[key] = value.strip('"')
        cpu = None
        for line in (self._read(self._path("/proc/cpuinfo"), "") or "").splitlines():
            if line.partition(":")[0].strip() == "model name":
                cpu = line.partition(":")[2].strip()
                break
        return {
            "manufacturer": self._read(dmi / "sys_vendor", tr("未知", "Unknown")),
            "model": self._read(dmi / "product_name", tr("未知", "Unknown")),
            "bios": self._read(dmi / "bios_version", tr("未知", "Unknown")),
            "os": os_values.get("PRETTY_NAME", "Linux"),
            "kernel": self._read(self._path("/proc/sys/kernel/osrelease"), platform.release()),
            "cpu": cpu or tr("未知", "Unknown"),
        }

    def _sensor_name(self, driver: str, label: str | None, fallback: str) -> tuple[str, str]:
        key = driver.casefold()
        detail = label if label and label != fallback else None
        if key in ("k10temp", "zenpower", "coretemp", "cpu_thermal", "soc_thermal"):
            kind = "cpu"
            title = "CPU"
        elif key in ("amdgpu", "radeon", "nouveau", "i915", "xe"):
            kind = "gpu"
            title = "GPU"
        elif key.startswith("nvme") or key == "drivetemp":
            kind = "storage"
            title = "NVMe"
        elif key.startswith("iwlwifi") or key in ("ath10k_hwmon", "mt7921"):
            kind = "wifi"
            title = "Wi-Fi"
            detail = None
        elif key == "acpitz":
            kind = "acpi"
            title = "ACPI"
            detail = None
        else:
            return f"{driver} / {label or fallback}", "other"
        return (f"{title} ({detail})" if detail else title), kind

    def _apu_metrics(self, device: Path, core_count: int) -> ApuMetrics:
        if self._driver_name(device) != "amdgpu":
            return ApuMetrics()
        try:
            path = self._safe(device / "gpu_metrics", sysfs=True)
            with path.open("rb") as stream:
                data = stream.read(METRICS_SIZE + 1)
        except (OSError, ValueError, RuntimeError):
            return ApuMetrics()
        return decode_apu_metrics(data, core_count)

    def metrics(self) -> dict:
        cpu_percent = None
        lines = (self._read(self._path("/proc/stat"), "") or "").splitlines()
        if lines and lines[0].startswith("cpu "):
            try:
                # guest/guest_nice are already included in user/nice.
                values = [int(value) for value in lines[0].split()[1:9]]
                if len(values) >= 4 and all(value >= 0 for value in values):
                    total = sum(values)
                    idle = values[3] + (values[4] if len(values) > 4 else 0)
                    if self._previous_cpu:
                        previous_total, previous_idle = self._previous_cpu
                        delta = total - previous_total
                        if delta > 0 and 0 <= idle - previous_idle <= delta:
                            cpu_percent = round(100 * (1 - (idle - previous_idle) / delta), 1)
                    self._previous_cpu = total, idle
            except ValueError:
                pass

        frequencies = []
        cpu_model = None
        core_count = 0
        for line in (self._read(self._path("/proc/cpuinfo"), "") or "").splitlines():
            key, _, value = line.partition(":")
            key = key.strip()
            if key == "model name" and cpu_model is None:
                cpu_model = value.strip() or None
            elif key == "cpu cores" and not core_count:
                try:
                    core_count = int(value)
                except ValueError:
                    pass
            elif key == "cpu MHz":
                try:
                    frequency = float(value)
                    if 0 < frequency < 0xffff:
                        frequencies.append(frequency)
                except ValueError:
                    pass

        cpufreq = self._cpufreq_dir()
        governor = self._read(cpufreq / "scaling_governor") or None
        scaling_driver = self._read(cpufreq / "scaling_driver") or None
        min_khz = self._number(cpufreq / "cpuinfo_min_freq")
        max_khz = self._number(cpufreq / "cpuinfo_max_freq")
        min_mhz = round(min_khz / 1000, 1) if min_khz is not None and min_khz > 0 else None
        max_mhz = round(max_khz / 1000, 1) if max_khz is not None and max_khz > 0 else None

        load_average = None
        load_fields = (self._read(self._path("/proc/loadavg")) or "").split()
        if len(load_fields) >= 3:
            try:
                load = [float(value) for value in load_fields[:3]]
                if all(math.isfinite(value) and value >= 0 for value in load):
                    load_average = [round(value, 2) for value in load]
            except ValueError:
                pass

        memory = {}
        for line in (self._read(self._path("/proc/meminfo"), "") or "").splitlines():
            key, _, tail = line.partition(":")
            try:
                memory[key] = max(0, int(tail.split()[0]))
            except (ValueError, IndexError):
                continue
        total_kib = memory.get("MemTotal", 0)
        available_kib = memory.get("MemAvailable")
        used_kib = None if not total_kib or available_kib is None else max(0, total_kib - available_kib)
        swap_total_kib = memory.get("SwapTotal")
        swap_free_kib = memory.get("SwapFree")
        if swap_total_kib is not None and swap_free_kib is not None:
            swap_used_kib = min(swap_total_kib, max(0, swap_total_kib - swap_free_kib))
            swap_total_gib = round(swap_total_kib / 1024**2, 2)
            swap_used_gib = round(swap_used_kib / 1024**2, 2)
            swap_percent = round(100 * swap_used_kib / swap_total_kib, 1) if swap_total_kib else 0.0
        else:
            swap_total_gib = swap_used_gib = swap_percent = None

        temperatures, fans = [], []
        gpu_power = None
        for device in self._glob(self._path("/sys/class/hwmon"), "hwmon*"):
            driver = self._read(device / "name", device.name)
            if (driver or "").casefold() in _GPU_DRIVER_KEYS and gpu_power is None:
                for field in ("power1_input", "power1_average"):
                    power = self._number(device / field, 1e6)
                    if power is not None and 0 <= power <= 1000:
                        gpu_power = round(power, 2)
                        break
            for sensor in self._glob(device, "temp*_input"):
                value = self._number(sensor, 1000)
                if value is not None and -30 <= value <= 150:
                    sensor_label = sensor.with_name(sensor.name.replace("_input", "_label"))
                    name, kind = self._sensor_name(driver, self._read(sensor_label), sensor.name)
                    temperatures.append({"name": name, "celsius": round(value, 1), "kind": kind})
            for sensor in self._glob(device, "fan*_input"):
                value = self._number(sensor)
                if value is not None and 0 <= value <= 100000:
                    label = self._read(sensor.with_name(sensor.name.replace("_input", "_label")), sensor.stem)
                    fans.append({"name": f"{driver} / {label}", "rpm": int(value)})

        gpu_percent = None
        gpu_card = None
        sclk = mclk = None
        apu = ApuMetrics()
        for card in self._glob(self._path("/sys/class/drm"), "card[0-9]*"):
            if not re.fullmatch(r"card[0-9]+", card.name):
                continue
            # The APU may not be the first GPU or expose a busy counter.
            device = card / "device"
            sample = self._apu_metrics(device, core_count)
            if not apu.core_mhz and sample.core_mhz:
                apu = sample
            if gpu_percent is None:
                value = self._number(device / "gpu_busy_percent")
                busy = value is not None and 0 <= value <= 100
                if busy or gpu_card is None:
                    clocks = self._gpu_clocks(device, sample.gfx_mhz)
                    if not busy and clocks == (None, None):
                        continue
                    gpu_card = card
                    gpu_percent = value if busy else None
                    sclk, mclk = clocks
            if gpu_percent is not None and apu.core_mhz:
                break
        temperatures.extend(apu.temperatures)
        # Prefer the same physical core readings as the per-core chart.
        frequencies = [mhz for mhz in apu.core_mhz if mhz is not None] or frequencies or self._policy_clocks()
        gpu_temp = next((sensor["celsius"] for sensor in temperatures
                         if sensor["kind"] == "gpu"), None)
        if gpu_card is not None:
            device = gpu_card / "device"
            gpu_driver = self._driver_name(device)
            vram_total = self._gib(device / "mem_info_vram_total")
            vram_used = self._gib(device / "mem_info_vram_used")
            gtt_total = self._gib(device / "mem_info_gtt_total")
            gtt_used = self._gib(device / "mem_info_gtt_used")
        else:
            gpu_driver = vram_total = vram_used = gtt_total = gtt_used = None
        return {
            "cpu_percent": cpu_percent,
            "cpu_mhz": round(sum(frequencies) / len(frequencies), 1) if frequencies else None,
            "cpu_core_mhz": apu.core_mhz,
            "cpu_model": cpu_model,
            "cpu_governor": governor,
            "cpu_scaling_driver": scaling_driver,
            "cpu_min_mhz": min_mhz,
            "cpu_max_mhz": max_mhz,
            "cpu_load": load_average,
            "memory_percent": round(100 * used_kib / total_kib, 1) if used_kib is not None else None,
            "memory_used_gib": round(used_kib / 1024**2, 2) if used_kib is not None else None,
            "memory_total_gib": round(total_kib / 1024**2, 2) if total_kib else None,
            "swap_total_gib": swap_total_gib,
            "swap_used_gib": swap_used_gib,
            "swap_percent": swap_percent,
            "temperatures": temperatures,
            "fans": fans,
            "gpu_percent": gpu_percent,
            "gpu_driver": gpu_driver,
            "gpu_temp_celsius": gpu_temp,
            "gpu_power_w": gpu_power,
            "gpu_vram_used_gib": vram_used,
            "gpu_vram_total_gib": vram_total,
            "gpu_gtt_used_gib": gtt_used,
            "gpu_gtt_total_gib": gtt_total,
            "gpu_sclk_mhz": sclk,
            "gpu_mclk_mhz": mclk,
        }

    def batteries(self) -> list[dict]:
        supplies = self._glob(self._path("/sys/class/power_supply"), "*")
        online_values = []
        for supply in supplies:
            if self._read(supply / "type") in ("Mains", "USB", "USB_C", "USB_PD"):
                value = self._read(supply / "online")
                if value in ("0", "1"):
                    online_values.append(value == "1")
        online = any(online_values) if online_values else None
        result = []
        for supply in supplies:
            if self._read(supply / "type") != "Battery" or self._read(supply / "present") == "0":
                continue
            # Peripheral batteries (mouse, keyboard) are not laptop capacity.
            if self._read(supply / "scope") == "Device":
                continue
            voltage_now = self._number(supply / "voltage_now", 1e6)
            voltage_design = self._number(supply / "voltage_min_design", 1e6)
            energy = {}
            for suffix in ("now", "full", "full_design"):
                value = self._number(supply / f"energy_{suffix}", 1e6)
                if value is None:
                    charge = self._number(supply / f"charge_{suffix}", 1e6)
                    # A common nominal voltage keeps health/capacity comparable.
                    voltage = voltage_design or voltage_now
                    value = charge * voltage if charge is not None and voltage else None
                energy[suffix] = value if value is not None and value >= 0 else None
            percent = self._number(supply / "capacity")
            if percent is None and energy["now"] is not None and energy["full"]:
                percent = energy["now"] * 100 / energy["full"]
            if percent is not None:
                percent = min(100, max(0, percent))
            power = self._number(supply / "power_now", 1e6)
            if power is None:
                current = self._number(supply / "current_now", 1e6)
                power = current * voltage_now if current is not None and voltage_now is not None else None
            health = None
            # A reported zero full capacity is usually unavailable/uninitialized
            # firmware data; do not turn it into a diagnosis of 0% health.
            if energy["full"] and energy["full_design"]:
                health = round(100 * energy["full"] / energy["full_design"], 1)
            cycles = self._number(supply / "cycle_count")
            battery_temp = self._number(supply / "temp", 10)
            if battery_temp is not None and not -40 <= battery_temp <= 100:
                battery_temp = None
            result.append({
                "name": supply.name,
                "status": self._read(supply / "status", "Unknown"),
                "percent": round(percent, 1) if percent is not None else None,
                "energy_now_wh": energy["now"],
                "energy_full_wh": energy["full"],
                "energy_design_wh": energy["full_design"],
                "health_percent": health,
                # Magnitude in W; status determines charging vs discharging.
                "power_w": abs(power) if power is not None else None,
                "cycles": int(cycles) if cycles is not None and cycles >= 0 else None,
                "online": online,
                "voltage_v": round(voltage_now, 2) if voltage_now is not None and voltage_now > 0 else None,
                "technology": self._read(supply / "technology") or None,
                "temperature_c": round(battery_temp, 1) if battery_temp is not None else None,
            })
        return result

    def _control(self, path: Path | None, choices: list[str], reason: str = "") -> dict:
        value = self._read(path) if path else None
        available = bool(path is not None and value is not None and value in choices)
        if not available and not reason:
            reason = (tr("此设备不支持", "Not supported by this device") if value is None
                      else tr(f"状态未知：{value}", f"Unknown state: {value}"))
        return {"available": available, "value": value, "choices": choices,
                "path": str(path.relative_to(self.root)) if path else None,
                "reason": reason if not available else ""}

    def controls(self) -> dict:
        profile = self._path("/sys/firmware/acpi/platform_profile")
        choices = (self._read(profile.with_name("platform_profile_choices"), "") or "").split()
        # Reject malformed/non-enumerated tokens even on a fixture filesystem.
        choices = list(dict.fromkeys(value for value in choices if re.fullmatch(r"[a-z][a-z-]{0,31}", value)))
        result = {"profile": self._control(profile, choices)}
        devices = self._glob(self._path("/sys/bus/platform/drivers/ideapad_acpi"), "VPC2004:*")
        device = devices[0] if devices else None
        for name, attribute in (("conservation", "conservation_mode"), ("usb_charging", "usb_charging"), ("fn_lock", "fn_lock")):
            path = device / attribute if device else None
            if name == "fn_lock" and (path is None or self._read(path) is None):
                path = self._path("/sys/class/leds/platform::fnlock/brightness")
            result[name] = self._control(path, ["0", "1"])
        backlight = self._path("/sys/class/leds/platform::kbd_backlight/brightness")
        maximum = self._number(backlight.with_name("max_brightness"))
        levels = [str(value) for value in range(int(maximum) + 1)] if maximum is not None and maximum.is_integer() and 0 < maximum <= 255 else []
        result["keyboard_backlight"] = self._control(backlight, levels)
        # fan_mode=133 on the target firmware is outside Linux's documented
        # 0/1/2/4 ABI. Do not interpret arbitrary EC flags as fan commands.
        result["fan_dust"] = {"available": False, "value": None, "choices": [], "path": None,
                              "reason": tr("暂不支持", "Not supported yet")}
        return result

    def set_control(self, name: str, value: str) -> str:
        """Write one enumerated, discovered sysfs attribute and verify readback.

        This method does not grant permissions. Installed GUI calls a separately
        packaged, polkit-authorized helper; CLI may be invoked by an admin.
        """
        controls = self.controls()
        if name not in controls or not controls[name]["available"]:
            raise ValueError(tr(f"设备设置不可用：{name}", f"Control unavailable: {name}"))
        control = controls[name]
        if not isinstance(value, str) or value not in control["choices"]:
            raise ValueError(tr(f"{name} 的取值无效：{value!r}",
                                f"Invalid value for {name}: {value!r}"))
        path = self._safe(self.root / control["path"], sysfs=True)
        # Resolve once, then refuse a final-component symlink introduced later.
        descriptor = os.open(path, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW)
        try:
            payload = (value + "\n").encode("ascii")
            if os.write(descriptor, payload) != len(payload):
                raise OSError(tr("硬件写入不完整，状态未确认",
                                 "Incomplete hardware write; state not confirmed"))
        finally:
            os.close(descriptor)
        actual = self._read(path)
        if actual != value:
            raise OSError(tr(
                f"硬件回读不匹配：请求 {value!r}，实际读取 {actual!r}",
                f"Hardware readback mismatch: requested {value!r}, received {actual!r}"))
        return actual

    @staticmethod
    def _field_entries(entries):
        fields = [{"label": label, "value": value} for label, value, _ in entries]
        return fields, " · ".join(detail for _, _, detail in entries)

    @staticmethod
    def _memory_usage_text(used, total):
        if used is not None and total is not None:
            return f"{used:.2f} / {total:.2f} GiB"
        value = used if used is not None else total
        return f"{value:.2f} GiB" if value is not None else None

    def _cpu_inventory_data(self, metrics: dict):
        entries = []
        model = metrics.get("cpu_model")
        if model:
            entries.append((tr("型号", "Model"), str(model), str(model)))
        if metrics.get("cpu_mhz") is not None:
            text = f"{metrics['cpu_mhz']:.0f} MHz"
            entries.append((tr("平均频率", "Average clock"), text,
                            tr(f"平均频率 {text}", f"Average clock {text}")))
        governor = metrics.get("cpu_governor")
        if governor:
            entries.append((tr("调频策略", "Governor"), governor,
                            tr(f"调频策略：{governor}", f"Governor: {governor}")))
        min_mhz, max_mhz = metrics.get("cpu_min_mhz"), metrics.get("cpu_max_mhz")
        if min_mhz is not None and max_mhz is not None:
            frequency_range = f"{min_mhz:.0f}–{max_mhz:.0f} MHz"
        elif min_mhz is not None or max_mhz is not None:
            frequency_range = f"{min_mhz if min_mhz is not None else max_mhz:.0f} MHz"
        else:
            frequency_range = None
        if frequency_range:
            entries.append((tr("频率范围", "Frequency range"), frequency_range,
                            frequency_range))
        driver = metrics.get("cpu_scaling_driver")
        if driver:
            entries.append((tr("调频驱动", "Scaling driver"), driver,
                            tr(f"驱动：{driver}", f"Driver: {driver}")))
        load = metrics.get("cpu_load")
        if isinstance(load, (list, tuple)) and len(load) >= 3:
            load_text = f"{load[0]:.2f} / {load[1]:.2f} / {load[2]:.2f}"
            entries.append((tr("系统负载", "Load average"), load_text,
                            tr(f"负载：{load_text}", f"Load: {load_text}")))
        fields, details = self._field_entries(entries)
        return fields, str(model) if model else "", details

    def _gpu_inventory_data(self, metrics: dict):
        entries = []
        usage = metrics.get("gpu_percent")
        if usage is not None:
            text = f"{usage:.1f}%"
            entries.append((tr("利用率", "Usage"), text,
                            tr(f"利用率 {text}", f"Usage {text}")))
        temperature = metrics.get("gpu_temp_celsius")
        if temperature is not None:
            text = f"{temperature:.1f} °C"
            entries.append((tr("温度", "Temperature"), text, text))
        power = metrics.get("gpu_power_w")
        if power is not None:
            text = f"{power:.1f} W"
            entries.append((tr("功率", "Power"), text, text))
        vram = self._memory_usage_text(metrics.get("gpu_vram_used_gib"),
                                       metrics.get("gpu_vram_total_gib"))
        if vram:
            entries.append((tr("显存", "VRAM"), vram,
                            tr(f"显存 {vram}", f"VRAM {vram}")))
        gtt = self._memory_usage_text(metrics.get("gpu_gtt_used_gib"),
                                      metrics.get("gpu_gtt_total_gib"))
        if gtt:
            entries.append(("GTT", gtt, f"GTT {gtt}"))
        sclk = metrics.get("gpu_sclk_mhz")
        if sclk is not None:
            text = f"{sclk:.0f} MHz"
            entries.append((tr("核心频率", "Core clock"), text,
                            tr(f"核心 {text}", f"Core {text}")))
        mclk = metrics.get("gpu_mclk_mhz")
        if mclk is not None:
            text = f"{mclk:.0f} MHz"
            entries.append((tr("显存频率", "VRAM clock"), text,
                            tr(f"显存频率 {text}", f"VRAM clock {text}")))
        fields, details = self._field_entries(entries)
        summary_parts = []
        if temperature is not None:
            summary_parts.append(f"{temperature:.1f} °C")
        if power is not None:
            summary_parts.append(f"{power:.1f} W")
        if not summary_parts and usage is not None:
            summary_parts.append(f"{usage:.1f}%")
        return fields, " · ".join(summary_parts), details

    def _network_inventory_data(self, interface: Path, wireless: dict | None):
        entries = []
        address = self._read(interface / "address", "?")
        if address:
            entries.append((tr("MAC 地址", "MAC address"), address, address))
        state = self._network_state_label(self._read(interface / "operstate"))
        entries.append((tr("状态", "State"), state, state))
        speed = self._number(interface / "speed")
        speed_label = None
        if speed is not None and speed > 0:
            speed_label = self._rate_label(speed)
            entries.append((tr("链路速率", "Link speed"), speed_label,
                            tr(f"速率 {speed_label}", f"Link {speed_label}")))
        signal_text = None
        signal = wireless or {}
        level = signal.get("level_dbm")
        quality = signal.get("quality_percent")
        if level is not None and quality is not None:
            signal_text = f"{level} dBm ({quality}%)"
            entries.append((tr("信号", "Signal"), signal_text,
                            tr(f"信号 {signal_text}", f"Signal {signal_text}")))
        elif level is not None:
            signal_text = f"{level} dBm"
            entries.append((tr("信号", "Signal"), signal_text,
                            tr(f"信号 {signal_text}", f"Signal {signal_text}")))
        elif quality is not None:
            signal_text = f"{quality}%"
            entries.append((tr("信号质量", "Signal quality"), signal_text,
                            tr(f"信号质量 {signal_text}", f"Signal quality {signal_text}")))
        driver = self._driver_name(interface / "device")
        if driver:
            entries.append((tr("驱动", "Driver"), driver,
                            tr(f"驱动：{driver}", f"Driver: {driver}")))
        fields, details = self._field_entries(entries)
        summary_parts = [state]
        if speed_label:
            summary_parts.append(speed_label)
        if signal_text:
            summary_parts.append(signal_text)
        return fields, " · ".join(summary_parts), details

    def _storage_temperature(self, controller: Path) -> float | None:
        hwmons = self._glob(controller, "hwmon*") + self._glob(controller / "hwmon", "hwmon*")
        for hwmon in hwmons:
            for sensor in self._glob(hwmon, "temp*_input"):
                value = self._number(sensor, 1000)
                if value is not None and -30 <= value <= 150:
                    return round(value, 1)
        return None

    def _storage_inventory_data(self, device: Path):
        controller = device / "device"
        entries = []
        model = self._read(controller / "model", "")
        if model:
            entries.append((tr("型号", "Model"), model, model))
        sectors = self._number(device / "size")
        size_label = (f"{sectors * 512 / 1e9:.1f} GB" if sectors is not None
                      else tr("容量未知", "Size unknown"))
        entries.append((tr("容量", "Capacity"), size_label, size_label))
        firmware = self._read(controller / "firmware_rev") or self._read(controller / "rev")
        if firmware:
            entries.append((tr("固件", "Firmware"), firmware,
                            tr(f"固件：{firmware}", f"Firmware: {firmware}")))
        state = self._read(controller / "state")
        if state:
            label = self._storage_state_label(state)
            entries.append((tr("状态", "State"), label,
                            tr(f"状态：{label}", f"State: {label}")))
        transport = self._read(controller / "transport")
        if transport:
            label = ("PCIe" if transport.casefold() == "pcie"
                     else transport.upper() if len(transport) <= 4 else transport)
            entries.append((tr("传输接口", "Transport"), label,
                            tr(f"接口 {label}", f"Transport {label}")))
        temperature = self._storage_temperature(controller)
        if temperature is not None:
            text = f"{temperature:.1f} °C"
            entries.append((tr("温度", "Temperature"), text,
                            tr(f"温度 {text}", f"Temp {text}")))
        link = self._pci_link(controller / "device")
        if link:
            entries.append((tr("PCIe 链路", "PCIe link"), link, link))
        fields, details = self._field_entries(entries)
        summary = " · ".join(part for part in (model, size_label) if part)
        return fields, summary, details

    def _usb_driver_name(self, device: Path) -> str | None:
        for interface in self._glob(device.parent, f"{device.name}:*"):
            driver = self._driver_name(interface)
            if driver:
                return driver
        return self._driver_name(device)

    def _usb_inventory_data(self, device: Path, vendor: str, product: str):
        entries = [
            (tr("设备路径", "Device path"), device.name, device.name),
            (tr("设备 ID", "Device ID"), f"{vendor}:{product}", f"{vendor}:{product}"),
        ]
        manufacturer = self._read(device / "manufacturer")
        if manufacturer:
            entries.append((tr("制造商", "Manufacturer"), manufacturer, manufacturer))
        version = self._read(device / "version")
        if version:
            entries.append((tr("USB 版本", "USB version"), version, f"USB {version}"))
        speed = self._number(device / "speed")
        speed_label = None
        if speed is not None and speed > 0:
            speed_label = self._rate_label(speed)
            entries.append((tr("速率", "Speed"), speed_label, speed_label))
        driver = self._usb_driver_name(device)
        if driver:
            entries.append((tr("驱动", "Driver"), driver,
                            tr(f"驱动：{driver}", f"Driver: {driver}")))
        fields, details = self._field_entries(entries)
        summary_parts = [device.name, f"{vendor}:{product}"]
        if speed_label:
            summary_parts.append(speed_label)
        return fields, " · ".join(summary_parts), details

    def _display_inventory_data(self, connector: Path):
        modes = (self._read(connector / "modes", "") or "").splitlines()
        listed = ", ".join(modes[:6])
        connected = tr("已连接", "Connected")
        entries = [(tr("状态", "State"), connected, connected)]
        if listed:
            entries.append((tr("支持模式", "Supported modes"), listed, listed))
        fields, details = self._field_entries(entries)
        return fields, modes[0] if modes else connected, details

    def _audio_inventory_data(self, card: Path):
        card_id = self._read(card / "id", tr("未知", "Unknown"))
        entries = [(tr("名称", "Name"), card_id, card_id)]
        fields, details = self._field_entries(entries)
        return fields, card_id, details

    def _bluetooth_inventory_data(self, adapter: Path):
        address = self._read(adapter / "address")
        if address:
            entries = [(tr("地址", "Address"), address, address)]
            summary = address
        else:
            detected = tr("已检测到蓝牙适配器", "Bluetooth adapter detected")
            entries = [(tr("状态", "Status"), detected, detected)]
            summary = detected
        fields, details = self._field_entries(entries)
        return fields, summary, details

    def _pci_inventory_data(self, device: Path):
        vendor = self._read(device / "vendor", "?")
        product = self._read(device / "device", "?")
        device_class = self._read(device / "class", "?")
        vendor_label = self._pci_vendor_label(vendor, product)
        class_name = self._pci_class_name(device_class)
        class_value = (f"{class_name} ({device_class})"
                       if device_class not in (None, "?") else class_name)
        driver = self._driver_name(device)
        if driver:
            driver_value = driver
            driver_status = tr(f"驱动：{driver}", f"Driver: {driver}")
            summary_driver = driver_status
        elif (device_class or "").casefold() in _PCI_PLATFORM_CLASSES:
            driver_value = tr("平台内部设备（无需驱动）",
                              "Platform device (no driver needed)")
            driver_status = driver_value
            summary_driver = tr("无需驱动", "No driver needed")
        else:
            driver_value = driver_status = tr("未绑定驱动", "No driver bound")
            summary_driver = driver_value
        entries = [
            (tr("厂商与设备", "Vendor & device"), vendor_label, vendor_label),
            (tr("设备类别", "Class"), class_value, class_value),
            (tr("驱动", "Driver"), driver_value, driver_status),
        ]
        link = self._pci_link(device)
        if link:
            entries.append((tr("PCIe 链路", "PCIe link"), link, link))
        fields, details = self._field_entries(entries)
        return fields, f"{class_name} · {summary_driver}", details

    @staticmethod
    def _add_inventory_item(result: list[dict], category: str, name: str, data) -> None:
        fields, summary, details = data
        if fields:
            result.append({"category": category, "name": name, "summary": summary,
                           "details": details, "fields": fields})

    def inventory(self, metrics: dict | None = None) -> list[dict]:
        now = time.monotonic()
        if self._inventory_cache is not None and now - self._inventory_at < 10:
            return self._inventory_cache
        if metrics is None:
            metrics = self.metrics()
        result = []
        self._add_inventory_item(result, tr("处理器", "CPU"), "CPU",
                                 self._cpu_inventory_data(metrics))
        self._add_inventory_item(result, tr("显卡", "GPU"),
                                 metrics.get("gpu_driver") or "GPU",
                                 self._gpu_inventory_data(metrics))
        wireless = self._wireless_status()
        for interface in self._glob(self._path("/sys/class/net"), "*"):
            self._add_inventory_item(
                result, tr("网络", "Network"), interface.name,
                self._network_inventory_data(interface, wireless.get(interface.name)))
        for device in self._glob(self._path("/sys/class/block"), "*"):
            if self._read(device / "partition") is not None or device.name.startswith(("loop", "ram")):
                continue
            self._add_inventory_item(result, tr("存储", "Storage"), device.name,
                                     self._storage_inventory_data(device))
        for connector in self._glob(self._path("/sys/class/drm"), "card*-*"):
            if self._read(connector / "status") != "connected":
                continue
            self._add_inventory_item(result, tr("显示器", "Display"), connector.name,
                                     self._display_inventory_data(connector))
        for card in self._glob(self._path("/sys/class/sound"), "card[0-9]*"):
            self._add_inventory_item(result, tr("音频", "Audio"), card.name,
                                     self._audio_inventory_data(card))
        for adapter in self._glob(self._path("/sys/class/bluetooth"), "hci*"):
            self._add_inventory_item(result, tr("蓝牙", "Bluetooth"), adapter.name,
                                     self._bluetooth_inventory_data(adapter))
        for device in self._glob(self._path("/sys/bus/usb/devices"), "*"):
            vendor, product = self._read(device / "idVendor"), self._read(device / "idProduct")
            if vendor is None or product is None:
                continue
            label = self._read(device / "product", device.name)
            self._add_inventory_item(result, "USB", label,
                                     self._usb_inventory_data(device, vendor, product))
        for device in self._glob(self._path("/sys/bus/pci/devices"), "*"):
            self._add_inventory_item(result, "PCI", device.name,
                                     self._pci_inventory_data(device))
        self._inventory_cache, self._inventory_at = result, now
        return result

    def health(self, metrics: dict | None = None, batteries: list[dict] | None = None) -> list[dict]:
        metrics = self.metrics() if metrics is None else metrics
        batteries = self.batteries() if batteries is None else batteries
        result = []
        if batteries:
            for battery in batteries:
                health = battery["health_percent"]
                result.append({"level": "unknown" if health is None else "warning" if health < 80 else "ok",
                               "name": tr(f"{battery['name']} 电池容量",
                                          f"{battery['name']} battery capacity"),
                               "detail": (tr("暂无容量数据", "Capacity data unavailable") if health is None
                                          else tr(f"满充容量为设计容量的 {health:.1f}%",
                                                  f"Full capacity is {health:.1f}% of design capacity"))})
        else:
            result.append({"level": "unknown", "name": tr("电池", "Battery"),
                           "detail": tr("暂无电池数据", "No battery data")})
        if metrics["temperatures"]:
            hottest = max(metrics["temperatures"], key=lambda sensor: sensor["celsius"])
            result.append({"level": "warning" if hottest["celsius"] >= 90 else "ok",
                           "name": tr("当前温度", "Current temperature"),
                           "detail": tr(f"最高 {hottest['celsius']:.1f} °C · {hottest['name']}",
                                        f"Highest {hottest['celsius']:.1f} °C · {hottest['name']}")})
        else:
            result.append({"level": "unknown", "name": tr("温度", "Temperature"),
                           "detail": tr("暂无温度数据", "No temperature data")})
        try:
            usage = shutil.disk_usage(self.root)
            available = usage.free / usage.total * 100
            result.append({"level": "warning" if available < 10 else "ok",
                           "name": tr("根文件系统空间", "Root filesystem space"),
                           "detail": tr(f"剩余 {usage.free / 1024**3:.1f} GiB ({available:.1f}%)",
                                        f"{usage.free / 1024**3:.1f} GiB free ({available:.1f}%)")})
        except OSError:
            result.append({"level": "unknown", "name": tr("根文件系统空间", "Root filesystem space"),
                           "detail": tr("无法读取文件系统容量", "Unable to read filesystem capacity")})
        result.append({"level": "unknown",
                       "name": tr("磁盘 SMART / NVMe 健康", "Disk SMART / NVMe health"),
                       "detail": tr("暂无检测数据", "No diagnostic data")})
        return result

    def snapshot(self) -> dict:
        metrics, batteries = self.metrics(), self.batteries()
        return {"identity": self.identity(), "metrics": metrics, "batteries": batteries,
                "controls": self.controls(), "inventory": self.inventory(metrics),
                "health": self.health(metrics, batteries)}
