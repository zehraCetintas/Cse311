"""Which courses count for the department's PO analytics.

Courses whose code starts with ACU, MED or EMED (university-wide and medical
school courses) and the codes in EXCLUDED_COURSE_CODES are not part of the
program. Spaces and letter case in the code are ignored, so "med 101" and
"MED101" are both excluded.

This is the same rule the course lists in views.py use
(views._exclude_unavailable_courses); a test checks that both agree.
"""

from django.db.models import Value
from django.db.models.functions import Replace, Upper

from main.models import Course

EXCLUDED_COURSE_PREFIXES = ("ACU", "MED", "EMED")

# Courses outside the program that do not start with one of the prefixes above.
EXCLUDED_COURSE_CODES = frozenset(
    """
    MBG042 MBG043 MBG044 MBG045 MBG046 MBG047 MBG048 MBG049 MBG050
    MBG051 MBG052 MBG053 MBG054 MBG055 MBG056 MBG057 MBG058 MBG059
    MBG060 MBG061 MBG062 MBG063 MBG442
    MESR204 MESR206 MESR208 MESR210 MESR212 MESR214 MESR216 MESR218 MESR220
    MTH101 MTH102 MTH103 MTH104 MTH105 MTH106 MTH201
    OHS001 OHS002
    EMLP203 EMLP205 EMLP207 EMLP209
    """.split()
)


def exclude_unavailable_courses(queryset):
    """Drop the courses that are not part of the program from a Course queryset."""
    normalized_code = Upper(Replace("code", Value(" "), Value("")))
    queryset = queryset.annotate(_normalized_code=normalized_code)
    for prefix in EXCLUDED_COURSE_PREFIXES:
        queryset = queryset.exclude(_normalized_code__startswith=prefix)
    return queryset.exclude(_normalized_code__in=EXCLUDED_COURSE_CODES)


def program_course_ids():
    """Primary keys of the courses that count for the department, as a subquery."""
    return exclude_unavailable_courses(Course.objects.all()).values("pk")
