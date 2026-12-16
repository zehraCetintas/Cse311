from django.test import TestCase
from django.urls import reverse

from main.models import (
    Assessment,
    AssessmentToLO,
    Course,
    LearningOutcome,
    LOToPO,
    ProgramOutcome,
    Student,
    StudentGrade,
    User,
)
from main.services import analytics
from main.services.course_scope import exclude_unavailable_courses
from main.test_analytics import AnalyticsDataMixin
from main.views import _exclude_unavailable_courses

CODES = {
    # counted for the department
    "CSE 311": True,
    "MAT 241": True,
    "AMED 100": True,
    # university-wide, medical school and listed courses
    "ACU 101": False,
    "acu102": False,
    "MED 101": False,
    "med102": False,
    "EMED 201": False,
    "MTH 101": False,
    "mth102": False,
}


class CourseRuleTestCase(TestCase):
    def setUp(self):
        for code in CODES:
            Course.objects.create(code=code, title=code)

    def test_excludes_university_medical_and_listed_courses(self):
        kept = set(exclude_unavailable_courses(Course.objects.all()).values_list("code", flat=True))

        self.assertEqual(kept, {code for code, counted in CODES.items() if counted})

    def test_same_rule_as_the_course_lists_in_views(self):
        shared = set(exclude_unavailable_courses(Course.objects.all()).values_list("pk", flat=True))
        in_views = set(_exclude_unavailable_courses(Course.objects.all()).values_list("pk", flat=True))

        self.assertEqual(shared, in_views)


class PODetailCourseRuleTestCase(AnalyticsDataMixin, TestCase):
    """The PO detail page used to skip only ACU courses; the dashboard also skips MED and others."""

    def setUp(self):
        super().setUp()
        self.po5 = ProgramOutcome.objects.create(code="PO5", title="PO 5", description="Desc 5")
        self.med_course = self._graded_course("MED 101", [self.po1, self.po5], score=0.0)
        self.listed_course = self._graded_course("MTH 101", [self.po2], score=0.0)
        head = User.objects.create_user(
            username="head", password="test-password", role=User.Role.HEAD_OF_FACULTY
        )
        self.client.force_login(head)

    def _graded_course(self, code, outcomes, score):
        course = Course.objects.create(code=code, title=code)
        lo = LearningOutcome.objects.create(course=course, code="LO1", description="LO")
        final = Assessment.objects.create(course=course, name="Final", weight=100.0)
        AssessmentToLO.objects.create(assessment=final, learning_outcome=lo, weight=100.0)
        for outcome in outcomes:
            LOToPO.objects.create(learning_outcome=lo, program_outcome=outcome, weight=100.0)
        student = Student.objects.create(student_number=f"9{course.pk:03d}", first_name="Other")
        StudentGrade.objects.create(student=student, assessment=final, score=score)
        return course

    def test_department_averages_skip_medical_and_listed_courses(self):
        self.assertEqual(analytics.department_po_averages(), {"PO1": 65.0, "PO2": 65.0})

    def test_po_detail_average_matches_head_dashboard(self):
        dashboard = self.client.get(reverse("head_dashboard")).context
        po1 = self.client.get(reverse("po_detail", args=["PO1"])).context
        po2 = self.client.get(reverse("po_detail", args=["PO2"])).context

        self.assertEqual(po1["dept_average"], dashboard["po_averages"][0])
        self.assertEqual(po2["dept_average"], dashboard["po_averages"][1])
        self.assertEqual(po1["dept_average"], 65.0)

    def test_po_detail_lists_only_department_courses(self):
        rows = self.client.get(reverse("po_detail", args=["PO1"])).context["rows"]

        self.assertEqual([row["course"] for row in rows], [self.course])

    def test_po_mapped_only_to_a_medical_course_is_uncovered(self):
        self.assertIn(self.po5, analytics.uncovered_pos())
        self.assertTrue(self.client.get(reverse("po_detail", args=["PO5"])).context["is_uncovered"])
