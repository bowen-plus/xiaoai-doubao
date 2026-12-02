"""Talk to OpenAI with the computer's default microphone and speakers."""

import asyncio
import base64
import os
import sys

from bridge import Upstream, UpstreamError, diagnostic, receive, send
from speaker_protocol import decode_audio
from tutor import TutorAccessError, resolve_tutor

RATE = 24000
MIN_FRAMES = RATE // 10
MAX_FRAMES = RATE * 60


class AudioError(Exception):
    pass


def command():
    """Nonblocking console input while recording and WebSocket heartbeats continue."""
    if os.name == "nt":
        import msvcrt
        while msvcrt.kbhit():
            char = msvcrt.getwch()
            if char in ("\x00", "\xe0"):
                msvcrt.getwch()  # Ignore the scan code for an extended key.
            elif char in ("\r", "\n"):
                return "enter"
            elif char.lower() == "q":
                return "quit"
    else:
        import select
        if select.select([sys.stdin], [], [], 0)[0]:
            line = sys.stdin.readline()
            if not line or line.strip().lower() == "q":
                return "quit"
            if not line.strip():
                return "enter"
    return None


def device_settings(sd, kind):
    info = sd.query_devices(kind=kind)
    options = dict(samplerate=RATE, channels=1, dtype="int16")
    if sd.query_hostapis(info["hostapi"])["name"] == "Windows WASAPI":
        options["extra_settings"] = sd.WasapiSettings(auto_convert=True)
    check = sd.check_input_settings if kind == "input" else sd.check_output_settings
    check(**options)
    return info["name"], options


async def configure(ws, voice, profile):
    async def expect(kind):
        event = await receive(ws)
        if event["type"] == "error":
            raise UpstreamError(event)
        if event["type"] != kind:
            raise RuntimeError("unexpected session event")

    await expect("session.created")
    pcm = {"type": "audio/pcm", "rate": RATE}
    await send(ws, {"type": "session.update", "session": {
        "type": "realtime", "output_modalities": ["audio"],
        "instructions": profile.instructions,
        "audio": {"input": {"format": pcm, "turn_detection": None},
                  "output": {"format": pcm, "voice": voice}},
    }})
    await expect("session.updated")


async def record(sd, settings):
    pcm = bytearray()
    with sd.RawInputStream(**settings) as microphone:
        print("正在录音。回车发送，Q 放弃并退出。最长 60 秒。", flush=True)
        deadline = asyncio.get_running_loop().time() + MAX_FRAMES / RATE
        while len(pcm) < 2 * MAX_FRAMES and asyncio.get_running_loop().time() < deadline:
            count = min(microphone.read_available, MAX_FRAMES - len(pcm) // 2)
            if count:
                data, overflow = microphone.read(count)
                if overflow:
                    raise AudioError("麦克风采集发生中断。请关闭占用声音设备的软件后重试。")
                pcm.extend(bytes(data))
            action = command()
            if action == "quit":
                return None
            if action == "enter":
                break
            await asyncio.sleep(0.02)
    return pcm


async def answer(ws, pcm, speaker):
    # Upload only a completed recording. No microphone is active during playback.
    for start in range(0, len(pcm), RATE):  # 0.5 s of mono PCM16 per event.
        encoded = base64.b64encode(pcm[start:start + RATE]).decode("ascii")
        await send(ws, {"type": "input_audio_buffer.append", "audio": encoded})
    await send(ws, {"type": "input_audio_buffer.commit"})
    await send(ws, {"type": "response.create"})
    played_audio = False
    while True:
        event = await asyncio.wait_for(receive(ws), 30)
        kind = event["type"]
        if kind == "error":
            raise UpstreamError(event)
        if kind == "response.output_audio.delta":
            data = decode_audio(event["delta"])
            await asyncio.to_thread(speaker.write, data)
            played_audio = True
        elif kind == "response.done":
            response = event["response"]
            if response.get("status") == "failed":
                raise UpstreamError(response.get("status_details") or {})
            if response.get("status") != "completed":
                raise AudioError("本次回答未完整生成，请重新连接后再试。")
            if not played_audio:
                raise AudioError("本次回答没有收到音频。请检查所选模型是否支持实时语音。")
            return


async def talk(sd, upstream, profile_name=None):
    profile = resolve_tutor(profile_name)
    print(profile.console_notice, flush=True)
    mic_name, mic = device_settings(sd, "input")
    speaker_name, speakers = device_settings(sd, "output")
    print(f"麦克风  {mic_name}\n播放设备  {speaker_name}")
    async with upstream.connect() as ws:
        await asyncio.wait_for(configure(ws, upstream.voice, profile), 15)
        while True:
            print("\n回车开始说话，Q 退出。", flush=True)
            action = None
            while action is None:
                action = command()
                if action is None:
                    await asyncio.sleep(0.05)
            if action == "quit":
                return
            pcm = await record(sd, mic)
            if pcm is None:
                return
            if len(pcm) < 2 * MIN_FRAMES or not any(pcm):
                print("没有录到有效语音。请检查默认麦克风后重试。")
                continue
            print("正在等待语音回答…", flush=True)
            with sd.RawOutputStream(**speakers) as output:
                await answer(ws, pcm, output)
            # An Enter pressed during playback must not start an unattended recording.
            while (pending := command()) is not None:
                if pending == "quit":
                    return


def main():
    try:
        import sounddevice as sd
    except (ImportError, OSError):
        raise SystemExit("缺少声音组件。请安装 requirements-pc.txt 后重试。") from None
    upstream = Upstream.from_environment()
    try:
        asyncio.run(talk(sd, upstream))
    except KeyboardInterrupt:
        pass
    except sd.PortAudioError as exc:
        raise SystemExit(f"声音设备未就绪（{exc}）。请检查 Windows 的默认输入/输出设备和麦克风隐私权限。") from None
    except (AudioError, TutorAccessError) as exc:
        raise SystemExit(str(exc)) from None
    except Exception as exc:
        raise SystemExit(diagnostic(exc, bool(upstream.proxy))) from None


if __name__ == "__main__":
    main()
