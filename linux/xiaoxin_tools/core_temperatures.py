"""Temperatures and clocks from the AMD APU's read-only gpu_metrics file."""

from dataclasses import dataclass, field
import struct

from .i18n import tr


# Linux drivers/gpu/drm/amd/include/kgd_pp_interface.h, gpu_metrics_v2_2.
# Renoir copies all eight SMU slots, including those without an enabled core.
METRICS_SIZE = 128


@dataclass
class ApuMetrics:
    temperatures: list[dict] = field(default_factory=list)
    core_mhz: list[int | None] = field(default_factory=list)
    gfx_mhz: int | None = None


def core_name(core: int) -> str:
    return tr(f"CPU 核心 {core}", f"CPU Core {core}")


def decode_apu_metrics(data: bytes, core_count: int) -> ApuMetrics:
    sample = ApuMetrics()
    if (len(data) != METRICS_SIZE
            or struct.unpack_from("<HBB", data) != (METRICS_SIZE, 2, 2)):
        return sample

    temperatures = struct.unpack_from("<8H", data, 8)   # hundredths of a degree C
    powers = struct.unpack_from("<8H", data, 48)        # mW
    gfx = struct.unpack_from("<H", data, 76)[0]         # current_gfxclk, MHz
    clocks = struct.unpack_from("<8H", data, 88)        # MHz
    if 0 < gfx < 0xffff:
        sample.gfx_mhz = gfx

    # Disabled slots can still have plausible temperatures. Only number
    # slots with clock or power data when their count matches the topology.
    slots = [i for i in range(8) if 0 < clocks[i] < 0xffff or 0 < powers[i] < 0xffff]
    if len(slots) != core_count:
        return sample

    for core, slot in enumerate(slots):
        clock = clocks[slot] if 0 < clocks[slot] < 0xffff else None
        sample.core_mhz.append(clock)
        # Skip an invalid reading without renumbering the remaining cores.
        if not 0 < temperatures[slot] <= 15000:
            continue
        sample.temperatures.append({
            "name": core_name(core),
            "kind": "cpu_core",
            "core": core,
            "celsius": temperatures[slot] / 100,
            "clock_mhz": clock,
            "power_w": powers[slot] / 1000 if powers[slot] != 0xffff else None,
        })
    return sample


def decode_core_temperatures(data: bytes, core_count: int) -> list[dict]:
    return decode_apu_metrics(data, core_count).temperatures


def core_summary(cores: list[dict]) -> str:
    if not cores:
        return ""
    hottest = max(cores, key=lambda sensor: sensor["celsius"])
    average = sum(sensor["celsius"] for sensor in cores) / len(cores)
    return tr(f"最高 {hottest['celsius']:.1f} °C（{hottest['name']}）· 平均 {average:.1f} °C",
              f"Max {hottest['celsius']:.1f} °C ({hottest['name']}) · Avg {average:.1f} °C")


def core_detail(sensor: dict) -> str:
    parts = [sensor["name"], f"{sensor['celsius']:.2f} °C"]
    if sensor.get("clock_mhz") is not None:
        parts.append(f"{sensor['clock_mhz']} MHz")
    if sensor.get("power_w") is not None:
        parts.append(f"{sensor['power_w']:.3f} W")
    return " · ".join(parts)
