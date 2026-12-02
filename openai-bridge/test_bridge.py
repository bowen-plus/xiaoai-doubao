"""Offline tests for the speaker, bridge, and simulated Realtime provider."""

import asyncio
import base64
import io
import json
import os
import struct
import unittest
from contextlib import asynccontextmanager, redirect_stdout, suppress
from unittest.mock import Mock, patch

from websockets.datastructures import Headers
from websockets.exceptions import InvalidProxyStatus, InvalidStatus
from websockets.http11 import Request, Response

from bridge import OpenAIWebSocket, Upstream, authorize, diagnostic, main, relay_session, upstream_proxy
from speaker_protocol import PCM16Upsampler, decode_audio
from tutor import resolve_tutor


TOKEN = "ba" * 32


class Socket:
    """One end of an in-process WebSocket text message stream."""

    def __init__(self):
        self.inbox = asyncio.Queue()
        self.outbox = asyncio.Queue()

    async def recv(self):
        return await self.inbox.get()

    async def send(self, text):
        await self.outbox.put(json.loads(text))

    def emit(self, kind, **fields):
        self.inbox.put_nowait(json.dumps(dict(type=kind, **fields)))

    async def read(self):
        return await asyncio.wait_for(self.outbox.get(), 2)


class SecurityAndAudioTests(unittest.TestCase):
    def test_windows_uses_system_settings_including_bypass(self):
        with (patch.dict(os.environ, {}, clear=True), patch("bridge.sys.platform", "win32"),
              patch("urllib.request.getproxies", return_value={"https": "http://127.0.0.1:9123"}) as proxies,
              patch("urllib.request.proxy_bypass", return_value=False) as bypass):
            self.assertEqual(upstream_proxy(), "http://127.0.0.1:9123")
            bypass.assert_called_once_with("api.openai.com:443")
            bypass.return_value = True
            self.assertIsNone(upstream_proxy())
            bypass.return_value = False
            proxies.return_value = {}
            self.assertIsNone(upstream_proxy())

    def test_explicit_settings_and_mac_default(self):
        for platform, setting, expected in [
            ("win32", "direct", None), ("win32", "http://127.0.0.1:6789", "http://127.0.0.1:6789"),
            ("darwin", "", None),
        ]:
            with (self.subTest(platform=platform, setting=setting),
                  patch.dict(os.environ, {"OPENAI_PROXY_URL": setting}, clear=True),
                  patch("bridge.sys.platform", platform), patch("bridge.get_proxy") as discover):
                self.assertEqual(upstream_proxy(), expected)
                discover.assert_not_called()
        with (patch.dict(os.environ, {"OPENAI_PROXY_URL": "https://example.invalid/subscription?secret=private"}),
              self.assertRaises(SystemExit) as rejected):
            upstream_proxy()
        self.assertNotIn("private", str(rejected.exception))

    def test_credentials_stay_on_fixed_origin(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "TEST_SECRET", "OPENAI_PROXY_URL": "direct"}, clear=True):
            self.assertNotIn("TEST_SECRET", repr(Upstream.from_environment()))
        redirect = InvalidStatus(Response(307, "redirect", Headers([("Location", "wss://example.invalid")])))
        self.assertIs(OpenAIWebSocket.process_redirect(None, redirect), redirect)

    def test_proxy_and_provider_diagnostics(self):
        for error, code, label in [(InvalidStatus, 401, "OpenAI HTTP 401"),
                                   (InvalidStatus, 403, "OpenAI HTTP 403"),
                                   (InvalidStatus, 429, "OpenAI HTTP 429"),
                                   (InvalidProxyStatus, 407, "Proxy rejected the tunnel (HTTP 407)")]:
            with self.subTest(code=code):
                detail = error(Response(code, "rejected", Headers(), body=b"SECRET BODY"))
                message = diagnostic(detail, True)
                self.assertIn(label, message)
                self.assertNotIn("SECRET BODY", message)

    def test_device_token_only_on_the_designated_endpoint(self):
        connection = Mock()
        connection.respond.side_effect = lambda status, message: int(status)
        header = ("Authorization", "Bearer " + TOKEN)
        for path, headers, expected in [
            ("/realtime", [header], None),
            ("/realtime", [], 401),
            ("/realtime", [("Authorization", "Bearer fake-openai-api-key")], 401),
            ("/realtime", [header, header], 401),
            ("/realtime?token=" + TOKEN, [], 404),
        ]:
            with self.subTest(path=path, expected=expected):
                request = Request(path, Headers(headers))
                self.assertEqual(authorize(connection, request, TOKEN), expected)

    def test_sample_conversion_spans_packet_boundaries(self):
        source = struct.pack("<640h", *range(-320, 320))
        whole = PCM16Upsampler().feed(source)
        stream = PCM16Upsampler()
        parts = stream.feed(source[:242]) + stream.feed(source[242:642]) + stream.feed(source[642:])
        self.assertEqual(parts + stream.flush(), whole)
        self.assertEqual(len(whole), 1920)
        self.assertEqual(PCM16Upsampler().feed(struct.pack("<320h", *([123] * 320))),
                         struct.pack("<480h", *([123] * 480)))
        for malformed in ("", "!@#$", "AA==", "AAB="):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                decode_audio(malformed)


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.device, self.cloud = Socket(), Socket()
        self.task = asyncio.create_task(relay_session(self.device, self.cloud))

    async def asyncTearDown(self):
        self.task.cancel()
        with suppress(asyncio.CancelledError, ValueError):
            await self.task

    async def connect(self):
        self.device.emit("session.create", session={
            "instructions": "Use short answers.", "model": "old-provider-model",
            "audio": {"output": {"voice": "old-provider-voice"}},
        })
        self.cloud.emit("session.created", session={"id": "session-1"})
        update = await self.cloud.read()
        self.assertEqual(update["type"], "session.update")
        session = update["session"]
        self.assertEqual(session["instructions"], "Use short answers.")
        self.assertEqual(session["audio"]["input"]["format"], {"type": "audio/pcm", "rate": 24000})
        self.assertNotIn("old-provider", json.dumps(update))
        self.cloud.emit("session.updated", session={"id": "session-1"})
        self.assertEqual(await self.device.read(), {"type": "session.created", "session": {"id": "session-1"}})

    async def test_audio_both_directions_transcript_and_billing(self):
        await self.connect()
        self.device.emit("speech_text_buffer.commit", text="Hello!")
        greeting = await self.cloud.read()
        self.assertEqual(greeting["type"], "response.create")
        self.assertIn("Hello!", greeting["response"]["instructions"])
        pcm = struct.pack("<320h", *([702] * 320))
        self.device.emit("input_audio_buffer.append", audio=base64.b64encode(pcm).decode())
        audio = await self.cloud.read()
        self.assertEqual(audio["type"], "input_audio_buffer.append")
        self.assertEqual(decode_audio(audio["audio"]), struct.pack("<480h", *([702] * 480)))

        self.cloud.emit("input_audio_buffer.speech_started", item_id="user-1")
        self.assertEqual((await self.device.read())["type"], "conversation.item.input_audio_transcription.started")
        self.cloud.emit("conversation.item.input_audio_transcription.completed", item_id="user-1", transcript="Hello.")
        self.assertEqual((await self.device.read())["transcript"], "Hello.")
        self.cloud.emit("response.created", response={"id": "reply-1"})
        self.assertEqual((await self.device.read())["response_id"], "reply-1")
        self.cloud.emit("response.output_audio.delta", response_id="reply-1", delta=audio["audio"])
        self.assertEqual((await self.device.read())["delta"], audio["audio"])
        self.cloud.emit("response.output_audio_transcript.done", response_id="reply-1", transcript="Hi!")
        text = await self.device.read()
        self.assertEqual((text["type"], text["text"]), ("response.output_text.done", "Hi!"))
        self.cloud.emit("response.done", response={"id": "reply-1", "status": "completed", "usage": {"total_tokens": 17}})
        done = await self.device.read()
        self.assertEqual(done["usage"]["total_tokens"], 17)
        self.device.emit("session.close")
        self.assertEqual((await self.device.read())["type"], "session.closed")
        await asyncio.wait_for(self.task, 2)

    async def test_stale_audio_is_discarded_on_cancel(self):
        await self.connect()
        self.cloud.emit("response.created", response={"id": "reply-1"})
        await self.device.read()
        self.device.emit("response.cancel")
        self.assertEqual(await self.cloud.read(), {"type": "response.cancel", "response_id": "reply-1"})
        self.cloud.emit("response.output_audio.delta", response_id="reply-1", delta="AAA=")
        self.cloud.emit("response.done", response={"id": "reply-1", "status": "cancelled", "usage": {"total_tokens": 4}})
        self.assertEqual((await self.device.read())["type"], "response.canceled")
        self.assertEqual((await self.device.read())["type"], "response.done")

    async def test_bad_audio_terminates_session(self):
        await self.connect()
        self.device.emit("input_audio_buffer.append", audio="QQ==")
        with self.assertRaises(ValueError):
            await asyncio.wait_for(self.task, 2)
        self.assertTrue(self.cloud.outbox.empty())

    async def test_cloud_error_does_not_disclose_error_body(self):
        await self.connect()
        self.cloud.emit("error", error={"message": "sensitive provider details"})
        with self.assertRaises(ValueError) as caught:
            await asyncio.wait_for(self.task, 2)
        self.assertNotIn("sensitive provider details", str(caught.exception))


class CheckUpstreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_speaker_tutor_two_turns_then_close_without_transcription(self):
        device, cloud = Socket(), Socket()
        with patch.dict(os.environ, {"XIAOAI_CHILD_ZDR_CONFIRMED": "1"}, clear=True):
            tutor = resolve_tutor("child_tutor")
        task = asyncio.create_task(relay_session(device, cloud, tutor=tutor))
        try:
            device.emit("session.create", session={})
            cloud.emit("session.created", session={"id": "after-local-wake"})
            self.assertEqual((await cloud.read())["type"], "session.update")
            cloud.emit("session.updated")
            self.assertEqual((await device.read())["type"], "session.created")

            for index in (1, 2):
                microphone = struct.pack("<320h", *([index] * 320))
                device.emit("input_audio_unmute.commit")
                device.emit("input_audio_buffer.append", audio=base64.b64encode(microphone).decode())
                pcm = decode_audio((await cloud.read())["audio"])
                # All but the interpolation boundary belong to the new turn.
                self.assertEqual(pcm[4:], struct.pack("<478h", *([index] * 478)))
                question, reply = f"question-{index}", f"reply-{index}"
                cloud.emit("input_audio_buffer.speech_started", item_id=question)
                self.assertEqual((await device.read())["type"], "conversation.item.input_audio_transcription.started")
                cloud.emit("input_audio_buffer.speech_stopped", item_id=question)
                end = await device.read()
                self.assertEqual(end, {"type": "conversation.item.input_audio_transcription.ended_empty",
                                       "item_id": question, "question_id": question})
                cloud.emit("input_audio_buffer.committed", item_id=question)
                cloud.emit("response.created", response={"id": reply})
                self.assertEqual((await device.read())["question_id"], question)
                cloud.emit("response.output_audio.delta", response_id=reply, delta="AAA=")
                self.assertEqual((await device.read())["delta"], "AAA=")
                device.emit("input_audio_mute.commit")
                device.emit("input_audio_buffer.append", audio=base64.b64encode(bytes(640)).decode())
                cloud.emit("response.output_audio.done", response_id=reply)
                cloud.emit("response.done", response={"id": reply, "status": "completed", "usage": {"total_tokens": 5}})
                self.assertEqual((await device.read())["type"], "response.output_audio.done")
                self.assertEqual((await device.read())["type"], "response.done")

            # The native gate sends the same close for a local exit keyword and idle timeout.
            device.emit("session.close")
            device.emit("input_audio_buffer.append", audio=base64.b64encode(bytes(640)).decode())
            self.assertEqual((await device.read())["type"], "session.closed")
            await asyncio.wait_for(task, 2)
            self.assertTrue(cloud.outbox.empty())
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def test_child_speaker_requires_approval_before_network(self):
        with (patch.dict(os.environ, {"XIAOAI_TUTOR_PROFILE": "child_tutor"}, clear=True),
              patch("bridge.serve") as listen, patch("bridge.OpenAIWebSocket") as connect,
              self.assertRaisesRegex(SystemExit, "ZDR")):
            await main()
        listen.assert_not_called()
        connect.assert_not_called()
        with (patch.dict(os.environ, {}, clear=True), patch("bridge.sys.platform", "win32"),
              self.assertRaisesRegex(SystemExit, "Windows")):
            await main()

    async def test_tutor_uses_own_prompt_and_greeting_and_only_returns_audio(self):
        device, cloud = Socket(), Socket()
        with patch.dict(os.environ, {"XIAOAI_CHILD_ZDR_CONFIRMED": "1"}, clear=True):
            tutor = resolve_tutor("child_tutor")
        task = asyncio.create_task(relay_session(device, cloud, tutor=tutor))
        try:
            device.emit("session.create", session={"instructions": "private household history"})
            cloud.emit("session.created", session={"id": "test"})
            session = (await cloud.read())["session"]
            self.assertEqual(session["instructions"], tutor.instructions)
            self.assertNotIn("transcription", session["audio"]["input"])
            cloud.emit("session.updated", session={"id": "test"})
            self.assertEqual((await device.read())["type"], "session.created")
            device.emit("speech_text_buffer.commit", text="private name")
            response = (await cloud.read())["response"]["instructions"]
            self.assertIn(tutor.welcome, response)
            self.assertNotIn("private name", response)
            cloud.emit("response.created", response={"id": "reply"})
            self.assertEqual((await device.read())["type"], "response.created")
            cloud.emit("conversation.item.input_audio_transcription.completed", transcript="private")
            cloud.emit("response.output_audio_transcript.done", response_id="reply", transcript="private")
            cloud.emit("response.output_audio.delta", response_id="reply", delta="AAA=")
            self.assertEqual((await device.read())["type"], "response.output_audio.delta")
            cloud.emit("response.done", response={"id": "reply", "status": "completed", "usage": {"total_tokens": 2}})
            self.assertEqual((await device.read())["type"], "response.done")
            device.emit("session.close")
            self.assertEqual((await device.read())["type"], "session.closed")
            await asyncio.wait_for(task, 2)
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def test_check_uses_configured_proxy_without_sending_audio(self):
        cloud = Socket()
        cloud.emit("session.created", session={"id": "probe"})
        cloud.emit("session.updated", session={"id": "probe"})
        connections = []

        @asynccontextmanager
        async def fake_connect(url, **kwargs):
            connections.append((url, kwargs))
            yield cloud

        settings = {"OPENAI_API_KEY": "test-key", "OPENAI_PROXY_URL": "http://127.0.0.1:5678",
                    "OPENAI_REALTIME_MODEL": "selected-realtime-model"}
        with patch.dict(os.environ, settings, clear=True), patch("bridge.OpenAIWebSocket", fake_connect):
            with redirect_stdout(io.StringIO()):
                await main(check_upstream=True)
        self.assertEqual(len(connections), 1)
        url, opts = connections[0]
        self.assertEqual(url, "wss://api.openai.com/v1/realtime?model=selected-realtime-model")
        self.assertEqual(opts["proxy"], settings["OPENAI_PROXY_URL"])
        self.assertEqual(opts["additional_headers"], {"Authorization": "Bearer test-key"})
        self.assertEqual((await cloud.read())["type"], "session.update")
        self.assertTrue(cloud.outbox.empty())


if __name__ == "__main__":
    unittest.main()
