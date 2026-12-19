"""Head dashboard PO averages come from the precomputed summary table.

These tests check that the numbers stay the same as the per-student
calculator, that they update after changes, and that the page does not run
more queries when there are more students.
"""
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from main.models import (
    Assessment,
    Course,
    LearningOutcome,
    LOToPO,
    Student,
    StudentGrade,
    User,
)
from main.services import analytics
from main.services.calculator import POCalculator
from main.test_analytics import AnalyticsDataMixin


class HeadDashboardSummaryTestCase(AnalyticsDataMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.head = User.objects.create_user(
            username="head", password="test-password", role=User.Role.HEAD_OF_FACULTY
        )
        self.client.force_login(self.head)

    def _po_averages(self):
        response = self.client.get(reverse("head_dashboard"))
        self.assertEqual(response.status_code, 200)
        return response.context["po_averages"]

    def _expected_average(self, po_code):
        """Average over students of the per-student calculator (CSE 311 is the only counted course)."""
        scores = [
            POCalculator.calculate_student_po_scores_for_course(student, self.course)[po_code]
            for student in (self.elif_, self.can)
        ]
        return round(sum(scores) / len(scores), 2)

    def test_po_averages_match_per_student_calculator(self):
        averages = self._po_averages()

        self.assertEqual(averages[0], self._expected_average("PO1"))
        self.assertEqual(averages[1], self._expected_average("PO2"))
        self.assertEqual(averages[:2], [65.0, 65.0])
        # PO3 is not mapped; PO4 is mapped only to the excluded ACU course.
        self.assertEqual(averages[2:4], [None, None])

    def test_search_does_not_change_department_metrics(self):
        other = Course.objects.create(code="CSE 312", title="Databases")
        outcome = LearningOutcome.objects.create(course=other, code="LO1", description="Model data.")
        LOToPO.objects.create(learning_outcome=outcome, program_outcome=self.po1, weight=100.0)
        final = Assessment.objects.create(course=other, name="Final", weight=100.0)
        StudentGrade.objects.create(student=self.can, assessment=final, score=0.0)
        everything = self.client.get(reverse("head_dashboard")).context

        searched = self.client.get(reverse("head_dashboard"), {"q": "CSE 311"}).context

        self.assertEqual(searched["po_averages"], everything["po_averages"])
        self.assertEqual(searched["total_courses"], everything["total_courses"])
        self.assertEqual(searched["total_courses"], 2)
        # The search still filters the course table.
        self.assertEqual([item["course"] for item in searched["course_audit"]], [self.course])

    def test_averages_update_after_a_grade_changes(self):
        self._po_averages()  # fills the summary table
        grade = StudentGrade.objects.get(student=self.can, assessment__name="Midterm")
        grade.score = 100.0
        grade.save()

        averages = self._po_averages()

        self.assertEqual(averages[0], self._expected_average("PO1"))
        self.assertEqual(averages[1], self._expected_average("PO2"))
        self.assertNotEqual(averages[:2], [65.0, 65.0])

    def test_query_count_does_not_grow_with_students(self):
        def count_queries():
            self.client.get(reverse("head_dashboard"))  # refreshes the summary if needed
            with CaptureQueriesContext(connection) as queries:
                self.client.get(reverse("head_dashboard"))
            return len(queries)

        few_students = count_queries()
        assessments = list(self.course.assessments.all())
        for number in range(30):
            student = Student.objects.create(
                student_number=f"Q{number:03d}", first_name="Extra", last_name=str(number)
            )
            for assessment in assessments:
                StudentGrade.objects.create(student=student, assessment=assessment, score=70.0)

        self.assertEqual(count_queries(), few_students)

    def test_course_without_assessment_weights_uses_default_split(self):
        # A graded course whose assessments have no Assessment->LO weights yet,
        # and whose summary was already built (e.g. the PO detail page was opened).
        course = Course.objects.create(code="CSE 312", title="Databases")
        outcome = LearningOutcome.objects.create(course=course, code="LO1", description="Model data.")
        LOToPO.objects.create(learning_outcome=outcome, program_outcome=self.po2, weight=100.0)
        midterm = Assessment.objects.create(course=course, name="Midterm", weight=50.0)
        final = Assessment.objects.create(course=course, name="Final", weight=50.0)
        StudentGrade.objects.create(student=self.elif_, assessment=midterm, score=60.0)
        StudentGrade.objects.create(student=self.elif_, assessment=final, score=80.0)
        analytics.ensure_scores_fresh([course.pk])

        averages = self._po_averages()

        # Default split: both assessments count fully for LO1, so CSE 312 PO2 = 70.
        # Elif PO2 = (82.86 * 100 + 70 * 100) / 200 = 76.43; Can PO2 = 47.14.
        self.assertAlmostEqual(averages[1], (76.43 + 47.14) / 2, delta=0.01)
        rows = {row["course"].pk: row for row in analytics.po_course_breakdown("PO2")["rows"]}
        self.assertEqual(rows[course.pk]["average"], 70.0)
        self.assertEqual(rows[course.pk]["student_count"], 1)
