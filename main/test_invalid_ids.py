from django.test import TestCase
from django.urls import reverse

from main.models import Course, Student, User


class NonNumericIdTestCase(TestCase):
    """Ids typed into the address bar or a changed form used to cause a 500 error."""

    def setUp(self):
        self.head = User.objects.create_user(
            username="head", password="test-password", role=User.Role.HEAD_OF_FACULTY
        )
        self.student_user = User.objects.create_user(
            username="123456789", password="test-password", role=User.Role.STUDENT
        )
        self.student = Student.objects.create(
            user=self.student_user, student_number="123456789", first_name="Elif", last_name="Cato"
        )
        self.course = Course.objects.create(code="CSE 311", title="Software")

    def test_staff_with_a_non_numeric_student_id_see_the_student_picker(self):
        self.client.force_login(self.head)

        for student_id in ("abc", "1abc", "-1", " 5", "1.5"):
            with self.subTest(student_id=student_id):
                response = self.client.get(reverse("student_dashboard"), {"student_id": student_id})

                self.assertEqual(response.status_code, 200)
                self.assertIsNone(response.context["selected_student"])
                self.assertIn(self.student, response.context["students"])

    def test_staff_can_still_open_a_student_by_id(self):
        self.client.force_login(self.head)

        response = self.client.get(reverse("student_dashboard"), {"student_id": str(self.student.pk)})

        self.assertEqual(response.context["selected_student"], self.student)

    def test_enrollment_with_a_non_numeric_course_id_shows_an_error(self):
        self.client.force_login(self.student_user)

        for data in ({"course_id": "abc", "action": "enroll"}, {"action": "enroll"}):
            with self.subTest(data=data):
                response = self.client.post(reverse("student_course_enrollment"), data, follow=True)

                self.assertRedirects(response, reverse("student_course_enrollment"))
                self.assertContains(response, "Choose a valid course.")
                self.assertFalse(self.student.enrolled_courses.exists())

    def test_enrollment_with_a_valid_course_id_still_works(self):
        self.client.force_login(self.student_user)

        self.client.post(
            reverse("student_course_enrollment"), {"course_id": str(self.course.pk), "action": "enroll"}
        )

        self.assertEqual(list(self.student.enrolled_courses.all()), [self.course])
