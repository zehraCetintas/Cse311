import re
from datetime import datetime, timedelta
from unittest.mock import patch

from django.contrib.auth.tokens import PasswordResetTokenGenerator, default_token_generator
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from main.models import User

LINK_SENT = "If an account uses that email address, we have sent it a link"
PASSWORD_CHANGED = "Your password has been changed. You can now log in with your new password."
LINK_INVALID = "This link does not work any more"


class PasswordResetEmailTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="987654321",
            password="OldPass123",
            email="reset.student@example.edu",
            first_name="Reset",
            last_name="Student",
            role=User.Role.STUDENT,
        )

    def _request_link(self, email):
        return self.client.post(reverse("reset_password"), {"email": email}, follow=True)

    def _link_from_email(self):
        self.assertEqual(len(mail.outbox), 1)
        match = re.search(r"https?://testserver(\S+)", mail.outbox[0].body)
        self.assertIsNotNone(match, mail.outbox[0].body)
        return match.group(1)

    def _open_link(self, link):
        """Opening a valid link redirects to the 'choose a new password' form."""
        response = self.client.get(link, follow=True)
        self.assertTrue(response.context["validlink"])
        return response.redirect_chain[-1][0]

    def _set_password(self, form_url, password, confirm=None):
        return self.client.post(
            form_url,
            {"new_password1": password, "new_password2": password if confirm is None else confirm},
            follow=True,
        )

    def test_reset_page_asks_only_for_the_email_address(self):
        response = self.client.get(reverse("reset_password"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Registered email")
        self.assertContains(response, "Send reset link")
        self.assertNotContains(response, 'name="number"')
        self.assertNotContains(response, 'name="new_password"')

    def test_known_email_gets_a_reset_link_by_email(self):
        response = self._request_link(self.user.email.upper())

        self.assertRedirects(response, reverse("login"))
        self.assertContains(response, LINK_SENT)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [self.user.email])
        self.assertEqual(message.subject, "Reset your Academic Information System password")
        self.assertIn(self.user.username, message.body)
        self.assertIn("expires in 1 hour", message.body)
        self.assertNotIn("OldPass123", message.body)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("OldPass123"))

    def test_unknown_email_gets_the_same_answer_and_no_email(self):
        response = self._request_link("nobody@example.edu")

        self.assertRedirects(response, reverse("login"))
        self.assertContains(response, LINK_SENT)
        self.assertEqual(mail.outbox, [])

    def test_inactive_account_gets_no_email(self):
        User.objects.create_user(
            username="pending-instructor",
            password="OldPass123",
            email="pending@example.edu",
            role=User.Role.INSTRUCTOR,
            is_active=False,
        )

        response = self._request_link("pending@example.edu")

        self.assertContains(response, LINK_SENT)
        self.assertEqual(mail.outbox, [])

    def test_link_from_the_email_lets_the_user_choose_a_new_password(self):
        self._request_link(self.user.email)
        form_url = self._open_link(self._link_from_email())

        response = self._set_password(form_url, "NewSecure456")

        self.assertRedirects(response, reverse("login"))
        self.assertContains(response, PASSWORD_CHANGED)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NewSecure456"))
        self.assertFalse(self.user.check_password("OldPass123"))

    def test_link_works_only_once(self):
        self._request_link(self.user.email)
        link = self._link_from_email()
        form_url = self._open_link(link)
        self._set_password(form_url, "NewSecure456")

        reopened = self.client.get(link, follow=True)
        reused = self._set_password(form_url, "Another789x")

        self.assertFalse(reopened.context["validlink"])
        self.assertContains(reopened, LINK_INVALID)
        self.assertContains(reused, LINK_INVALID)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NewSecure456"))

    def test_link_expires_after_one_hour(self):
        self._request_link(self.user.email)
        link = self._link_from_email()
        later = datetime.now()

        with patch.object(PasswordResetTokenGenerator, "_now", return_value=later + timedelta(minutes=59)):
            self.assertTrue(self.client.get(link, follow=True).context["validlink"])
        with patch.object(PasswordResetTokenGenerator, "_now", return_value=later + timedelta(minutes=61)):
            response = self.client.get(link, follow=True)

        self.assertFalse(response.context["validlink"])
        self.assertContains(response, LINK_INVALID)

    def test_made_up_or_borrowed_links_are_rejected(self):
        other = User.objects.create_user(username="123123123", password="OtherPass1", email="other@example.edu")
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        links = {
            "made-up token": reverse("password_reset_confirm", args=[uid, "abc-123"]),
            "token of another user": reverse(
                "password_reset_confirm", args=[uid, default_token_generator.make_token(other)]
            ),
        }
        for name, link in links.items():
            with self.subTest(name):
                response = self.client.get(link, follow=True)

                self.assertFalse(response.context["validlink"])
                self.assertContains(response, LINK_INVALID)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("OldPass123"))

    def test_weak_or_mismatched_new_passwords_are_rejected(self):
        self._request_link(self.user.email)
        form_url = self._open_link(self._link_from_email())
        cases = {
            "too short": ("Short1", None),
            "letters only": ("LettersOnly", None),
            "numbers only": ("12345678", None),
            "too common": ("password1", None),
            "different confirmation": ("SecurePass123", "DifferentPass123"),
        }
        for name, (password, confirm) in cases.items():
            with self.subTest(name):
                response = self._set_password(form_url, password, confirm)

                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)
                self.user.refresh_from_db()
                self.assertTrue(self.user.check_password("OldPass123"))

    def test_old_number_and_email_form_no_longer_changes_the_password(self):
        """Before, knowing someone's number and email was enough to set their password."""
        response = self.client.post(
            reverse("reset_password"),
            {
                "number": self.user.username,
                "email": self.user.email,
                "new_password": "Attacker123",
                "confirm_password": "Attacker123",
            },
            follow=True,
        )

        self.assertContains(response, LINK_SENT)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("OldPass123"))
        self.assertFalse(self.user.check_password("Attacker123"))
        # The real owner gets the link in their own inbox instead.
        self.assertEqual(mail.outbox[0].to, [self.user.email])

    def test_logged_in_user_is_sent_to_their_dashboard(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("reset_password"))

        self.assertRedirects(response, reverse("student_dashboard"), fetch_redirect_response=False)
