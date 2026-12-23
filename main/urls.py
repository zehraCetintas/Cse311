from django.contrib.auth.views import LogoutView
from django.urls import path

from main import views


urlpatterns = [
    path("", views.login_view, name="login"),
    path("reset-password/", views.reset_password, name="reset_password"),
    path(
        "reset-password/<uidb64>/<token>/",
        views.PasswordResetConfirmLinkView.as_view(),
        name="password_reset_confirm",
    ),
    path("register/", views.register_student, name="register_student"),
    path("instructor/", views.instructor_dashboard, name="instructor_dashboard"),
    path("instructor/assessment-lo-mappings/", views.save_assessment_lo_mappings, name="save_assessment_lo_mappings"),
    path("student/", views.student_dashboard, name="student_dashboard"),
    path("student/enrollment/", views.student_course_enrollment, name="student_course_enrollment"),
    path("student/grades/", views.student_grades, name="student_grades"),
    path(
        "student/program-outcomes/",
        views.student_program_outcomes,
        name="student_program_outcomes",
    ),
    path(
        "student/profile-picture/",
        views.update_profile_picture,
        name="update_student_profile_picture",
    ),
    path(
        "profile-picture/",
        views.update_profile_picture,
        name="update_profile_picture",
    ),
    path("faculty-head/", views.head_dashboard, name="head_dashboard"),
    path("faculty-head/po/<str:po_code>/", views.po_detail, name="po_detail"),
    path(
        "faculty-head/import-course/",
        views.import_bologna_course,
        name="import_bologna_course",
    ),
    path(
        "faculty-head/assign-course/",
        views.assign_course_instructor,
        name="assign_course_instructor",
    ),
    path(
        "faculty-head/instructors/<int:user_id>/approve/",
        views.approve_instructor,
        name="approve_instructor",
    ),
    path(
        "faculty-head/instructors/<int:user_id>/reject/",
        views.reject_instructor,
        name="reject_instructor",
    ),
    path(
        "faculty-head/course/<int:course_id>/recalculate-lo-po/",
        views.recalculate_course_po_mappings,
        name="recalculate_course_po_mappings",
    ),
    path("instructor/upload-grades/", views.upload_grades, name="upload_grades"),
    path(
        "course/<int:course_id>/report/",
        views.download_course_report,
        name="download_course_report",
    ),
    path("logout/", LogoutView.as_view(next_page="login"), name="logout"),
]
