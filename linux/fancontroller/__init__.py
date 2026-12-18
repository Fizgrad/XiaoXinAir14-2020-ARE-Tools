"""Native Linux XiaoXin Control Center."""

import locale
import os

APP_NAME_EN = "XiaoXin Control Center"
APP_NAME_ZH = "小新控制中心"


def _language_candidates(environment):
    candidates = [item for item in environment.get("LANGUAGE", "").split(":") if item]
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = environment.get(key)
        if value:
            candidates.append(value)
            break
    if not candidates and environment is os.environ:
        try:
            value = locale.getlocale(locale.LC_CTYPE)[0]
        except (ValueError, locale.Error):
            value = None
        if value:
            candidates.append(value)
    return candidates


def app_name_from_environment(environment=None):
    environment = os.environ if environment is None else environment
    for candidate in _language_candidates(environment):
        code = candidate.strip().replace("_", "-").split(".", 1)[0].split("@", 1)[0].lower()
        if not code:
            continue
        if code == "zh" or code.startswith("zh-"):
            return APP_NAME_ZH
        if code in ("c", "posix", "en") or code.startswith("en-"):
            return APP_NAME_EN
    return APP_NAME_EN


APP_NAME = app_name_from_environment()
__version__ = "1.4.3"
