import re

from django.test import TestCase
from django.urls import reverse

from main.models import Assessment, Course, Student, StudentGrade, User
from main.views import COURSE_SORT_OPTIONS, COURSE_STATUS_FILTERS


class HeadDashboardFilterTestCase(TestCase):
    def setUp(self):
        head = User.objects.create_user(
            username="head", password="test-password", role=User.Role.HEAD_OF_FACULTY
        )
        self.client.force_login(head)
        # CSE 101: weights add up to 100 -> compliant, 1 student
        # CSE 102: weights add up to 60 -> incomplete, 3 students
        # CSE 103: no assessments -> unconfigured, 0 students
        self._course("CSE 101", {"Midterm": 40.0, "Final": 60.0}, students=1)
        self._course("CSE 102", {"Final": 60.0}, students=3)
        self._course("CSE 103", {}, students=0)

    def _course(self, code, weights, students):
        course = Course.objects.create(code=code, title=f"{code} title")
        assessments = [
            Assessment.objects.create(course=course, name=name, weight=weight)
            for name, weight in weights.items()
        ]
        for number in range(students):
            student = Student.objects.create(student_number=f"{code[-3:]}{number:06d}")
            StudentGrade.objects.create(student=student, assessment=assessments[0], score=70.0)
        return course

    def _codes(self, **params):
        response = self.client.get(reverse("head_dashboard"), params)
        return [item["course"].code for item in response.context["course_audit"]]

    def _menu_values(self, html, menu_id):
        menu = re.search(rf'<select id="{menu_id}".*?</select>', html, re.S).group(0)
        return [value for value in re.findall(r'<option value="([^"]*)"', menu) if value]

    def test_menu_options_are_values_the_view_understands(self):
        html = self.client.get(reverse("head_dashboard")).content.decode()

        self.assertEqual(self._menu_values(html, "status"), list(COURSE_STATUS_FILTERS))
        self.assertEqual(self._menu_values(html, "sort"), list(COURSE_SORT_OPTIONS))

    def test_status_filter_shows_only_courses_with_that_status(self):
        self.assertEqual(self._codes(status="compliant"), ["CSE 101"])
        self.assertEqual(self._codes(status="incomplete"), ["CSE 102"])
        self.assertEqual(self._codes(status="unconfigured"), ["CSE 103"])

    def test_every_sort_option_orders_the_courses(self):
        expected = {
            "code_asc": ["CSE 101", "CSE 102", "CSE 103"],
            "code_desc": ["CSE 103", "CSE 102", "CSE 101"],
            "students_desc": ["CSE 102", "CSE 101", "CSE 103"],
            "students_asc": ["CSE 103", "CSE 101", "CSE 102"],
        }
        self.assertEqual(set(expected), set(COURSE_SORT_OPTIONS))
        for sort_by, codes in expected.items():
            with self.subTest(sort_by):
                self.assertEqual(self._codes(sort=sort_by), codes)

    def test_unknown_values_are_ignored(self):
        """The old menu sent status=risk/ok and sort=score_*; those hid every course."""
        all_codes = ["CSE 101", "CSE 102", "CSE 103"]

        self.assertEqual(self._codes(status="risk"), all_codes)
        self.assertEqual(self._codes(status="ok"), all_codes)
        self.assertEqual(self._codes(sort="score_desc"), all_codes)

    def test_empty_result_says_no_course_matches(self):
        response = self.client.get(reverse("head_dashboard"), {"q": "no such course"})

        self.assertContains(response, "No courses match these filters.")
        self.assertNotContains(response, "No courses have been registered or imported.")
