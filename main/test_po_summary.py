"""Tests for the precomputed PO summary table (StudentPOScore)."""
from io import BytesIO

import openpyxl
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from main.models import CourseScoreState, StudentGrade, StudentPOScore
from main.services import analytics
from main.services.grade_importer import GradeImporterService
from main.test_analytics import AnalyticsDataMixin


class POSummaryTestCase(AnalyticsDataMixin, TestCase):
    def _summary(self, student, po_code):
        return StudentPOScore.objects.get(
            student=student, course=self.course, program_outcome__code=po_code
        )

    def test_rows_match_direct_calculation(self):
        analytics.ensure_scores_fresh([self.course.pk])
        direct = analytics.compute_student_scores([self.course.pk])
        for student in (self.elif_, self.can):
            for po_code, score in direct[student.pk]["courses"][self.course.pk]["po"].items():
                self.assertEqual(self._summary(student, po_code).score, score)

    def test_weight_is_sum_of_used_lo_weights(self):
        analytics.ensure_scores_fresh([self.course.pk])
        # PO1 gets LO1 (100) + LO2 (50); PO2 gets LO2 (100)
        self.assertEqual(self._summary(self.elif_, "PO1").weight, 150.0)
        self.assertEqual(self._summary(self.elif_, "PO2").weight, 100.0)

    def test_overall_scores_match_direct_calculation(self):
        course_ids = [self.course.pk, self.acu_course.pk]
        from_summary = analytics.overall_scores_from_summary(course_ids)
        direct = analytics.compute_student_scores(course_ids)
        for student in (self.elif_, self.can):
            for po_code, score in direct[student.pk]["po"].items():
                self.assertAlmostEqual(from_summary[student.pk][po_code], score, places=9)

    def test_course_is_fresh_after_refresh(self):
        analytics.ensure_scores_fresh([self.course.pk])
        state = CourseScoreState.objects.get(course=self.course)
        self.assertEqual(state.version, state.refreshed_version)
        self.assertIsNotNone(state.refreshed_at)

    def test_grade_change_marks_course_stale_and_refreshes(self):
        analytics.ensure_scores_fresh([self.course.pk])
        old_score = self._summary(self.can, "PO1").score

        grade = StudentGrade.objects.get(student=self.can, assessment__name="Midterm")
        grade.score = 100.0
        grade.save()
        state = CourseScoreState.objects.get(course=self.course)
        self.assertNotEqual(state.version, state.refreshed_version)

        analytics.ensure_scores_fresh([self.course.pk])
        self.assertGreater(self._summary(self.can, "PO1").score, old_score)

    def test_fresh_course_is_not_recomputed(self):
        analytics.ensure_scores_fresh([self.course.pk])
        with self.assertNumQueries(1):  # only the freshness check
            analytics.ensure_scores_fresh([self.course.pk])

    def test_bulk_grade_import_marks_course_stale(self):
        analytics.ensure_scores_fresh([self.course.pk])
        self.course.enrolled_students.add(self.can)
        midterm = self.course.assessments.get(name="Midterm")
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.append(["Student Number", "Score"])
        sheet.append(["1002", 100])
        buffer = BytesIO()
        workbook.save(buffer)
        upload = SimpleUploadedFile("grades.xlsx", buffer.getvalue())

        result = GradeImporterService.import_excel_grades(midterm, upload)

        self.assertTrue(result["success"], result)
        state = CourseScoreState.objects.get(course=self.course)
        self.assertNotEqual(state.version, state.refreshed_version)

    def test_deleting_a_grade_updates_summary(self):
        analytics.ensure_scores_fresh([self.course.pk])
        StudentGrade.objects.filter(student=self.can, assessment__course=self.course).delete()
        analytics.ensure_scores_fresh([self.course.pk])
        self.assertFalse(
            StudentPOScore.objects.filter(student=self.can, course=self.course).exists()
        )