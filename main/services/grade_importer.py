import math
import re
import unicodedata

import openpyxl
from django.db import transaction

from main.models import Assessment, StudentGrade
from main.services.analytics import mark_courses_stale

class GradeImporterService:
    STUDENT_NUMBER_HEADERS = ("student number", "student id", "student no", "ogrenci no", "id")
    FULL_NAME_HEADERS = ("full name", "student name", "name")
    GRADE_HEADERS = ("grade", "score", "not", "puan")

    @staticmethod
    def _normalize_header(value):
        normalized = unicodedata.normalize("NFKD", str(value).replace("ı", "i").replace("İ", "I"))
        normalized = normalized.encode("ascii", "ignore").decode("ascii")
        return re.sub(r"[^a-z0-9]+", " ", normalized.casefold()).strip()

    @staticmethod
    def _normalize_name(value):
        normalized = unicodedata.normalize("NFKD", str(value).replace("ı", "i").replace("İ", "I"))
        normalized = normalized.encode("ascii", "ignore").decode("ascii")
        return re.sub(r"\s+", " ", normalized.casefold()).strip()

    @classmethod
    def _find_header_columns(cls, sheet):
        for row_number, row in enumerate(
            sheet.iter_rows(values_only=True), start=1
        ):
            student_number_column = None
            full_name_column = None
            grade_column = None
            for column_number, value in enumerate(row):
                if value is None:
                    continue
                label = cls._normalize_header(value)
                if any(
                    re.search(rf"\b{re.escape(header)}\b", label)
                    for header in cls.STUDENT_NUMBER_HEADERS
                ):
                    student_number_column = column_number
                if any(re.search(rf"\b{re.escape(header)}\b", label) for header in cls.FULL_NAME_HEADERS):
                    full_name_column = column_number
                if any(
                    re.search(rf"\b{re.escape(header)}\b", label)
                    for header in cls.GRADE_HEADERS
                ):
                    grade_column = column_number
            if (student_number_column is not None or full_name_column is not None) and grade_column is not None:
                return row_number, student_number_column, full_name_column, grade_column
        raise ValueError(
            "No header row containing student number and grade columns was found."
        )

    @staticmethod
    def _cell(row, column_number):
        if column_number >= len(row):
            return None
        return row[column_number]

    @staticmethod
    def import_excel_grades(assessment: Assessment, file_obj):
        """Import a single assessment atomically, matching enrolled students by ID or name."""
        workbook = openpyxl.load_workbook(file_obj, data_only=True)
        sheet = workbook.active
        header_row, student_number_column, full_name_column, grade_column = (
            GradeImporterService._find_header_columns(sheet)
        )

        rows = list(sheet.iter_rows(min_row=header_row + 1, values_only=True))
        if not rows:
            raise ValueError("The uploaded Excel file contains no grade rows.")

        enrolled = list(assessment.course.enrolled_students.all())
        students_map = {student.student_number.casefold(): student for student in enrolled}
        names_map = {}
        for student in enrolled:
            name = GradeImporterService._normalize_name(f"{student.first_name} {student.last_name}")
            names_map.setdefault(name, []).append(student)
        existing_grades = {
            grade.student_id: grade
            for grade in StudentGrade.objects.filter(
                assessment=assessment, student__in=enrolled,
            )
        }

        grades_to_create = []
        grades_to_update = []
        errors = []
        first_row_by_student = {}  # student id -> row where the student first appeared

        for row_number, row in enumerate(rows, start=header_row + 1):
            raw_student_number = (GradeImporterService._cell(row, student_number_column)
                                  if student_number_column is not None else None)
            raw_full_name = (GradeImporterService._cell(row, full_name_column)
                             if full_name_column is not None else None)
            raw_score = GradeImporterService._cell(row, grade_column)

            if raw_student_number is None and raw_full_name is None and raw_score is None:
                continue
            student_number = (
                str(raw_student_number).strip()
                if raw_student_number is not None
                else ""
            )
            student = students_map.get(student_number.casefold()) if student_number else None
            if student is None and raw_full_name is not None and str(raw_full_name).strip():
                matches = names_map.get(GradeImporterService._normalize_name(raw_full_name), [])
                student = matches[0] if len(matches) == 1 else None
                if len(matches) > 1:
                    errors.append(f"Row {row_number}: Full name '{raw_full_name}' matches multiple enrolled students.")
            if student is None:
                identifier = student_number or (str(raw_full_name).strip() if raw_full_name else "")
                if not identifier:
                    errors.append(f"Row {row_number}: Missing student number or full name.")
                else:
                    errors.append(
                        f"Row {row_number}: Student '{identifier}' is not uniquely matched among students enrolled in this course."
                    )

            try:
                score = float(raw_score)
            except (ValueError, TypeError):
                errors.append(
                    f"Row {row_number}: Invalid score value '{raw_score}'. "
                    "Must be a number."
                )
                continue

            if not math.isfinite(score) or score < 0.0 or score > 100.0:
                errors.append(
                    f"Row {row_number}: Score {score} must be between 0 and 100."
                )
                continue
            if student is None:
                continue
            # The same student twice would either crash on the unique
            # (student, assessment) constraint or silently keep the last row.
            if student.id in first_row_by_student:
                errors.append(
                    f"Row {row_number}: Student '{student.student_number}' appears more than once "
                    f"in the file (first on row {first_row_by_student[student.id]})."
                )
                continue
            first_row_by_student[student.id] = row_number

            if student.id in existing_grades:
                grade_record = existing_grades[student.id]
                grade_record.score = score
                grades_to_update.append(grade_record)
            else:
                grades_to_create.append(
                    StudentGrade(
                        student=student,
                        assessment=assessment,
                        score=score,
                    )
                )

        if errors:
            return {"success": False, "errors": errors, "created": 0, "updated": 0}

        with transaction.atomic():
            if grades_to_create:
                StudentGrade.objects.bulk_create(grades_to_create)
            if grades_to_update:
                StudentGrade.objects.bulk_update(grades_to_update, ["score"])
            # bulk_create/bulk_update send no signals, so mark the course here.
            mark_courses_stale([assessment.course_id])

        return {
            "success": True,
            "errors": [],
            "created": len(grades_to_create),
            "updated": len(grades_to_update),
        }
