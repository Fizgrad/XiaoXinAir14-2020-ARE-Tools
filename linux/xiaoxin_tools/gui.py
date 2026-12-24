"""GTK 3 desktop UI. No X11 APIs, global input hooks, or root GUI process."""

from collections import deque
import datetime
import json
import threading
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from . import APP_NAME, __version__
from .backend import Backend
from .cli import export_report
from .choice_buttons import ChoiceButtons
from .control_session import ControlSession
from .core_temperatures import core_detail
from .display import initial_window_size
from .state import (Automation, BatteryHistory, Settings, autostart_path,
                    process_names, set_autostart)
from .temperature_chart import CPU_COLOR, GPU_COLOR, ResourceChart, TemperatureChart
from .i18n import tr


PROFILE_VALUES = ("low-power", "balanced", "performance")


def control_label(name):
    labels = {
        "profile": tr("Fn+Q 散热模式", "Fn+Q thermal mode"),
        "conservation": tr("养护充电", "Battery conservation"),
        "usb_charging": tr("USB 持续供电", "USB always-on charging"),
        "fn_lock": tr("Fn 锁", "Fn lock"),
        "keyboard_backlight": tr("键盘背光", "Keyboard backlight"),
        "fan_dust": tr("单次除尘", "Fan dust cleaning"),
    }
    return labels.get(name, name)


def profile_values():
    return {
        "low-power": tr("节能 / 静音", "Power saving / Quiet"),
        "balanced": tr("智能散热 / 均衡", "Balanced"),
        "performance": tr("性能", "Performance"),
    }


def profile_choices():
    return (("low-power", tr("节能", "Power save")),
            ("balanced", tr("均衡", "Balanced")),
            ("performance", tr("性能", "Performance")))

CSS = b"""
headerbar.compact-titlebar { min-height: 32px; padding: 2px 8px; }
headerbar.compact-titlebar button { min-height: 26px; min-width: 0; padding: 0 8px; margin: 0; }
headerbar.compact-titlebar .compact-tabs button { min-width: 0; padding: 0 6px; }
headerbar.compact-titlebar .compact-tabs label { font-size: 0.90em; }
headerbar.compact-titlebar .app-title { font-weight: bold; font-size: 0.94em; }
.card { background-color: @theme_base_color; border: 1px solid alpha(@theme_fg_color, 0.10); border-radius: 12px; }
.tile { background-color: alpha(@theme_fg_color, 0.04); border: 1px solid alpha(@theme_fg_color, 0.07); border-radius: 8px; }
.hint-card { background-color: alpha(@theme_fg_color, 0.035); border: 1px solid alpha(@theme_fg_color, 0.08); border-radius: 10px; }
.section-title { font-weight: bold; font-size: 1.05em; }
.section-subtitle { font-size: 0.86em; color: alpha(@theme_fg_color, 0.55); }
.caption { font-size: 0.82em; color: alpha(@theme_fg_color, 0.60); }
.metric-title { font-weight: 600; font-size: 0.90em; }
.metric-clock { font-weight: bold; font-size: 1.04em; }
.metric-value { font-weight: bold; font-size: 1.2em; }
.metric-sub { font-size: 0.82em; color: alpha(@theme_fg_color, 0.60); }
.chart-selector button { min-height: 22px; padding: 0 10px; font-size: 0.86em; }
.legend-name { font-size: 0.84em; color: alpha(@theme_fg_color, 0.66); }
.legend-value { font-size: 0.84em; font-weight: 600; }
.fan-value { font-size: 0.86em; }
.battery-percent { font-size: 1.75em; font-weight: bold; }
.stat-value { font-weight: 600; font-size: 0.95em; }
.device-model { font-weight: 600; font-size: 0.90em; }
.row-title { font-weight: 600; }
.row-sub { font-size: 0.82em; color: alpha(@theme_fg_color, 0.60); }
.control-row { padding: 8px 0; }
.setting-row { padding: 6px 0; }
.row-separator { background-color: alpha(@theme_fg_color, 0.09); min-height: 1px; }
.badge { border-radius: 6px; padding: 2px 8px; font-size: 0.80em; font-weight: bold; }
.badge-ok { background-color: alpha(#2ec27e, 0.18); color: mix(#2ec27e, @theme_fg_color, 0.35); }
.badge-warning { background-color: alpha(#e5a50a, 0.22); color: mix(#c88800, @theme_fg_color, 0.35); }
.badge-info { background-color: alpha(#3584e4, 0.18); color: mix(#3584e4, @theme_fg_color, 0.35); }
.badge-unknown { background-color: alpha(@theme_fg_color, 0.08); color: alpha(@theme_fg_color, 0.72); }
.status-bar { border-top: 1px solid alpha(@theme_fg_color, 0.10); padding: 8px 18px; }
.status-text { font-size: 0.86em; color: alpha(@theme_fg_color, 0.66); }
.field { background-color: alpha(@theme_fg_color, 0.035); border: 1px solid alpha(@theme_fg_color, 0.12); border-radius: 8px; }
.rule-editor { background-color: transparent; color: @theme_fg_color; }
.rule-editor text { background-color: transparent; color: @theme_fg_color; font-family: monospace; }
.inventory { background-color: transparent; }
.health-row { padding: 3px 0; }
progressbar progress { min-height: 8px; }
"""


def control_value(name, value):
    if name == "profile":
        return profile_values().get(value, value)
    if name in ("conservation", "usb_charging", "fn_lock"):
        return tr("开启", "On") if value == "1" else tr("关闭", "Off")
    if name == "keyboard_backlight":
        return tr("关闭", "Off") if value == "0" else tr("亮度 ", "Brightness ") + value
    return value


def number(value, unit="", digits=1):
    return tr("暂无数据", "No data") if value is None else f"{value:.{digits}f}{unit}"


def battery_status(value):
    statuses = {
        "Charging": (tr("充电中", "Charging"), "badge-ok"),
        "Discharging": (tr("放电中", "Discharging"), "badge-info"),
        "Full": (tr("已充满", "Full"), "badge-ok"),
        "Not charging": (tr("未充电", "Not charging"), "badge-unknown"),
        "Unknown": (tr("状态未知", "Unknown"), "badge-unknown"),
    }
    return statuses.get(value, (value or tr("状态未知", "Unknown"), "badge-unknown"))


def health_mark(level):
    marks = {
        "ok": (tr("正常", "OK"), "badge-ok"),
        "warning": (tr("需关注", "Attention"), "badge-warning"),
        "unknown": (tr("暂无数据", "No data"), "badge-unknown"),
    }
    return marks.get(level, (str(level), "badge-unknown"))


def cpu_temperature_sensor(temperatures):
    cpu_sensors = [sensor for sensor in temperatures if sensor.get("kind") == "cpu"]
    return next((sensor for sensor in cpu_sensors if sensor.get("name") == "CPU (Tctl)"),
                cpu_sensors[0] if cpu_sensors else {})


def cpu_summary(metrics, *, include_clock=True):
    temperatures = metrics.get("temperatures", [])
    cpu_temp = cpu_temperature_sensor(temperatures).get("celsius")
    parts = []
    if cpu_temp is not None:
        parts.append(f"{cpu_temp:.1f} °C")
    else:
        values = [s["celsius"] for s in temperatures if s.get("kind") == "cpu_core"]
        if values:
            parts.append(tr(f"核心最高 {max(values):.1f} °C", f"Core max {max(values):.1f} °C"))
    if include_clock and metrics.get("cpu_mhz") is not None:
        parts.append(number(metrics.get("cpu_mhz"), " MHz", 0))
    if metrics.get("cpu_governor"):
        parts.append(str(metrics["cpu_governor"]))
    if not parts and metrics.get("cpu_mhz") is not None:
        return tr("平均频率", "Average clock")
    return " · ".join(parts) if parts else tr("暂无数据", "No data")


def cpu_detail(metrics):
    parts = []
    if metrics.get("cpu_model"):
        parts.append(str(metrics["cpu_model"]))
    if metrics.get("cpu_mhz") is not None:
        parts.append(tr(f"平均频率 {metrics['cpu_mhz']:.0f} MHz",
                        f"Average clock {metrics['cpu_mhz']:.0f} MHz"))
    if metrics.get("cpu_governor"):
        parts.append(tr(f"调频策略：{metrics['cpu_governor']}",
                        f"Governor: {metrics['cpu_governor']}"))
    min_mhz, max_mhz = metrics.get("cpu_min_mhz"), metrics.get("cpu_max_mhz")
    if min_mhz is not None and max_mhz is not None:
        parts.append(f"CPUFreq {min_mhz:.0f}–{max_mhz:.0f} MHz")
    elif min_mhz is not None or max_mhz is not None:
        parts.append(f"{min_mhz if min_mhz is not None else max_mhz:.0f} MHz")
    if metrics.get("cpu_scaling_driver"):
        parts.append(tr(f"驱动：{metrics['cpu_scaling_driver']}",
                        f"Driver: {metrics['cpu_scaling_driver']}"))
    load = metrics.get("cpu_load")
    if isinstance(load, (list, tuple)) and len(load) >= 3:
        parts.append(tr(f"负载：{load[0]:.2f} / {load[1]:.2f} / {load[2]:.2f}",
                        f"Load: {load[0]:.2f} / {load[1]:.2f} / {load[2]:.2f}"))
    temperatures = metrics.get("temperatures", [])
    cores = [core_detail(sensor) for sensor in temperatures if sensor.get("kind") == "cpu_core"]
    if not cores:
        return " · ".join(parts) if parts else cpu_summary(metrics)
    lines = [" · ".join(parts)] if parts else []
    sensor = cpu_temperature_sensor(temperatures)
    if sensor.get("celsius") is not None:
        lines.append(f"{sensor['name']} · {sensor['celsius']:.1f} °C")
    return "\n".join(lines + cores)


def memory_pair(used, total, zh, en):
    if used is None and total is None:
        return None
    if used is not None and total is not None:
        return tr(f"{zh} {used:.2f} / {total:.2f} GiB",
                  f"{en} {used:.2f} / {total:.2f} GiB")
    value = used if used is not None else total
    return tr(f"{zh} {value:.2f} GiB", f"{en} {value:.2f} GiB")


def gpu_summary(metrics, *, include_clock=True):
    parts = []
    if metrics.get("gpu_temp_celsius") is not None:
        parts.append(f"{metrics['gpu_temp_celsius']:.1f} °C")
    if metrics.get("gpu_power_w") is not None:
        parts.append(f"{metrics['gpu_power_w']:.1f} W")
    if include_clock and metrics.get("gpu_sclk_mhz") is not None:
        parts.append(f"{metrics['gpu_sclk_mhz']:.0f} MHz")
    if parts:
        return " · ".join(parts)
    if metrics.get("gpu_mclk_mhz") is not None:
        return tr(f"显存 {metrics['gpu_mclk_mhz']:.0f} MHz",
                  f"VRAM {metrics['gpu_mclk_mhz']:.0f} MHz")
    if metrics.get("gpu_sclk_mhz") is not None:
        return tr("核心频率", "Core clock")
    return (tr("当前利用率", "Current utilization") if metrics.get("gpu_percent") is not None
            else tr("暂无数据", "No data"))


def gpu_detail(metrics):
    parts = []
    if metrics.get("gpu_driver"):
        parts.append(str(metrics["gpu_driver"]))
    if metrics.get("gpu_percent") is not None:
        parts.append(tr(f"利用率 {metrics['gpu_percent']:.1f}%",
                        f"Usage {metrics['gpu_percent']:.1f}%"))
    if metrics.get("gpu_temp_celsius") is not None:
        parts.append(tr(f"温度 {metrics['gpu_temp_celsius']:.1f} °C",
                        f"Temp {metrics['gpu_temp_celsius']:.1f} °C"))
    if metrics.get("gpu_power_w") is not None:
        parts.append(tr(f"功率 {metrics['gpu_power_w']:.1f} W",
                        f"Power {metrics['gpu_power_w']:.1f} W"))
    vram = memory_pair(metrics.get("gpu_vram_used_gib"), metrics.get("gpu_vram_total_gib"),
                       "显存", "VRAM")
    if vram:
        parts.append(vram)
    gtt = memory_pair(metrics.get("gpu_gtt_used_gib"), metrics.get("gpu_gtt_total_gib"),
                      "GTT", "GTT")
    if gtt:
        parts.append(gtt)
    if metrics.get("gpu_sclk_mhz") is not None:
        parts.append(tr(f"核心 {metrics['gpu_sclk_mhz']:.0f} MHz",
                        f"Core {metrics['gpu_sclk_mhz']:.0f} MHz"))
    if metrics.get("gpu_mclk_mhz") is not None:
        parts.append(tr(f"显存频率 {metrics['gpu_mclk_mhz']:.0f} MHz",
                        f"VRAM clock {metrics['gpu_mclk_mhz']:.0f} MHz"))
    return " · ".join(parts) if parts else gpu_summary(metrics)


def memory_summary(metrics):
    used, total = metrics.get("memory_used_gib"), metrics.get("memory_total_gib")
    base = (f"{number(used, ' GiB')} / {number(total, ' GiB')}"
            if used is not None and total is not None else tr("暂无数据", "No data"))
    swap_total = metrics.get("swap_total_gib")
    swap_used = metrics.get("swap_used_gib")
    if swap_total is not None and swap_total > 0 and swap_used is not None:
        base += tr(f" · 交换 {swap_used:.1f}/{swap_total:.1f} GiB",
                   f" · Swap {swap_used:.1f}/{swap_total:.1f} GiB")
    return base


def memory_detail(metrics):
    parts = []
    used, total = metrics.get("memory_used_gib"), metrics.get("memory_total_gib")
    if used is not None and total is not None:
        parts.append(tr(f"已用 {used:.1f} / {total:.1f} GiB",
                        f"Used {used:.1f} / {total:.1f} GiB"))
    swap_total = metrics.get("swap_total_gib")
    if swap_total is not None:
        if swap_total > 0:
            swap_used = metrics.get("swap_used_gib") or 0.0
            parts.append(tr(f"交换空间 {swap_used:.1f} / {swap_total:.1f} GiB",
                            f"Swap {swap_used:.1f} / {swap_total:.1f} GiB"))
        else:
            parts.append(tr("未启用交换空间", "Swap disabled"))
    return " · ".join(parts) if parts else tr("暂无数据", "No data")


def battery_extra(battery):
    parts = []
    if battery.get("technology"):
        parts.append(str(battery["technology"]))
    if battery.get("voltage_v") is not None:
        parts.append(f"{battery['voltage_v']:.2f} V")
    if battery.get("temperature_c") is not None:
        parts.append(f"{battery['temperature_c']:.1f} °C")
    return " · ".join(parts)


def inventory_tree(inventory):
    categories = []
    by_title = {}
    for index, item in enumerate(inventory):
        category = str(item.get("category") or tr("其他", "Other"))
        bucket = by_title.get(category)
        if bucket is None:
            bucket = {"title": category, "devices": []}
            by_title[category] = bucket
            categories.append(bucket)
        fields = []
        for field in item.get("fields") or []:
            if isinstance(field, dict):
                label, value = field.get("label", ""), field.get("value", "")
            elif isinstance(field, (list, tuple)) and len(field) >= 2:
                label, value = field[0], field[1]
            else:
                continue
            label, value = str(label), str(value)
            if label or value:
                fields.append({"label": label, "value": value})
        if not fields:
            for part in str(item.get("details", "") or "").split(" · "):
                part = part.strip()
                if not part:
                    continue
                if "：" in part:
                    label, value = part.split("：", 1)
                elif ": " in part:
                    label, value = part.split(": ", 1)
                else:
                    label, value = part, ""
                fields.append({"label": label, "value": value})
        bucket["devices"].append({
            "name": str(item.get("name") or tr("未知设备", "Unknown device")),
            "summary": str(item.get("summary") or ""),
            "details": str(item.get("details") or ""),
            "fields": fields,
            "key": f"{category}:{index}",
        })
    return categories


def label(text="", style=None, xalign=0):
    widget = Gtk.Label(label=text)
    widget.set_xalign(xalign)
    if style:
        widget.get_style_context().add_class(style)
    return widget


def wrapped(text="", style=None, max_chars=80):
    widget = label(text, style)
    widget.set_line_wrap(True)
    widget.set_max_width_chars(max_chars)
    return widget


def ellipsized(text="", style=None, chars=None):
    widget = label(text, style)
    widget.set_ellipsize(Pango.EllipsizeMode.END)
    if chars:
        widget.set_max_width_chars(chars)
    return widget


def box(spacing=10, orientation=Gtk.Orientation.VERTICAL, homogeneous=False):
    widget = Gtk.Box(orientation=orientation, spacing=spacing)
    widget.set_homogeneous(homogeneous)
    return widget


def separator():
    line = Gtk.Box()
    line.set_size_request(-1, 1)
    line.get_style_context().add_class("row-separator")
    return line


def section(title, parent, subtitle=None, accessory=None, spacing=8, expand=False, padding=14):
    frame = Gtk.Frame()
    frame.set_shadow_type(Gtk.ShadowType.NONE)
    frame.get_style_context().add_class("card")
    content = box(spacing)
    content.set_border_width(padding)
    heading = Gtk.Box(spacing=8)
    heading.pack_start(label(title, "section-title"), False, False, 0)
    if subtitle is not None:
        sub = subtitle if isinstance(subtitle, Gtk.Widget) else label(subtitle, "section-subtitle")
        sub.set_valign(Gtk.Align.CENTER)
        heading.pack_start(sub, False, False, 0)
    if accessory is not None:
        accessory.set_valign(Gtk.Align.CENTER)
        heading.pack_end(accessory, False, False, 0)
    content.pack_start(heading, False, False, 0)
    frame.add(content)
    parent.pack_start(frame, expand, expand, 0)
    return content


def clear_box(container):
    for child in list(container.get_children()):
        container.remove(child)
        child.destroy()


def set_badge(widget, text, style):
    context = widget.get_style_context()
    for name in ("badge-ok", "badge-warning", "badge-info", "badge-unknown"):
        context.remove_class(name)
    context.add_class(style)
    widget.set_text(text)


def setting_row(title, subtitle, control, max_chars=80):
    row = Gtk.Box(spacing=16)
    row.get_style_context().add_class("setting-row")
    text = box(2)
    text.pack_start(label(title, "row-title"), False, False, 0)
    text.pack_start(wrapped(subtitle, "row-sub", max_chars), False, False, 0)
    row.pack_start(text, True, True, 0)
    control.set_valign(Gtk.Align.CENTER)
    row.pack_end(control, False, False, 0)
    return row


class Window(Gtk.Window):
    def __init__(self, smoke_test=False):
        super().__init__(title=APP_NAME)
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor()
        if monitor is None and display.get_n_monitors():
            monitor = display.get_monitor(0)
        area = monitor.get_workarea() if monitor else None
        self.set_default_size(*initial_window_size(area.width, area.height) if area else initial_window_size())
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon_name("xiaoxin-tools")
        self.backend = Backend()
        self.control_session = ControlSession()
        self.settings = Settings()
        self.history = BatteryHistory()
        self.automation = Automation()
        self.snapshot = None
        self.polling = False
        self.busy = False
        self.sample_status = tr("正在读取设备信息…", "Reading device information…")
        self.feedback_message = ""
        self.feedback_until = 0
        self.closed = False
        self.smoke_test = smoke_test
        self.smoke_ok = False
        self.recent = deque(maxlen=8)
        self.editors = {}
        self.control_handlers = []
        self.control_signature = None
        self.inventory_signature = None
        self.inventory_expanded = set()
        self.inventory_built = False
        self.inventory_syncing = False
        self.inventory_total = 0
        self.connect("destroy", self.on_close)

        header = Gtk.HeaderBar(title=APP_NAME)
        header.set_has_subtitle(False)
        header.set_tooltip_text(f"Debian · {__version__}")
        header.get_style_context().add_class("compact-titlebar")
        header.set_show_close_button(True)
        export = Gtk.Button(label=tr("导出报告", "Export Report"))
        export.set_valign(Gtk.Align.CENTER)
        export.set_tooltip_text(tr("导出硬件报告（JSON / HTML）",
                                   "Export hardware report (JSON / HTML)"))
        export.connect("clicked", self.export)
        header.pack_end(export)
        self.set_titlebar(header)
        root = box(0)
        self.add(root)
        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        switcher = Gtk.StackSwitcher(stack=stack, halign=Gtk.Align.CENTER)
        switcher.get_style_context().add_class("compact-tabs")
        header.set_custom_title(switcher)
        # Let the title shrink before the rightmost tile leaves the screen.
        app_title = label(APP_NAME, "app-title")
        app_title.set_ellipsize(Pango.EllipsizeMode.END)
        app_title.set_width_chars(11)
        app_title.set_tooltip_text(APP_NAME)
        header.pack_start(app_title)
        root.pack_start(stack, True, True, 0)

        self.status = label(self.sample_status, "status-text")
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        status_bar = Gtk.Box()
        status_bar.get_style_context().add_class("status-bar")
        status_bar.pack_start(self.status, True, True, 0)
        root.pack_end(status_bar, False, False, 0)

        self.pages = {}
        for name, title in (("dashboard", tr("仪表盘", "Dashboard")),
                            ("controls", tr("设备控制", "Controls")),
                            ("inventory", tr("硬件清单", "Hardware")),
                            ("health", tr("健康检查", "Health")),
                            ("settings", tr("设置", "Settings"))):
            content = box(12)
            content.set_border_width(14)
            if name == "inventory":
                container = content
            else:
                scroll = Gtk.ScrolledWindow()
                scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
                scroll.set_shadow_type(Gtk.ShadowType.NONE)
                scroll.add(content)
                content.set_valign(Gtk.Align.FILL)
                content.set_vexpand(True)
                container = scroll
            stack.add_titled(container, name, title)
            self.pages[name] = content
        self.make_dashboard()
        self.make_controls()
        self.make_inventory()
        self.make_health()
        self.make_settings()
        self.show_all()
        if self.settings.error:
            self.feedback(self.settings.error)
        GLib.timeout_add_seconds(2, self.poll)
        self.poll()
        if smoke_test:
            GLib.timeout_add_seconds(6, self.finish_smoke)

    def make_dashboard(self):
        page = self.pages["dashboard"]
        monitor = section(tr("实时监控", "Live Monitoring"), page,
                          subtitle=tr("最近 5 分钟", "Last 5 minutes"), spacing=8)
        tiles = box(10, Gtk.Orientation.HORIZONTAL, homogeneous=True)
        self.memory_name = tr("内存", "Memory")
        self.resource_charts = {
            "CPU": ResourceChart("CPU", CPU_COLOR, tr("CPU 平均频率", "Average CPU clock")),
            self.memory_name: ResourceChart(self.memory_name, "#3b82f6"),
            "GPU": ResourceChart("GPU", GPU_COLOR, tr("GPU 核心频率", "GPU core clock")),
        }
        headings = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.VERTICAL)
        for chart in self.resource_charts.values():
            headings.add_widget(chart.heading_row)
            tiles.pack_start(chart, True, True, 0)
        monitor.pack_start(tiles, False, False, 0)
        self.temperature_chart = TemperatureChart()
        monitor.pack_start(self.temperature_chart, False, False, 0)
        fan_row = box(8, Gtk.Orientation.HORIZONTAL)
        fan_row.pack_start(label(tr("风扇转速", "Fan speed"), "caption"), False, False, 0)
        self.thermal_label = label(tr("暂无数据", "No data"), "fan-value")
        self.thermal_label.set_line_wrap(True)
        self.thermal_label.set_hexpand(True)
        fan_row.pack_start(self.thermal_label, True, True, 0)
        monitor.pack_start(fan_row, False, False, 0)

        bottom = box(12, Gtk.Orientation.HORIZONTAL)
        page.pack_start(bottom, False, False, 0)
        self.battery_badge = label("", "badge")
        self.battery_badge.get_style_context().add_class("badge-unknown")
        battery = section(tr("电池", "Battery"), bottom, accessory=self.battery_badge,
                          spacing=6, expand=True)
        battery_body = box(14, Gtk.Orientation.HORIZONTAL)
        battery.pack_start(battery_body, False, False, 0)
        percent_col = box(0)
        self.battery_percent = label("—", "battery-percent")
        self.battery_percent.set_valign(Gtk.Align.END)
        percent_col.pack_start(self.battery_percent, False, False, 0)
        percent_col.pack_start(label(tr("当前电量", "Battery level"), "metric-sub"), False, False, 0)
        battery_body.pack_start(percent_col, False, False, 0)
        stats = Gtk.Grid(column_spacing=18, row_spacing=6, hexpand=True, valign=Gtk.Align.CENTER)
        self.battery_health = label("—", "stat-value")
        self.battery_power = label("—", "stat-value")
        self.battery_cycles = label("—", "stat-value")
        self.battery_design = label("—", "stat-value")
        for col, row, caption, widget in (
                (0, 0, tr("健康度", "Health"), self.battery_health),
                (1, 0, tr("功率", "Power"), self.battery_power),
                (0, 1, tr("循环次数", "Cycles"), self.battery_cycles),
                (1, 1, tr("设计容量", "Design capacity"), self.battery_design)):
            cell = box(0)
            cell.pack_start(label(caption, "caption"), False, False, 0)
            cell.pack_start(widget, False, False, 0)
            stats.attach(cell, col, row, 1, 1)
        battery_body.pack_start(stats, True, True, 0)
        self.battery_capacity = wrapped(tr("正在读取电池信息…", "Reading battery information…"), "row-sub")
        battery.pack_start(self.battery_capacity, False, False, 0)

        right = box(10)
        right.set_size_request(300, -1)
        bottom.pack_start(right, False, True, 0)
        device = section(tr("当前设备", "Current Device"), right, spacing=3)
        self.identity_primary = ellipsized(tr("正在识别设备…", "Identifying device…"), "device-model")
        self.identity_cpu = ellipsized("", "row-sub")
        self.identity_os = ellipsized("", "row-sub")
        device.pack_start(self.identity_primary, False, False, 0)
        device.pack_start(self.identity_cpu, False, False, 0)
        device.pack_start(self.identity_os, False, False, 0)
        device.pack_start(separator(), False, False, 0)
        recent_header = label(tr("最近操作", "Recent Activity"), "metric-title")
        device.pack_start(recent_header, False, False, 0)
        self.feedback_label = wrapped(tr("尚无设置操作", "No setting changes yet"), "row-sub")
        self.feedback_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.feedback_label.set_lines(2)
        device.pack_start(self.feedback_label, False, False, 0)

    def make_controls(self):
        page = self.pages["controls"]
        columns = box(12, Gtk.Orientation.HORIZONTAL, homogeneous=True)
        columns.set_valign(Gtk.Align.START)
        page.pack_start(columns, False, False, 0)
        thermal = section(tr("散热模式", "Thermal Mode"), columns, subtitle="Fn+Q",
                          spacing=0, expand=True)
        self.control_boxes = {"thermal": box(0), "device": box(0)}
        thermal.pack_start(self.control_boxes["thermal"], False, False, 0)
        thermal_hint = wrapped(tr("通过 platform_profile 写入并由内核回读确认。手动修改后，自动切换会暂停 10 分钟。",
                                  "Writes through platform_profile and verifies via kernel readback. "
                                  "Manual changes pause automatic switching for 10 minutes."),
                               "row-sub", 52)
        thermal_hint.set_margin_top(8)
        thermal.pack_start(thermal_hint, False, False, 0)
        device = section(tr("设备开关", "Device Toggles"), columns,
                         subtitle=tr("按设备能力显示", "Shown based on device capabilities"),
                         spacing=0, expand=True)
        device.pack_start(self.control_boxes["device"], False, False, 0)
        hint = box(0)
        hint.get_style_context().add_class("hint-card")
        hint.set_border_width(12)
        hint.pack_start(wrapped(
            tr("首次修改设备设置时，系统会请求一次管理员授权；授权仅在本次运行有效，关闭窗口后自动结束。",
               "The first device setting change requests administrator authorization once. "
               "Authorization lasts only for this run and ends when the window closes."),
            "row-sub", 52), False, False, 0)
        page.pack_start(hint, False, False, 0)

    def make_inventory(self):
        page = self.pages["inventory"]
        self.search = Gtk.SearchEntry(placeholder_text=tr("搜索设备、分类或属性",
                                                          "Search devices, categories or fields"))
        self.search.set_size_request(240, -1)
        self.search.set_tooltip_text(tr("搜索设备、分类、属性或值",
                                        "Search devices, categories, fields or values"))
        self.search.connect("search-changed", self.filter_inventory)
        self.inventory_count = label("", "section-subtitle")
        hardware = section(tr("硬件清单", "Hardware Inventory"), page,
                           subtitle=self.inventory_count, accessory=self.search,
                           spacing=10, expand=True)
        # Columns: stable key, row kind, font weight, item, value, tooltip.
        self.inventory = Gtk.TreeStore(str, str, int, str, str, str)
        self.filtered = self.inventory.filter_new()
        self.filtered.set_visible_func(self.inventory_visible)
        tree = Gtk.TreeView(model=self.filtered)
        tree.get_style_context().add_class("inventory")
        tree.set_headers_visible(True)
        tree.set_enable_search(False)
        tree.set_activate_on_single_click(False)
        tree.set_show_expanders(True)
        tree.set_level_indentation(16)
        tree.set_tooltip_column(5)
        tree.connect("row-activated", self.toggle_inventory_row)
        tree.connect("row-expanded", self.on_inventory_row_toggled)
        tree.connect("row-collapsed", self.on_inventory_row_toggled)
        for title, index, expand, width in ((tr("目录", "Item"), 3, False, 250),
                                            (tr("信息", "Details"), 4, True, 0)):
            cell = Gtk.CellRendererText()
            cell.set_property("ypad", 5)
            cell.set_property("xpad", 6)
            cell.set_property("ellipsize", Pango.EllipsizeMode.END)
            column = Gtk.TreeViewColumn(title, cell, text=index, weight=2)
            column.set_resizable(True)
            if expand:
                column.set_expand(True)
                column.set_min_width(280)
            else:
                column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
                column.set_fixed_width(width)
            tree.append_column(column)
        self.inventory_tree = tree
        tree_scroll = Gtk.ScrolledWindow()
        tree_scroll.set_shadow_type(Gtk.ShadowType.NONE)
        tree_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        tree_scroll.add(tree)
        self.inventory_empty = label(tr("没有匹配的设备", "No matching devices"),
                                     "dim-label", xalign=0.5)
        self.inventory_empty.set_halign(Gtk.Align.CENTER)
        self.inventory_empty.set_valign(Gtk.Align.CENTER)
        self.inventory_empty.set_no_show_all(True)
        overlay = Gtk.Overlay()
        overlay.add(tree_scroll)
        overlay.add_overlay(self.inventory_empty)
        hardware.pack_start(overlay, True, True, 0)

    def make_health(self):
        page = self.pages["health"]
        health = section(tr("健康检查", "Health Check"), page, spacing=6)
        self.health_box = box(2)
        health.pack_start(self.health_box, False, False, 0)
        health.pack_start(wrapped(
            tr("基于内核可读传感器、电池和文件系统信息；磁盘 SMART 自检未执行时如实显示暂无数据。",
               "Based on kernel-readable sensors, battery and filesystem data; disk SMART "
               "is shown as unavailable when diagnostics have not been run."),
            "caption", 64), False, False, 0)

    def make_settings(self):
        page = self.pages["settings"]
        columns = box(12, Gtk.Orientation.HORIZONTAL)
        page.pack_start(columns, False, False, 0)
        self.auto_toggle = Gtk.Switch(halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        self.auto_toggle.set_active(self.settings.values["automation"])
        self.auto_toggle.set_tooltip_text(tr("启用自动场景", "Enable automatic profiles"))
        auto_switch = box(6, Gtk.Orientation.HORIZONTAL)
        auto_switch.pack_start(label(tr("启用", "Enable"), "row-sub"), False, False, 0)
        auto_switch.pack_start(self.auto_toggle, False, False, 0)
        automatic = section(tr("自动场景", "Automatic Profiles"), columns,
                            subtitle=tr("按电源与进程规则切换",
                                        "By power and process rules"),
                            accessory=auto_switch, spacing=6, expand=True)
        choices = profile_choices()
        self.ac_choice, self.battery_choice = ChoiceButtons(choices), ChoiceButtons(choices)
        power = box(8)
        for choice, key, title in (
                (self.ac_choice, "ac_profile", tr("接通电源", "On AC power")),
                (self.battery_choice, "battery_profile", tr("使用电池", "On battery"))):
            choice.set_active_id(self.settings.values[key])
            choice.set_hexpand(True)
            block = box(4)
            block.set_hexpand(True)
            block.pack_start(label(title, "metric-title"), False, False, 0)
            block.pack_start(choice, True, True, 0)
            power.pack_start(block, False, False, 0)
        automatic.pack_start(power, False, False, 0)
        automatic.pack_start(label(tr("应用规则", "Application Rules"), "metric-title"), False, False, 0)
        automatic.pack_start(wrapped(
            tr("每行一条，按顺序匹配：进程名=模式（low-power / balanced / performance）。例如 firefox=balanced。",
               "One rule per line, matched in order: process=profile "
               "(low-power / balanced / performance). For example: firefox=balanced."),
            "caption", 56), False, False, 0)
        editor = Gtk.ScrolledWindow()
        editor.set_shadow_type(Gtk.ShadowType.NONE)
        editor.get_style_context().add_class("field")
        editor.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        editor.set_size_request(-1, 78)
        self.rules = Gtk.TextView()
        self.rules.get_style_context().add_class("rule-editor")
        self.rules.set_left_margin(8)
        self.rules.set_right_margin(8)
        self.rules.set_top_margin(6)
        self.rules.set_bottom_margin(6)
        self.rules.get_buffer().set_text("\n".join(r["process"] + "=" + r["profile"]
            for r in self.settings.values["applications"]))
        editor.add(self.rules)
        automatic.pack_start(editor, False, False, 0)
        status_row = box(8, Gtk.Orientation.HORIZONTAL)
        status_left = box(1)
        self.auto_status = wrapped(self.automation.status, "row-sub", 26)
        status_left.pack_start(self.auto_status, False, False, 0)
        status_left.pack_start(wrapped(tr("切换间隔 30 秒 · 手动优先 10 分钟",
                                         "Switch interval 30 s · Manual override 10 min"),
                                      "caption", 26), False, False, 0)
        status_row.pack_start(status_left, True, True, 0)
        resume = Gtk.Button(label=tr("恢复自动切换", "Resume Auto Switching"))
        resume.set_valign(Gtk.Align.CENTER)
        resume.set_tooltip_text(tr("清除手动优先暂停并恢复自动切换",
                                   "Clear the manual override pause and resume automatic switching"))
        resume.connect("clicked", lambda _: self.automation.resume())
        status_row.pack_end(resume, False, False, 0)
        automatic.pack_start(status_row, False, False, 0)

        right = box(12)
        right.set_size_request(260, -1)
        columns.pack_start(right, False, True, 0)
        desktop = section(tr("启动与记录", "Startup & Logging"), right, spacing=4)
        self.startup_toggle = Gtk.Switch(halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        self.startup_toggle.set_active(autostart_path().exists())
        self.startup_toggle.set_tooltip_text(tr("登录时启动", "Start automatically on login"))
        desktop.pack_start(setting_row(
            tr("登录时启动", "Launch at login"),
            tr("登录桌面后自动启动小新控制中心",
               f"Start {APP_NAME} automatically after desktop login"), self.startup_toggle,
            max_chars=30), False, False, 0)
        desktop.pack_start(separator(), False, False, 0)
        self.record_toggle = Gtk.Switch(halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        self.record_toggle.set_active(self.settings.values["record_battery"])
        self.record_toggle.set_tooltip_text(tr("记录电池历史", "Record battery history"))
        desktop.pack_start(setting_row(
            tr("记录电池历史", "Record battery history"),
            tr("每 30 秒记录一次，自动保留最近 30 天",
               "Record once every 30 seconds; keep the last 30 days"), self.record_toggle,
            max_chars=30), False, False, 0)
        desktop.pack_start(separator(), False, False, 0)
        export_row = box(8, Gtk.Orientation.HORIZONTAL)
        export_row.pack_start(wrapped(tr("电池历史可导出为 CSV 文件",
                                         "Battery history can be exported as CSV"),
                                      "row-sub", 26),
                              True, True, 0)
        export = Gtk.Button(label=tr("导出 CSV", "Export CSV"))
        export.set_valign(Gtk.Align.CENTER)
        export.set_tooltip_text(tr("导出电池历史 CSV", "Export battery history as CSV"))
        export.connect("clicked", self.export_history)
        export_row.pack_end(export, False, False, 0)
        desktop.pack_start(export_row, False, False, 0)
        desktop.pack_start(wrapped(
            tr("配置与历史保存在用户目录，卸载软件包时不会删除。",
               "Settings and history are stored in your home directory and are not removed when the package is uninstalled."),
            "caption", 32), False, False, 0)

        actions = box(10, Gtk.Orientation.HORIZONTAL)
        tip = label(tr("修改后点击保存生效", "Click Save to apply changes"), "caption")
        tip.set_valign(Gtk.Align.CENTER)
        save = Gtk.Button(label=tr("保存设置", "Save Settings"))
        save.get_style_context().add_class("suggested-action")
        save.set_size_request(110, -1)
        save.connect("clicked", self.save_settings)
        actions.pack_end(save, False, False, 0)
        actions.pack_end(tip, False, False, 10)
        page.pack_end(actions, False, False, 0)

    def save_settings(self, _):
        if self.smoke_test:
            return
        try:
            buffer = self.rules.get_buffer()
            text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
            rules = []
            for line in text.splitlines():
                if not line.strip():
                    continue
                name, sep, profile = line.strip().partition("=")
                if not sep or not name.strip() or profile.strip() not in PROFILE_VALUES:
                    raise ValueError(tr(
                        "应用规则格式应为 进程名=low-power/balanced/performance",
                        "Rule format must be process=low-power/balanced/performance"))
                rules.append({"process": name.strip(), "profile": profile.strip()})
            new_values = dict(self.settings.values, automation=self.auto_toggle.get_active(),
                ac_profile=self.ac_choice.get_active_id(), battery_profile=self.battery_choice.get_active_id(),
                applications=rules, record_battery=self.record_toggle.get_active())
            previous = self.settings.values
            self.settings.values = new_values
            try:
                self.settings.save()
                set_autostart(self.startup_toggle.get_active())
            except OSError:
                self.settings.values = previous
                self.settings.save()
                raise
            self.automation.resume()
            self.feedback(tr("设置已保存", "Settings saved"))
        except (OSError, ValueError) as exc:
            self.feedback(tr("保存失败：", "Save failed: ") + str(exc))

    def feedback(self, message):
        self.feedback_message = message
        self.feedback_until = time.monotonic() + 8
        self.refresh_status()
        self.recent.appendleft(datetime.datetime.now().strftime("%H:%M:%S") + "  " + message)
        self.render_recent()

    def render_recent(self):
        if not self.recent:
            self.feedback_label.set_text(tr("尚无设置操作", "No setting changes yet"))
            self.feedback_label.set_tooltip_text(None)
            return
        entries = list(self.recent)
        self.feedback_label.set_text("\n".join(entries[:2]))
        self.feedback_label.set_tooltip_text("\n".join(entries))

    def refresh_status(self):
        if self.busy:
            text = (tr("正在应用设置…", "Applying settings…") if self.control_session.authorized
                    else tr("等待管理员授权并应用设置…",
                            "Waiting for administrator authorization to apply settings…"))
        elif time.monotonic() < self.feedback_until:
            text = self.feedback_message
        else:
            text = self.sample_status
        self.status.set_text(text)
        self.status.set_tooltip_text(text)

    def poll(self):
        if self.closed:
            return False
        if not self.polling and not self.busy:
            self.polling = True
            def collect():
                try:
                    data = self.backend.snapshot()
                    processes = process_names() if self.settings.values["applications"] else set()
                    GLib.idle_add(self.update, data, processes)
                except Exception as exc:
                    GLib.idle_add(self.poll_error, str(exc))
            threading.Thread(target=collect, daemon=True).start()
        return True

    def poll_error(self, message):
        self.polling = False
        if not self.closed:
            self.sample_status = tr("读取失败：", "Read failed: ") + message
            self.temperature_chart.add([])
            for chart in self.resource_charts.values():
                chart.add([])
                chart.set_subtitle(tr("暂无数据", "No data"))
            self.thermal_label.set_text(tr("暂无数据", "No data"))
            self.refresh_status()
        return False

    def update_identity(self, identity):
        model = f"{identity.get('manufacturer', '')} {identity.get('model', '')}".strip()
        bios = identity.get("bios", "")
        primary = f"{model}  ·  BIOS {bios}" if bios else model
        self.identity_primary.set_text(primary)
        self.identity_primary.set_tooltip_text(primary)
        cpu = identity.get("cpu", "")
        self.identity_cpu.set_text(cpu)
        self.identity_cpu.set_tooltip_text(cpu)
        os_kernel = f"{identity.get('os', '')} · {identity.get('kernel', '')}"
        self.identity_os.set_text(os_kernel)
        self.identity_os.set_tooltip_text(os_kernel)

    def update_battery(self, batteries):
        if not batteries:
            set_badge(self.battery_badge, tr("未检测到电池", "No battery detected"), "badge-unknown")
            self.battery_percent.set_text("—")
            for widget in (self.battery_health, self.battery_power, self.battery_cycles, self.battery_design):
                widget.set_text("—")
            self.battery_capacity.set_text(tr("未检测到系统电池", "No system battery detected"))
            self.battery_capacity.set_tooltip_text(None)
            return
        battery = batteries[0]
        caption, style = battery_status(battery.get("status"))
        set_badge(self.battery_badge, caption, style)
        self.battery_percent.set_text(number(battery.get("percent"), "%"))
        self.battery_health.set_text(number(battery.get("health_percent"), "%"))
        self.battery_power.set_text(number(battery.get("power_w"), " W"))
        self.battery_cycles.set_text(number(battery.get("cycles"), tr(" 次", " cycles"), 0))
        self.battery_design.set_text(number(battery.get("energy_design_wh"), " Wh"))
        now_wh = number(battery.get("energy_now_wh"), " Wh")
        full_wh = number(battery.get("energy_full_wh"), " Wh")
        footer = tr(f"当前容量 {now_wh}  ·  满充容量 {full_wh}",
                    f"Current capacity {now_wh}  ·  Full charge capacity {full_wh}")
        extra = battery_extra(battery)
        if extra:
            footer += "  ·  " + extra
        if len(batteries) > 1:
            extra_count = len(batteries) - 1
            footer += tr(f"  ·  另有 {extra_count} 块电池",
                         f"  ·  {extra_count} more {'battery' if extra_count == 1 else 'batteries'}")
        self.battery_capacity.set_text(footer)
        lines = []
        for item in batteries:
            status = battery_status(item.get("status"))[0]
            detail = battery_extra(item)
            detail_text = f"  ·  {detail}" if detail else ""
            lines.append(tr(
                f"{item['name']} · {status} · {number(item.get('percent'), '%')}\n"
                f"健康度 {number(item.get('health_percent'), '%')}  ·  功率 {number(item.get('power_w'), ' W')}"
                f"  ·  循环 {number(item.get('cycles'), '', 0)}\n"
                f"容量 {number(item.get('energy_now_wh'), ' Wh')} / {number(item.get('energy_full_wh'), ' Wh')}"
                f"  ·  设计容量 {number(item.get('energy_design_wh'), ' Wh')}{detail_text}",
                f"{item['name']} · {status} · {number(item.get('percent'), '%')}\n"
                f"Health {number(item.get('health_percent'), '%')}  ·  Power {number(item.get('power_w'), ' W')}"
                f"  ·  Cycles {number(item.get('cycles'), '', 0)}\n"
                f"Capacity {number(item.get('energy_now_wh'), ' Wh')} / "
                f"{number(item.get('energy_full_wh'), ' Wh')}"
                f"  ·  Design capacity {number(item.get('energy_design_wh'), ' Wh')}{detail_text}"))
        self.battery_capacity.set_tooltip_text("\n\n".join(lines))

    def update_health(self, health):
        clear_box(self.health_box)
        self.health_names = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        names = self.health_names
        for item in health:
            caption, style = health_mark(item.get("level"))
            row = Gtk.Box(spacing=10)
            row.get_style_context().add_class("health-row")
            badge = label(caption, "badge", xalign=0.5)
            badge.get_style_context().add_class(style)
            badge.set_size_request(78, -1)
            name = label(item.get("name", ""), "row-title")
            detail = label(item.get("detail", ""), "row-sub")
            detail.set_ellipsize(Pango.EllipsizeMode.END)
            detail.set_hexpand(True)
            detail.set_tooltip_text(item.get("detail", ""))
            names.add_widget(name)
            row.pack_start(badge, False, False, 0)
            row.pack_start(name, False, False, 0)
            row.pack_start(detail, True, True, 0)
            self.health_box.pack_start(row, False, False, 0)
        self.health_box.show_all()

    def inventory_children(self, model, parent=None):
        iterator = model.get_iter_first() if parent is None else model.iter_children(parent)
        while iterator is not None:
            yield iterator
            iterator = model.iter_next(iterator)

    def restore_inventory_expansion(self):
        def walk(parent=None):
            for iterator in self.inventory_children(self.filtered, parent):
                key = self.filtered.get_value(iterator, 0)
                if key in self.inventory_expanded and self.filtered.iter_has_child(iterator):
                    self.inventory_tree.expand_row(self.filtered.get_path(iterator), False)
                walk(iterator)
        walk()

    def populate_inventory(self, inventory):
        self.inventory_syncing = True
        try:
            self.inventory.clear()
            categories = inventory_tree(inventory)
            self.inventory_total = 0
            for category in categories:
                devices = category["devices"]
                self.inventory_total += len(devices)
                category_count = tr(
                    f"{len(devices)} 项",
                    f"{len(devices)} {'item' if len(devices) == 1 else 'items'}")
                category_key = f"category|{category['title']}"
                category_iter = self.inventory.append(None, [
                    category_key, "category", 700, category["title"], category_count,
                    f"{category['title']} · {category_count}"])
                for index, device in enumerate(devices):
                    device_key = f"device|{category['title']}|{index}"
                    device_iter = self.inventory.append(category_iter, [
                        device_key, "device", 600, device["name"], device["summary"],
                        device["details"] or device["summary"] or device["name"]])
                    for field_index, field in enumerate(device["fields"]):
                        self.inventory.append(device_iter, [
                            f"field|{category['title']}|{index}|{field_index}", "field", 400,
                            field["label"], field["value"],
                            field["value"] or field["label"] or device["details"]])
            self.filtered.refilter()
            if not self.inventory_built:
                self.inventory_built = True
                for iterator in self.inventory_children(self.filtered):
                    if self.filtered.iter_has_child(iterator):
                        self.inventory_expanded.add(self.filtered.get_value(iterator, 0))
            self.inventory_tree.collapse_all()
            self.restore_inventory_expansion()
            if self.search.get_text().strip():
                self.inventory_tree.expand_all()
        finally:
            self.inventory_syncing = False
        self.update_inventory_empty()
        self.update_inventory_count()

    def update_inventory_count(self):
        total = self.inventory_total
        if self.search.get_text().strip():
            visible = self.visible_inventory_devices()
            self.inventory_count.set_text(tr(
                f"显示 {visible} / {total} 项",
                f"Showing {visible} of {total} {'item' if total == 1 else 'items'}"))
        else:
            self.inventory_count.set_text(tr(
                f"共 {total} 项", f"{total} {'item' if total == 1 else 'items'}"))

    def visible_inventory_devices(self, parent=None):
        count = 0
        for iterator in self.inventory_children(self.filtered, parent):
            if self.filtered.get_value(iterator, 1) == "device":
                count += 1
            count += self.visible_inventory_devices(iterator)
        return count

    def update_inventory_empty(self):
        empty = self.filtered.get_iter_first() is None
        self.inventory_empty.set_visible(empty)

    def toggle_inventory_row(self, tree, path, _column):
        if tree.row_expanded(path):
            tree.collapse_row(path)
        elif self.filtered.iter_has_child(self.filtered.get_iter(path)):
            tree.expand_row(path, False)

    def on_inventory_row_toggled(self, tree, _iterator, path):
        if self.inventory_syncing or self.search.get_text().strip():
            return
        iterator = self.filtered.get_iter(path)
        if iterator is None:
            return
        key = self.filtered.get_value(iterator, 0)
        if tree.row_expanded(path):
            self.inventory_expanded.add(key)
        else:
            self.inventory_expanded.discard(key)

    def update(self, data, processes):
        self.polling = False
        if self.closed:
            return False
        self.snapshot = data
        identity, metrics = data["identity"], data["metrics"]
        self.update_identity(identity)
        for name, key, clock in (("CPU", "cpu_percent", "cpu_mhz"),
                                 (self.memory_name, "memory_percent", None),
                                 ("GPU", "gpu_percent", "gpu_sclk_mhz")):
            self.resource_charts[name].add([{"name": name, "value": metrics.get(key)}],
                                           metrics.get(clock))
        temperatures = metrics.get("temperatures", [])
        self.resource_charts["CPU"].set_subtitle(cpu_summary(metrics, include_clock=False), cpu_detail(metrics))
        self.resource_charts[self.memory_name].set_subtitle(memory_summary(metrics),
                                                            memory_detail(metrics))
        self.resource_charts["GPU"].set_subtitle(gpu_summary(metrics, include_clock=False), gpu_detail(metrics))
        self.temperature_chart.add(temperatures, metrics)
        sensors = metrics.get("fans", [])
        if sensors:
            parts = []
            for sensor in sensors:
                name = GLib.markup_escape_text(str(sensor.get("name", "")))
                reading = GLib.markup_escape_text(number(sensor.get("rpm"), " RPM", 0))
                parts.append(f'<span fgalpha="68%">{name}</span>  <b>{reading}</b>')
            self.thermal_label.set_markup("   ·   ".join(parts))
        else:
            self.thermal_label.set_text(tr("暂无数据", "No data"))
        self.update_battery(data["batteries"])
        self.update_health(data["health"])

        inventory = data["inventory"]
        signature = json.dumps(inventory, sort_keys=True, ensure_ascii=False)
        if signature != self.inventory_signature:
            self.inventory_signature = signature
            self.populate_inventory(inventory)

        controls_signature = json.dumps(data["controls"], sort_keys=True)
        if controls_signature != self.control_signature and not self.busy:
            self.update_controls(data["controls"])
            self.control_signature = controls_signature
        self.sample_status = (tr("监控中 · 更新于 ", "Monitoring · Updated at ")
                              + datetime.datetime.now().strftime("%H:%M:%S"))
        if self.settings.values["record_battery"] and not self.smoke_test:
            try:
                self.history.add(data["batteries"])
            except OSError as exc:
                self.sample_status += (tr(" · 电池历史写入失败：", " · Battery history write failed: ")
                                       + str(exc))
        profile = data["controls"].get("profile", {})
        online = next((b.get("online") for b in data["batteries"] if b.get("online") is not None), None)
        if not self.busy and not self.smoke_test:
            target = self.automation.evaluate(self.settings.values, profile.get("value"), online, processes)
            if target:
                self.apply_control("profile", target, automatic=True)
        self.auto_status.set_text(self.automation.status)
        self.refresh_status()
        self.smoke_ok = True
        return False

    def make_control_row(self, name, state):
        vertical = name == "profile"
        row = Gtk.Box(spacing=6 if vertical else 16,
                      orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL)
        row.get_style_context().add_class("control-row")
        text = box(2)
        text.pack_start(label(control_label(name), "row-title"), False, False, 0)
        available = state["available"] and name != "fan_dust"
        if available:
            sub_text = tr("当前：", "Current: ") + control_value(name, state["value"])
        else:
            sub_text = state.get("reason") or tr("暂不可用", "Unavailable")
        text.pack_start(wrapped(sub_text, "row-sub"), False, False, 0)
        row.pack_start(text, not vertical, True, 0)
        row.set_tooltip_text(sub_text)
        if available:
            if state["choices"] == ["0", "1"]:
                selector = Gtk.Switch(valign=Gtk.Align.CENTER, halign=Gtk.Align.END)
                selector.set_active(state["value"] == "1")
                handler = selector.connect("notify::active", lambda widget, _, n=name:
                    self.request_control(n, "1" if widget.get_active() else "0"))
            elif name == "profile" or len(state["choices"]) <= 4:
                captions = dict(profile_choices()) if name == "profile" else {}
                selector = ChoiceButtons((value, captions.get(value, control_value(name, value)))
                                         for value in state["choices"])
                selector.set_active_id(state["value"])
                selector.set_valign(Gtk.Align.CENTER)
                handler = selector.connect("changed", lambda widget, n=name:
                    self.request_control(n, widget.get_active_id()))
            else:
                selector = Gtk.Button(label=control_value(name, state["value"]))
                selector.set_valign(Gtk.Align.CENTER)
                next_value = state["choices"][(state["choices"].index(state["value"]) + 1) % len(state["choices"])]
                handler = selector.connect("clicked", lambda _, n=name, v=next_value: self.request_control(n, v))
            self.control_handlers.append((selector, handler))
            if vertical:
                selector.set_hexpand(True)
                row.pack_start(selector, False, True, 0)
            else:
                row.pack_end(selector, False, False, 0)
            self.editors[name] = (selector,)
        return row

    def update_controls(self, controls):
        for widget, handler in self.control_handlers:
            widget.disconnect(handler)
        self.control_handlers.clear()
        for container in self.control_boxes.values():
            clear_box(container)
        self.editors.clear()
        grouped = {"thermal": [], "device": []}
        for name, state in controls.items():
            group = "thermal" if name in ("profile", "fan_dust") else "device"
            grouped[group].append(self.make_control_row(name, state))
        for group, rows in grouped.items():
            container = self.control_boxes[group]
            for index, row in enumerate(rows):
                if index:
                    container.pack_start(separator(), False, False, 0)
                container.pack_start(row, False, False, 0)
            container.show_all()

    def request_control(self, name, value):
        if self.closed:
            return
        current = self.snapshot["controls"][name]["value"] if self.snapshot else None
        if current != value:
            self.apply_control(name, value)

    def set_controls_sensitive(self, sensitive):
        for widgets in self.editors.values():
            for widget in widgets:
                widget.set_sensitive(sensitive)

    def apply_control(self, name, value, automatic=False):
        if self.busy or value is None or self.smoke_test:
            return
        if not automatic:
            self.automation.pause()
        self.busy = True
        self.set_controls_sensitive(False)
        self.refresh_status()
        def work():
            try:
                actual = self.control_session.set_control(name, value)
                GLib.idle_add(self.control_done, name, actual, True, automatic)
            except Exception as exc:
                GLib.idle_add(self.control_done, name, str(exc), False, automatic)
        threading.Thread(target=work, daemon=True).start()

    def control_done(self, name, value, success, automatic):
        self.busy = False
        if automatic:
            self.automation.complete(value, success)
        if self.closed:
            return False
        self.control_signature = None
        self.set_controls_sensitive(True)
        if success:
            message = tr(control_label(name) + "已设为" + control_value(name, value),
                         control_label(name) + " set to " + control_value(name, value))
        else:
            message = tr("设置失败：", "Setting failed: ") + value
        self.feedback(message)
        self.poll()
        return False

    @staticmethod
    def _inventory_matches(model, iterator, query):
        title = model.get_value(iterator, 3) or ""
        value = model.get_value(iterator, 4) or ""
        tooltip = model.get_value(iterator, 5) or ""
        return query in f"{title} {value} {tooltip}".casefold()

    def _inventory_descendant_matches(self, model, iterator, query):
        for child in self.inventory_children(model, iterator):
            if self._inventory_matches(model, child, query):
                return True
            if self._inventory_descendant_matches(model, child, query):
                return True
        return False

    def inventory_visible(self, model, iterator, _):
        query = self.search.get_text().strip().casefold()
        if not query:
            return True
        if self._inventory_matches(model, iterator, query):
            return True
        parent = model.iter_parent(iterator)
        while parent is not None:
            if self._inventory_matches(model, parent, query):
                return True
            parent = model.iter_parent(parent)
        return self._inventory_descendant_matches(model, iterator, query)

    def filter_inventory(self, _):
        self.filtered.refilter()
        query = self.search.get_text().strip()
        self.inventory_syncing = True
        try:
            if query:
                self.inventory_tree.expand_all()
            else:
                self.inventory_tree.collapse_all()
                self.restore_inventory_expansion()
        finally:
            self.inventory_syncing = False
        self.update_inventory_empty()
        self.update_inventory_count()

    def choose_file(self, title, default):
        dialog = Gtk.FileChooserDialog(title=title, parent=self, action=Gtk.FileChooserAction.SAVE)
        dialog.add_buttons(tr("取消", "Cancel"), Gtk.ResponseType.CANCEL,
                           tr("导出", "Export"), Gtk.ResponseType.OK)
        dialog.set_current_name(default)
        dialog.set_do_overwrite_confirmation(True)
        response = dialog.run()
        path = dialog.get_filename() if response == Gtk.ResponseType.OK else None
        dialog.destroy()
        return path

    def export(self, _):
        if self.snapshot is None:
            self.feedback(tr("尚无可导出的报告", "No report available to export"))
            return
        path = self.choose_file(tr("导出硬件报告（.json 或 .html）",
                                   "Export hardware report (.json or .html)"),
                                "xiaoxin-report.html")
        if path:
            try:
                export_report(self.snapshot, path)
                self.feedback(tr("报告已导出：", "Report exported: ") + path)
            except (OSError, ValueError) as exc:
                self.feedback(tr("导出失败：", "Export failed: ") + str(exc))

    def export_history(self, _):
        path = self.choose_file(tr("导出电池历史", "Export battery history"), "xiaoxin-battery.csv")
        if path:
            try:
                self.history.export(path)
                self.feedback(tr("电池历史已导出：", "Battery history exported: ") + path)
            except (OSError, ValueError) as exc:
                self.feedback(tr("导出失败：", "Export failed: ") + str(exc))

    def finish_smoke(self):
        display = Gdk.Display.get_default()
        chart_draws = self.temperature_chart.draw_count + sum(chart.draw_count for chart in self.resource_charts.values())
        self.smoke_ok = self.smoke_ok and chart_draws > 0
        print(json.dumps({"smoke_test": self.smoke_ok, "display": type(display).__name__,
                          "controls": list(self.editors), "chart_draws": chart_draws,
                          "resource_charts": list(self.resource_charts),
                          "scale_factor": self.get_scale_factor(),
                          "window_size": tuple(self.get_size())}, ensure_ascii=False), flush=True)
        self.destroy()
        return False

    def on_close(self, _):
        self.closed = True
        self.control_session.close()
        Gtk.main_quit()


def run(smoke_test=False):
    GLib.set_prgname("xiaoxin-tools")
    GLib.set_application_name(APP_NAME)
    Gdk.set_program_class("xiaoxin-tools")
    ok, _ = Gtk.init_check()
    if not ok:
        raise RuntimeError(tr(
            "无法连接图形会话；请在桌面终端启动，或使用 --status / --json",
            "Cannot connect to a graphical session; start from a desktop terminal, "
            "or use --status / --json"))
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    window = Window(smoke_test)
    Gtk.main()
    return 0 if not smoke_test or window.smoke_ok else 1
