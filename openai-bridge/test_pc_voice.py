import asyncio
import base64
from contextlib import contextmanager, redirect_stdout
import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from pc_voice import AudioError, MIN_FRAMES, UpstreamError, answer, talk
from tutor import TutorAccessError, resolve_tutor


class Provider:
    def __init__(self):
        self.events = asyncio.Queue()
        self.events.put_nowait({"type": "session.created"})
        self.sent = []
        self.voice = "marin"
        self.closed = False

    def connect(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.closed = True

    async def send(self, payload):
        event = json.loads(payload)
        self.sent.append(event)
        if event["type"] == "session.update":
            self.events.put_nowait({"type": "session.updated"})
        elif event["type"] == "response.create":
            self.events.put_nowait({"type": "response.output_audio.delta",
                                    "delta": base64.b64encode(b"\x01\x02").decode()})
            self.events.put_nowait({"type": "response.done", "response": {"status": "completed"}})

    async def recv(self):
        return json.dumps(await self.events.get())


class Computer:
    def __init__(self):
        self.recording = False
        self.playback = []
        self.data = b"\x31\x00" * MIN_FRAMES
        self.mic = Mock(read_available=MIN_FRAMES)
        self.mic.read = lambda frames: (self.data[:frames * 2], False)
        self.check_input_settings = Mock()
        self.check_output_settings = Mock()
        self.WasapiSettings = Mock(return_value="shared mixer")

    def query_devices(self, kind):
        return {"name": kind, "hostapi": 1}

    def query_hostapis(self, _index):
        return {"name": "Windows WASAPI"}

    @contextmanager
    def RawInputStream(self, **kwargs):
        self.recording = True
        try:
            yield self.mic
        finally:
            self.recording = False

    @contextmanager
    def RawOutputStream(self, **kwargs):
        if self.recording:
            raise AssertionError("microphone still active during playback")
        yield Mock(write=self.playback.append)


class PCVoiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_demo_only_invites_the_parent_to_use_the_microphone(self):
        with patch.dict(os.environ, {}, clear=True):
            profile = resolve_tutor()
            self.assertEqual(profile.name, "parent_demo")
            self.assertFalse(profile.child_direct)
            self.assertIn("成年人", profile.instructions)
            self.assertIn("成人", profile.console_notice)

    async def test_direct_child_mode_checks_parent_confirmation_before_device_or_network_access(self):
        pc, provider = Mock(), Mock()
        for name in ("child_tutor", "unrecognized"):
            with self.subTest(name=name), patch.dict(os.environ, {"XIAOAI_TUTOR_PROFILE": name}, clear=True):
                with self.assertRaises(TutorAccessError):
                    await talk(pc, provider)
        pc.query_devices.assert_not_called()
        pc.RawInputStream.assert_not_called()
        provider.connect.assert_not_called()

    async def test_approved_child_mode_sends_tutor_instructions_and_no_transcription_setting(self):
        pc, provider = Computer(), Provider()
        with patch.dict(os.environ, {"XIAOAI_TUTOR_PROFILE": "child_tutor", "XIAOAI_CHILD_ZDR_CONFIRMED": "1"}), \
             patch("pc_voice.command", return_value="quit"), redirect_stdout(io.StringIO()):
            await talk(pc, provider)
            self.assertTrue(resolve_tutor().child_direct)
            self.assertEqual(provider.sent[0]["session"]["instructions"], resolve_tutor().instructions)
        self.assertNotIn("transcription", provider.sent[0]["session"]["audio"]["input"])
        self.assertNotIn("tracing", provider.sent[0]["session"])
        self.assertEqual(len(provider.sent), 1)

    async def test_two_turns_share_one_keyed_session_and_do_not_record_during_playback(self):
        pc, provider = Computer(), Provider()
        commands = ["enter", "enter", None, "enter", "enter", None, "quit"]
        with patch("pc_voice.command", side_effect=commands), redirect_stdout(io.StringIO()):
            await talk(pc, provider)
        sent = [event["type"] for event in provider.sent]
        turn = ["input_audio_buffer.append", "input_audio_buffer.commit", "response.create"]
        self.assertEqual(sent, ["session.update"] + turn + turn)
        self.assertIsNone(provider.sent[0]["session"]["audio"]["input"]["turn_detection"])
        self.assertEqual(base64.b64decode(provider.sent[1]["audio"]), pc.data)
        self.assertEqual(pc.playback, [b"\x01\x02", b"\x01\x02"])
        self.assertTrue(provider.closed)
        self.assertFalse(pc.recording)
        self.assertTrue(pc.check_input_settings.call_args.kwargs["extra_settings"])

    async def test_quit_during_capture_discards_every_sample(self):
        pc, provider = Computer(), Provider()
        with patch("pc_voice.command", side_effect=["enter", "quit"]), redirect_stdout(io.StringIO()):
            await talk(pc, provider)
        self.assertEqual([e["type"] for e in provider.sent], ["session.update"])
        self.assertFalse(pc.recording)
        self.assertTrue(provider.closed)

    async def test_silent_microphone_does_not_trigger_a_billable_response(self):
        pc, provider = Computer(), Provider()
        pc.data = bytes(len(pc.data))
        with patch("pc_voice.command", side_effect=["enter", "enter", "quit"]), redirect_stdout(io.StringIO()):
            await talk(pc, provider)
        self.assertEqual([e["type"] for e in provider.sent], ["session.update"])
        self.assertEqual(pc.playback, [])

    async def test_failed_or_empty_response_explained(self):
        for response, error in [({"status": "failed", "status_details": {
            "error": {"code": "insufficient_quota", "message": "SECRET"}}}, UpstreamError),
            ({"status": "completed"}, AudioError)]:
            with self.subTest(response=response["status"]):
                provider = Provider()
                provider.events.get_nowait()
                provider.events.put_nowait({"type": "response.done", "response": response})
                with self.assertRaises(error) as caught:
                    await answer(provider, b"\x12\x01" * MIN_FRAMES, Mock())
                self.assertNotIn("SECRET", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
