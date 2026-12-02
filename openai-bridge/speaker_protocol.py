"""PCM helpers for the speaker's 16 kHz microphone and OpenAI's 24 kHz input."""

from array import array
import base64
import binascii
import sys


MAX_AUDIO_BYTES = 512 * 1024


def decode_audio(audio: str, expected_bytes: int | None = None) -> bytes:
    """Decode one base64 PCM16LE frame, rejecting malformed or oversized data."""
    if not isinstance(audio, str) or not audio or len(audio) % 4:
        raise ValueError("invalid audio base64 length")
    if len(audio) > 4 * ((MAX_AUDIO_BYTES + 2) // 3):
        raise ValueError("audio frame too large")
    try:
        pcm = base64.b64decode(audio, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("invalid audio base64") from exc
    if not pcm or len(pcm) % 2 or len(pcm) > MAX_AUDIO_BYTES:
        raise ValueError("invalid PCM16 frame size")
    if expected_bytes is not None and len(pcm) != expected_bytes:
        raise ValueError("unexpected PCM16 frame size")
    if base64.b64encode(pcm).decode("ascii") != audio:
        raise ValueError("noncanonical audio base64")
    return pcm


class PCM16Upsampler:
    """Stateful 3:2 linear interpolation for mono, 16-bit little-endian speech.

    One output sample of delay lets every 20 ms microphone frame produce
    exactly 20 ms of output without waiting for the next WebSocket message.
    """

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self._previous: int | None = None
        self._even_index = True

    def feed(self, pcm: bytes) -> bytes:
        if len(pcm) % 2:
            raise ValueError("incomplete PCM16 sample")
        samples = array("h")
        samples.frombytes(pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        result = array("h")
        previous = self._previous
        even_index = self._even_index
        for sample in samples:
            if previous is None:
                previous = sample
            if even_index:
                result.append((2 * previous + sample + 1) // 3)
                result.append(sample)
            else:
                result.append((previous + 2 * sample + 1) // 3)
            previous = sample
            even_index = not even_index
        self._previous = previous
        self._even_index = even_index
        if sys.byteorder != "little":
            result.byteswap()
        return result.tobytes()

    def flush(self) -> bytes:
        """End the stream. All pending output was already emitted by feed()."""
        self.reset()
        return b""
