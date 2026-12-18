import unittest
from unittest.mock import patch

from fancontroller import (APP_NAME, APP_NAME_EN, APP_NAME_ZH,
                           app_name_from_environment, i18n)


class AppNameTests(unittest.TestCase):
    def test_chinese_and_english_system_locales(self):
        for language in ("zh_CN.UTF-8", "zh_TW.UTF-8", "zh_SG", "zh"):
            with self.subTest(language=language):
                self.assertEqual(app_name_from_environment({"LANG": language}), APP_NAME_ZH)
        for language in ("en_US.UTF-8", "en_GB.UTF-8", "C.UTF-8", "POSIX", "fr_FR.UTF-8"):
            with self.subTest(language=language):
                self.assertEqual(app_name_from_environment({"LANG": language}), APP_NAME_EN)

    def test_locale_priority_and_language_list(self):
        self.assertEqual(app_name_from_environment(
            {"LC_ALL": "zh_CN.UTF-8", "LC_MESSAGES": "en_US.UTF-8", "LANG": "en_US.UTF-8"}), APP_NAME_ZH)
        self.assertEqual(app_name_from_environment(
            {"LC_MESSAGES": "zh_CN.UTF-8", "LANG": "en_US.UTF-8"}), APP_NAME_ZH)
        self.assertEqual(app_name_from_environment(
            {"LANGUAGE": "en_US:zh_CN", "LANG": "zh_CN.UTF-8"}), APP_NAME_EN)
        self.assertEqual(app_name_from_environment(
            {"LANGUAGE": "fr_FR:zh_CN", "LANG": "en_US.UTF-8"}), APP_NAME_ZH)

    def test_imported_name_matches_supported_languages(self):
        self.assertIn(APP_NAME, (APP_NAME_EN, APP_NAME_ZH))

    def test_translation_helpers_follow_active_language(self):
        for chinese, expected in ((True, "中文"), (False, "English")):
            with self.subTest(chinese=chinese), patch.object(i18n, "IS_CHINESE", chinese):
                self.assertEqual(i18n.tr("中文", "English"), expected)

    def test_language_codes_skip_unrecognized_locales(self):
        self.assertEqual(i18n.language_from_environment({"LANG": "zh_CN.UTF-8"}), "zh")
        self.assertEqual(i18n.language_from_environment({"LANG": "en_GB.UTF-8"}), "en")
        self.assertEqual(i18n.language_from_environment(
            {"LANGUAGE": "fr_FR:zh_CN", "LANG": "en_US.UTF-8"}), "zh")
        self.assertEqual(i18n.language_from_environment({"LANG": "fr_FR.UTF-8"}), "en")


if __name__ == "__main__":
    unittest.main()
