import random
import re
import secrets
import string
from functools import wraps
from math import isclose
from urllib.parse import urlencode, urlsplit
from zipfile import BadZipFile

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth import authenticate, login
from django.views.decorators.http import require_POST
from django.core.validators import validate_email
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpResponse, HttpResponseForbidden, HttpResponseNotAllowed
from django.db.models import Value
from django.db.models.functions import Replace, Upper
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from openpyxl.utils.exceptions import InvalidFileException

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
from main.services.bologna_scraper import (
    EXCLUDED_COURSE_CODES,
    BolognaScraperService,
)
from main.services.calculator import POCalculator
from main.services.grade_importer import GradeImporterService
from main.services import analytics as analytics_service
from main.services.po_matcher import map_course_los_to_pos
from main.services.report_generator import CourseReportService

def _dashboard_url_for_user(user):
    if user.role == User.Role.HEAD_OF_FACULTY or user.is_superuser:
        return reverse("head_dashboard")
    if user.role == User.Role.INSTRUCTOR:
        return reverse("instructor_dashboard")
    if user.role == User.Role.STUDENT:
        return reverse("student_dashboard")
    return reverse("login")


def _set_captcha(request):
    first = secrets.randbelow(50) + 1
    second = secrets.randbelow(50) + 1
    operation = secrets.choice(("+", "-"))
    expected_result = first + second if operation == "+" else first - second
    request.session["captcha_result"] = expected_result
    return f"{first} {operation} {second} = ?"


def login_view(request):
    if request.user.is_authenticated:
        return redirect(_dashboard_url_for_user(request.user))

    captcha_question = ""
    if request.method == "POST":
        username = request.POST.get("number", "").strip()
        password = request.POST.get("password", "")
        captcha_answer = request.POST.get("captcha_answer", "").strip()
        expected_answer = request.session.pop("captcha_result", None)

        try:
            is_captcha_valid = (
                expected_answer is not None
                and int(captcha_answer) == expected_answer
            )
        except ValueError:
            is_captcha_valid = False

        if not is_captcha_valid:
            messages.error(request, "The math verification answer is incorrect.")
        elif not username or not password:
            messages.error(request, "Enter your number and password.")
        else:
            user = authenticate(
                request, username=username, password=password
            )
            if user is None:
                pending = _pending_instructors().filter(username=username).first()
                if pending is not None and pending.check_password(password):
                    messages.error(
                        request,
                        "Your instructor account is waiting for approval "
                        "by the head of department.",
                    )
                else:
                    messages.error(request, "The number or password is incorrect.")
            elif not user.is_active:
                messages.error(request, "This account is inactive.")
            else:
                login(request, user)
                return redirect(_dashboard_url_for_user(user))
        captcha_question = _set_captcha(request)
    else:
        captcha_question = _set_captcha(request)

    return render(
        request,
        "registration/login.html",
        {
            "captcha_question": captcha_question,
            "active_tab": request.GET.get("tab", "login"),
        },
    )


def reset_password(request):
    if request.user.is_authenticated:
        return redirect(_dashboard_url_for_user(request.user))
    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])

    reset_errors = []
    reset_number = ""
    reset_email = ""
    if request.method == "POST":
        reset_number = request.POST.get("number", "").strip()
        reset_email = request.POST.get("email", "").strip()
        new_password = request.POST.get("new_password", "")
        confirm_password = request.POST.get("confirm_password", "")

        if not re.fullmatch(r"\d{9}", reset_number):
            reset_errors.append("Enter your 9-digit ID number.")
        if not reset_email:
            reset_errors.append("Enter the email address registered to your account.")
        if not re.search(r"[A-Za-z]", new_password) or not re.search(
            r"\d", new_password
        ):
            reset_errors.append(
                "Your new password must contain at least one letter and one number."
            )
        if len(new_password) < 8:
            reset_errors.append("Your new password must be at least 8 characters.")
        if new_password != confirm_password:
            reset_errors.append("The new password and confirmation do not match.")

        if not reset_errors:
            user = User.objects.filter(
                username=reset_number,
                email__iexact=reset_email,
                is_active=True,
            ).first()
            if user is None:
                reset_errors.append(
                    "No active account found with the provided ID number and email combination."
                )
            else:
                user.set_password(new_password)
                user.save(update_fields=["password"])
                messages.success(
                    request,
                    "Your password has been successfully updated. "
                    "You can now log in with your new password.",
                )
                return redirect("login")

    return render(
        request,
        "registration/login.html",
        {
            "captcha_question": _set_captcha(request),
            "active_tab": "reset",
            "reset_errors": reset_errors,
            "reset_number": reset_number,
            "reset_email": reset_email,
        },
    )


def _pending_instructors():
    """Instructor registrations the head of department has not approved yet."""
    return User.objects.filter(
        role=User.Role.INSTRUCTOR, is_active=False, last_login__isnull=True
    )


def _generate_temporary_password():
    required_chars = (
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
    )
    alphabet = string.ascii_letters + string.digits
    length = secrets.choice(range(8, 11))
    characters = list(required_chars)
    characters.extend(
        secrets.choice(alphabet) for _ in range(length - len(required_chars))
    )
    secrets.SystemRandom().shuffle(characters)
    return "".join(characters)


def register_student(request):
    if request.method != "POST":
        return redirect(f"{reverse('login')}?tab=register")
    if request.user.is_authenticated:
        return redirect(_dashboard_url_for_user(request.user))

    first_name = request.POST.get("first_name", "").strip()
    last_name = request.POST.get("last_name", "").strip()
    email = request.POST.get("email", "").strip()
    role = request.POST.get("role", User.Role.STUDENT)
    if role not in (User.Role.STUDENT, User.Role.INSTRUCTOR):
        messages.error(request, "Choose Student or Instructor registration.")
        return redirect(f"{reverse('login')}?tab=register")
    if not first_name or not last_name or not email:
        messages.error(request, "Enter your first name, last name, and email.")
        return redirect(f"{reverse('login')}?tab=register")
    try:
        validate_email(email)
    except ValidationError:
        messages.error(request, "Enter a valid email address.")
        return redirect(f"{reverse('login')}?tab=register")
    if User.objects.filter(email__iexact=email).exists():
        messages.error(request, "An account with that email address already exists.")
        return redirect(f"{reverse('login')}?tab=register")

    for _ in range(5):
        student_number = str(random.randint(100000000, 999999999))
        if User.objects.filter(username=student_number).exists():
            continue
        if Student.objects.filter(student_number=student_number).exists():
            continue

        temporary_password = _generate_temporary_password()
        try:
            with transaction.atomic():
                user = User(
                    username=student_number,
                    email=email,
                    first_name=first_name,
                    last_name=last_name,
                    role=role,
                    # Instructor accounts can see student grades, so they
                    # stay inactive until a head of faculty approves them.
                    is_active=role == User.Role.STUDENT,
                )
                user.set_password(temporary_password)
                user.save()
                if role == User.Role.STUDENT:
                    Student.objects.create(
                        user=user,
                        student_number=student_number,
                        first_name=first_name,
                        last_name=last_name,
                        faculty="Engineering",
                        department="Computer Engineering",
                    )
        except IntegrityError:
            continue

        if role == User.Role.INSTRUCTOR:
            messages.success(
                request,
                "Instructor registration received! You can log in after the "
                "head of department approves your account. "
                f"Staff Number: {student_number}, "
                f"Temporary Password: {temporary_password}.",
            )
        else:
            messages.success(
                request,
                "Registration Complete! "
                f"Number: {student_number}, Temporary Password: "
                f"{temporary_password}. Please note it!",
            )
        return redirect(f"{reverse('login')}?tab=register")

    messages.error(
        request,
        "We could not generate a unique student number. Please try again.",
    )
    return redirect(f"{reverse('login')}?tab=register")


def instructor_required(view):
    @login_required
    @wraps(view)
    def wrapped_view(request, *args, **kwargs):
        if request.user.role != User.Role.INSTRUCTOR:
            return HttpResponseForbidden(
                "Only instructors can access the instructor workspace."
            )
        return view(request, *args, **kwargs)

    return wrapped_view


def _exclude_unavailable_courses(queryset):
    normalized_code = Upper(Replace("code", Value(" "), Value("")))
    return (
        queryset.annotate(_normalized_code=normalized_code)
        .exclude(_normalized_code__startswith="ACU")
        .exclude(_normalized_code__startswith="MED")
        .exclude(_normalized_code__startswith="EMED")
        .exclude(_normalized_code__in=EXCLUDED_COURSE_CODES)
    )


def _assigned_courses(user):
    return _exclude_unavailable_courses(
        Course.objects.filter(instructor=user)
    ).order_by("code")


def _available_courses():
    return _exclude_unavailable_courses(
        Course.objects.select_related("instructor")
    ).order_by("code")


def _dashboard_redirect(course_id=None):
    url = reverse("instructor_dashboard")
    if course_id is not None:
        return f"{url}?{urlencode({'course_id': course_id})}"
    return url


def _submitted_course_id(request):
    course_id = request.POST.get("course_id")
    if (
        course_id
        and course_id.isdecimal()
        and _assigned_courses(request.user).filter(pk=course_id).exists()
    ):
        return course_id
    return None


@instructor_required
def instructor_dashboard(request):
    courses = _assigned_courses(request.user)
    selected_course = None
    selected_id = request.GET.get("course_id")
    if selected_id and selected_id.isdecimal():
        selected_course = courses.filter(pk=selected_id).first()
    if selected_course is None:
        selected_course = courses.first()

    assessments = (
        BolognaScraperService.deduplicate_assessments(
            assessment
            for assessment in selected_course.assessments.order_by("name")
            if BolognaScraperService.is_component_assessment(assessment.name)
        )
        if selected_course
        else []
    )
    total_assessment_weight = sum(
        assessment.weight for assessment in assessments
    )
    assessment_lo_rows = []
    if selected_course:
        from main.services.calculator import ensure_default_assessment_lo_mappings

        ensure_default_assessment_lo_mappings(selected_course)
        learning_outcomes = list(
            selected_course.learning_outcomes.order_by("code", "pk")
        )
        mapping_by_identity = {}
        for mapping in AssessmentToLO.objects.filter(
            assessment__course=selected_course
        ).select_related("assessment", "learning_outcome"):
            identity = BolognaScraperService.assessment_identity(
                mapping.assessment.name
            )
            mapping_by_identity.setdefault(identity, {})[
                mapping.learning_outcome_id
            ] = mapping.weight
        for assessment in assessments:
            weights = mapping_by_identity.get(
                BolognaScraperService.assessment_identity(assessment.name), {}
            )
            assessment_lo_rows.append(
                {
                    "assessment": assessment,
                    "outcomes": [
                        {"outcome": outcome, "weight": weights.get(outcome.pk, 0)}
                        for outcome in learning_outcomes
                    ],
                }
            )

    return render(
        request,
        "instructor/dashboard.html",
        {
            "courses": courses,
            "selected_course": selected_course,
            "assessments": assessments,
            "assessment_lo_rows": assessment_lo_rows,
            "learning_outcomes": selected_course.learning_outcomes.order_by("code", "pk") if selected_course else [],
            "total_assessment_weight": total_assessment_weight,
            "assessment_weight_is_valid": isclose(
                total_assessment_weight, 100, abs_tol=0.01
            ),
            "roster": selected_course.enrolled_students.select_related("user").order_by("user__username", "student_number") if selected_course else [],
        },
    )


@instructor_required
@require_POST
def save_assessment_lo_mappings(request):
    course_id = _submitted_course_id(request)
    if not course_id:
        messages.error(request, "Choose one of your assigned courses.")
        return redirect("instructor_dashboard")
    course = get_object_or_404(Course, pk=course_id, instructor=request.user)
    assessments = BolognaScraperService.deduplicate_assessments(
        assessment
        for assessment in course.assessments.order_by("name", "pk")
        if BolognaScraperService.is_component_assessment(assessment.name)
    )
    learning_outcomes = list(course.learning_outcomes.order_by("code", "pk"))
    if not assessments or not learning_outcomes:
        messages.error(request, "This course needs scraped assessments and learning outcomes before mappings can be saved.")
        return redirect(_dashboard_redirect(course.pk))

    submitted_rows = []
    for assessment in assessments:
        row_weights = []
        for outcome in learning_outcomes:
            raw_weight = request.POST.get(
                f"weight_{assessment.pk}_{outcome.pk}", ""
            ).strip()
            if not raw_weight:
                weight = 0.0
            else:
                try:
                    weight = float(raw_weight)
                except ValueError:
                    messages.error(request, f"Enter a valid weight for {assessment.name} / {outcome.code}.")
                    return redirect(_dashboard_redirect(course.pk))
            if not 0 <= weight <= 100:
                messages.error(request, f"Weights for {assessment.name} must be between 0 and 100%.")
                return redirect(_dashboard_redirect(course.pk))
            row_weights.append((outcome, weight))
        row_total = sum(weight for _, weight in row_weights)
        if not isclose(row_total, 100.0, abs_tol=0.01):
            messages.error(request, f"Weights for {assessment.name} must total 100% (currently {row_total:g}%).")
            return redirect(_dashboard_redirect(course.pk))
        submitted_rows.append((assessment, row_weights))

    from main.services.calculator import POCalculator

    with transaction.atomic():
        all_course_assessments = list(course.assessments.all())
        for assessment, row_weights in submitted_rows:
            identity = BolognaScraperService.assessment_identity(assessment.name)
            aliases = [
                item
                for item in all_course_assessments
                if BolognaScraperService.assessment_identity(item.name) == identity
            ]
            AssessmentToLO.objects.filter(assessment__in=aliases).delete()
            AssessmentToLO.objects.bulk_create(
                [
                    AssessmentToLO(
                        assessment=assessment,
                        learning_outcome=outcome,
                        weight=weight,
                    )
                    for outcome, weight in row_weights
                    if weight > 0
                ]
            )

    for student in course.enrolled_students.all():
        POCalculator.calculate_student_lo_scores(student, course)
        POCalculator.calculate_student_po_scores_for_course(student, course)
    messages.success(request, f"Assessment-to-LO weights saved for {course.code}; student contributions have been recalculated.")
    return redirect(_dashboard_redirect(course.pk))


@login_required
@require_POST
def import_bologna_course(request):
    if (
        request.user.role != User.Role.HEAD_OF_FACULTY
        and not request.user.is_superuser
    ):
        return HttpResponseForbidden(
            "Only heads of faculty can import Bologna courses."
        )

    syllabus_url = request.POST.get("syllabus_url", "").strip()
    parsed_url = urlsplit(syllabus_url)
    if (
        parsed_url.scheme not in ("http", "https")
        or parsed_url.hostname != "obs.acibadem.edu.tr"
    ):
        messages.error(
            request,
            "Enter a valid Bologna syllabus URL from obs.acibadem.edu.tr.",
        )
        return redirect("head_dashboard")

    result = BolognaScraperService.scrape_course_data(syllabus_url)
    if not result.get("success"):
        messages.error(
            request,
            f"Course import failed: {result.get('error') or 'No course data was found.'}",
        )
        return redirect("head_dashboard")

    try:
        synced_courses = BolognaScraperService.sync_to_database(result)
    except ValueError as exc:
        messages.error(request, f"Course import failed: {exc}")
        return redirect("head_dashboard")

    if not isinstance(synced_courses, list):
        synced_courses = [synced_courses]
    if not synced_courses:
        messages.error(request, "Course import failed: no courses were synchronized.")
        return redirect("head_dashboard")

    for course in synced_courses:
        course.syllabus_url = syllabus_url
        course.save(update_fields=["syllabus_url"])
    if len(synced_courses) == 1:
        messages.success(
            request,
            f"Imported {synced_courses[0].code}; assign an instructor in the workspace below.",
        )
    else:
        messages.success(
            request,
            f"Imported {len(synced_courses)} courses; assign instructors in the workspace below.",
        )
    return redirect("head_dashboard")


@login_required
@require_POST
def assign_course_instructor(request):
    if (
        request.user.role != User.Role.HEAD_OF_FACULTY
        and not request.user.is_superuser
    ):
        return HttpResponseForbidden(
            "Only heads of faculty can assign instructors to courses."
        )

    course_id = request.POST.get("course_id", "")
    if not course_id.isdecimal():
        messages.error(request, "Choose a valid course.")
        return redirect("head_dashboard")
    course = get_object_or_404(Course, pk=course_id)

    instructor_id = request.POST.get("instructor_id", "")
    if instructor_id:
        if not instructor_id.isdecimal():
            messages.error(request, "Choose a valid instructor.")
            return redirect("head_dashboard")
        instructor = User.objects.filter(
            pk=instructor_id,
            role=User.Role.INSTRUCTOR,
            is_active=True,
        ).first()
        if instructor is None:
            messages.error(request, "Choose a registered active instructor.")
            return redirect("head_dashboard")
    else:
        instructor = None

    course.instructor = instructor
    course.save(update_fields=["instructor"])
    if instructor:
        messages.success(
            request,
            f"{course.code} assigned to "
            f"{instructor.get_full_name() or instructor.username}.",
        )
    else:
        messages.success(request, f"{course.code} is now unassigned.")
    return redirect("head_dashboard")


def _require_head(user, action):
    if user.role != User.Role.HEAD_OF_FACULTY and not user.is_superuser:
        raise PermissionDenied(f"Only heads of faculty can {action}.")


@login_required
@require_POST
def approve_instructor(request, user_id):
    _require_head(request.user, "approve instructor accounts")
    instructor = get_object_or_404(_pending_instructors(), pk=user_id)
    instructor.is_active = True
    instructor.save(update_fields=["is_active"])
    messages.success(
        request,
        f"{instructor.get_full_name() or instructor.username} can now log in as an instructor.",
    )
    return redirect("head_dashboard")


@login_required
@require_POST
def reject_instructor(request, user_id):
    _require_head(request.user, "reject instructor accounts")
    instructor = get_object_or_404(_pending_instructors(), pk=user_id)
    name = instructor.get_full_name() or instructor.username
    instructor.delete()
    messages.success(request, f"The instructor registration of {name} was rejected.")
    return redirect("head_dashboard")


@instructor_required
def upload_grades(request):
    course_id = _submitted_course_id(request)
    assessment_id = request.POST.get("assessment_id")
    if not assessment_id or not assessment_id.isdecimal():
        messages.error(request, "Choose a valid assessment.")
        return redirect(_dashboard_redirect(course_id))
    assessment = (
        Assessment.objects.filter(course__instructor=request.user)
        .filter(pk=assessment_id)
        .first()
    )
    if assessment is None or not BolognaScraperService.is_component_assessment(
        assessment.name
    ):
        messages.error(request, "That assessment is not assigned to your courses.")
        return redirect(_dashboard_redirect(course_id))
    grades_file = request.FILES.get("grades_file")
    if grades_file is None:
        messages.error(request, "Choose an Excel (.xlsx) file to upload.")
        return redirect(_dashboard_redirect(course_id or assessment.course_id))
    if not grades_file.name.lower().endswith(".xlsx"):
        messages.error(request, "Only Excel .xlsx files are supported.")
        return redirect(_dashboard_redirect(assessment.course_id))

    try:
        result = GradeImporterService.import_excel_grades(assessment, grades_file)
    except (BadZipFile, InvalidFileException, ValueError, IndexError) as exc:
        messages.error(request, f"Grade import failed; no grades were saved: {exc}")
        return redirect(_dashboard_redirect(assessment.course_id))

    if not result["success"]:
        details = " ".join(result["errors"])
        messages.error(
            request,
            f"No grades were imported; no changes were saved. {details}",
        )
    else:
        messages.success(
            request,
            "Grade import complete: "
            f"{result['created']} created, {result['updated']} updated.",
        )
    return redirect(_dashboard_redirect(assessment.course_id))


@login_required
def download_course_report(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    is_head = (
        request.user.role == User.Role.HEAD_OF_FACULTY or request.user.is_superuser
    )
    if not is_head and course.instructor_id != request.user.pk:
        return HttpResponseForbidden(
            "Only the course instructor or a head of faculty can download this report."
        )

    report_file = CourseReportService.export_excel(course)
    response = HttpResponse(
        report_file.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    filename = f"{course.code.replace(' ', '_')}_report.xlsx"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def student_dashboard(request):
    if request.user.role == User.Role.STUDENT:
        student = get_object_or_404(Student, user=request.user)
    elif request.user.role in (
        User.Role.HEAD_OF_FACULTY,
        User.Role.INSTRUCTOR,
    ):
        visible_students = Student.objects.all()
        if request.user.role == User.Role.INSTRUCTOR:
            # Instructors only see students who take or took their courses.
            visible_students = (
                visible_students.filter(enrolled_courses__instructor=request.user)
                | visible_students.filter(
                    grades__assessment__course__instructor=request.user
                )
            ).distinct()
        student_id = request.GET.get("student_id")
        if not student_id:
            return render(
                request,
                "student/dashboard.html",
                {
                    "students": visible_students.order_by(
                        "last_name", "first_name", "student_number"
                    ),
                    "selected_student": None,
                    "po_labels": [f"PO{number}" for number in range(1, 12)],
                    "po_scores": [None] * 11,
                    "course_breakdowns": [],
                    "faculty": "Not specified",
                    "department": "Not specified",
                    "learning_outcomes": [],
                },
            )
        student = get_object_or_404(visible_students, pk=student_id)
    else:
        return HttpResponseForbidden(
            "Only students, instructors, and heads of faculty can access this page."
        )

    grade_rows = list(
        StudentGrade.objects.filter(student=student)
        .select_related("assessment", "assessment__course")
        .order_by("assessment__course__code", "assessment__name")
    )
    course_ids = set(student.enrolled_courses.values_list("pk", flat=True))
    course_ids.update(grade.assessment.course_id for grade in grade_rows)
    courses = list(_available_courses().filter(pk__in=course_ids))
    if request.user.role == User.Role.INSTRUCTOR:
        # An instructor sees the student's results in their own courses only.
        courses = [course for course in courses if course.instructor_id == request.user.pk]
    course_ids = {course.pk for course in courses}
    course_breakdowns = []
    course_lo_scores = {}
    course_po_scores = {}
    for course in courses:
        lo_scores = POCalculator.calculate_student_lo_scores(student, course)
        po_scores = POCalculator.calculate_student_po_scores_for_course(
            student, course
        )
        course_lo_scores[course.pk] = lo_scores
        course_po_scores[course.pk] = po_scores
        course_breakdowns.append(
            {
                "course": course,
                "lo_scores": lo_scores,
                "grades": [
                    grade
                    for grade in grade_rows
                    if grade.assessment.course_id == course.pk
                ],
            }
        )

    po_labels = [f"PO{number}" for number in range(1, 12)]
    po_weighted_totals = {label: 0.0 for label in po_labels}
    po_total_weights = {label: 0.0 for label in po_labels}
    mappings = LOToPO.objects.filter(
        learning_outcome__course_id__in=course_ids,
        program_outcome__code__in=po_labels,
    ).select_related("learning_outcome", "program_outcome")
    for mapping in mappings:
        course_id = mapping.learning_outcome.course_id
        lo_score = course_lo_scores[course_id].get(
            mapping.learning_outcome.code
        )
        course_po_score = course_po_scores[course_id].get(
            mapping.program_outcome.code
        )
        if lo_score is None or course_po_score is None:
            continue
        po_weighted_totals[mapping.program_outcome.code] += (
            course_po_score * mapping.weight
        )
        po_total_weights[mapping.program_outcome.code] += mapping.weight

    po_scores = [
        round(po_weighted_totals[label] / po_total_weights[label], 2)
        if po_total_weights[label]
        else None
        for label in po_labels
    ]

    return render(
        request,
        "student/dashboard.html",
        {
            "students": None,
            "selected_student": student,
            "student": student,
            "courses": courses,
            "course_breakdowns": course_breakdowns,
            "po_labels": po_labels,
            "po_scores": po_scores,
            "faculty": student.faculty or "Not specified",
            "department": student.department or "Not specified",
            "full_name": f"{student.first_name} {student.last_name}".strip(),
            "avatar_url": (
                student.profile_picture.url if student.profile_picture else None
            ),
            "enrolled_courses": courses,
            "learning_outcomes": (
                LearningOutcome.objects.filter(course_id__in=course_ids)
                .select_related("course")
                .order_by("course__code", "code")
            ),
        },
    )


@login_required
def student_course_enrollment(request):
    if request.user.role != User.Role.STUDENT:
        return HttpResponseForbidden("Only students can change course enrollment.")
    student = get_object_or_404(Student, user=request.user)
    if request.method == "GET":
        return render(
            request,
            "student/course_enrollment.html",
            {
                "student": student,
                "enrolled_courses": list(
                    student.enrolled_courses.order_by("code")
                ),
                "available_courses": _available_courses(),
            },
        )
    if request.method != "POST":
        return HttpResponseNotAllowed(["GET", "POST"])

    course = get_object_or_404(
        _available_courses(),
        pk=request.POST.get("course_id"),
    )
    action = request.POST.get("action")
    if action == "enroll":
        student.enrolled_courses.add(course)
        messages.success(request, f"Enrolled in {course.code}.")
    elif action == "drop":
        student.enrolled_courses.remove(course)
        messages.success(request, f"Dropped {course.code}.")
    else:
        messages.error(request, "Choose a valid enrollment action.")
    return redirect("student_course_enrollment")


@login_required
def student_grades(request):
    if request.user.role != User.Role.STUDENT:
        return HttpResponseForbidden("Only students can access grades.")
    student = get_object_or_404(Student, user=request.user)
    courses = _available_courses().filter(
        pk__in=student.enrolled_courses.values("pk")
    ).prefetch_related("assessments", "assessments__student_grades")
    rows = []
    for course in courses:
        assessments = BolognaScraperService.deduplicate_assessments(
            assessment
            for assessment in course.assessments.order_by("name")
            if BolognaScraperService.is_component_assessment(assessment.name)
        )
        grades_by_identity = {}
        for grade in StudentGrade.objects.filter(
            student=student, assessment__course=course
        ).select_related("assessment"):
            identity = BolognaScraperService.assessment_identity(
                grade.assessment.name
            )
            grades_by_identity.setdefault(identity, []).append(grade.score)
        scores_by_assessment = {
            assessment.pk: next(
                iter(
                    grades_by_identity.get(
                        BolognaScraperService.assessment_identity(assessment.name), []
                    )
                ),
                None,
            )
            for assessment in assessments
        }
        all_assessments_graded = bool(assessments) and all(
            score is not None for score in scores_by_assessment.values()
        )
        rows.append(
            {
                "course": course,
                "assessments": [
                    (assessment, scores_by_assessment[assessment.pk])
                    for assessment in assessments
                ],
                "all_assessments_graded": all_assessments_graded,
                "lo_scores": (
                    POCalculator.calculate_student_lo_scores(student, course)
                    if all_assessments_graded
                    else {}
                ),
                "po_scores": (
                    POCalculator.calculate_student_po_scores_for_course(
                        student, course
                    )
                    if all_assessments_graded
                    else {}
                ),
            }
        )
    return render(request, "student/grades.html", {"grade_courses": rows})


@login_required
def student_program_outcomes(request):
    if request.user.role != User.Role.STUDENT:
        return HttpResponseForbidden(
            "Only students can access the program outcome list."
        )

    get_object_or_404(Student, user=request.user)
    return render(
        request,
        "student/program_outcomes.html",
        {"program_outcomes": ProgramOutcome.objects.order_by("code")},
    )


@login_required
@require_POST
def update_profile_picture(request):
    image = request.FILES.get("profile_picture")
    if image is None:
        messages.error(request, "Choose an image to upload.")
        return redirect(_dashboard_url_for_user(request.user))

    from django.forms import ImageField

    try:
        cleaned_image = ImageField().clean(image)
    except ValidationError as exc:
        messages.error(
            request,
            "Profile picture upload failed: " + " ".join(exc.messages),
        )
        return redirect(_dashboard_url_for_user(request.user))

    request.user.profile_picture = cleaned_image
    request.user.save(update_fields=["profile_picture"])
    if request.user.role == User.Role.STUDENT:
        student = get_object_or_404(Student, user=request.user)
        student.profile_picture = request.user.profile_picture
        student.save(update_fields=["profile_picture"])
    messages.success(request, "Profile picture updated.")
    return redirect(_dashboard_url_for_user(request.user))


@login_required

def head_dashboard(request):
    if (
        request.user.role != User.Role.HEAD_OF_FACULTY
        and not request.user.is_superuser
    ):
        return HttpResponseForbidden(
            "Only heads of faculty can access this dashboard."
        )

    courses = list(
        _exclude_unavailable_courses(Course.objects.all())
        .select_related("instructor")
        .prefetch_related("assessments", "assessments__student_grades")
        .order_by("code")
    )
    search_query = request.GET.get("q", "").strip()
    if search_query:
        courses = [
            course
            for course in courses
            if search_query.lower() in course.code.lower()
            or search_query.lower() in course.title.lower()
        ]

    instructor_filter = request.GET.get("instructor", "").strip()
    status_filter = request.GET.get("status", "").strip()
    sort_by = request.GET.get("sort", "code_asc").strip()

    course_audit = []
    for course in courses:
        if instructor_filter == "unassigned" and course.instructor is not None:
            continue
        if (
            instructor_filter
            and instructor_filter != "unassigned"
            and instructor_filter.isdecimal()
            and course.instructor_id != int(instructor_filter)
        ):
            continue

        assessments = BolognaScraperService.deduplicate_assessments(
            assessment
            for assessment in course.assessments.all()
            if BolognaScraperService.is_component_assessment(assessment.name)
        )
        total_weight = sum(assessment.weight for assessment in assessments)
        student_count = (
            StudentGrade.objects.filter(assessment__course=course)
            .values("student_id")
            .distinct()
            .count()
        )
        compliant = isclose(total_weight, 100, abs_tol=0.01)

        if compliant:
            status_code = "compliant"
            status_label = "Compliant"
        elif assessments:
            status_code = "incomplete"
            status_label = "Incomplete assessment weights"
        else:
            status_code = "unconfigured"
            status_label = "No assessments configured"

        if status_filter and status_filter != status_code:
            continue

        course_audit.append(
            {
                "course": course,
                "instructor": course.instructor,
                "learning_outcomes": [
                    {
                        "outcome": learning_outcome,
                        "mappings": list(
                            learning_outcome.po_mappings.select_related(
                                "program_outcome"
                            ).order_by("program_outcome__code")
                        ),
                    }
                    for learning_outcome in course.learning_outcomes.order_by(
                        "code"
                    )
                ],
                "assessment_total_weight": total_weight,
                "assessment_weight_is_valid": compliant,
                "student_count": student_count,
                "status": status_label,
            }
        )

    if sort_by == "code_desc":
        course_audit.sort(key=lambda item: item["course"].code, reverse=True)
    elif sort_by == "students_desc":
        course_audit.sort(key=lambda item: item["student_count"], reverse=True)
    elif sort_by == "students_asc":
        course_audit.sort(key=lambda item: item["student_count"])

    po_labels = [f"PO{number}" for number in range(1, 12)]
    po_score_totals = {label: 0.0 for label in po_labels}
    po_student_counts = {label: 0 for label in po_labels}
    students_with_grades = Student.objects.filter(
        grades__isnull=False
    ).distinct()

    course_lo_ids = [
        lo.id
        for course in courses
        for lo in course.learning_outcomes.all()
    ]
    po_ids = list(
        ProgramOutcome.objects.filter(code__in=po_labels).values_list("id", flat=True)
    )
    outcome_mappings = LOToPO.objects.filter(
        learning_outcome_id__in=course_lo_ids,
        program_outcome_id__in=po_ids,
    ).select_related("learning_outcome", "program_outcome")
    mappings_by_course = {}
    for mapping in outcome_mappings:
        mappings_by_course.setdefault(mapping.learning_outcome.course_id, []).append(
            mapping
        )
    courses_by_id = {course.pk: course for course in courses}
    for student in students_with_grades:
        grades = StudentGrade.objects.filter(student=student).select_related(
            "assessment"
        )
        student_course_ids = {
            grade.assessment.course_id
            for grade in grades
            if grade.assessment.course_id in mappings_by_course
        }
        weighted_totals = {label: 0.0 for label in po_labels}
        total_weights = {label: 0.0 for label in po_labels}
        for course_id in student_course_ids:
            course = courses_by_id[course_id]
            lo_scores = POCalculator.calculate_student_lo_scores(student, course)
            course_po_scores = POCalculator.calculate_student_po_scores_for_course(
                student, course
            )
            for mapping in mappings_by_course[course_id]:
                if lo_scores.get(mapping.learning_outcome.code) is None:
                    continue
                po_code = mapping.program_outcome.code
                course_po_score = course_po_scores.get(po_code)
                if course_po_score is None:
                    continue
                weighted_totals[po_code] += course_po_score * mapping.weight
                total_weights[po_code] += mapping.weight

        for po_code in po_labels:
            if total_weights[po_code]:
                po_score_totals[po_code] += (
                    weighted_totals[po_code] / total_weights[po_code]
                )
                po_student_counts[po_code] += 1

    po_averages = [
        round(po_score_totals[label] / po_student_counts[label], 2)
        if po_student_counts[label]
        else None
        for label in po_labels
    ]
    outcomes_by_code = {
        outcome.code: outcome
        for outcome in ProgramOutcome.objects.filter(code__in=po_labels)
    }
    po_summary = []
    for label, score in zip(po_labels, po_averages):
        outcome = outcomes_by_code.get(label)
        po_summary.append(
            {
                "label": label,
                "score": score,
                "title": outcome.title if outcome else "",
                "description": outcome.description if outcome else "",
            }
        )
    accreditation_threshold = 50.0
    po_warnings = [
        outcome
        for outcome in po_summary
        if outcome["score"] is not None
        and outcome["score"] < accreditation_threshold
    ]
    overall_scores = [score for score in po_averages if score is not None]
    overall_department_score = (
        round(sum(overall_scores) / len(overall_scores), 2)
        if overall_scores
        else None
    )
    return render(
        request,
        "faculty_head/dashboard.html",
        {
            "total_courses": len(courses),
            "total_instructors": User.objects.filter(
                role=User.Role.INSTRUCTOR, is_active=True
            ).count(),
            "total_students": Student.objects.count(),
            "overall_department_score": overall_department_score,
            "po_labels": po_labels,
            "po_averages": po_averages,
            "po_summary": po_summary,
            "po_warnings": po_warnings,
            "course_audit": course_audit,
            "accreditation_threshold": accreditation_threshold,
            "instructors": User.objects.filter(
                role=User.Role.INSTRUCTOR, is_active=True
            ).order_by("first_name", "last_name", "username"),
            "pending_instructors": _pending_instructors().order_by("date_joined"),
            "search_query": search_query,
            "instructor_filter": instructor_filter,
            "status_filter": status_filter,
            "sort_by": sort_by,
        },
    )
@login_required
@require_POST
def recalculate_course_po_mappings(request, course_id):
    if (
        request.user.role != User.Role.HEAD_OF_FACULTY
        and not request.user.is_superuser
    ):
        return HttpResponseForbidden(
            "Only heads of faculty can recalculate course outcome mappings."
        )

    course = get_object_or_404(Course, pk=course_id)
    mappings = map_course_los_to_pos(course)
    mapped_count = sum(bool(outcome_mappings) for outcome_mappings in mappings.values())
    messages.success(
        request,
        f"Recalculated LO-PO weights for {course.code}: "
        f"{mapped_count} of {len(mappings)} learning outcomes matched.",
    )
    return redirect("head_dashboard")


@login_required
def po_detail(request, po_code):
    if (
        request.user.role != User.Role.HEAD_OF_FACULTY
        and not request.user.is_superuser
    ):
        return HttpResponseForbidden("Only heads of faculty can access this page.")

    outcome = get_object_or_404(ProgramOutcome, code=po_code)
    breakdown = analytics_service.po_course_breakdown(po_code)
    uncovered = {po.code for po in analytics_service.uncovered_pos()}
    return render(
        request,
        "faculty_head/po_detail.html",
        {
            "outcome": outcome,
            "rows": breakdown["rows"],
            "dept_average": breakdown["dept_average"],
            "is_uncovered": po_code in uncovered,
        },
    )
