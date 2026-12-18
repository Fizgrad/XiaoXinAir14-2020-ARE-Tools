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
from .display import initial_window_size
from .state import (Automation, BatteryHistory, Settings, autostart_path,
                    process_names, set_autostart)
from .temperature_chart import ResourceChart, TemperatureChart


LABELS = {"profile": "Fn+Q 散热模式", "conservation": "养护充电",
          "usb_charging": "USB 持续供电", "fn_lock": "Fn 锁",
          "keyboard_backlight": "键盘背光", "fan_dust": "单次除尘"}
VALUES = {"low-power": "节能 / 静音", "balanced": "智能散热 / 均衡", "performance": "性能"}
PROFILE_CHOICES = (("low-power", "节能"), ("balanced", "均衡"), ("performance", "性能"))
BATTERY_STATUS = {"Charging": ("充电中", "badge-ok"), "Discharging": ("放电中", "badge-info"),
                  "Full": ("已充满", "badge-ok"), "Not charging": ("未充电", "badge-unknown"),
                  "Unknown": ("状态未知", "badge-unknown")}
HEALTH_MARKS = {"ok": ("正常", "badge-ok"), "warning": ("需关注", "badge-warning"),
                "unknown": ("暂无数据", "badge-unknown")}

CSS = b"""
headerbar.compact-titlebar { min-height: 32px; padding: 2px 8px; }
headerbar.compact-titlebar button { min-height: 26px; min-width: 26px; padding: 0 8px; margin: 0; }
headerbar.compact-titlebar .compact-tabs button { min-width: 0; padding: 0 12px; }
headerbar.compact-titlebar .app-title { font-weight: bold; }
.card { background-color: @theme_base_color; border: 1px solid alpha(@theme_fg_color, 0.10); border-radius: 12px; }
.tile { background-color: alpha(@theme_fg_color, 0.04); border: 1px solid alpha(@theme_fg_color, 0.07); border-radius: 8px; }
.hint-card { background-color: alpha(@theme_fg_color, 0.035); border: 1px solid alpha(@theme_fg_color, 0.08); border-radius: 10px; }
.section-title { font-weight: bold; font-size: 1.05em; }
.section-subtitle { font-size: 0.86em; color: alpha(@theme_fg_color, 0.55); }
.caption { font-size: 0.82em; color: alpha(@theme_fg_color, 0.60); }
.metric-title { font-weight: 600; font-size: 0.90em; }
.metric-value { font-weight: bold; font-size: 1.2em; }
.metric-sub { font-size: 0.82em; color: alpha(@theme_fg_color, 0.60); }
.chart-title { font-weight: bold; font-size: 0.92em; }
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
        return VALUES.get(value, value)
    if name in ("conservation", "usb_charging", "fn_lock"):
        return "开启" if value == "1" else "关闭"
    if name == "keyboard_backlight":
        return "关闭" if value == "0" else "亮度 " + value
    return value


def number(value, unit="", digits=1):
    return "暂无数据" if value is None else f"{value:.{digits}f}{unit}"


def battery_status(value):
    return BATTERY_STATUS.get(value, (value or "状态未知", "badge-unknown"))


def label(text="", style=None, xalign=0):
    widget = Gtk.Label(label=text)
    widget.set_xalign(xalign)
    if style:
        widget.get_style_context().add_class(style)
    return widget


def wrapped(text="", style=None):
    widget = label(text, style)
    widget.set_line_wrap(True)
    widget.set_max_width_chars(80)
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


def setting_row(title, subtitle, control):
    row = Gtk.Box(spacing=16)
    row.get_style_context().add_class("setting-row")
    text = box(2)
    text.pack_start(label(title, "row-title"), False, False, 0)
    text.pack_start(wrapped(subtitle, "row-sub"), False, False, 0)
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
        self.set_icon_name("fancontroller")
        self.backend = Backend()
        self.control_session = ControlSession()
        self.settings = Settings()
        self.history = BatteryHistory()
        self.automation = Automation()
        self.snapshot = None
        self.polling = False
        self.busy = False
        self.sample_status = "正在读取设备信息…"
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
        self.connect("destroy", self.on_close)

        header = Gtk.HeaderBar(title=APP_NAME)
        header.set_has_subtitle(False)
        header.set_tooltip_text(f"Debian · {__version__}")
        header.get_style_context().add_class("compact-titlebar")
        header.set_show_close_button(True)
        export = Gtk.Button(label="导出报告")
        export.set_valign(Gtk.Align.CENTER)
        export.set_tooltip_text("导出硬件报告（JSON / HTML）")
        export.connect("clicked", self.export)
        header.pack_end(export)
        self.set_titlebar(header)
        root = box(0)
        self.add(root)
        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        switcher = Gtk.StackSwitcher(stack=stack, halign=Gtk.Align.CENTER)
        switcher.get_style_context().add_class("compact-tabs")
        header.set_custom_title(switcher)
        header.pack_start(label(APP_NAME, "app-title"))
        root.pack_start(stack, True, True, 0)

        self.status = label(self.sample_status, "status-text")
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        status_bar = Gtk.Box()
        status_bar.get_style_context().add_class("status-bar")
        status_bar.pack_start(self.status, True, True, 0)
        root.pack_end(status_bar, False, False, 0)

        self.pages = {}
        for name, title in (("dashboard", "仪表盘"), ("controls", "设备控制"),
                            ("hardware", "硬件健康"), ("settings", "设置")):
            content = box(12)
            content.set_border_width(14)
            if name == "hardware":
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
        self.make_hardware()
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
        monitor = section("实时监控", page, subtitle="最近 5 分钟", spacing=8)
        tiles = box(10, Gtk.Orientation.HORIZONTAL, homogeneous=True)
        self.resource_charts = {name: ResourceChart(name, color) for name, color in
                                (("CPU", "#e76f36"), ("内存", "#3b82f6"), ("GPU", "#ab65d9"))}
        for chart in self.resource_charts.values():
            tiles.pack_start(chart, True, True, 0)
        monitor.pack_start(tiles, False, False, 0)
        self.temperature_chart = TemperatureChart()
        monitor.pack_start(self.temperature_chart, False, False, 0)
        fan_row = box(8, Gtk.Orientation.HORIZONTAL)
        fan_row.pack_start(label("风扇转速", "caption"), False, False, 0)
        self.thermal_label = label("暂无数据", "fan-value")
        self.thermal_label.set_line_wrap(True)
        self.thermal_label.set_hexpand(True)
        fan_row.pack_start(self.thermal_label, True, True, 0)
        monitor.pack_start(fan_row, False, False, 0)

        bottom = box(12, Gtk.Orientation.HORIZONTAL)
        page.pack_start(bottom, False, False, 0)
        self.battery_badge = label("", "badge")
        self.battery_badge.get_style_context().add_class("badge-unknown")
        battery = section("电池", bottom, accessory=self.battery_badge, spacing=6, expand=True)
        battery_body = box(14, Gtk.Orientation.HORIZONTAL)
        battery.pack_start(battery_body, False, False, 0)
        percent_col = box(0)
        self.battery_percent = label("—", "battery-percent")
        self.battery_percent.set_valign(Gtk.Align.END)
        percent_col.pack_start(self.battery_percent, False, False, 0)
        percent_col.pack_start(label("当前电量", "metric-sub"), False, False, 0)
        battery_body.pack_start(percent_col, False, False, 0)
        stats = Gtk.Grid(column_spacing=18, row_spacing=6, hexpand=True, valign=Gtk.Align.CENTER)
        self.battery_health = label("—", "stat-value")
        self.battery_power = label("—", "stat-value")
        self.battery_cycles = label("—", "stat-value")
        self.battery_design = label("—", "stat-value")
        for col, row, caption, widget in (
                (0, 0, "健康度", self.battery_health), (1, 0, "功率", self.battery_power),
                (0, 1, "循环次数", self.battery_cycles), (1, 1, "设计容量", self.battery_design)):
            cell = box(0)
            cell.pack_start(label(caption, "caption"), False, False, 0)
            cell.pack_start(widget, False, False, 0)
            stats.attach(cell, col, row, 1, 1)
        battery_body.pack_start(stats, True, True, 0)
        self.battery_capacity = wrapped("正在读取电池信息…", "row-sub")
        battery.pack_start(self.battery_capacity, False, False, 0)

        right = box(10)
        right.set_size_request(300, -1)
        bottom.pack_start(right, False, True, 0)
        device = section("当前设备", right, spacing=3)
        self.identity_primary = ellipsized("正在识别设备…", "device-model")
        self.identity_cpu = ellipsized("", "row-sub")
        self.identity_os = ellipsized("", "row-sub")
        device.pack_start(self.identity_primary, False, False, 0)
        device.pack_start(self.identity_cpu, False, False, 0)
        device.pack_start(self.identity_os, False, False, 0)
        device.pack_start(separator(), False, False, 0)
        recent_header = label("最近操作", "metric-title")
        device.pack_start(recent_header, False, False, 0)
        self.feedback_label = wrapped("尚无设置操作", "row-sub")
        self.feedback_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.feedback_label.set_lines(2)
        device.pack_start(self.feedback_label, False, False, 0)

    def make_controls(self):
        page = self.pages["controls"]
        columns = box(12, Gtk.Orientation.HORIZONTAL, homogeneous=True)
        columns.set_valign(Gtk.Align.START)
        page.pack_start(columns, False, False, 0)
        thermal = section("散热模式", columns, subtitle="Fn+Q", spacing=0, expand=True)
        self.control_boxes = {"thermal": box(0), "device": box(0)}
        thermal.pack_start(self.control_boxes["thermal"], False, False, 0)
        thermal_hint = wrapped("通过 platform_profile 写入并由内核回读确认。手动修改后，自动切换会暂停 10 分钟。", "row-sub")
        thermal_hint.set_margin_top(8)
        thermal.pack_start(thermal_hint, False, False, 0)
        device = section("设备开关", columns, subtitle="按设备能力显示", spacing=0, expand=True)
        device.pack_start(self.control_boxes["device"], False, False, 0)
        hint = box(0)
        hint.get_style_context().add_class("hint-card")
        hint.set_border_width(12)
        hint.pack_start(wrapped("首次修改设备设置时，系统会请求一次管理员授权；授权仅在本次运行有效，关闭窗口后自动结束。", "row-sub"), False, False, 0)
        page.pack_start(hint, False, False, 0)

    def make_hardware(self):
        page = self.pages["hardware"]
        self.search = Gtk.SearchEntry(placeholder_text="搜索设备、分类或型号")
        self.search.set_size_request(260, -1)
        self.search.connect("search-changed", self.filter_inventory)
        self.inventory_count = label("", "section-subtitle")
        hardware = section("硬件清单", page, subtitle=self.inventory_count, accessory=self.search,
                           spacing=10, expand=True)
        self.inventory = Gtk.ListStore(str, str, str)
        self.filtered = self.inventory.filter_new()
        self.filtered.set_visible_func(self.inventory_visible)
        tree = Gtk.TreeView(model=self.filtered)
        tree.get_style_context().add_class("inventory")
        tree.set_headers_visible(True)
        tree.set_enable_search(False)
        tree.set_activate_on_single_click(False)
        for i, (title, width, expand) in enumerate((("分类", 88, False), ("设备", 200, False), ("详情", 0, True))):
            cell = Gtk.CellRendererText()
            cell.set_property("ypad", 6)
            cell.set_property("xpad", 6)
            column = Gtk.TreeViewColumn(title, cell, text=i)
            column.set_resizable(True)
            if expand:
                column.set_expand(True)
                column.set_min_width(240)
            else:
                column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
                column.set_fixed_width(width)
            tree.append_column(column)
        self.inventory_tree = tree
        tree_scroll = Gtk.ScrolledWindow()
        tree_scroll.set_shadow_type(Gtk.ShadowType.NONE)
        tree_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        tree_scroll.add(tree)
        self.inventory_empty = label("没有匹配的设备", "dim-label", xalign=0.5)
        self.inventory_empty.set_halign(Gtk.Align.CENTER)
        self.inventory_empty.set_valign(Gtk.Align.CENTER)
        self.inventory_empty.set_no_show_all(True)
        overlay = Gtk.Overlay()
        overlay.add(tree_scroll)
        overlay.add_overlay(self.inventory_empty)
        hardware.pack_start(overlay, True, True, 0)
        health = section("健康检查", page, spacing=6)
        self.health_box = box(2)
        health.pack_start(self.health_box, False, False, 0)

    def make_settings(self):
        page = self.pages["settings"]
        columns = box(12, Gtk.Orientation.HORIZONTAL)
        page.pack_start(columns, False, False, 0)
        self.auto_toggle = Gtk.Switch(halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        self.auto_toggle.set_active(self.settings.values["automation"])
        self.auto_toggle.set_tooltip_text("启用自动场景")
        auto_switch = box(6, Gtk.Orientation.HORIZONTAL)
        auto_switch.pack_start(label("启用", "row-sub"), False, False, 0)
        auto_switch.pack_start(self.auto_toggle, False, False, 0)
        automatic = section("自动场景", columns, subtitle="按电源与进程规则切换", accessory=auto_switch,
                            spacing=6, expand=True)
        self.ac_choice, self.battery_choice = ChoiceButtons(PROFILE_CHOICES), ChoiceButtons(PROFILE_CHOICES)
        power = Gtk.Grid(column_homogeneous=True, column_spacing=14, row_spacing=4, hexpand=True)
        for col, (choice, key, title) in enumerate(((self.ac_choice, "ac_profile", "接通电源"),
                                                    (self.battery_choice, "battery_profile", "使用电池"))):
            choice.set_active_id(self.settings.values[key])
            choice.set_hexpand(True)
            block = box(4)
            block.set_hexpand(True)
            block.pack_start(label(title, "metric-title"), False, False, 0)
            block.pack_start(choice, True, True, 0)
            power.attach(block, col, 0, 1, 1)
        automatic.pack_start(power, False, False, 0)
        automatic.pack_start(label("应用规则", "metric-title"), False, False, 0)
        automatic.pack_start(wrapped("每行一条，按顺序匹配：进程名=模式（low-power / balanced / performance）。例如 firefox=balanced。", "caption"), False, False, 0)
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
        self.auto_status = label(self.automation.status, "row-sub")
        status_left.pack_start(self.auto_status, False, False, 0)
        status_left.pack_start(label("切换间隔 30 秒 · 手动优先 10 分钟", "caption"), False, False, 0)
        status_row.pack_start(status_left, True, True, 0)
        resume = Gtk.Button(label="恢复自动切换")
        resume.set_valign(Gtk.Align.CENTER)
        resume.set_tooltip_text("清除手动优先暂停并恢复自动切换")
        resume.connect("clicked", lambda _: self.automation.resume())
        status_row.pack_end(resume, False, False, 0)
        automatic.pack_start(status_row, False, False, 0)

        right = box(12)
        right.set_size_request(300, -1)
        columns.pack_start(right, False, True, 0)
        desktop = section("启动与记录", right, spacing=4)
        self.startup_toggle = Gtk.Switch(halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        self.startup_toggle.set_active(autostart_path().exists())
        self.startup_toggle.set_tooltip_text("登录时启动")
        desktop.pack_start(setting_row("登录时启动", "登录桌面后自动启动小新控制中心", self.startup_toggle), False, False, 0)
        desktop.pack_start(separator(), False, False, 0)
        self.record_toggle = Gtk.Switch(halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        self.record_toggle.set_active(self.settings.values["record_battery"])
        self.record_toggle.set_tooltip_text("记录电池历史")
        desktop.pack_start(setting_row("记录电池历史", "每 30 秒记录一次，自动保留最近 30 天", self.record_toggle), False, False, 0)
        desktop.pack_start(separator(), False, False, 0)
        export_row = box(8, Gtk.Orientation.HORIZONTAL)
        export_row.pack_start(label("电池历史可导出为 CSV 文件", "row-sub"), True, False, 0)
        export = Gtk.Button(label="导出 CSV")
        export.set_valign(Gtk.Align.CENTER)
        export.set_tooltip_text("导出电池历史 CSV")
        export.connect("clicked", self.export_history)
        export_row.pack_end(export, False, False, 0)
        desktop.pack_start(export_row, False, False, 0)
        desktop.pack_start(wrapped("配置与历史保存在用户目录，卸载软件包时不会删除。", "caption"), False, False, 0)

        actions = box(10, Gtk.Orientation.HORIZONTAL)
        tip = label("修改后点击保存生效", "caption")
        tip.set_valign(Gtk.Align.CENTER)
        save = Gtk.Button(label="保存设置")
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
                if not sep or not name.strip() or profile.strip() not in VALUES:
                    raise ValueError("应用规则格式应为 进程名=low-power/balanced/performance")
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
            self.feedback("设置已保存")
        except (OSError, ValueError) as exc:
            self.feedback("保存失败：" + str(exc))

    def feedback(self, message):
        self.feedback_message = message
        self.feedback_until = time.monotonic() + 8
        self.refresh_status()
        self.recent.appendleft(datetime.datetime.now().strftime("%H:%M:%S") + "  " + message)
        self.render_recent()

    def render_recent(self):
        if not self.recent:
            self.feedback_label.set_text("尚无设置操作")
            self.feedback_label.set_tooltip_text(None)
            return
        entries = list(self.recent)
        self.feedback_label.set_text("\n".join(entries[:2]))
        self.feedback_label.set_tooltip_text("\n".join(entries))

    def refresh_status(self):
        if self.busy:
            text = "正在应用设置…" if self.control_session.authorized else "等待管理员授权并应用设置…"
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
            self.sample_status = "读取失败：" + message
            self.temperature_chart.add([])
            for chart in self.resource_charts.values():
                chart.add([])
                chart.set_subtitle("暂无数据")
            self.thermal_label.set_text("暂无数据")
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
            set_badge(self.battery_badge, "未检测到电池", "badge-unknown")
            self.battery_percent.set_text("—")
            for widget in (self.battery_health, self.battery_power, self.battery_cycles, self.battery_design):
                widget.set_text("—")
            self.battery_capacity.set_text("未检测到系统电池")
            self.battery_capacity.set_tooltip_text(None)
            return
        battery = batteries[0]
        caption, style = battery_status(battery.get("status"))
        set_badge(self.battery_badge, caption, style)
        self.battery_percent.set_text(number(battery.get("percent"), "%"))
        self.battery_health.set_text(number(battery.get("health_percent"), "%"))
        self.battery_power.set_text(number(battery.get("power_w"), " W"))
        self.battery_cycles.set_text(number(battery.get("cycles"), " 次", 0))
        self.battery_design.set_text(number(battery.get("energy_design_wh"), " Wh"))
        footer = (f"当前容量 {number(battery.get('energy_now_wh'), ' Wh')}  ·  "
                  f"满充容量 {number(battery.get('energy_full_wh'), ' Wh')}")
        if len(batteries) > 1:
            footer += f"  ·  另有 {len(batteries) - 1} 块电池"
        self.battery_capacity.set_text(footer)
        lines = []
        for item in batteries:
            status = battery_status(item.get("status"))[0]
            lines.append(
                f"{item['name']} · {status} · {number(item.get('percent'), '%')}\n"
                f"健康度 {number(item.get('health_percent'), '%')}  ·  功率 {number(item.get('power_w'), ' W')}"
                f"  ·  循环 {number(item.get('cycles'), '', 0)}\n"
                f"容量 {number(item.get('energy_now_wh'), ' Wh')} / {number(item.get('energy_full_wh'), ' Wh')}"
                f"  ·  设计容量 {number(item.get('energy_design_wh'), ' Wh')}")
        self.battery_capacity.set_tooltip_text("\n\n".join(lines))

    def update_health(self, health):
        clear_box(self.health_box)
        self.health_names = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        names = self.health_names
        for item in health:
            caption, style = HEALTH_MARKS.get(item.get("level"), (str(item.get("level", "")), "badge-unknown"))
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

    def update_inventory_empty(self):
        empty = self.filtered.get_iter_first() is None
        self.inventory_empty.set_visible(empty)

    def update(self, data, processes):
        self.polling = False
        if self.closed:
            return False
        self.snapshot = data
        identity, metrics = data["identity"], data["metrics"]
        self.update_identity(identity)
        for name, key in (("CPU", "cpu_percent"), ("内存", "memory_percent"), ("GPU", "gpu_percent")):
            self.resource_charts[name].add([{"name": name, "value": metrics.get(key)}])
        cpu_mhz = metrics.get("cpu_mhz")
        self.resource_charts["CPU"].set_subtitle("频率 " + number(cpu_mhz, " MHz", 0)
                                                 if cpu_mhz is not None else "暂无数据")
        memory_used, memory_total = metrics.get("memory_used_gib"), metrics.get("memory_total_gib")
        self.resource_charts["内存"].set_subtitle(
            f"{number(memory_used, ' GiB')} / {number(memory_total, ' GiB')}"
            if memory_used is not None and memory_total is not None else "暂无数据")
        self.resource_charts["GPU"].set_subtitle(
            "当前利用率" if metrics.get("gpu_percent") is not None else "暂无数据")
        self.temperature_chart.add(metrics.get("temperatures", []))
        sensors = metrics.get("fans", [])
        if sensors:
            parts = []
            for sensor in sensors:
                name = GLib.markup_escape_text(str(sensor.get("name", "")))
                reading = GLib.markup_escape_text(number(sensor.get("rpm"), " RPM", 0))
                parts.append(f'<span fgalpha="68%">{name}</span>  <b>{reading}</b>')
            self.thermal_label.set_markup("   ·   ".join(parts))
        else:
            self.thermal_label.set_text("暂无数据")
        self.update_battery(data["batteries"])
        self.update_health(data["health"])

        inventory = data["inventory"]
        signature = json.dumps(inventory, sort_keys=True, ensure_ascii=False)
        if signature != self.inventory_signature:
            self.inventory_signature = signature
            self.inventory.clear()
            for item in inventory:
                self.inventory.append([str(item.get(k, "")) for k in ("category", "name", "details")])
            self.inventory_count.set_text(f"共 {len(inventory)} 项")
            self.update_inventory_empty()

        controls_signature = json.dumps(data["controls"], sort_keys=True)
        if controls_signature != self.control_signature and not self.busy:
            self.update_controls(data["controls"])
            self.control_signature = controls_signature
        self.sample_status = "监控中 · 更新于 " + datetime.datetime.now().strftime("%H:%M:%S")
        if self.settings.values["record_battery"] and not self.smoke_test:
            try:
                self.history.add(data["batteries"])
            except OSError as exc:
                self.sample_status += " · 电池历史写入失败：" + str(exc)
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
        row = Gtk.Box(spacing=16)
        row.get_style_context().add_class("control-row")
        text = box(2)
        text.pack_start(label(LABELS.get(name, name), "row-title"), False, False, 0)
        available = state["available"] and name != "fan_dust"
        sub_text = ("当前：" + control_value(name, state["value"])) if available else (state.get("reason") or "暂不可用")
        text.pack_start(wrapped(sub_text, "row-sub"), False, False, 0)
        row.pack_start(text, True, True, 0)
        row.set_tooltip_text(("当前：" + control_value(name, state["value"])) if state["available"] else sub_text)
        if available:
            if state["choices"] == ["0", "1"]:
                selector = Gtk.Switch(valign=Gtk.Align.CENTER, halign=Gtk.Align.END)
                selector.set_active(state["value"] == "1")
                handler = selector.connect("notify::active", lambda widget, _, n=name:
                    self.request_control(n, "1" if widget.get_active() else "0"))
            elif name == "profile" or len(state["choices"]) <= 4:
                captions = dict(PROFILE_CHOICES) if name == "profile" else {}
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
        self.feedback((LABELS.get(name, name) + "已设为" + control_value(name, value)) if success else "设置失败：" + value)
        self.poll()
        return False

    def inventory_visible(self, model, iterator, _):
        query = self.search.get_text().casefold()
        return query in " ".join(model[iterator]).casefold()

    def filter_inventory(self, _):
        self.filtered.refilter()
        self.update_inventory_empty()

    def choose_file(self, title, default):
        dialog = Gtk.FileChooserDialog(title=title, parent=self, action=Gtk.FileChooserAction.SAVE)
        dialog.add_buttons("取消", Gtk.ResponseType.CANCEL, "导出", Gtk.ResponseType.OK)
        dialog.set_current_name(default)
        dialog.set_do_overwrite_confirmation(True)
        response = dialog.run()
        path = dialog.get_filename() if response == Gtk.ResponseType.OK else None
        dialog.destroy()
        return path

    def export(self, _):
        if self.snapshot is None:
            self.feedback("尚无可导出的报告")
            return
        path = self.choose_file("导出硬件报告（.json 或 .html）", "xiaoxin-report.html")
        if path:
            try:
                export_report(self.snapshot, path)
                self.feedback("报告已导出：" + path)
            except (OSError, ValueError) as exc:
                self.feedback("导出失败：" + str(exc))

    def export_history(self, _):
        path = self.choose_file("导出电池历史", "xiaoxin-battery.csv")
        if path:
            try:
                self.history.export(path)
                self.feedback("电池历史已导出：" + path)
            except (OSError, ValueError) as exc:
                self.feedback("导出失败：" + str(exc))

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
    GLib.set_prgname("fancontroller")
    GLib.set_application_name(APP_NAME)
    Gdk.set_program_class("fancontroller")
    ok, _ = Gtk.init_check()
    if not ok:
        raise RuntimeError("无法连接图形会话；请在桌面终端启动，或使用 --status / --json")
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    window = Window(smoke_test)
    Gtk.main()
    return 0 if not smoke_test or window.smoke_ok else 1
