"""Decode local audio and apply VoiceAttend's shared quality checks."""

import asyncio
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

import numpy as np
from numpy.typing import NDArray

from .api import APIError

SAMPLE_RATE = 16_000
MAX_AUDIO_BYTES = 20_000_000
DECODE_SECONDS = 60
DECODE_TIMEOUT_SECONDS = 30
FRAME_SAMPLES = SAMPLE_RATE * 25 // 1000
DECODE_SLOTS = BoundedSemaphore(2)
FFMPEG_FORMATS = "wav,matroska,webm,ogg,mp3,mov,mp4,m4a,3gp,aac,flac"

Samples = NDArray[np.float32]


@dataclass(frozen=True)
class AudioQuality:
    accepted: bool
    duration_ms: int
    issues: list[str]


def audio_too_large() -> APIError:
    return APIError(413, "AUDIO_TOO_LARGE", "Ukuran unggahan audio melebihi batas.")


def unreadable_audio() -> APIError:
    return APIError(422, "AUDIO_UNREADABLE", "Audio tidak dapat dibaca.")


def decode_pcm(audio: bytes | bytearray) -> Samples:
    if len(audio) > MAX_AUDIO_BYTES:
        raise audio_too_large()
    if not audio:
        raise unreadable_audio()
    if not DECODE_SLOTS.acquire(blocking=False):
        raise APIError(503, "SERVICE_UNAVAILABLE", "Dekoder sedang sibuk.", retry_after=1)
    try:
        # The worker owns the temporary path until FFmpeg exits, even if the
        # awaiting request is cancelled. A seekable input also supports MP4.
        with TemporaryDirectory(prefix="voiceattend-audio-") as directory:
            input_path = Path(directory) / "audio"
            input_path.write_bytes(audio)
            result = subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
                    "-protocol_whitelist", "file,pipe", "-format_whitelist", FFMPEG_FORMATS,
                    "-t", str(DECODE_SECONDS), "-i", str(input_path),
                    "-map", "0:a:0", "-vn", "-sn", "-dn",
                    "-t", str(DECODE_SECONDS), "-ac", "1", "-ar", str(SAMPLE_RATE),
                    "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=DECODE_TIMEOUT_SECONDS,
                check=False,
            )
    except subprocess.TimeoutExpired:
        raise unreadable_audio() from None
    except OSError:
        raise APIError(503, "SERVICE_UNAVAILABLE", "Dekoder audio tidak tersedia.") from None
    finally:
        DECODE_SLOTS.release()

    if result.returncode != 0:
        if b"not on whitelist" in result.stderr.lower():
            raise APIError(415, "AUDIO_FORMAT_UNSUPPORTED", "Format audio tidak didukung.")
        raise unreadable_audio()

    output = result.stdout
    if not output or len(output) % 4 or len(output) > DECODE_SECONDS * SAMPLE_RATE * 4:
        raise unreadable_audio()
    samples = np.frombuffer(output, dtype="<f4").astype(np.float32, copy=False)
    if not np.isfinite(samples).all():
        raise unreadable_audio()
    return samples


def mean_square(samples: NDArray, axis: int | None = None):
    return np.mean(np.square(samples, dtype=np.float64), axis=axis)


def assess_quality(samples: Samples) -> AudioQuality:
    """Apply the audited energy-based checks to mono, 16 kHz float32 PCM."""
    if samples.ndim != 1 or not samples.size or not np.isfinite(samples).all():
        raise unreadable_audio()

    duration = samples.size / SAMPLE_RATE
    duration_ms = round(duration * 1000)
    if samples.size < FRAME_SAMPLES:
        return AudioQuality(False, duration_ms, ["DURATION_OUT_OF_RANGE"])

    issues = []
    if not 2 <= duration <= 30:
        issues.append("DURATION_OUT_OF_RANGE")
    if 20 * np.log10(np.sqrt(mean_square(samples)) + 1e-12) < -40:
        issues.append("VOLUME_TOO_LOW")
    if np.count_nonzero(np.abs(samples) >= 0.99) / samples.size > 0.01:
        issues.append("CLIPPING")

    frames = samples[: samples.size - samples.size % FRAME_SAMPLES].reshape(-1, FRAME_SAMPLES)
    levels = 10 * np.log10(mean_square(frames, axis=1) + 1e-12)
    low, high = np.percentile(levels, [10, 95])
    speech_seconds = np.count_nonzero(levels > max(high - 25, -50)) * FRAME_SAMPLES / SAMPLE_RATE
    energy_range = high - low
    if speech_seconds < 1:
        issues.append("SPEECH_TOO_SHORT")
    if energy_range < 12:
        issues.append("DYNAMIC_RANGE_LOW")

    return AudioQuality(not issues, duration_ms, issues)


def decode_and_check(audio: bytes | bytearray) -> tuple[Samples, AudioQuality]:
    samples = decode_pcm(audio)
    return samples, assess_quality(samples)


async def prepare_audio(audio: bytes | bytearray) -> tuple[Samples, AudioQuality]:
    # Windows SelectorEventLoop cannot run asyncio subprocesses. Keep decode
    # and NumPy work in a thread, with subprocess.run owning the child timeout.
    return await asyncio.to_thread(decode_and_check, audio)
