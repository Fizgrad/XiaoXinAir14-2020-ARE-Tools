"""CPU core sensors exposed by the AMD APU's read-only gpu_metrics file."""

import struct

from .i18n import tr


# Linux drivers/gpu/drm/amd/include/kgd_pp_interface.h, gpu_metrics_v2_2.
# Renoir copies all eight SMU slots, including those without an enabled core.
METRICS_SIZE = 128


def decode_core_temperatures(data: bytes, core_count: int) -> list[dict]:
    if (len(data) != METRICS_SIZE
            or struct.unpack_from("<HBB", data) != (METRICS_SIZE, 2, 2)):
        return []

    temperatures = struct.unpack_from("<8H", data, 8)   # hundredths of a degree C
    powers = struct.unpack_from("<8H", data, 48)        # mW
    clocks = struct.unpack_from("<8H", data, 88)        # MHz

    # Disabled slots can still have plausible temperatures. Only number
    # slots with clock or power data when their count matches the topology.
    slots = [i for i in range(8) if 0 < clocks[i] < 0xffff or 0 < powers[i] < 0xffff]
    if len(slots) != core_count:
        return []

    sensors = []
    for core, slot in enumerate(slots):
        # Skip an invalid reading without renumbering the remaining cores.
        if not 0 < temperatures[slot] <= 15000:
            continue
        sensors.append({
            "name": tr(f"CPU 核心 {core}", f"CPU Core {core}"),
            "kind": "cpu_core",
            "core": core,
            "celsius": temperatures[slot] / 100,
            "clock_mhz": clocks[slot] if 0 < clocks[slot] < 0xffff else None,
            "power_w": powers[slot] / 1000 if powers[slot] != 0xffff else None,
        })
    return sensors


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
