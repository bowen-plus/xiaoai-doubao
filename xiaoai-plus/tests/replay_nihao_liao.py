"""Replay open-source synthetic Mandarin speech through the OH2P wake detector.

Run with sherpa-onnx==1.12.25, numpy, eSpeak NG (cmn), and the upstream KWS
model archive. No speaker, microphone, personal audio, or API key is used.
"""
import argparse
import hashlib
import json
import os
import subprocess
import tarfile
import tempfile
import wave
from pathlib import Path

import numpy as np
import sherpa_onnx


MODEL = "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20"
MODEL_SHA = "68447f4fbc67e70eee3a93961f36e81e98f47aef73ce7e7ca00885c6cd3616a6"
PREFIX = "epoch-13-avg-2-chunk-8-left-64"
MODEL_FILES = {
    "encoder": f"encoder-{PREFIX}.int8.onnx",
    "decoder": f"decoder-{PREFIX}.onnx",
    "joiner": f"joiner-{PREFIX}.int8.onnx",
    "tokens": "tokens.txt",
}
WAKE = "你好里奥"


def load_spotter(archive, keywords, tmp):
    with archive.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != MODEL_SHA:
            raise ValueError("KWS archive differs from the model pinned in setup/speaker.py")
    files = {}
    with tarfile.open(archive, "r:bz2") as tar:
        for key, name in MODEL_FILES.items():
            member = tar.getmember(f"{MODEL}/{name}")
            if not member.isfile():
                raise ValueError(f"Invalid KWS model member {name}")
            dest = tmp / name
            with tar.extractfile(member) as source:
                dest.write_bytes(source.read())
            files[key] = str(dest)

    # The speaker only includes non-exit phrases in its pre-wake stream.
    lines = [line.strip() for line in keywords.read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.lstrip().startswith(("#", ";")) and not line.endswith("@结束")]
    if not lines or any(line.rpartition("@")[2] != WAKE for line in lines):
        raise ValueError("The idle keyword set must contain only 你好里奥")
    known = {line.rsplit(" ", 1)[0] for line in (tmp / "tokens.txt").read_text(encoding="utf-8").splitlines()}
    for line in lines:
        phones = {token for token in line.split() if not token.startswith(("@", "#", ":"))}
        if not phones or phones - known:
            raise ValueError(f"Unknown model tokens {phones - known}")
    wake_file = tmp / "wake.txt"
    wake_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sherpa_onnx.KeywordSpotter(
        **files, keywords_file=str(wake_file), num_threads=2, sample_rate=16000,
        max_active_paths=8, keywords_score=3.0, keywords_threshold=0.10,
        num_trailing_blanks=0, provider="cpu",
    )


def synthetic_audio(phrase, rate, tmp):
    output = tmp / "mandarin.wav"
    subprocess.run(["espeak-ng", "-v", "cmn", "-s", str(rate), "-w", str(output), phrase], check=True)
    with wave.open(str(output), "rb") as f:
        if f.getsampwidth() != 2 or f.getnchannels() != 1:
            raise ValueError("Mandarin sample must be mono PCM16")
        samples = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype(np.float32) / 32768
        sr = f.getframerate()
    if len(samples) < sr // 4 or np.abs(samples).max() < 0.01:
        raise ValueError("Mandarin synthesizer produced no audible sample")
    # Present the same 16 kHz packets as a device microphone.
    target = np.arange(round(len(samples) * 16000 / sr)) * sr / 16000
    return np.interp(target, np.arange(len(samples)), samples).astype(np.float32)


def hits_for(spotter, samples):
    stream = spotter.create_stream()
    labels = []
    padded = np.pad(samples, (6400, 16000))
    for start in range(0, len(padded), 320):
        stream.accept_waveform(16000, padded[start:start + 320])
        while spotter.is_ready(stream):
            spotter.decode_stream(stream)
            label = spotter.get_result(stream)
            if label:
                labels.append(label)
                spotter.reset_stream(stream)
    return labels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--keywords", type=Path, default=Path(__file__).resolve().parents[1] /
                        "keywords" / "keywords_nihao_liao.txt")
    args = parser.parse_args()
    report = []
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        spotter = load_spotter(args.archive, args.keywords, tmp)
        report.append(("silence", "silence", hits_for(spotter, np.zeros(32000, dtype=np.float32))))
        for phrase, rates in [(WAKE, (115, 145, 175)), ("豆包豆包", (145,)), ("你好朋友", (145,))]:
            for rate in rates:
                audio = synthetic_audio(phrase, rate, tmp)
                report.append((phrase, str(rate), hits_for(spotter, audio)))
    counts = [row for row in report if row[0] == WAKE and WAKE in row[2]]
    print(json.dumps({"synthetic_positive_hits": len(counts), "synthetic_positive_trials": 3,
                      "rows": report}, ensure_ascii=False, indent=2))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            print("## OH2P keyword replay with synthetic adult Mandarin\n", file=f)
            print("| Synthesized text | Rate (words/min) | Recognized labels |\n|---|---:|---|", file=f)
            for phrase, rate, hits in report:
                print(f"| {phrase} | {rate} | {', '.join(hits) or 'none'} |", file=f)
            print("\nThis uses the pinned acoustic model. It does not test a physical microphone or a child's voice.", file=f)
    if report[0][2]:
        raise ValueError("The idle detector activated on digital silence")
    if not counts:
        print("::warning::No hit on this synthetic voice. Physical wake behavior is unverified.")
    if any(hits for phrase, _, hits in report if phrase not in (WAKE, "silence")):
        print("::warning::A negative synthetic phrase triggered the detector.")


if __name__ == "__main__":
    main()
