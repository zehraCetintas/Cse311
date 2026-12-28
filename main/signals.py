"""Keep the PO summary table (StudentPOScore) in sync.

Any change to grades, assessments, learning outcomes or their mappings marks
the affected course as stale; analytics refreshes it the next time it is read.
Bulk operations (bulk_create / bulk_update) do not send these signals, so code
that uses them calls analytics.mark_courses_stale() itself.
"""
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from main.models import Assessment, AssessmentToLO, LearningOutcome, LOToPO, StudentGrade
from main.services.analytics import mark_courses_stale


def _course_of_assessment(assessment_id):
    return Assessment.objects.filter(pk=assessment_id).values_list("course_id", flat=True).first()


def _course_of_learning_outcome(learning_outcome_id):
    return (
        LearningOutcome.objects.filter(pk=learning_outcome_id)
        .values_list("course_id", flat=True)
        .first()
    )


@receiver([post_save, post_delete], sender=StudentGrade)
@receiver([post_save, post_delete], sender=AssessmentToLO)
def assessment_data_changed(sender, instance, **kwargs):
    mark_courses_stale([_course_of_assessment(instance.assessment_id)])


@receiver([post_save, post_delete], sender=LOToPO)
def lo_mapping_changed(sender, instance, **kwargs):
    mark_courses_stale([_course_of_learning_outcome(instance.learning_outcome_id)])


@receiver([post_save, post_delete], sender=Assessment)
@receiver([post_save, post_delete], sender=LearningOutcome)
def course_item_changed(sender, instance, **kwargs):
    mark_courses_stale([instance.course_id])