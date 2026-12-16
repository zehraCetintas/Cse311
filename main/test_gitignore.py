import shutil
import subprocess
import unittest

from django.conf import settings
from django.test import SimpleTestCase


def _git(*args):
    return subprocess.run(
        ["git", *args],
        cwd=settings.BASE_DIR,
        capture_output=True,
        text=True,
        check=False,
    )


@unittest.skipUnless(
    shutil.which("git") and _git("rev-parse", "--is-inside-work-tree").returncode == 0,
    "needs a git checkout",
)
class UploadedFilesGitTestCase(SimpleTestCase):
    """Profile pictures are user data: they must never end up in the repository."""

    def test_uploaded_files_are_ignored(self):
        result = _git("check-ignore", "--quiet", "media/profile_pics/photo.jpg")

        self.assertEqual(result.returncode, 0, "media/ is not in .gitignore")

    def test_no_uploaded_files_are_tracked(self):
        tracked = _git("ls-files", "--", "media").stdout.split()

        self.assertEqual(tracked, [])
