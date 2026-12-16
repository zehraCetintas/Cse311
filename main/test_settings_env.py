import os
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from cse311_project.env import DEV_SECRET_KEY, email_mailers, env_bool, env_list, secret_key


class EnvSettingsTestCase(SimpleTestCase):
    def test_env_bool_reads_common_spellings(self):
        for value, expected in (("true", True), ("1", True), ("Yes", True), ("false", False), ("0", False), ("off", False)):
            with self.subTest(value=value), patch.dict(os.environ, {"FLAG": value}):
                self.assertIs(env_bool("FLAG", default=not expected), expected)

    def test_env_bool_uses_default_when_missing_or_empty(self):
        with patch.dict(os.environ, {"FLAG": ""}):
            self.assertIs(env_bool("FLAG", default=True), True)
        with patch.dict(os.environ, {}, clear=True):
            self.assertIs(env_bool("FLAG", default=False), False)

    def test_env_bool_rejects_unknown_values(self):
        with patch.dict(os.environ, {"FLAG": "maybe"}), self.assertRaises(ImproperlyConfigured):
            env_bool("FLAG", default=True)

    def test_env_list_splits_on_commas(self):
        with patch.dict(os.environ, {"HOSTS": " example.com, www.example.com ,"}):
            self.assertEqual(env_list("HOSTS"), ["example.com", "www.example.com"])
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(env_list("HOSTS"), [])

    def test_secret_key_from_environment(self):
        with patch.dict(os.environ, {"DJANGO_SECRET_KEY": "real-secret"}):
            self.assertEqual(secret_key(debug=False), "real-secret")

    def test_secret_key_falls_back_only_in_debug(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(secret_key(debug=True), DEV_SECRET_KEY)
            with self.assertRaises(ImproperlyConfigured):
                secret_key(debug=False)


class EmailSettingsTestCase(SimpleTestCase):
    def test_emails_go_to_the_console_without_an_smtp_server(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                email_mailers(),
                {"default": {"BACKEND": "django.core.mail.backends.console.EmailBackend"}},
            )

    def test_smtp_server_from_environment(self):
        env = {
            "DJANGO_EMAIL_HOST": "smtp.example.com",
            "DJANGO_EMAIL_PORT": "465",
            "DJANGO_EMAIL_HOST_USER": "sender@example.com",
            "DJANGO_EMAIL_HOST_PASSWORD": "app-password",
            "DJANGO_EMAIL_USE_TLS": "false",
        }
        with patch.dict(os.environ, env, clear=True):
            mailer = email_mailers()["default"]

        self.assertEqual(mailer["BACKEND"], "django.core.mail.backends.smtp.EmailBackend")
        self.assertEqual(
            mailer["OPTIONS"],
            {
                "host": "smtp.example.com",
                "port": 465,
                "username": "sender@example.com",
                "password": "app-password",
                "use_tls": False,
            },
        )

    def test_smtp_defaults_to_port_587_with_tls(self):
        with patch.dict(os.environ, {"DJANGO_EMAIL_HOST": "smtp.example.com"}, clear=True):
            options = email_mailers()["default"]["OPTIONS"]

        self.assertEqual((options["port"], options["use_tls"]), (587, True))

    def test_smtp_port_must_be_a_number(self):
        env = {"DJANGO_EMAIL_HOST": "smtp.example.com", "DJANGO_EMAIL_PORT": "abc"}
        with patch.dict(os.environ, env, clear=True), self.assertRaises(ImproperlyConfigured):
            email_mailers()
