import re

from django.core.management.base import BaseCommand
from django.db import transaction

from main.models import Course
from main.services.bologna_scraper import EXCLUDED_COURSE_CODES


class Command(BaseCommand):
    help = "Deletes the specifically excluded courses and their dependent records."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="List matching course codes without deleting any data.",
        )

    def handle(self, *args, **options):
        excluded_codes = {code.upper() for code in EXCLUDED_COURSE_CODES}
        courses = [
            course
            for course in Course.objects.all().iterator()
            if re.sub(r"\s+", "", course.code).upper() in excluded_codes
        ]
        course_codes = [course.code for course in courses]

        if not courses:
            self.stdout.write("No excluded courses found.")
            return

        if options["dry_run"]:
            self.stdout.write(
                f"Would delete {len(courses)} courses: {', '.join(course_codes)}"
            )
            return

        with transaction.atomic():
            deleted_count, _ = Course.objects.filter(
                pk__in=[course.pk for course in courses]
            ).delete()

        self.stdout.write(
            self.style.SUCCESS(
                f"Deleted {len(course_codes)} excluded courses "
                f"({deleted_count} total records including dependent data)."
            )
        )
        self.stdout.write(f"Course codes: {', '.join(course_codes)}")
