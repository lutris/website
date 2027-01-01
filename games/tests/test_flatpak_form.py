"""Integration tests for Flatpak installer form validation."""

from types import SimpleNamespace

from django.test import TestCase

from games.forms import InstallerForm
from games.serializers import InstallerDraftWriteSerializer
from runners.models import Runner

from . import factories


class FlatpakInstallerFormTests(TestCase):
    def setUp(self):
        self.game = factories.GameFactory(name="Flatpak Form Test")
        self.runner = Runner.objects.get(slug="flatpak")

    def make_form(self, script, save_as_draft=False):
        data = {
            "runner": str(self.runner.pk),
            "version": "Flatpak test",
            "description": "",
            "notes": "",
            "credits": "",
            "content": script,
        }
        if save_as_draft:
            data["save"] = "1"
        return InstallerForm(
            data=data,
            instance=factories.InstallerDraftFactory.build(game=self.game),
        )

    def test_flathub_appid_is_accepted(self):
        form = self.make_form(
            "game:\n  appid: org.example.Game\ninstaller:\n  - task:\n      name: install_flatpak\n"
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_missing_appid_is_rejected(self):
        form = self.make_form("game:\\n  args: --fullscreen\\n".replace("\\n", "\n"))
        self.assertFalse(form.is_valid())
        self.assertIn("content", form.errors)

    def test_unknown_bundle_file_is_rejected(self):
        script = (
            "game:\n  appid: org.example.Game\n"
            "installer:\n  - task:\n      name: install_flatpak\n      file: missing\n"
        )
        form = self.make_form(script)
        self.assertFalse(form.is_valid())
        self.assertIn("content", form.errors)

    def test_valid_flatpak_form_can_be_saved_as_draft(self):
        form = self.make_form(
            "game:\\n  appid: org.example.Game\\n".replace("\\n", "\n"), save_as_draft=True
        )
        self.assertTrue(form.is_valid(), form.errors)
        draft = form.save()
        self.assertEqual(draft.runner.slug, "flatpak")
        self.assertEqual(draft.game, self.game)
        self.assertIn("org.example.Game", draft.content)
        self.assertTrue(draft.draft)

    def test_yuno_real_world_flatpak_installer(self):
        """Validate a bundle, an archive extraction, and a font copy."""
        script = """files:
- engine: https://github.com/nunuhara/ai5-sdl2/releases/download/1.5.0/ai5-sdl2-linux-x86_64-1.5.0.flatpak
- font:
     url: https://github.com/xerysherry/uEmuera/raw/refs/heads/master/Assets/Resources/Fonts/MS%20PGothic.ttf
     filename: MS PGothic.ttf
- data: https://archive.org/download/yuno.-7z/YUNO.7z
game:
  appid: technology.haniwa.ai5-sdl2
  args: '--font "MS PGothic.ttf"'
installer:
- task:
     name: install_flatpak
     file: engine
- extract:
     file: data
     dst: $GAMEDIR
- copy:
     src: font
     dst: $GAMEDIR
"""
        form = self.make_form(script)
        self.assertTrue(form.is_valid(), form.errors)
        draft = form.save()
        self.assertEqual(draft.runner.slug, "flatpak")
        self.assertIn("technology.haniwa.ai5-sdl2", draft.content)
        self.assertIn("install_flatpak", draft.content)

    def test_yuno_api_submission_for_review(self):
        """Exercise the API serializer through validation and database persistence."""
        script = """files:
- engine: https://github.com/nunuhara/ai5-sdl2/releases/download/1.5.0/ai5-sdl2-linux-x86_64-1.5.0.flatpak
- font:
     url: https://github.com/xerysherry/uEmuera/raw/refs/heads/master/Assets/Resources/Fonts/MS%20PGothic.ttf
     filename: MS PGothic.ttf
- data: https://archive.org/download/yuno.-7z/YUNO.7z
game:
  appid: technology.haniwa.ai5-sdl2
  args: '--font "MS PGothic.ttf"'
installer:
- task:
     name: install_flatpak
     file: engine
- extract:
     file: data
     dst: $GAMEDIR
- copy:
     src: font
     dst: $GAMEDIR
"""
        user = factories.UserNoLibraryFactory()
        serializer = InstallerDraftWriteSerializer(
            data={
                "game_slug": self.game.slug,
                "runner": "flatpak",
                "version": "YUNO Flatpak",
                "content": script,
                "draft": False,
            },
            context={"request": SimpleNamespace(user=user)},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        submission = serializer.save()
        submission.refresh_from_db()
        self.assertEqual(submission.game, self.game)
        self.assertEqual(submission.runner.slug, "flatpak")
        self.assertFalse(submission.draft)
        self.assertEqual(submission.user, user)
        self.assertIn("technology.haniwa.ai5-sdl2", submission.content)
