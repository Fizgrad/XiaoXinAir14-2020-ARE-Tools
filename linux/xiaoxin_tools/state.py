"""User-owned configuration, battery history, and conservative scene switching."""

import csv
import io
import json
import os
from pathlib import Path
import shutil
import time

from .i18n import tr


PROFILES = ("low-power", "balanced", "performance")

APP_DIR = "xiaoxin-tools"
LEGACY_APP_DIR = "fancontroller"


def _config_base():
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))


def _data_base():
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))


def config_home():
    return _config_base() / APP_DIR


def data_home():
    return _data_base() / APP_DIR


def _legacy_config_home():
    return _config_base() / LEGACY_APP_DIR


def _legacy_data_home():
    return _data_base() / LEGACY_APP_DIR


def _legacy_autostart_path():
    return _config_base() / "autostart/fancontroller.desktop"


def migrate_legacy_paths():
    """Copy 1.4.x user data to the renamed xiaoxin-tools locations once."""
    try:
        new_config, old_config = config_home(), _legacy_config_home()
        if not new_config.exists() and old_config.is_dir():
            shutil.copytree(old_config, new_config)
        new_data, old_data = data_home(), _legacy_data_home()
        if not new_data.exists() and old_data.is_dir():
            shutil.copytree(old_data, new_data)
        old_autostart = _legacy_autostart_path()
        if old_autostart.exists():
            if not autostart_path().exists():
                set_autostart(True)
            old_autostart.unlink(missing_ok=True)
    except OSError:
        pass


class Settings:
    def __init__(self, directory=None):
        if directory is None:
            migrate_legacy_paths()
        self.directory = Path(directory) if directory else config_home()
        self.path = self.directory / "settings.json"
        self.values = {"automation": False, "ac_profile": "balanced", "battery_profile": "low-power",
                       "applications": [], "record_battery": False}
        self.error = ""
        try:
            if self.path.exists():
                saved = json.loads(self.path.read_text())
                if not isinstance(saved, dict):
                    raise ValueError(tr("配置必须是 JSON 对象", "Configuration must be a JSON object"))
                for key in ("automation", "record_battery"):
                    if type(saved.get(key)) is bool:
                        self.values[key] = saved[key]
                for key in ("ac_profile", "battery_profile"):
                    if saved.get(key) in PROFILES:
                        self.values[key] = saved[key]
                rules = saved.get("applications", [])
                if isinstance(rules, list):
                    self.values["applications"] = [r for r in rules if isinstance(r, dict)
                        and isinstance(r.get("process"), str) and r["process"]
                        and r.get("profile") in PROFILES]
        except (OSError, ValueError) as exc:
            self.error = tr(f"配置读取失败，使用默认配置：{exc}",
                            f"Failed to read configuration; using defaults: {exc}")

    def save(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.values, ensure_ascii=False, indent=2) + "\n")
        temporary.replace(self.path)


class Automation:
    """Debounce for 3s, cooldown for 30s, manual changes take priority for 10min.

    Only a completed successful readback commits ownership. Polling cannot open
    repeated authentication prompts after a cancelled/failed attempt.
    """
    def __init__(self):
        self.candidate = None
        self.since = 0
        self.last_attempt = float("-inf")
        self.observed = None
        self.pause_until = 0
        self.failed = False
        self.status = tr("自动场景未启用", "Automatic profiles disabled")

    def pause(self, now=None):
        now = time.monotonic() if now is None else now
        self.pause_until = now + 600
        self.candidate = None
        self.status = tr("手动优先，自动切换暂停 10 分钟",
                         "Manual override: automatic switching paused for 10 minutes")

    def resume(self):
        self.pause_until = 0
        self.failed = False
        self.candidate = None
        self.last_attempt = float("-inf")

    def evaluate(self, settings, current, online, processes, now=None):
        now = time.monotonic() if now is None else now
        if not settings["automation"]:
            self.observed = current
            self.candidate = None
            self.status = tr("自动场景未启用", "Automatic profiles disabled")
            return None
        if current not in PROFILES:
            self.candidate = None
            self.status = tr("等待有效的散热模式", "Waiting for a valid thermal profile")
            return None
        if self.observed is not None and current != self.observed:
            self.pause(now)
        self.observed = current
        if now < self.pause_until:
            self.status = tr("手动优先，自动切换暂停中",
                             "Manual override: automatic switching paused")
            return None
        if self.failed:
            self.status = tr("上次切换未完成，请点击「恢复自动切换」重试",
                             "Previous switch did not complete; click \"Resume Auto Switching\" to retry")
            return None
        if settings["applications"] and processes is None:
            self.candidate = None
            self.status = tr("进程列表不可读，保留当前模式",
                             "Process list unavailable; keeping current profile")
            return None
        rule = next((r for r in settings["applications"] if r["process"] in (processes or set())), None)
        if rule:
            desired = rule["profile"]
            reason = tr("应用：" + rule["process"], "App: " + rule["process"])
        elif online is not None:
            desired = settings["ac_profile"] if online else settings["battery_profile"]
            reason = tr("接通电源", "AC power") if online else tr("使用电池", "On battery")
        else:
            self.candidate = None
            self.status = tr("电源状态未知，保留当前模式",
                             "Power state unknown; keeping current profile")
            return None
        if current == desired:
            self.candidate = None
            self.status = reason + " · " + current
            return None
        if desired != self.candidate:
            self.candidate, self.since = desired, now
        self.status = tr("等待切换：" + reason, "Waiting to switch: " + reason)
        if now - self.since < 3 or now - self.last_attempt < 30:
            return None
        self.last_attempt = now
        return desired

    def complete(self, value, success):
        self.failed = not success
        if success:
            self.observed = value
            self.candidate = None
            self.status = tr("已自动切换：" + value, "Automatically switched: " + value)


def process_names(proc=Path("/proc")):
    try:
        names = set()
        for path in proc.iterdir():
            if path.name.isdigit():
                try:
                    # comm is the Linux task name (limited by the kernel).
                    names.add((path / "comm").read_text().strip())
                except FileNotFoundError:
                    continue
                except PermissionError:
                    return None
        return names
    except OSError:
        return None


HISTORY_FIELDS = ("time", "battery", "status", "percent", "energy_now_wh", "energy_full_wh",
                  "energy_design_wh", "health_percent", "power_w", "cycles")


class BatteryHistory:
    def __init__(self, directory=None):
        if directory is None:
            migrate_legacy_paths()
        self.directory = Path(directory) if directory else data_home() / "history"
        self.last = float("-inf")

    def add(self, batteries, now=None):
        now = time.time() if now is None else now
        if now - self.last < 30 or not batteries:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        path = self.directory / ("battery-" + day + ".csv")
        exists = path.exists() and path.stat().st_size > 0
        with path.open("a", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=HISTORY_FIELDS)
            if not exists:
                writer.writeheader()
            for battery in batteries:
                row = {key: battery.get(key) for key in HISTORY_FIELDS}
                row.update(time=time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
                           battery=battery.get("name"))
                writer.writerow(row)
        self.last = now
        for old in self.directory.glob("battery-????-??-??.csv"):
            if old.stat().st_mtime < now - 30 * 86400:
                old.unlink()

    def export(self, destination):
        destination = Path(destination)
        files = sorted(self.directory.glob("battery-????-??-??.csv"))
        if destination.resolve().is_relative_to(self.directory.resolve()) or any(
                destination.exists() and f.samefile(destination) for f in files):
            raise ValueError(tr("请选择历史记录目录以外的导出文件",
                                "Choose an export file outside the history directory"))
        # Build before opening destination, including when a source is unreadable.
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=HISTORY_FIELDS)
        writer.writeheader()
        for source in files:
            with source.open(newline="", encoding="utf-8") as stream:
                for row in csv.DictReader(stream):
                    writer.writerow({k: row.get(k, "") for k in HISTORY_FIELDS})
        destination.write_text(buffer.getvalue(), encoding="utf-8-sig")


def autostart_path():
    return _config_base() / "autostart/xiaoxin-tools.desktop"


def set_autostart(enabled):
    path = autostart_path()
    legacy = _legacy_autostart_path()
    if enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"[Desktop Entry]\nType=Application\n"
                        f"Name=XiaoXin Control Center\n"
                        f"Name[zh]=小新控制中心\n"
                        f"Name[zh_CN]=小新控制中心\n"
                        f"Name[zh_TW]=小新控制中心\n"
                        "Exec=/usr/bin/xiaoxin-tools\nIcon=xiaoxin-tools\nTerminal=false\n")
        legacy.unlink(missing_ok=True)
    else:
        path.unlink(missing_ok=True)
        legacy.unlink(missing_ok=True)
