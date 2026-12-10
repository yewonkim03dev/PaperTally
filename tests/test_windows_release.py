import unittest
from unittest.mock import patch

from scripts.windows_release import INNO_SCRIPT, check_release, draft_marker, installer_path, publish, release_tag


class WindowsReleaseTest(unittest.TestCase):
    def test_installer_filename_matches_the_inno_version(self):
        tag = release_tag()
        source = INNO_SCRIPT.read_text(encoding="utf-8-sig")
        output = next(line.split("=", 1)[1] for line in source.splitlines() if line.startswith("OutputBaseFilename="))
        self.assertEqual(installer_path().name, output.replace("{#MyAppVersion}", tag[1:]) + ".exe")
        self.assertEqual(installer_path("v2.3.4").name, "PaperTallySetup-2.3.4-x64.exe")

    def test_version_cannot_be_reused_for_a_different_commit_or_draft(self):
        with self.assertRaisesRegex(ValueError, "different commit"):
            check_release("v0.1.0", "new", "old", None)
        with self.assertRaisesRegex(ValueError, "different draft"):
            check_release("v0.1.0", "new", None, {
                "draft": True, "target_commitish": "new", "body": "Hand-written draft",
            })

    def test_retries_publish_only_the_existing_automation_draft(self):
        sha = "a" * 40
        repository = "test/PaperTally"
        tag = "v0.1.0"
        installer = installer_path(tag)
        draft = {
            "draft": True, "target_commitish": sha, "body": draft_marker(sha),
            "assets": [{"name": installer.name, "state": "starter"}],
        }
        check_release(tag, sha, None, draft)
        with patch("scripts.windows_release.subprocess.run") as run:
            publish(repository, tag, sha, draft)
            upload, edit = [call.args[0] for call in run.call_args_list]
            self.assertEqual(upload[:4], ["gh", "release", "upload", tag])
            self.assertIn("--clobber", upload)
            self.assertEqual(edit[:4], ["gh", "release", "edit", tag])
            self.assertIn("--draft=false", edit)

        published = {"draft": False, "assets": [{"name": installer.name, "state": "uploaded"}]}
        check_release(tag, sha, sha, published)
        with patch("scripts.windows_release.subprocess.run") as run:
            publish(repository, tag, sha, published)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
