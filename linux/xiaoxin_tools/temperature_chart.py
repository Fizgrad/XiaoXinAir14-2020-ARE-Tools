"""Native vector monitoring charts in GTK logical coordinates."""

import math

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
gi.require_foreign("cairo")
from gi.repository import Gtk, Pango, PangoCairo

from .choice_buttons import ChoiceButtons
from .clocks import clock_summary, core_clocks, device_clock_labels, device_clocks
from .core_temperatures import core_detail, core_name, core_summary
from .i18n import tr
from .trends import FrequencyHistory, PercentageHistory, TemperatureHistory, sample_time


COLORS = ("#e76f36", "#3b82f6", "#14a38b", "#ab65d9", "#d59b17",
          "#e05c91", "#599329", "#5f83a6", "#a97956", "#26a4c8")
CPU_COLOR, GPU_COLOR = COLORS[0], COLORS[3]


class HistoryChart(Gtk.Box):
    """Multi-sensor history chart with a compact legend below the canvas."""

    def __init__(self, history, unit, minimum, maximum, empty_text, *, step=20, digits=1):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.history = history
        self.unit = unit
        self.minimum = minimum
        self.maximum = maximum
        self.step = step
        self.digits = digits
        self.empty_text = empty_text
        self.height_lines = 5
        self.minimum_height = 116
        self.colors = {}
        self.highlighted = None
        self.draw_count = 0
        self.last_scale = 1

        self.legend = Gtk.FlowBox()
        self.legend.set_selection_mode(Gtk.SelectionMode.NONE)
        self.legend.set_homogeneous(False)
        self.legend.set_min_children_per_line(1)
        self.legend.set_max_children_per_line(4)
        self.legend.set_column_spacing(10)
        self.legend.set_row_spacing(0)
        self.legend.set_can_focus(False)
        self.legend.set_activate_on_single_click(False)

        self.legend_labels = {}
        self.canvas = Gtk.DrawingArea()
        self.canvas.connect("draw", self.draw_chart)
        self.canvas.connect("style-updated", self.font_changed)
        self.canvas.connect("notify::scale-factor", lambda *_: self.canvas.queue_draw())
        self.font_changed(self.canvas)
        self.pack_start(self.canvas, False, False, 0)
        self.pack_start(self.legend, False, False, 0)

    def _make_legend_chip(self, name):
        target = Gtk.EventBox()
        target.set_visible_window(False)
        target.set_tooltip_text(name)
        target.connect("enter-notify-event", self._highlight, name)
        target.connect("leave-notify-event", self._highlight, None)
        chip = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
        target.add(chip)
        dot = Gtk.Label(valign=Gtk.Align.CENTER)
        dot.set_markup(f'<span foreground="{self.colors[name]}">●</span>')
        caption = Gtk.Label(label=name, xalign=0)
        caption.get_style_context().add_class("legend-name")
        caption.set_ellipsize(Pango.EllipsizeMode.END)
        caption.set_max_width_chars(12)
        reading = Gtk.Label(xalign=1)
        reading.get_style_context().add_class("legend-value")
        reading.set_width_chars(8)
        chip.pack_start(dot, False, False, 0)
        chip.pack_start(caption, False, False, 0)
        chip.pack_start(reading, False, False, 0)
        return target, reading

    def _highlight(self, _widget, _event, name):
        self.highlighted = name
        self.canvas.queue_draw()
        return False

    def add(self, sensors):
        self.history.add(sensors)
        latest = self.history.latest()
        for name in list(self.legend_labels):
            if name not in latest:
                chip, _ = self.legend_labels.pop(name)
                if name == self.highlighted:
                    self.highlighted = None
                parent = chip.get_parent()
                self.legend.remove(parent if parent is not None else chip)
        for name, value in latest.items():
            if name not in self.colors:
                self.colors[name] = COLORS[len(self.colors) % len(COLORS)]
            if name not in self.legend_labels:
                chip, reading = self._make_legend_chip(name)
                chip.show_all()
                self.legend.add(chip)
                self.legend_labels[name] = (chip, reading)
            reading = self.legend_labels[name][1]
            reading.set_text(tr("暂无数据", "No data") if value is None
                             else f"{value:.{self.digits}f} {self.unit}")
        self.legend.show_all()
        self.canvas.queue_draw()

    def font_changed(self, _):
        _, line_height = self.canvas.create_pango_layout("20 " + self.unit).get_pixel_size()
        self.canvas.set_size_request(-1, max(self.minimum_height, line_height * self.height_lines))
        self.canvas.queue_draw()

    def draw_chart(self, widget, context):
        width, height = widget.get_allocated_width(), widget.get_allocated_height()
        if width < 120 or height < 70:
            return False
        now = sample_time()
        series = self.history.series(now)
        points = [point for segments in series.values() for segment in segments for point in segment]
        minimum = math.floor(min([self.minimum] + [p[1] for p in points]) / self.step) * self.step
        maximum = math.ceil(max([self.maximum] + [p[1] for p in points]) / self.step) * self.step
        label_width, line_height = self.canvas.create_pango_layout(str(max(100, maximum))).get_pixel_size()
        end_width, _ = self.canvas.create_pango_layout(tr("现在", "Now")).get_pixel_size()
        left, right = label_width + 10, width - max(16, end_width / 2 + 4)
        top, bottom = line_height + 2, height - line_height - 8
        foreground = widget.get_style_context().get_color(Gtk.StateFlags.NORMAL)

        def text(caption, px, py, anchor=0, alpha=0.72):
            layout = widget.create_pango_layout(caption)
            attrs = Pango.AttrList()
            attrs.insert(Pango.attr_scale_new(0.85))
            layout.set_attributes(attrs)
            text_width, _ = layout.get_pixel_size()
            context.set_source_rgba(foreground.red, foreground.green, foreground.blue, alpha)
            context.move_to(px - anchor * text_width, py)
            PangoCairo.show_layout(context, layout)

        def x(timestamp):
            return left + (timestamp - now + 300) / 300 * (right - left)

        def y(value):
            return bottom - (value - minimum) / (maximum - minimum) * (bottom - top)

        desired_divisions = max(1, int((maximum - minimum) / self.step))
        divisions = desired_divisions if bottom - top >= desired_divisions * line_height * 1.1 else 2
        if bottom - top < 2 * line_height * 1.1:
            divisions = 1
        for i in range(divisions + 1):
            value = minimum + (maximum - minimum) * i / divisions
            position = y(value)
            context.set_source_rgba(foreground.red, foreground.green, foreground.blue, 0.10)
            context.set_line_width(1)
            context.move_to(left, position)
            context.line_to(right, position)
            context.stroke()
            text(f"{value:g}", left - 7, position - line_height * 0.425, 1, 0.62)
        tick_width, _ = self.canvas.create_pango_layout("−5m").get_pixel_size()
        tick_seconds = (300, 240, 180, 120, 60, 0) if right - left >= 6 * (tick_width + 14) else (300, 180, 0)
        if right - left < 3 * (tick_width + 14):
            tick_seconds = (300, 0)
        for seconds in tick_seconds:
            position = left + (300 - seconds) / 300 * (right - left)
            caption = f"−{seconds // 60}m" if seconds else tr("现在", "Now")
            text(caption, position, bottom + 6, 0.5, 0.62)
        context.save()
        context.rectangle(left - 3, top - 3, right - left + 6, bottom - top + 6)
        context.clip()
        # Draw the hovered curve last so it stays visible across overlaps.
        if self.highlighted in series:
            series[self.highlighted] = series.pop(self.highlighted)
        for name, segments in series.items():
            color = self.colors.get(name, COLORS[0])
            rgb = tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
            context.set_source_rgba(*rgb, 0.18 if self.highlighted and name != self.highlighted else 1)
            context.set_line_width(2.5 if name == self.highlighted else 2)
            context.set_line_join(1)
            for segment in segments:
                if not segment:
                    continue
                context.new_path()
                context.move_to(x(segment[0][0]), y(segment[0][1]))
                for timestamp, value in segment[1:]:
                    context.line_to(x(timestamp), y(value))
                context.stroke()
                timestamp, value = segment[-1]
                context.arc(x(timestamp), y(value), 2.5, 0, 2 * math.pi)
                context.fill()
        context.restore()
        if not points:
            text(self.empty_text, (left + right) / 2, (top + bottom - line_height) / 2, 0.5, 0.62)
        self.draw_count += 1
        self.last_scale = widget.get_scale_factor()
        return False


class TemperatureChart(Gtk.Box):
    """Keep temperature and frequency histories live in both views."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        heading = Gtk.Box(spacing=12)
        self.mode = ChoiceButtons((("temperature", tr("温度 (°C)", "Temperature (°C)")),
                                   ("frequency", tr("频率 (MHz)", "Frequency (MHz)"))))
        self.mode.get_style_context().add_class("chart-selector")
        heading.pack_start(self.mode, False, False, 0)
        self.summaries = {"temperature": "", "frequency": ""}
        self.summary = Gtk.Label(xalign=0)
        self.summary.get_style_context().add_class("legend-name")
        self.summary.set_ellipsize(Pango.EllipsizeMode.END)
        heading.pack_start(self.summary, True, True, 0)
        self.selector = ChoiceButtons((("devices", tr("设备", "Devices")),
                                       ("cores", tr("CPU 核心", "CPU Cores"))))
        self.selector.get_style_context().add_class("chart-selector")
        self.selector.show_all()
        self.selector.set_no_show_all(True)
        self.selector.hide()
        heading.pack_end(self.selector, False, False, 0)
        self.pack_start(heading, False, False, 0)

        self.stack = Gtk.Stack()
        empty = tr("暂无温度数据", "No temperature data")
        self.devices = HistoryChart(TemperatureHistory(), "°C", 20, 100, empty)
        self.cores = HistoryChart(TemperatureHistory(), "°C", 60, 80, empty)
        empty = tr("暂无频率数据", "No frequency data")
        self.frequencies = HistoryChart(FrequencyHistory(), "MHz", 0, 2000, empty, step=1000, digits=0)
        self.core_frequencies = HistoryChart(FrequencyHistory(), "MHz", 0, 2000, empty, step=1000, digits=0)
        # Match the tiles and keep core colors stable even if a sensor is missing.
        labels = device_clock_labels()
        self.frequencies.colors = {labels["cpu_mhz"]: CPU_COLOR, labels["gpu_sclk_mhz"]: GPU_COLOR,
                                   labels["gpu_mclk_mhz"]: COLORS[2]}
        for chart in (self.cores, self.core_frequencies):
            chart.legend.set_homogeneous(True)
            chart.colors = {core_name(index): color for index, color in enumerate(COLORS)}
        self.stack.add_named(self.devices, "devices")
        self.stack.add_named(self.cores, "cores")
        self.stack.add_named(self.frequencies, "frequencies")
        self.stack.add_named(self.core_frequencies, "core_frequencies")
        self.mode.connect("changed", self._refresh_view)
        self.selector.connect("changed", self._refresh_view)
        self.pack_start(self.stack, False, False, 0)

    @property
    def draw_count(self):
        return sum(chart.draw_count for chart in self.stack.get_children())

    def _refresh_view(self, *_):
        mode = self.mode.get_active_id()
        if mode == "frequency":
            devices, cores = self.frequencies, self.core_frequencies
        else:
            devices, cores = self.devices, self.cores
        # Only fall back once the history expires, not on a momentary gap.
        if not cores.legend_labels:
            self.selector.set_active_id("devices")
        elif not devices.legend_labels:
            self.selector.set_active_id("cores")
        self.selector.set_visible(bool(devices.legend_labels and cores.legend_labels))
        self.stack.set_visible_child(cores if self.selector.get_active_id() == "cores" else devices)
        summary = self.summaries[mode]
        self.summary.set_text(summary)
        self.summary.set_tooltip_text(summary + "\n" + tr(
            "按当前有效的核心读数计算。悬停在图例上可突出显示对应曲线。",
            "Based on current core readings. Hover over a legend entry to highlight its curve."
        ) if summary else None)

    def add(self, sensors, metrics=None):
        metrics = metrics or {}
        cores = [sensor for sensor in sensors if sensor.get("kind") == "cpu_core"]
        clocks = core_clocks(metrics)
        self.devices.add([sensor for sensor in sensors if sensor.get("kind") != "cpu_core"])
        self.cores.add(cores)
        self.frequencies.add(device_clocks(metrics))
        self.core_frequencies.add(clocks)
        details = {sensor["name"]: core_detail(sensor) for sensor in cores}
        for chart in (self.cores, self.core_frequencies):
            count = len(chart.legend_labels)
            chart.legend.set_max_children_per_line(3 if count in (5, 6) else 4)
            for name, (chip, _) in chart.legend_labels.items():
                chip.set_tooltip_text(details.get(name))
        self.summaries["temperature"] = core_summary(cores)
        if self.cores.legend_labels and not cores:
            self.summaries["temperature"] = tr("暂无核心温度数据", "No core temperature data")
        self.summaries["frequency"] = clock_summary(clocks)
        if self.core_frequencies.legend_labels and not clocks:
            self.summaries["frequency"] = tr("暂无核心频率数据", "No core frequency data")
        self._refresh_view()


class ResourceChart(Gtk.Box):
    """Compact metric tile with a large reading, subtitle and 5-minute sparkline."""

    def __init__(self, name, color, clock_title=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.name = name
        self.color = color
        self.history = PercentageHistory()
        self.draw_count = 0
        self.last_scale = 1
        self.get_style_context().add_class("tile")
        self.set_border_width(8)

        self.heading_row = Gtk.Box(spacing=6)
        dot = Gtk.Label(valign=Gtk.Align.CENTER)
        dot.set_markup(f'<span foreground="{color}">●</span>')
        title = Gtk.Label(label=name, xalign=0)
        title.get_style_context().add_class("metric-title")
        self.value_label = Gtk.Label(label="—", xalign=1)
        self.value_label.get_style_context().add_class("metric-value")
        self.value_label.set_margin_end(5)
        self.value_label.set_margin_top(2)
        self.heading_row.pack_start(dot, False, False, 0)
        self.heading_row.pack_start(title, False, False, 0)
        self.clock_label = None
        if clock_title:
            self.clock_label = Gtk.Label(label="— MHz", xalign=0.5)
            self.clock_label.get_style_context().add_class("metric-clock")
            self.clock_label.set_tooltip_text(clock_title)
            self.clock_label.set_line_wrap(True)
            self.clock_label.set_justify(Gtk.Justification.CENTER)
            self.heading_row.pack_start(self.clock_label, True, True, 0)
        self.heading_row.pack_end(self.value_label, False, False, 0)
        self.pack_start(self.heading_row, False, False, 0)

        self.sub_label = Gtk.Label(label=tr("暂无数据", "No data"), xalign=0)
        self.sub_label.get_style_context().add_class("metric-sub")
        self.sub_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.pack_start(self.sub_label, False, False, 0)

        self.canvas = Gtk.DrawingArea()
        self.canvas.set_size_request(-1, 34)
        self.canvas.connect("draw", self.draw_chart)
        self.canvas.connect("notify::scale-factor", lambda *_: self.canvas.queue_draw())
        self.pack_start(self.canvas, False, False, 0)

    def set_subtitle(self, text, tooltip=None):
        self.sub_label.set_text(text)
        self.sub_label.set_tooltip_text(tooltip or text)

    def add(self, sensors, clock_mhz=None):
        self.history.add(sensors)
        value = self.history.latest().get(self.name)
        if self.clock_label is not None:
            self.clock_label.set_text("— MHz" if clock_mhz is None else f"{clock_mhz:.0f} MHz")
        self.value_label.set_text("—" if value is None else f"{value:.1f}%")
        self.value_label.set_tooltip_text(tr("暂无数据", "No data") if value is None else None)
        self.canvas.queue_draw()

    def draw_chart(self, widget, context):
        width, height = widget.get_allocated_width(), widget.get_allocated_height()
        if width < 30 or height < 16:
            return False
        now = sample_time()
        series = self.history.series(now)
        foreground = widget.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        left, right = 2.0, width - 2.0
        top, bottom = 4.0, height - 4.0

        context.set_line_width(1)
        context.set_source_rgba(foreground.red, foreground.green, foreground.blue, 0.08)
        for level in (0, 50, 100):
            position = bottom - level / 100 * (bottom - top)
            context.move_to(left, position)
            context.line_to(right, position)
            context.stroke()

        def x(timestamp):
            return left + (timestamp - now + self.history.window_seconds) / self.history.window_seconds * (right - left)

        def y(value):
            return bottom - max(0.0, min(100.0, value)) / 100 * (bottom - top)

        rgb = tuple(int(self.color[i:i + 2], 16) / 255 for i in (1, 3, 5))
        points = [point for segments in series.values() for segment in segments for point in segment]
        if points:
            context.save()
            context.rectangle(left, top - 2, right - left, bottom - top + 4)
            context.clip()
            for segments in series.values():
                for segment in segments:
                    if not segment:
                        continue
                    if len(segment) > 1:
                        context.new_path()
                        context.move_to(x(segment[0][0]), y(segment[0][1]))
                        for timestamp, value in segment[1:]:
                            context.line_to(x(timestamp), y(value))
                        context.line_to(x(segment[-1][0]), y(0))
                        context.line_to(x(segment[0][0]), y(0))
                        context.close_path()
                        context.set_source_rgba(*rgb, 0.12)
                        context.fill()
                    context.new_path()
                    context.move_to(x(segment[0][0]), y(segment[0][1]))
                    for timestamp, value in segment[1:]:
                        context.line_to(x(timestamp), y(value))
                    context.set_source_rgb(*rgb)
                    context.set_line_width(1.8)
                    context.set_line_join(1)
                    context.stroke()
            timestamp, value = max(points, key=lambda point: point[0])
            context.arc(x(timestamp), y(value), 2.6, 0, 2 * math.pi)
            context.set_source_rgb(*rgb)
            context.fill()
            context.restore()
        else:
            layout = widget.create_pango_layout(tr("暂无数据", "No data"))
            attrs = Pango.AttrList()
            attrs.insert(Pango.attr_scale_new(0.8))
            layout.set_attributes(attrs)
            layout_width, layout_height = layout.get_pixel_size()
            context.set_source_rgba(foreground.red, foreground.green, foreground.blue, 0.42)
            context.move_to((width - layout_width) / 2, (height - layout_height) / 2)
            PangoCairo.show_layout(context, layout)
        self.draw_count += 1
        self.last_scale = widget.get_scale_factor()
        return False
