"""Offline checks of the startup log wait; no SSH or device access."""
import hashlib
import io
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import tarfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import speaker

class ReadyTest(unittest.TestCase):
    def test_waits_for_both_new_messages(self):
        clock=SimpleNamespace(monotonic=Mock(side_effect=[0,0,1]),sleep=Mock())
        with patch.object(speaker,'time',clock), patch.object(speaker,'ssh',side_effect=[
            'app components started',
            'app components started\nkws keywords: 1 wake, 6 exit',
        ]) as ssh:
            speaker.wait_ready(None,123)
            self.assertEqual(ssh.call_count,2)
            self.assertIn('tail -c +124',ssh.call_args.args[1])
            clock.sleep.assert_called_once_with(1)

    @unittest.skipIf(os.name == 'nt', 'Device log shell simulation requires a POSIX host')
    def test_ready_after_log_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            log=Path(tmp)/'xiaoai_plus.log'
            log.write_text('app components started\nkws keywords: 1 wake, 6 exit\n')
            def local_ssh(a, command):
                return subprocess.check_output(['sh','-c',command],text=True)
            with patch.object(speaker,'APP',tmp), patch.object(speaker,'ssh',side_effect=local_ssh):
                speaker.wait_ready(None,4*1024*1024+1)

    def test_missing_either_message_stops_at_deadline(self):
        for text in ('app components started','kws keywords: 1 wake, 6 exit',''):
            with self.subTest(text=text):
                clock=SimpleNamespace(monotonic=Mock(side_effect=[0,0,35]),sleep=Mock())
                with patch.object(speaker,'time',clock), patch.object(speaker,'ssh',return_value=text):
                    with self.assertRaisesRegex(RuntimeError,'启动35秒'):
                        speaker.wait_ready(None,123)

class BridgeUpdateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name) / 'bridge'
        prepare = Path(__file__).resolve().parents[2] / 'openai-bridge' / 'prepare.py'
        subprocess.run([sys.executable, str(prepare), '192.168.1.10', '--out', str(cls.root)],
                       check=True, stdout=subprocess.DEVNULL)
        cls.family = cls.root.parent / 'family'
        subprocess.run([sys.executable, str(prepare), '192.168.1.10', '--out', str(cls.family), '--parent-demo'],
                       check=True, stdout=subprocess.DEVNULL)
        source = prepare.parents[1] / 'xiaoai-plus' / 'keywords' / speaker.FAMILY_KEYWORDS
        cls.keywords = source.read_bytes().replace(b'\r\n', b'\n')
        cls.package = cls.root / 'test.tar.gz'
        cls.binary = b'test fixture: invalid realtime.openai_bridge.host'
        cls.write_package(cls.package, [cls.keywords])

    @classmethod
    def write_package(cls, package, keywords):
        with tarfile.open(package, 'w:gz') as archive:
            entries = [('oh2p/xiaoai_plus_speaker', cls.binary)]
            entries.extend(('oh2p/keywords/' + speaker.FAMILY_KEYWORDS, data) for data in keywords)
            for name, data in entries:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))

    def args(self):
        return SimpleNamespace(openai_bridge_config=self.root / 'config.ini',
                               bridge_ca=self.root / 'openai-bridge-ca.crt', package=self.package,
                               package_sha=hashlib.sha256(self.package.read_bytes()).hexdigest(),
                               memory_server=None, device_secret_file=None, child=None,
                               skip_arm_checks=True, check_only=False)

    def family_args(self):
        a = self.args()
        a.openai_bridge_config = self.family / 'config.ini'
        a.bridge_ca = self.family / 'openai-bridge-ca.crt'
        return a

    def test_family_requires_exactly_one_matching_wake_file(self):
        a = self.family_args()
        self.assertEqual(speaker.bridge_payload(a)[speaker.FAMILY_KEYWORDS], self.keywords)
        with tempfile.TemporaryDirectory() as tmp:
            a.package = Path(tmp) / 'bad.tar.gz'
            for contents in ([], [b'unrelated'], [self.keywords, self.keywords]):
                with self.subTest(contents=len(contents)):
                    self.write_package(a.package, contents)
                    a.package_sha = hashlib.sha256(a.package.read_bytes()).hexdigest()
                    with self.assertRaises(RuntimeError):
                        speaker.bridge_payload(a)

    @unittest.skipUnless(os.name == 'nt', 'Windows DACL test')
    def test_native_private_pairing_rejects_unprotected_copy(self):
        a = self.family_args()
        speaker.check_private_ini(a.openai_bridge_config)
        with tempfile.TemporaryDirectory() as tmp:
            loose = Path(tmp) / 'config.ini'
            loose.write_bytes(a.openai_bridge_config.read_bytes())
            with self.assertRaisesRegex(RuntimeError, '私有配对目录'):
                speaker.check_private_ini(loose)

    @unittest.skipIf(os.name == 'nt', 'The target speaker runs a POSIX shell')
    def test_activation_and_rollback_preserve_other_keywords(self):
        for prior, fail in [(None, False), (None, True), (b'previous custom version', True)]:
            with self.subTest(prior=prior, fail=fail), tempfile.TemporaryDirectory() as tmp:
                app = Path(tmp)
                (app / 'keywords').mkdir()
                (app / 'assets').mkdir()
                for name in ('config.ini', 'xiaoai_plus_speaker', 'boot.sh'):
                    (app / name).write_bytes(b'old app')
                other = app / 'keywords' / 'keywords_doubao_repeat_end.txt'
                other.write_bytes(b'existing wake list')
                custom = app / 'keywords' / 'my-custom.txt'
                custom.write_bytes(b'other account')
                selected = app / 'keywords' / speaker.FAMILY_KEYWORDS
                if prior is not None:
                    selected.write_bytes(prior)
                stage = app / 'bridge-update-abc123'
                stage.mkdir()
                def local(_, command, data=None, **kwargs):
                    if 'mktemp -d' in command:
                        return str(stage)
                    if data is not None:
                        name = command.split('cat > ', 1)[1].split(';', 1)[0]
                        Path(name).write_bytes(data)
                    elif command.startswith('sh -c '):
                        subprocess.run(['sh', '-c', command], check=True)
                        if fail and 'mv "$stage/config.ini"' in command:
                            raise RuntimeError('mock update interrupted')
                    return ''
                a = self.family_args()
                files = speaker.bridge_payload(a)
                with patch.object(speaker, 'APP', str(app)), patch.object(speaker, 'STOP_MANAGED_APP', ':'), \
                     patch.object(speaker, 'precheck', return_value='EXISTING_INSTALL'), \
                     patch.object(speaker, 'ssh', side_effect=local):
                    if fail:
                        with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                            speaker.update_bridge_application(a, files)
                    else:
                        speaker.update_bridge_application(a, files)
                self.assertEqual(selected.read_bytes() if selected.exists() else None,
                                 prior if fail else self.keywords)
                self.assertEqual((app / 'config.ini').read_bytes(), b'old app' if fail else files['config.ini'])
                self.assertEqual((app / 'xiaoai_plus_speaker').read_bytes(), b'old app' if fail else self.binary)
                self.assertEqual(other.read_bytes(), b'existing wake list')
                self.assertEqual(custom.read_bytes(), b'other account')

    def test_three_files_and_no_cloud_downloads(self):
        a = self.args()
        stage = speaker.APP + '/bridge-update-abc123'
        with patch.object(speaker, 'config', side_effect=AssertionError), \
             patch.object(speaker, 'download', side_effect=AssertionError), \
             patch.object(speaker, 'precheck', return_value='EXISTING_INSTALL'), \
             patch.object(speaker, 'ssh', side_effect=lambda _, cmd, *args, **kw:
                          stage if 'mktemp -d' in cmd else '') as mock_ssh:
            files = speaker.bridge_payload(a)
            self.assertEqual(files, {'xiaoai_plus_speaker': self.binary,
                                     'config.ini': a.openai_bridge_config.read_bytes(),
                                     'openai-bridge-ca.crt': a.bridge_ca.read_bytes()})
            speaker.update_bridge_application(a, files)
        uploads = [call.args[1] for call in mock_ssh.call_args_list if len(call.args) == 3]
        self.assertEqual(len(uploads), 3)
        self.assertTrue(any('chmod 600' in cmd and 'config.ini' in cmd for cmd in uploads))
        self.assertTrue(any('chmod 700' in cmd and 'xiaoai_plus_speaker' in cmd for cmd in uploads))

    def test_refuses_wrong_artifacts_before_connecting(self):
        for flag, value in [('bridge_ca', self.root / 'bridge.key'), ('package_sha', '0' * 64),
                            ('package', None), ('openai_bridge_config', None)]:
            with self.subTest(flag=flag):
                a = self.args()
                setattr(a, flag, value)
                with self.assertRaises(RuntimeError):
                    speaker.bridge_payload(a)
        a = self.args()
        with patch.object(speaker, 'precheck', return_value='NEW_INSTALL'), patch.object(speaker, 'ssh') as ssh:
            with self.assertRaisesRegex(RuntimeError, '已安装'):
                speaker.update_bridge_application(a, speaker.bridge_payload(a))
            ssh.assert_not_called()

    def test_failed_activation_requests_rollback(self):
        a = self.args()
        stage = speaker.APP + '/bridge-update-abc123'
        def offline(_, command, *args, **kwargs):
            if 'mktemp -d' in command:
                return stage
            if 'mv "$stage/config.ini"' in command:
                raise RuntimeError('simulated activation failure')
            return ''
        with patch.object(speaker, 'precheck', return_value='EXISTING_INSTALL'), \
             patch.object(speaker, 'ssh', side_effect=offline) as ssh:
            with self.assertRaisesRegex(RuntimeError, 'simulated'):
                speaker.update_bridge_application(a, speaker.bridge_payload(a))
        calls = [call.args[1] for call in ssh.call_args_list]
        self.assertTrue(any('cp -p "$backup/xiaoai_plus_speaker"' in cmd for cmd in calls))
        self.assertTrue(calls[-1].startswith('rmdir '))

    def test_upload_failure_discards_staging_without_touching_application(self):
        stage = speaker.APP + '/bridge-update-abc123'
        def offline(_, command, *args, **kwargs):
            if 'mktemp -d' in command:
                return stage
            if 'chmod 600' in command:
                raise RuntimeError('upload failed')
            return ''
        a = self.args()
        with patch.object(speaker, 'precheck', return_value='EXISTING_INSTALL'), \
             patch.object(speaker, 'ssh', side_effect=offline) as ssh:
            with self.assertRaisesRegex(RuntimeError, 'upload failed'):
                speaker.update_bridge_application(a, speaker.bridge_payload(a))
        commands = [call.args[1] for call in ssh.call_args_list]
        self.assertIn('rmdir ' + stage, commands[-1])
        self.assertFalse(any('mkdir "$stage/previous"' in cmd for cmd in commands))

if __name__=='__main__':unittest.main()
