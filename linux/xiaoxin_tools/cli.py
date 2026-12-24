"""CLI stays usable on headless Debian systems without importing GTK."""

import argparse
import html
import json
from pathlib import Path
import shutil
import subprocess
import sys

from . import APP_NAME, __version__
from .backend import Backend
from .clocks import core_clocks, device_clocks
from .core_temperatures import core_detail, core_summary
from .i18n import tr



CONTROL_NAMES = ("profile", "conservation", "usb_charging", "fn_lock", "keyboard_backlight")
HELPER = "/usr/libexec/xiaoxin-tools-helper"


def change_control(name, value):
    if name not in CONTROL_NAMES:
        raise ValueError(tr("不支持的设备设置", "Unsupported device setting"))
    control = Backend().controls().get(name, {})
    if not control.get("available"):
        raise ValueError(control.get("reason") or tr("内核未提供此设备设置",
                                                      "Kernel does not expose this device setting"))
    if not isinstance(value, str) or value not in control.get("choices", []):
        raise ValueError(tr("无效的设备设置值", "Invalid device setting value"))
    if not Path(HELPER).is_file():
        raise RuntimeError(tr("请先安装 .deb 软件包，设备设置需要已安装的授权助手",
                              "Install the .deb package first; device settings need the installed authorization helper"))
    if not shutil.which("pkexec"):
        raise RuntimeError(tr("未安装 pkexec；请运行 sudo apt install pkexec",
                              "pkexec is not installed; run: sudo apt install pkexec"))
    result = subprocess.run(["/usr/bin/pkexec", HELPER, name, value], text=True,
                            capture_output=True, timeout=120, check=False)
    if result.returncode != 0:
        if result.returncode in (126, 127):
            raise RuntimeError(tr("管理员授权未完成或已取消",
                                  "Administrator authorization was not completed or was cancelled"))
        try:
            error = json.loads(result.stdout).get("error")
        except (ValueError, AttributeError):
            error = None
        raise RuntimeError(error or result.stderr.strip()
                           or tr("设备设置失败", "Device setting failed"))
    try:
        response = json.loads(result.stdout)
    except ValueError as exc:
        raise RuntimeError(tr("设备设置助手返回无效响应",
                              "Device settings helper returned an invalid response")) from exc
    if not isinstance(response, dict) or "success" not in response:
        raise RuntimeError(tr("设备设置助手返回无效响应",
                              "Device settings helper returned an invalid response"))
    if response.get("success") is not True:
        raise RuntimeError(response.get("error", tr("设备设置失败", "Device setting failed")))
    if response.get("result") != value:
        raise RuntimeError(tr("设备设置助手未返回有效的内核状态",
                              "Device settings helper did not return the requested kernel state"))
    return str(response["result"])


def export_report(snapshot, destination):
    path = Path(destination)
    report = json.dumps(snapshot, ensure_ascii=False, indent=2)
    if path.suffix.lower() in (".html", ".htm"):
        language = tr("zh-CN", "en")
        title = tr(f"{APP_NAME} 硬件报告", f"{APP_NAME} hardware report")
        report = (f'<!doctype html><html lang="{language}"><meta charset="utf-8">'
                  f'<meta name="viewport" content="width=device-width"><title>{title}</title>'
                  '<style>body{font:16px system-ui;max-width:1100px;margin:40px auto;padding:20px}'
                  'pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f3f4f6;padding:24px}</style>'
                  f'<h1>{title}</h1><pre>'
                  + html.escape(report) + '</pre></html>')
    elif path.suffix.lower() != ".json":
        raise ValueError(tr("报告文件扩展名应为 .json 或 .html",
                            "Report file extension must be .json or .html"))
    path.write_text(report + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=tr(f"{APP_NAME} — 小新 Air 14 Debian 硬件管理工具（Wayland / X11）",
                      f"{APP_NAME} — XiaoXin Air 14 Debian hardware manager (Wayland / X11)"))
    parser.add_argument("--version", action="version", version=APP_NAME + " " + __version__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true",
                       help=tr("在终端查看设备状态", "Show device status in the terminal"))
    group.add_argument("--json", action="store_true",
                       help=tr("以 JSON 输出当前硬件报告", "Print the current hardware report as JSON"))
    group.add_argument("--export", metavar="PATH",
                       help=tr("导出 JSON 或 HTML 硬件报告", "Export a JSON or HTML hardware report"))
    group.add_argument("--set", nargs=2, metavar=("NAME", "VALUE"),
                       help=tr("设置 profile/conservation/usb_charging/fn_lock/keyboard_backlight；需要管理员授权",
                               "Set profile/conservation/usb_charging/fn_lock/keyboard_backlight; requires administrator authorization"))
    group.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        if args.set:
            print(change_control(*args.set))
            return 0
        if args.status or args.json or args.export:
            snapshot = Backend().snapshot()
            if args.export:
                export_report(snapshot, args.export)
                print(tr("报告已导出：", "Report exported: ") + args.export)
            elif args.json:
                print(json.dumps(snapshot, ensure_ascii=False, indent=2))
            else:
                identity = snapshot["identity"]
                print(f"{APP_NAME} {__version__} · {identity.get('os', '')}")
                print(f"{identity.get('manufacturer', '')} {identity.get('model', '')} / {identity.get('bios', '')}")
                metrics = snapshot.get("metrics", {})
                clocks = device_clocks(metrics)
                if clocks:
                    print(" · ".join(f"{item['name']} {item['mhz']:.0f} MHz" for item in clocks))
                sensors = metrics.get("temperatures", [])
                cores = [sensor for sensor in sensors if sensor.get("kind") == "cpu_core"]
                if cores:
                    for sensor in sensors:
                        if sensor.get("kind") == "cpu":
                            print(f"{sensor['name']} · {sensor['celsius']:.1f} °C")
                    print(core_summary(cores))
                    for core in cores:
                        print(core_detail(core))
                # A bad temperature must not hide a valid core clock.
                shown = {core["name"] for core in cores if core.get("clock_mhz") is not None}
                for clock in core_clocks(metrics):
                    if clock["name"] not in shown:
                        print(f"{clock['name']} · {clock['mhz']:.0f} MHz")
                for name, control in snapshot["controls"].items():
                    print(f"{name}: {control['value'] if control['available'] else control['reason']}")
                for item in snapshot["health"]:
                    print(f"[{item['level']}] {item['name']}: {item['detail']}")
            return 0
        from .gui import run
        return run(smoke_test=args.smoke_test)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, ImportError) as exc:
        print(f"{APP_NAME}: {exc}", file=sys.stderr)
        return 1
