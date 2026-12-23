import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

TEMPLATE_DIR = Path(settings.BASE_DIR) / "main" / "templates"
JSDELIVR_NPM_URL = re.compile(r"https://cdn\.jsdelivr\.net/npm/([^\"'\s]+)")
SCRIPT_TAG = re.compile(r"<script\b[^>]*>", re.IGNORECASE)


def _templates():
    return sorted(TEMPLATE_DIR.rglob("*.html"))


class CdnAssetTestCase(SimpleTestCase):
    def test_every_jsdelivr_file_names_an_exact_version(self):
        """A URL without a version silently switches to the newest release."""
        for template in _templates():
            for package_path in JSDELIVR_NPM_URL.findall(template.read_text(encoding="utf-8")):
                with self.subTest(template=template.name, url=package_path):
                    self.assertRegex(package_path, r"^[a-z0-9.\-]+@\d+\.\d+\.\d+/")

    def test_chart_js_is_pinned_with_integrity(self):
        chart_tags = [
            tag
            for template in _templates()
            for tag in SCRIPT_TAG.findall(template.read_text(encoding="utf-8"))
            if "chart.js" in tag
        ]

        self.assertEqual(len(chart_tags), 2)  # head of faculty and student dashboards
        for tag in chart_tags:
            with self.subTest(tag=tag):
                self.assertIn("chart.js@4.6.3/dist/chart.umd.min.js", tag)
                self.assertIn('integrity="sha384-', tag)
                self.assertIn('crossorigin="anonymous"', tag)
