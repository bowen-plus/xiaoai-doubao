"""Bridge a XiaoAI V3 voice session to the OpenAI Realtime WebSocket API."""

import argparse
import asyncio
import base64
import hmac
import json
import logging
import os
import re
import ssl
import sys
from dataclasses import dataclass
from http import HTTPStatus
from urllib.parse import urlencode, urlsplit

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidProxy, InvalidProxyStatus, InvalidStatus, ProxyError
from websockets.uri import get_proxy, parse_uri

from speaker_protocol import PCM16Upsampler, decode_audio
from tutor import TutorAccessError, resolve_tutor

LOG = logging.getLogger("xiaoai.bridge")
ASR = "conversation.item.input_audio_transcription."
REALTIME_URL = "wss://api.openai.com/v1/realtime"


class OpenAIWebSocket(connect):
    def process_redirect(self, exc):
        # Keep the API key on the original endpoint even if a peer redirects.
        return exc


def upstream_proxy():
    value = os.environ.get("OPENAI_PROXY_URL", "").strip()
    if not value:
        value = "system" if sys.platform == "win32" else "direct"
    if value.lower() == "direct":
        return None
    if value.lower() == "system":
        # websockets uses urllib's Windows proxy settings, environment and bypass list.
        value = get_proxy(parse_uri(REALTIME_URL))
        if value is None:
            return None
    try:
        address = urlsplit(value)
        valid = (address.scheme in ("http", "https") and address.hostname
                 and address.port != 0 and address.path in ("", "/")
                 and not address.query and not address.fragment
                 and not any(char.isspace() for char in value))
    except ValueError:
        valid = False
    if not valid:
        raise SystemExit("Set OPENAI_PROXY_URL to system, direct or an HTTP(S) proxy listener address, "
                         "such as http://127.0.0.1:PORT.")
    return value


@dataclass(frozen=True, repr=False)
class Upstream:
    key: str
    model: str
    voice: str
    proxy: str | None

    @classmethod
    def from_environment(cls):
        key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not key:
            raise SystemExit("Set OPENAI_API_KEY to an OpenAI Platform project key.")
        return cls(key=key, model=os.environ.get("OPENAI_REALTIME_MODEL", "gpt-realtime-2.1-mini"),
                   voice=os.environ.get("OPENAI_REALTIME_VOICE", "marin"), proxy=upstream_proxy())

    def connect(self):
        uri = REALTIME_URL + "?" + urlencode({"model": self.model})
        return OpenAIWebSocket(uri, additional_headers={"Authorization": "Bearer " + self.key},
                               proxy=self.proxy, open_timeout=10, close_timeout=2,
                               compression=None, max_size=1024 * 1024)


class UpstreamError(ValueError):
    def __init__(self, event):
        error = event.get("error") or {}
        code = error.get("code") if isinstance(error, dict) else None
        # Only stable diagnostic codes are safe to expose in logs.
        known_codes = {"insufficient_quota", "invalid_api_key", "model_not_found",
                       "rate_limit_exceeded", "server_error", "invalid_request_error",
                       "unsupported_country_region_territory"}
        self.code = code if isinstance(code, str) and code in known_codes else "upstream_error"
        super().__init__(self.code)


async def receive(ws):
    raw = await ws.recv()
    if not isinstance(raw, str):
        raise ValueError("text frame required")
    event = json.loads(raw)
    if not isinstance(event, dict) or not isinstance(event.get("type"), str):
        raise ValueError("invalid realtime event")
    return event


async def send(ws, event):
    await ws.send(json.dumps(event, ensure_ascii=False, separators=(",", ":")))


def authorize(connection, request, token):
    if request.path != "/realtime":
        return connection.respond(HTTPStatus.NOT_FOUND, "Unknown endpoint\n")
    values = request.headers.get_all("Authorization")
    expected = ("Bearer " + token).encode("ascii")
    if len(values) != 1 or not hmac.compare_digest(values[0].encode("utf-8"), expected):
        return connection.respond(HTTPStatus.UNAUTHORIZED, "Device authentication required\n")
    return None


def session_update(create, voice, silence_ms, tutor=None):
    if create["type"] != "session.create":
        raise ValueError("expected session.create")
    # A previously configured speaker can send a household roster or memory.
    instructions = tutor.instructions if tutor else create.get("session", {}).get("instructions")
    if not isinstance(instructions, str) or len(instructions) > 60000:
        raise ValueError("invalid session instructions")
    pcm = {"type": "audio/pcm", "rate": 24000}
    audio = {
        "input": {
            "format": pcm,
            "turn_detection": {
                "type": "server_vad",
                "silence_duration_ms": silence_ms,
                "prefix_padding_ms": 300,
                "create_response": True,
                "interrupt_response": True,
            },
        },
        "output": {"format": pcm, "voice": voice},
    }
    if tutor is None:
        audio["input"]["transcription"] = {"model": "gpt-transcribe"}
    return {"type": "session.update", "session": {
        "type": "realtime", "instructions": instructions,
        "audio": audio, "output_modalities": ["audio"],
    }}


class Session:
    def __init__(self, speaker, upstream, silence_ms, tutor=None):
        self.speaker = speaker
        self.upstream = upstream
        self.resampler = PCM16Upsampler()
        self.silence_ms = silence_ms
        self.tutor = tutor
        self.buffered = False
        self.muted = False
        self.last_question = None
        self.response_id = None
        self.response_question = None
        self.cancelling = False
        self.settled = asyncio.Event()

    async def end_input(self):
        # The device can stop its audio clock (mute, or a local end-of-turn).
        # Provide enough *audio time* for server VAD to finish the utterance.
        # A raw commit racing an automatic VAD commit can create duplicates.
        if self.buffered:
            self.buffered = False
            silence = bytes(48 * (self.silence_ms + 100))
            await send(self.upstream, {"type": "input_audio_buffer.append",
                                       "audio": base64.b64encode(silence).decode("ascii")})
        self.resampler.reset()

    async def cancel(self):
        if self.response_id and not self.cancelling:
            self.cancelling = True
            await send(self.upstream, {"type": "response.cancel", "response_id": self.response_id})

    async def from_speaker(self):
        while True:
            if self.muted and self.buffered:
                try:
                    event = await asyncio.wait_for(receive(self.speaker), self.silence_ms / 1000)
                except asyncio.TimeoutError:
                    await self.end_input()
                    continue
            else:
                event = await receive(self.speaker)
            kind = event["type"]
            if kind == "session.close":
                if self.response_id:
                    await self.cancel()
                    try:
                        await asyncio.wait_for(self.settled.wait(), 1.0)
                    except asyncio.TimeoutError:
                        pass
                await send(self.speaker, {"type": "session.closed"})
                return
            if kind == "input_audio_buffer.append":
                pcm = decode_audio(event["audio"], expected_bytes=640)
                if self.muted:
                    continue
                pcm24 = self.resampler.feed(pcm)
                self.buffered = True
                await send(self.upstream, {"type": kind, "audio": base64.b64encode(pcm24).decode("ascii")})
            elif kind == "input_audio_mute.commit":
                self.muted = True
            elif kind == "input_audio_unmute.commit":
                self.muted = False
            elif kind == "input_audio_buffer.commit":
                await self.end_input()
            elif kind == "response.cancel":
                await self.cancel()
            elif kind == "speech_text_buffer.commit":
                text = self.tutor.welcome if self.tutor else event.get("text")
                if not isinstance(text, str) or not 0 < len(text) <= 8192:
                    raise ValueError("invalid greeting")
                await send(self.upstream, {"type": "response.create", "response": {
                    "instructions": "Say exactly this greeting aloud, then wait: " + json.dumps(text, ensure_ascii=False)
                }})
            else:
                raise ValueError("unsupported device event")

    async def from_upstream(self):
        while True:
            event = await receive(self.upstream)
            kind = event["type"]
            item = event.get("item_id")
            if kind == "input_audio_buffer.speech_started":
                self.last_question = item
                out = {"type": ASR + "started", "question_id": item, "item_id": item}
            elif kind == "input_audio_buffer.speech_stopped" and self.tutor:
                # The device pauses its idle timer on speech start. End the turn
                # even when the VAD segment yields no reply or transcript.
                out = {"type": ASR + "ended_empty", "question_id": item, "item_id": item}
            elif kind == "input_audio_buffer.committed":
                self.last_question = item
                continue
            elif kind.startswith(ASR):
                if self.tutor:
                    continue
                if kind not in {ASR + "delta", ASR + "completed", ASR + "failed"}:
                    continue
                out = {k: event[k] for k in ("type", "delta", "transcript", "item_id") if k in event}
                out["question_id"] = item
                if kind == ASR + "completed" and not event.get("transcript", "").strip():
                    out["type"] = ASR + "ended_empty"
            elif kind == "response.created":
                self.response_id = event["response"]["id"]
                self.response_question = self.last_question
                self.settled.clear()
                self.cancelling = False
                out = {"type": kind, "response_id": self.response_id}
            elif kind == "response.done":
                response = event["response"]
                rid = response["id"]
                if response.get("status") == "cancelled":
                    await send(self.speaker, {"type": "response.canceled", "response_id": rid,
                                              "question_id": self.response_question})
                out = {"type": kind, "response_id": rid, "usage": response.get("usage")}
            elif kind in {"response.output_audio.delta", "response.output_audio.done",
                          "response.output_audio_transcript.delta", "response.output_audio_transcript.done"}:
                if self.tutor and kind.startswith("response.output_audio_transcript."):
                    continue
                if event.get("response_id") != self.response_id:
                    continue
                if self.cancelling and kind != "response.output_audio.done":
                    continue
                out = {k: event[k] for k in ("type", "response_id", "item_id", "content_index", "delta") if k in event}
                if kind == "response.output_audio_transcript.delta":
                    out["type"] = "response.output_text.delta"
                elif kind == "response.output_audio_transcript.done":
                    out.update(type="response.output_text.done", text=event.get("transcript", ""))
            elif kind == "error":
                # VAD may finish a response just before a device cancel arrives.
                if event.get("error", {}).get("code") == "response_cancel_not_active":
                    continue
                raise UpstreamError(event)
            else:
                continue
            if event.get("event_id"):
                out["event_id"] = event["event_id"]
            if out.get("response_id") and self.response_question:
                out["question_id"] = self.response_question
            await send(self.speaker, out)
            if kind == "response.done":
                if rid == self.response_id:
                    self.response_id = None
                    self.response_question = None
                    self.cancelling = False
                    self.settled.set()
                if response.get("status") == "failed":
                    raise UpstreamError(response.get("status_details") or {})


async def configure_upstream(upstream, create, voice, silence_ms, tutor=None):
    created = await receive(upstream)
    if created["type"] == "error":
        raise UpstreamError(created)
    if created["type"] != "session.created":
        raise ValueError("upstream session unavailable")
    await send(upstream, session_update(create, voice, silence_ms, tutor))
    updated = await receive(upstream)
    if updated["type"] == "error":
        raise UpstreamError(updated)
    if updated["type"] != "session.updated":
        raise ValueError("upstream configuration rejected")
    return created["session"]["id"]


async def relay_session(speaker, upstream, *, voice="marin", silence_ms=1200, tutor=None):
    async def handshake():
        create = await receive(speaker)
        session_id = await configure_upstream(upstream, create, voice, silence_ms, tutor)
        await send(speaker, {"type": "session.created", "session": {"id": session_id}})

    await asyncio.wait_for(handshake(), 12)
    session = Session(speaker, upstream, silence_ms, tutor)
    tasks = [asyncio.create_task(session.from_speaker()), asyncio.create_task(session.from_upstream())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def diagnostic(exc, using_proxy):
    if isinstance(exc, InvalidProxyStatus):
        return f"Proxy rejected the tunnel (HTTP {exc.response.status_code}). Check the proxy port and authentication."
    if isinstance(exc, (ProxyError, InvalidProxy)):
        return "Proxy tunnel failed. Check OPENAI_PROXY_URL and the local HTTP proxy."
    if isinstance(exc, InvalidStatus):
        status = exc.response.status_code
        hint = {
            401: "Check OPENAI_API_KEY.",
            403: "Check your project permissions and supported service region.",
            429: "Check API quota, billing and rate limits.",
        }.get(status, "The upstream service rejected the WebSocket connection.")
        return f"OpenAI HTTP {status}. {hint}"
    if isinstance(exc, UpstreamError):
        return "OpenAI rejected the session (" + exc.code + "). Check the model, voice and project settings."
    if isinstance(exc, ssl.SSLError):
        return "TLS validation or negotiation failed. Check the computer's certificate trust store and system clock."
    if isinstance(exc, asyncio.TimeoutError):
        return "Timed out waiting for the proxy or OpenAI." if using_proxy else "Timed out waiting for OpenAI."
    if isinstance(exc, OSError):
        if using_proxy:
            return "Network connection failed. Check that the configured proxy is running and reachable."
        return "Network connection failed. Check DNS and access to api.openai.com."
    return "Unexpected upstream session failure (" + type(exc).__name__ + ")."


async def main(check_upstream=False):
    profile = os.environ.get("XIAOAI_TUTOR_PROFILE")
    tutor = None
    if check_upstream and (profile is not None or sys.platform == "win32"):
        # A configuration-only probe doesn't collect audio or require a child's session approval.
        tutor = resolve_tutor("parent_demo")
    elif profile is not None:
        try:
            tutor = resolve_tutor(profile)
        except TutorAccessError as exc:
            raise SystemExit(str(exc)) from None
    elif sys.platform == "win32":
        raise SystemExit("请通过 Windows 启动器选择「仅家长代说」或「儿童直接对话」后启动音箱。")
    settings = Upstream.from_environment()
    silence_ms = int(os.environ.get("BRIDGE_SILENCE_MS", "1200"))
    if not 150 <= silence_ms <= 5000:
        raise SystemExit("BRIDGE_SILENCE_MS must be between 150 and 5000")
    if check_upstream:
        try:
            async with settings.connect() as upstream:
                create = {"type": "session.create", "session": {"instructions": ""}}
                await asyncio.wait_for(configure_upstream(upstream, create, settings.voice, silence_ms, tutor), 12)
        except Exception as exc:
            raise SystemExit(diagnostic(exc, bool(settings.proxy))) from None
        input_text = "no input transcription" if tutor else "gpt-transcribe"
        print(f"OpenAI Realtime OK: {settings.model}, {settings.voice}, {input_text}. "
              "No audio sent or response requested.")
        return

    token = os.environ.get("BRIDGE_TOKEN", "")
    cert, private_key = os.environ.get("BRIDGE_CERT"), os.environ.get("BRIDGE_KEY")
    if not cert or not private_key or not re.fullmatch("[a-fA-F0-9]{64}", token):
        raise SystemExit("Set BRIDGE_CERT, BRIDGE_KEY and a 64-hex-character BRIDGE_TOKEN.")
    host = os.environ.get("BRIDGE_HOST", "127.0.0.1")
    port = int(os.environ.get("BRIDGE_PORT", "8765"))
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(cert, private_key)

    async def handle(speaker):
        try:
            async with settings.connect() as upstream:
                await relay_session(speaker, upstream, voice=settings.voice, silence_ms=silence_ms, tutor=tutor)
        except Exception as exc:
            LOG.warning("Session ended: %s", diagnostic(exc, bool(settings.proxy)))
            try:
                await send(speaker, {"type": "error", "error": {"message": "Voice bridge session unavailable"}})
            except ConnectionClosed:
                pass

    async with serve(handle, host, port, ssl=tls,
                     process_request=lambda conn, req: authorize(conn, req, token),
                     compression=None, max_size=1024 * 1024, close_timeout=2):
        LOG.info("Listening on %s:%d; model %s", host, port, settings.model)
        await asyncio.Future()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-upstream", action="store_true",
                        help="Verify OpenAI credentials, network and realtime session settings without generating audio")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(main(check_upstream=args.check_upstream))
    except KeyboardInterrupt:
        pass
