import configparser
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

import prepare


class PreparationTest(unittest.TestCase):
    def test_child_pairing_scrubs_legacy_household_and_audio_settings(self):
        self.assertNotEqual(prepare.default_directory(), prepare.default_directory(child_tutor=True))
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "old.ini"
            source.write_text("""
[DEFAULT]
hidden_name = personal-marker-default
[realtime]
api_key = personal-marker-key
system_role = personal-marker-role
[wakeup]
say_hello = personal-marker-greeting
spoken_cues = on
keywords_file = /data/xiaoai-plus/keywords/keywords_doubao_repeat_end.txt
[audio]
dump_output_audio_raw = 1
playback_gain = 0.85
[conversation]
ordinary_barge_in = on
[memory]
enabled = on
identity_text_log = on
child_names = personal-marker-name
identity_question = personal-marker-question
server = personal-marker-server
device_secret_file = personal-marker-secret-path
device_id = personal-marker-id
""", encoding="utf-8")
            target = root / "child"
            subprocess.run([sys.executable, Path(__file__).with_name("prepare.py"), "192.168.0.10",
                            "--child-tutor", "--base-config", source, "--out", target],
                           check=True, capture_output=True)
            text = (target / "config.ini").read_text(encoding="utf-8")
            self.assertNotIn("personal-marker", text)
            config = configparser.ConfigParser()
            config.read_string(text)
            prepare.require_child_config(config)
            self.assertEqual(config["audio"]["playback_gain"], "0.85")
            self.assertEqual(config["wakeup"]["keywords_file"],
                             "/data/xiaoai-plus/keywords/keywords_nihao_liao.txt")
            with patch.dict(config.defaults(), {"identity_text_log": "off"}), self.assertRaises(ValueError):
                prepare.require_child_config(config)
            for section, key, unsafe in [("memory", "enabled", "on"), ("wakeup", "spoken_cues", "on"),
                                         ("audio", "dump_output_audio_raw", "1"), ("memory", "identity_text_log", "on"),
                                         ("memory", "device_secret_file", "old-secret"), ("memory", "child_names", "name"),
                                         ("wakeup", "say_hello", "Tell me your name"),
                                         ("wakeup", "keywords_file", "/data/xiaoai-plus/keywords/keywords_doubao_repeat_end.txt"),
                                         ("realtime.openai_bridge", "profile", "")]:
                with self.subTest(option=key), patch.dict(config[section], {key: unsafe}), self.assertRaises(ValueError):
                    prepare.require_child_config(config)

    def test_adult_rehearsal_uses_family_wake_phrase_and_separate_identity(self):
        self.assertEqual(len({prepare.default_directory(), prepare.default_directory(child_tutor=True),
                              prepare.default_directory(parent_demo=True)}), 3)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            old = root / "older pair" / "config.ini"
            old.parent.mkdir()
            old.write_text("[realtime]\n[wakeup]\nkeywords_file = /data/old.txt\n", encoding="utf-8")
            target = root / "new pair"
            subprocess.run([sys.executable, Path(__file__).with_name("prepare.py"), "192.168.0.10",
                            "--parent-demo", "--base-config", old, "--out", target],
                           check=True, capture_output=True)
            config = configparser.ConfigParser()
            config.read(target / "config.ini", encoding="utf-8")
            prepare.require_tutor_config(config, "parent_demo")
            with self.assertRaises(ValueError):
                prepare.require_child_config(config)
            self.assertEqual(config["wakeup"]["keywords_file"],
                             "/data/xiaoai-plus/keywords/keywords_nihao_liao.txt")
            self.assertIn("/data/old.txt", old.read_text(encoding="utf-8"))

    def test_generated_identity_and_configuration(self):
        host = "192.168.10.20"
        with TemporaryDirectory() as temporary:
            target = Path(temporary) / "identity"
            command = [sys.executable, Path(__file__).with_name("prepare.py"),
                       host, "--out", target]
            subprocess.run(command, check=True, capture_output=True)
            config = configparser.ConfigParser()
            config.read(target / "config.ini", encoding="utf-8")
            with self.assertRaises(ValueError):
                prepare.require_child_config(config)
            token = (target / "bridge.token").read_text().strip()
            self.assertNotIn("api_key", config["realtime"])
            self.assertEqual(config["realtime.openai_bridge"]["token"], token)
            self.assertEqual(config["realtime.openai_bridge"]["host"], host)
            if os.name == "nt":
                # Windows ACL rights differ from POSIX mode bits. Inspect the
                # actual inherited identities on the secret-bearing files.
                script = """
$ErrorActionPreference = 'Stop'
$sidType = [System.Security.Principal.SecurityIdentifier]
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$expected = @($user, 'S-1-5-18') | Sort-Object -Unique
$root = $env:XIAOAI_PAIRING_TEST
if (-not (Get-Acl -LiteralPath $root).AreAccessRulesProtected) { exit 1 }
foreach ($name in 'config.ini','bridge.key','bridge.token') {
    $acl = Get-Acl -LiteralPath (Join-Path $root $name)
    $ids = @($acl.GetAccessRules($true, $true, $sidType) |
        ForEach-Object { $_.IdentityReference.Value }) | Sort-Object -Unique
    if (Compare-Object $expected $ids) { exit 1 }
}
"""
                subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                               env={**os.environ, "XIAOAI_PAIRING_TEST": str(target)}, check=True)
            else:
                self.assertEqual((target / "config.ini").stat().st_mode & 0o777, 0o600)
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual((target / "bridge.token").read_text().strip(), token)

            client = ssl.create_default_context(cafile=str(target / "openai-bridge-ca.crt"))
            client.verify_flags |= ssl.VERIFY_X509_STRICT
            server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server.load_cert_chain(target / "bridge.crt", target / "bridge.key")
            a, b = socket.socketpair()
            a.settimeout(3)
            b.settimeout(3)

            def transmit():
                with server.wrap_socket(a, server_side=True) as stream:
                    stream.sendall(b"OK")

            thread = threading.Thread(target=transmit)
            thread.start()
            try:
                with client.wrap_socket(b, server_hostname=host) as stream:
                    self.assertIn(("DNS", host), stream.getpeercert()["subjectAltName"])
                    self.assertEqual(stream.recv(2), b"OK")
            finally:
                thread.join()


if __name__ == "__main__":
    unittest.main()
