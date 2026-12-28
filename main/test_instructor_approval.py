"""Instructor accounts need head approval, and instructors only see their own students."""
from django.contrib.auth import authenticate
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from main.models import Assessment, Course, Student, StudentGrade, User


class InstructorApprovalTestCase(TestCase):
    def setUp(self):
        self.head = User.objects.create_user(
            username="head", password="test-password", role=User.Role.HEAD_OF_FACULTY
        )
        self.pending = User.objects.create_user(
            username="234567891",
            password="Pending123",
            first_name="Deniz",
            last_name="Yilmaz",
            email="deniz@example.edu",
            role=User.Role.INSTRUCTOR,
            is_active=False,
        )

    def _login(self, number, password):
        self.client.get(reverse("login"))
        return self.client.post(
            reverse("login"),
            {
                "number": number,
                "password": password,
                "captcha_answer": self.client.session["captcha_result"],
            },
        )

    def test_head_sees_pending_registrations(self):
        self.client.force_login(self.head)

        response = self.client.get(reverse("head_dashboard"))

        self.assertEqual(list(response.context["pending_instructors"]), [self.pending])
        self.assertContains(response, "Instructor registrations awaiting approval")
        self.assertContains(response, "deniz@example.edu")
        # A pending instructor cannot be given courses yet.
        self.assertNotIn(self.pending, list(response.context["instructors"]))

    def test_no_pending_section_when_nothing_waits(self):
        self.pending.delete()
        self.client.force_login(self.head)

        response = self.client.get(reverse("head_dashboard"))

        self.assertNotContains(response, "Instructor registrations awaiting approval")

    def test_approve_activates_the_account(self):
        self.client.force_login(self.head)

        response = self.client.post(reverse("approve_instructor", args=[self.pending.pk]), follow=True)

        self.pending.refresh_from_db()
        self.assertTrue(self.pending.is_active)
        self.assertContains(response, "Deniz Yilmaz can now log in as an instructor.")
        self.assertEqual(authenticate(username="234567891", password="Pending123"), self.pending)

    def test_reject_deletes_the_registration(self):
        self.client.force_login(self.head)

        response = self.client.post(reverse("reject_instructor", args=[self.pending.pk]), follow=True)

        self.assertFalse(User.objects.filter(pk=self.pending.pk).exists())
        self.assertContains(response, "The instructor registration of Deniz Yilmaz was rejected.")

    def test_only_heads_can_approve_or_reject(self):
        instructor = User.objects.create_user(
            username="instructor", password="test-password", role=User.Role.INSTRUCTOR
        )
        student = User.objects.create_user(
            username="student", password="test-password", role=User.Role.STUDENT
        )
        for user in (instructor, student):
            for url_name in ("approve_instructor", "reject_instructor"):
                with self.subTest(role=user.role, url=url_name):
                    self.client.force_login(user)

                    response = self.client.post(reverse(url_name, args=[self.pending.pk]))

                    self.assertEqual(response.status_code, 403)
        self.pending.refresh_from_db()
        self.assertFalse(self.pending.is_active)

    def test_only_pending_instructor_accounts_can_be_approved_or_rejected(self):
        active_instructor = User.objects.create_user(
            username="active", password="test-password", role=User.Role.INSTRUCTOR
        )
        # Deactivated after using the system: not a new registration.
        deactivated = User.objects.create_user(
            username="deactivated",
            password="test-password",
            role=User.Role.INSTRUCTOR,
            is_active=False,
        )
        deactivated.last_login = timezone.now()
        deactivated.save(update_fields=["last_login"])
        inactive_student = User.objects.create_user(
            username="inactive-student",
            password="test-password",
            role=User.Role.STUDENT,
            is_active=False,
        )
        self.client.force_login(self.head)
        for user in (active_instructor, deactivated, inactive_student, self.head):
            for url_name in ("approve_instructor", "reject_instructor"):
                with self.subTest(user=user.username, url=url_name):
                    response = self.client.post(reverse(url_name, args=[user.pk]))

                    self.assertEqual(response.status_code, 404)
        self.assertEqual(User.objects.filter(pk=deactivated.pk, is_active=False).count(), 1)
        self.assertTrue(User.objects.filter(pk=inactive_student.pk).exists())

    def test_approve_and_reject_need_post(self):
        self.client.force_login(self.head)
        for url_name in ("approve_instructor", "reject_instructor"):
            with self.subTest(url=url_name):
                response = self.client.get(reverse(url_name, args=[self.pending.pk]))

                self.assertEqual(response.status_code, 405)
        self.pending.refresh_from_db()
        self.assertFalse(self.pending.is_active)

    def test_pending_account_with_right_password_is_told_to_wait(self):
        response = self._login("234567891", "Pending123")

        self.assertContains(response, "waiting for approval by the head of department")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_pending_account_with_wrong_password_gets_the_normal_error(self):
        response = self._login("234567891", "wrong-password")

        self.assertContains(response, "The number or password is incorrect.")
        self.assertNotContains(response, "waiting for approval")


class InstructorStudentAccessTestCase(TestCase):
    def setUp(self):
        self.head = User.objects.create_user(
            username="head", password="test-password", role=User.Role.HEAD_OF_FACULTY
        )
        self.teacher_a = User.objects.create_user(
            username="teacher-a", password="test-password", role=User.Role.INSTRUCTOR
        )
        self.teacher_b = User.objects.create_user(
            username="teacher-b", password="test-password", role=User.Role.INSTRUCTOR
        )
        self.course_a = Course.objects.create(code="CSE 311", title="Software", instructor=self.teacher_a)
        self.course_b = Course.objects.create(code="CSE 312", title="Databases", instructor=self.teacher_b)
        exam_a = Assessment.objects.create(course=self.course_a, name="Final", weight=100)
        exam_b = Assessment.objects.create(course=self.course_b, name="Final", weight=100)

        # Both courses, graded in both.
        self.both = Student.objects.create(student_number="1001", first_name="Elif", last_name="Both")
        self.both.enrolled_courses.add(self.course_a, self.course_b)
        StudentGrade.objects.create(student=self.both, assessment=exam_a, score=81)
        StudentGrade.objects.create(student=self.both, assessment=exam_b, score=37)
        # Only course B.
        self.only_b = Student.objects.create(student_number="1002", first_name="Can", last_name="OnlyB")
        self.only_b.enrolled_courses.add(self.course_b)
        # Dropped course A after being graded there.
        self.dropped_a = Student.objects.create(student_number="1003", first_name="Ece", last_name="Dropped")
        StudentGrade.objects.create(student=self.dropped_a, assessment=exam_a, score=64)

    def _picker(self, user):
        self.client.force_login(user)
        return list(self.client.get(reverse("student_dashboard")).context["students"])

    def test_instructor_picker_lists_only_their_students(self):
        self.assertEqual(self._picker(self.teacher_a), [self.both, self.dropped_a])
        self.assertEqual(self._picker(self.teacher_b), [self.both, self.only_b])

    def test_instructor_cannot_open_other_students(self):
        self.client.force_login(self.teacher_a)

        response = self.client.get(reverse("student_dashboard"), {"student_id": self.only_b.pk})

        self.assertEqual(response.status_code, 404)

    def test_instructor_sees_only_results_of_their_own_courses(self):
        self.client.force_login(self.teacher_a)

        response = self.client.get(reverse("student_dashboard"), {"student_id": self.both.pk})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["courses"], [self.course_a])
        grades = [
            grade.score
            for breakdown in response.context["course_breakdowns"]
            for grade in breakdown["grades"]
        ]
        self.assertEqual(grades, [81])

    def test_head_sees_every_student_and_course(self):
        self.assertEqual(self._picker(self.head), [self.both, self.dropped_a, self.only_b])

        response = self.client.get(reverse("student_dashboard"), {"student_id": self.both.pk})

        self.assertEqual(response.context["courses"], [self.course_a, self.course_b])
