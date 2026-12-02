"""Verify that choosing a lesson authorizes only that lesson's input path."""

import contextlib
import configparser
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import windows_start as launcher
from prepare import TUTOR_SETTINGS


class WindowsMenuTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stack.enter_context(patch.dict(os.environ, {
            "XIAOAI_CHILD_ZDR_CONFIRMED": "1",
            "XIAOAI_TUTOR_PROFILE": "child_tutor", "OPENAI_API_KEY": "test-key",
        }, clear=True))
        self.install = self.stack.enter_context(patch.object(launcher, "check_requirements", return_value=0))
        self.run_process = self.stack.enter_context(patch.object(launcher, "run", return_value=0))
        self.key_prompt = self.stack.enter_context(patch("getpass.getpass"))

    def choose(self, mode, *answers):
        with patch("builtins.input", side_effect=answers):
            return launcher.main(mode)

    def test_child_denial_returns_without_opening_or_installing_anything(self):
        self.assertEqual(self.choose("child", ""), 1)
        self.assertEqual(self.choose("bridge", "2", "yes"), 1)
        self.assertEqual(self.choose("menu", "5", "", "0"), 0)
        self.install.assert_not_called()
        self.run_process.assert_not_called()
        self.key_prompt.assert_not_called()

    def test_parent_demo_discards_inherited_child_authorization(self):
        self.assertEqual(self.choose("voice"), 0)
        args, kwargs = self.run_process.call_args
        self.assertEqual(args, ("pc_voice.py",))
        self.assertEqual(kwargs["env"]["XIAOAI_TUTOR_PROFILE"], "parent_demo")
        self.assertNotIn("XIAOAI_CHILD_ZDR_CONFIRMED", kwargs["env"])

    def test_explicit_child_acknowledgment_is_only_for_one_start(self):
        self.assertEqual(self.choose("menu", "5", "已核实ZDR", "5", "", "0"), 0)
        self.assertEqual(self.run_process.call_count, 1)
        env = self.run_process.call_args.kwargs["env"]
        self.assertEqual((env["XIAOAI_TUTOR_PROFILE"], env["XIAOAI_CHILD_ZDR_CONFIRMED"]),
                         ("child_tutor", "1"))

    def test_offline_lesson_needs_neither_api_credentials_nor_bootstrap(self):
        self.assertEqual(self.choose("menu", "6", "0"), 0)
        self.install.assert_not_called()
        self.key_prompt.assert_not_called()
        args, kwargs = self.run_process.call_args
        self.assertEqual(args, ("local_tutor.py",))
        self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
        self.assertNotIn("XIAOAI_CHILD_ZDR_CONFIRMED", kwargs["env"])

    def test_child_speaker_rejects_a_previous_generic_pairing(self):
        with TemporaryDirectory() as tmp:
            Path(tmp, "config.ini").write_text(
                "[realtime.openai_bridge]\nhost=192.168.1.2\nport=8765\n", encoding="utf-8")
            with patch.dict(os.environ, {"XIAOAI_CHILD_PAIRING_DIR": tmp}):
                self.assertEqual(self.choose("bridge", "2", "已核实ZDR"), 1)
            self.run_process.assert_not_called()

    def test_both_speaker_modes_prepare_versioned_wake_pairings(self):
        for profile, flag, override in [("parent_demo", "--parent-demo", "XIAOAI_PAIRING_DIR"),
                                        ("child_tutor", "--child-tutor", "XIAOAI_CHILD_PAIRING_DIR")]:
            with self.subTest(profile=profile), TemporaryDirectory() as tmp:
                directory = Path(tmp).resolve() / "new pairing"
                env = {override: str(directory), "XIAOAI_TUTOR_PROFILE": profile}

                def create_pairing(script, ip, option, target, selected):
                    self.assertEqual((script, ip, option, target, selected),
                                     ("prepare.py", "192.168.1.3", "--out", str(directory), flag))
                    directory.mkdir()
                    cfg = configparser.ConfigParser()
                    cfg.read_dict(TUTOR_SETTINGS)
                    cfg["realtime.openai_bridge"] = {"profile": profile, "host": ip,
                                                     "port": "8765", "token": "a" * 64}
                    with (directory / "config.ini").open("w", encoding="utf-8") as handle:
                        cfg.write(handle)
                    (directory / "bridge.token").write_text("a" * 64, encoding="ascii")
                    return 0

                self.run_process.side_effect = create_pairing
                with patch("builtins.input", return_value="192.168.1.3"), patch.object(launcher, "local_addresses", return_value=[]):
                    self.assertEqual(launcher.speaker_environment(env)["BRIDGE_HOST"], "192.168.1.3")
                ini = directory / "config.ini"
                previous = ini.read_text(encoding="utf-8").replace("keywords_nihao_liao.txt", "keywords_doubao_repeat_end.txt")
                ini.write_text(previous, encoding="utf-8")
                self.assertIsNone(launcher.speaker_environment(env))
                self.assertEqual(ini.read_text(encoding="utf-8"), previous)


if __name__ == "__main__":
    unittest.main()
