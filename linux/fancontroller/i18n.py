"""Dependency-free Chinese/English localization for the Linux application."""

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


def language_from_environment(environment=None):
    """Return ``zh`` for Chinese locales and ``en`` for everything else."""
    environment = os.environ if environment is None else environment
    for candidate in _language_candidates(environment):
        code = candidate.strip().replace("_", "-").split(".", 1)[0].split("@", 1)[0].lower()
        if not code:
            continue
        if code == "zh" or code.startswith("zh-"):
            return "zh"
        if code in ("c", "posix", "en") or code.startswith("en-"):
            return "en"
    return "en"


def app_name_from_environment(environment=None):
    return APP_NAME_ZH if language_from_environment(environment) == "zh" else APP_NAME_EN


LANGUAGE = language_from_environment()
IS_CHINESE = LANGUAGE == "zh"
APP_NAME = APP_NAME_ZH if IS_CHINESE else APP_NAME_EN


def tr(zh, en):
    """Return the Chinese or English copy for the active system language."""
    return zh if IS_CHINESE else en
