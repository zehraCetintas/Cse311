from django.test import SimpleTestCase
from django.urls import URLResolver, get_resolver, resolve, reverse


class ProjectUrlsTestCase(SimpleTestCase):
    def test_main_urls_are_included_once(self):
        includes = [
            pattern
            for pattern in get_resolver().url_patterns
            if isinstance(pattern, URLResolver)
            and getattr(pattern.urlconf_name, "__name__", pattern.urlconf_name) == "main.urls"
        ]

        self.assertEqual(len(includes), 1)

    def test_main_pages_still_resolve(self):
        for name in ("login", "head_dashboard", "instructor_dashboard", "student_dashboard"):
            with self.subTest(name=name):
                self.assertEqual(resolve(reverse(name)).url_name, name)
