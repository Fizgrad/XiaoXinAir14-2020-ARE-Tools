"""Shared frequency readings for the dashboard and headless status output."""

from .core_temperatures import core_name
from .i18n import tr


def device_clock_labels() -> dict[str, str]:
    return {"cpu_mhz": tr("CPU 平均", "CPU average"),
            "gpu_sclk_mhz": tr("GPU 核心", "GPU core"),
            "gpu_mclk_mhz": tr("GPU 显存", "GPU memory")}


def device_clocks(metrics: dict) -> list[dict]:
    return [{"name": name, "mhz": metrics[key]} for key, name in device_clock_labels().items()
            if metrics.get(key) is not None]


def core_clocks(metrics: dict) -> list[dict]:
    return [{"name": core_name(core), "mhz": mhz}
            for core, mhz in enumerate(metrics.get("cpu_core_mhz", [])) if mhz is not None]


def clock_summary(clocks: list[dict]) -> str:
    if not clocks:
        return ""
    peak = max(clock["mhz"] for clock in clocks)
    average = sum(clock["mhz"] for clock in clocks) / len(clocks)
    return tr(f"CPU 最高 {peak:.0f} MHz · 平均 {average:.0f} MHz",
              f"CPU max {peak:.0f} MHz · Avg {average:.0f} MHz")
