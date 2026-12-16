from collections import defaultdict

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from main.models import (
    AssessmentToLO,
    Course,
    CourseScoreState,
    LOToPO,
    ProgramOutcome,
    StudentGrade,
    StudentPOScore,
)
from main.services.course_scope import program_course_ids


def compute_student_scores(course_ids=None):
    """
    Same formulas as POCalculator, but loads all data in a few queries.
    Returns: {student_id: {"courses": {course_id: {"lo": {...}, "po": {...}}},
                           "po": {po_code: overall_score}}}
    """
    a2lo_qs = AssessmentToLO.objects.select_related("learning_outcome")
    lo2po_qs = LOToPO.objects.select_related("learning_outcome", "program_outcome")
    grade_qs = StudentGrade.objects.select_related("assessment")
    if course_ids is not None:
        a2lo_qs = a2lo_qs.filter(learning_outcome__course_id__in=course_ids)
        lo2po_qs = lo2po_qs.filter(learning_outcome__course_id__in=course_ids)
        grade_qs = grade_qs.filter(assessment__course_id__in=course_ids)

    lo_inputs = defaultdict(list)  # lo_id -> [(assessment_id, weight)]
    los_by_course = defaultdict(set)  # course_id -> {lo_id}
    for m in a2lo_qs:
        lo_inputs[m.learning_outcome_id].append((m.assessment_id, m.weight))
        los_by_course[m.learning_outcome.course_id].add(m.learning_outcome_id)

    po_inputs = defaultdict(lambda: defaultdict(list))  # course_id -> po_code -> [(lo_id, weight)]
    mappings_by_course = defaultdict(list)  # course_id -> [(lo_id, po_code, weight)]
    for m in lo2po_qs:
        course_id = m.learning_outcome.course_id
        po_code = m.program_outcome.code
        po_inputs[course_id][po_code].append((m.learning_outcome_id, m.weight))
        mappings_by_course[course_id].append((m.learning_outcome_id, po_code, m.weight))

    grades = defaultdict(dict)  # student_id -> {assessment_id: score}
    grade_courses = defaultdict(set)  # student_id -> {course_id}
    for g in grade_qs:
        grades[g.student_id][g.assessment_id] = g.score
        grade_courses[g.student_id].add(g.assessment.course_id)

    result = {}
    for student_id, scores in grades.items():
        courses = {}
        totals = defaultdict(float)
        weights = defaultdict(float)
        for course_id in grade_courses[student_id]:
            lo_scores = {}
            for lo_id in los_by_course.get(course_id, ()):
                num = den = 0.0
                for assessment_id, w in lo_inputs[lo_id]:
                    if assessment_id in scores:
                        num += scores[assessment_id] * w
                        den += w
                lo_scores[lo_id] = round(num / den, 2) if den > 0 else None

            po_scores = {}
            for po_code, items in po_inputs[course_id].items():
                num = den = 0.0
                for lo_id, w in items:
                    s = lo_scores.get(lo_id)
                    if s is not None:
                        num += s * w
                        den += w
                if den > 0:
                    po_scores[po_code] = round(num / den, 2)

            for lo_id, po_code, w in mappings_by_course[course_id]:
                if lo_scores.get(lo_id) is None or po_code not in po_scores:
                    continue
                totals[po_code] += po_scores[po_code] * w
                weights[po_code] += w

            courses[course_id] = {"lo": lo_scores, "po": po_scores}

        result[student_id] = {
            "courses": courses,
            "po": {code: totals[code] / weights[code] for code in weights if weights[code]},
        }
    return result


def department_po_averages():
    """Same logic as the PO averages in head_dashboard, read from the summary table.

    Only courses that count for the department are used (see course_scope.py).
    """
    course_ids = [row["pk"] for row in program_course_ids()]
    sums = defaultdict(float)
    counts = defaultdict(int)
    for po_scores in overall_scores_from_summary(course_ids).values():
        for po_code, score in po_scores.items():
            sums[po_code] += score
            counts[po_code] += 1
    return {code: round(sums[code] / counts[code], 2) for code in counts}


def po_course_breakdown(po_code, threshold=50.0):
    """Per-course breakdown for one PO: which courses raise it and which lower it."""
    mappings = LOToPO.objects.filter(
        program_outcome__code=po_code,
        learning_outcome__course_id__in=program_course_ids(),
    ).select_related("learning_outcome__course")
    courses = {}
    los_by_course = defaultdict(list)
    for m in mappings:
        course = m.learning_outcome.course
        courses[course.pk] = course
        los_by_course[course.pk].append(
            {"code": m.learning_outcome.code, "weight": m.weight}
        )

    ensure_scores_fresh(list(courses))
    values_by_course = defaultdict(list)
    for course_id, score in StudentPOScore.objects.filter(
            course_id__in=list(courses), program_outcome__code=po_code
    ).values_list("course_id", "score"):
        values_by_course[course_id].append(score)
    dept_average = department_po_averages().get(po_code)

    rows = []
    for course_id, course in courses.items():
        values = values_by_course[course_id]
        average = round(sum(values) / len(values), 2) if values else None
        rows.append(
            {
                "course": course,
                "los": los_by_course[course_id],
                "student_count": len(values),
                "average": average,
                "lowest": min(values) if values else None,
                "below_threshold": sum(1 for v in values if v < threshold),
                "difference": (
                    round(average - dept_average, 2)
                    if average is not None and dept_average is not None
                    else None
                ),
            }
        )
    rows.sort(key=lambda r: (r["average"] is None, r["average"] or 0))
    return {"rows": rows, "dept_average": dept_average}


def uncovered_pos():
    """POs not mapped to any course that counts for the department (e.g. PO9)."""
    covered = set(
        LOToPO.objects.filter(learning_outcome__course_id__in=program_course_ids())
        .values_list("program_outcome__code", flat=True)
    )
    return [po for po in ProgramOutcome.objects.order_by("code") if po.code not in covered]


# ---------------------------------------------------------------------------
# Summary table (StudentPOScore): precomputed PO scores, like a materialized view.
# Writers call mark_courses_stale(); readers call ensure_scores_fresh(), which
# recomputes only the courses whose data changed since the last refresh.
# ---------------------------------------------------------------------------

def mark_courses_stale(course_ids):
    """Call after anything that changes a course's scores (grades, mappings)."""
    course_ids = {course_id for course_id in course_ids if course_id is not None}
    if course_ids:
        # A course without a state row is already treated as stale.
        CourseScoreState.objects.filter(course_id__in=course_ids).update(
            version=F("version") + 1
        )


def ensure_scores_fresh(course_ids):
    """Refresh the summary rows of every stale course in course_ids."""
    course_ids = set(course_ids)
    fresh = set(
        CourseScoreState.objects.filter(
            course_id__in=course_ids, refreshed_version=F("version")
        ).values_list("course_id", flat=True)
    )
    stale = course_ids - fresh
    if stale:
        refresh_course_scores(stale)


def refresh_course_scores(course_ids):
    """Recompute the summary rows of the given courses in one transaction."""
    course_ids = set(Course.objects.filter(pk__in=course_ids).values_list("pk", flat=True))
    if not course_ids:
        return
    with transaction.atomic():
        states = {
            state.course_id: state
            for state in CourseScoreState.objects.select_for_update().filter(
                course_id__in=course_ids
            )
        }
        rows = _summary_rows(course_ids)
        StudentPOScore.objects.filter(course_id__in=course_ids).delete()
        StudentPOScore.objects.bulk_create(rows)
        now = timezone.now()
        for course_id in course_ids:
            state = states.get(course_id)
            if state is None:
                CourseScoreState.objects.create(
                    course_id=course_id, version=1, refreshed_version=1, refreshed_at=now
                )
            else:
                # Use the version read at the start: a change made meanwhile
                # leaves the course stale, so it is refreshed again next time.
                CourseScoreState.objects.filter(pk=state.pk).update(
                    refreshed_version=state.version, refreshed_at=now
                )


def _summary_rows(course_ids):
    """Build StudentPOScore rows (course PO score + its weight) for the courses."""
    po_ids = dict(ProgramOutcome.objects.values_list("code", "pk"))
    mappings = defaultdict(list)  # course_id -> [(lo_id, po_code, weight)]
    for lo_id, course_id, po_code, weight in LOToPO.objects.filter(
        learning_outcome__course_id__in=course_ids
    ).values_list(
        "learning_outcome_id", "learning_outcome__course_id", "program_outcome__code", "weight"
    ):
        mappings[course_id].append((lo_id, po_code, weight))

    rows = []
    for student_id, data in compute_student_scores(list(course_ids)).items():
        for course_id, course_data in data["courses"].items():
            weights = defaultdict(float)
            for lo_id, po_code, weight in mappings[course_id]:
                if course_data["lo"].get(lo_id) is not None and po_code in course_data["po"]:
                    weights[po_code] += weight
            for po_code, weight in weights.items():
                if weight:
                    rows.append(
                        StudentPOScore(
                            student_id=student_id,
                            course_id=course_id,
                            program_outcome_id=po_ids[po_code],
                            score=course_data["po"][po_code],
                            weight=weight,
                        )
                    )
    return rows


def overall_scores_from_summary(course_ids):
    """{student_id: {po_code: overall PO score}} over the given courses."""
    ensure_scores_fresh(course_ids)
    weighted = defaultdict(float)
    weights = defaultdict(float)
    for student_id, po_code, score, weight in StudentPOScore.objects.filter(
        course_id__in=course_ids
    ).values_list("student_id", "program_outcome__code", "score", "weight"):
        weighted[student_id, po_code] += score * weight
        weights[student_id, po_code] += weight
    result = defaultdict(dict)
    for (student_id, po_code), weight in weights.items():
        if weight:
            result[student_id][po_code] = weighted[student_id, po_code] / weight
    return dict(result)