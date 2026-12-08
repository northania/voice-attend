"""Offline Whisper experiment for exactly six spoken Indonesian digits."""

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from unicodedata import category
from urllib.error import HTTPError
from urllib.request import urlopen

from .api import APIError
from .audio import MAX_AUDIO_BYTES, Samples, decode_pcm

WHISPER_VERSION = "20250625"
WEIGHTS_SHA256 = "9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794"
WEIGHTS_URL = f"https://openaipublic.azureedge.net/main/whisper/models/{WEIGHTS_SHA256}/small.pt"
DEFAULT_CACHE = Path.home() / ".cache" / "voiceattend" / "whisper-small"
PIPELINE = "whisper-small-id-mono16k-six-digits-v1"
CHUNK_SIZE = 1024 * 1024
DIGIT_WORDS = dict(zip("nol satu dua tiga empat lima enam tujuh delapan sembilan".split(), "0123456789"))
DIGIT_WORDS["kosong"] = "0"
NUMBER_MAGNITUDES = {"belas", "puluh", "ratus", "ribu", "juta", "miliar", "triliun",
                     "sebelas", "sepuluh", "seratus", "seribu", "sejuta", "semiliar", "setriliun"}
CODE = re.compile(r"[0-9]{6}")
DIGITS = re.compile(r"[0-9]+")
TOKENS = re.compile(r"[^\W_]+|[^\s]")
Transcriber = Callable[[Samples], str]


def extract_code(transcript: str) -> str | None:
    """Accept one contiguous run, with whitespace and punctuation as separators."""
    digits = ""
    run_ended = False
    for token in TOKENS.findall(transcript.casefold()):
        value = DIGIT_WORDS.get(token)
        if DIGITS.fullmatch(token):
            value = token
        if value is not None:
            if run_ended or len(digits) + len(value) > 6:
                return None
            digits += value
        elif token in NUMBER_MAGNITUDES or any(char.isnumeric() for char in token):
            return None
        elif not category(token[0]).startswith("P"):
            run_ended = bool(digits)
    return digits if len(digits) == 6 else None


def require_code(value: str) -> str:
    if not CODE.fullmatch(value):
        raise ValueError("Kode harus tepat enam digit ASCII, termasuk nol awal.")
    return value


def matches_code(observed: str | None, expected: str) -> bool:
    return observed == require_code(expected)


def checksum(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def download_weights(path: Path) -> None:
    """Fetch only the explicitly requested, pinned model into the STT cache."""
    if path.is_file() and checksum(path) == WEIGHTS_SHA256:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with urlopen(WEIGHTS_URL, timeout=30) as response, NamedTemporaryFile(
            dir=path.parent, suffix=".part", delete=False,
        ) as file:
            temporary = Path(file.name)
            digest = hashlib.sha256()
            received = 0
            while chunk := response.read(CHUNK_SIZE):
                received += len(chunk)
                if received > 512 * CHUNK_SIZE:
                    raise ValueError("Ukuran bobot melampaui batas unduhan.")
                digest.update(chunk)
                file.write(chunk)
        if digest.hexdigest() != WEIGHTS_SHA256:
            raise ValueError("SHA-256 bobot unduhan tidak cocok.")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_transcriber(weights: Path, device: str) -> Transcriber:
    if not weights.is_file():
        raise ValueError("Bobot belum tersedia. Jalankan subperintah download.")
    if checksum(weights) != WEIGHTS_SHA256:
        raise ValueError("SHA-256 bobot lokal tidak cocok. Jalankan subperintah download.")
    if version("openai-whisper") != WHISPER_VERSION:
        raise ValueError("Pasang versi Whisper dari requirements-stt.txt.")

    import torch
    import whisper

    cuda = device.startswith("cuda")
    if cuda and not torch.cuda.is_available():
        raise ValueError("CUDA tidak tersedia pada instalasi Torch ini.")
    # The verified file path keeps Whisper from fetching weights by model name.
    model = whisper.load_model(str(weights), device=device).eval()

    def transcribe(samples: Samples) -> str:
        with torch.inference_mode():
            result = model.transcribe(
                samples, language="id", task="transcribe", temperature=0.0,
                fp16=cuda, condition_on_previous_text=False, verbose=None,
            )
            if cuda:
                torch.cuda.synchronize(device=device)
        return result["text"].strip()

    return transcribe


@dataclass(frozen=True)
class ClipResult:
    transcript: str
    code: str | None
    decode_ms: float
    asr_ms: float
    clip_ms: float


def run_clip(path: Path, transcribe: Transcriber) -> ClipResult:
    started = perf_counter()
    with path.open("rb") as file:
        samples = decode_pcm(file.read(MAX_AUDIO_BYTES + 1))
    decoded = perf_counter()
    transcript = transcribe(samples)
    transcribed = perf_counter()
    code = extract_code(transcript)
    return ClipResult(
        transcript, code, (decoded - started) * 1000, (transcribed - decoded) * 1000,
        (perf_counter() - started) * 1000,
    )


@dataclass(frozen=True)
class Example:
    audio_path: Path
    spoken_code: str
    expected_code: str


def read_manifest(path: Path) -> list[Example]:
    examples = []
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = csv.DictReader(file)
        if rows.fieldnames != ["audio_path", "spoken_code", "expected_code"]:
            raise ValueError("Header manifest harus audio_path,spoken_code,expected_code.")
        for row in rows:
            audio, spoken, expected = (row[field] for field in rows.fieldnames)
            if None in row or not audio or spoken is None or expected is None:
                raise ValueError(f"Baris manifest {rows.line_num} tidak lengkap atau memiliki kolom tambahan.")
            try:
                examples.append(Example(path.parent / audio, require_code(spoken), require_code(expected)))
            except ValueError:
                raise ValueError(f"Kode pada baris manifest {rows.line_num} harus enam digit ASCII.") from None
    if not examples:
        raise ValueError("Manifest tidak berisi klip.")
    return examples


def latency_summary(values: list[float]) -> dict:
    if not values:
        return {"p50_ms": None, "p95_ms": None}
    ordered = sorted(values)
    return {
        f"p{percentile}_ms": round(ordered[math.ceil(len(ordered) * percentile / 100) - 1], 1)
        for percentile in (50, 95)
    }


def evaluate(examples: list[Example], transcribe: Transcriber) -> dict:
    totals = dict(exact_matches=0, true_accepts=0, false_accepts=0, true_rejects=0,
                  false_rejects=0, errors=0)
    timings = {"decode": [], "asr": [], "clip": []}
    error_rows = []
    for index, example in enumerate(examples, start=1):
        try:
            result = run_clip(example.audio_path, transcribe)
        except (APIError, OSError, RuntimeError, ValueError) as error:
            totals["errors"] += 1
            error_rows.append({"case": index, "error": error.body["error_code"] if isinstance(error, APIError)
                               else type(error).__name__})
            continue
        totals["exact_matches"] += matches_code(result.code, example.spoken_code)
        positive = matches_code(example.spoken_code, example.expected_code)
        accepted = matches_code(result.code, example.expected_code)
        if positive:
            totals["true_accepts" if accepted else "false_rejects"] += 1
        else:
            totals["false_accepts" if accepted else "true_rejects"] += 1
        timings["decode"].append(result.decode_ms)
        timings["asr"].append(result.asr_ms)
        timings["clip"].append(result.clip_ms)
    return {
        "total": len(examples), "processed": len(examples) - totals["errors"], **totals,
        "exact_code_rate": totals["exact_matches"] / len(examples),
        "latency": {name: latency_summary(values) for name, values in timings.items()},
        "error_cases": error_rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--device", default="cpu", help="cpu, cuda, atau cuda:N (default: cpu)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("download", help="Unduh bobot small yang dipatok, lalu verifikasi SHA-256.")
    single = commands.add_parser("transcribe", help="Transkripsi satu file lokal.")
    single.add_argument("audio", type=Path)
    batch = commands.add_parser("evaluate", help="Evaluasi klip berlabel dari manifest lokal.")
    batch.add_argument("manifest", type=Path)
    args = parser.parse_args(argv)
    if not re.fullmatch(r"cpu|cuda(?::[0-9]+)?", args.device):
        parser.error("--device harus cpu, cuda, atau cuda:N.")

    weights = args.cache_dir.expanduser() / "small.pt"
    report = {"pipeline": PIPELINE, "whisper_release": WHISPER_VERSION,
              "model": "small", "weights_sha256": WEIGHTS_SHA256}
    try:
        if args.command == "download":
            download_weights(weights)
            report["download"] = "verified"
        else:
            examples = read_manifest(args.manifest) if args.command == "evaluate" else None
            started = perf_counter()
            transcribe = load_transcriber(weights, args.device)
            report.update(device=args.device, model_load_ms=round((perf_counter() - started) * 1000, 1))
            if examples is None:
                result = run_clip(args.audio, transcribe)
                report.update(transcript=result.transcript, code=result.code,
                              decode_ms=round(result.decode_ms, 1), asr_ms=round(result.asr_ms, 1),
                              clip_ms=round(result.clip_ms, 1))
            else:
                report.update(evaluate(examples, transcribe))
    except APIError as error:
        print(error.body["message"], file=sys.stderr)
        return 1
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    except ImportError:
        print("Dependensi STT belum lengkap. Lihat docs/stt-experiment.md.", file=sys.stderr)
        return 1
    except (OSError, RuntimeError) as error:
        status = f"HTTP {error.code}" if isinstance(error, HTTPError) else type(error).__name__
        print(f"Operasi STT gagal ({status}).", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 1 if report.get("errors") else 0


if __name__ == "__main__":
    raise SystemExit(main())
