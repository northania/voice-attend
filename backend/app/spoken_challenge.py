"""Offline Whisper experiment for exactly six spoken Indonesian digits."""

import argparse
import csv
import hashlib
import json
import math
import os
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

import numpy as np

from .api import APIError
from .audio import MAX_AUDIO_BYTES, Samples, decode_pcm

WHISPER_VERSION = "20250625"
WHISPER_REVISION = "31243bad24cc746f07d4c8bfdd2d974872cb1803"
DEFAULT_CACHE = Path.home() / ".cache" / "voiceattend"
CHUNK_SIZE = 1024 * 1024
DIGIT_WORDS = dict(zip("nol satu dua tiga empat lima enam tujuh delapan sembilan".split(), "0123456789"))
DIGIT_WORDS["kosong"] = "0"
NUMBER_MAGNITUDES = {"belas", "puluh", "ratus", "ribu", "juta", "miliar", "triliun",
                     "sebelas", "sepuluh", "seratus", "seribu", "sejuta", "semiliar", "setriliun"}
CODE = re.compile(r"[0-9]{6}")
DIGITS = re.compile(r"[0-9]+")
TOKENS = re.compile(r"[^\W_]+|[^\s]")
Transcriber = Callable[[Samples], str]


@dataclass(frozen=True)
class ModelWeights:
    name: str
    sha256: str
    max_download_mib: int

    @property
    def filename(self) -> str:
        return f"{self.name}.pt"

    @property
    def url(self) -> str:
        return f"https://openaipublic.azureedge.net/main/whisper/models/{self.sha256}/{self.filename}"


MODELS = {
    weights.name: weights for weights in (
        ModelWeights("small", "9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794", 512),
        ModelWeights("medium", "345ae4da62f9b3d59415adc60127b97c714f32e89e936602e85993674d08dcb1", 2048),
    )
}
DECODING_BEAMS = {"greedy": None, "beam5": 5}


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


def download_weights(path: Path, spec: ModelWeights) -> None:
    """Fetch only the explicitly requested, pinned model into the STT cache."""
    if path.is_file() and checksum(path) == spec.sha256:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with urlopen(spec.url, timeout=30) as response, NamedTemporaryFile(
            dir=path.parent, suffix=".part", delete=False,
        ) as file:
            temporary = Path(file.name)
            digest = hashlib.sha256()
            received = 0
            while chunk := response.read(CHUNK_SIZE):
                received += len(chunk)
                if received > spec.max_download_mib * 1024 * 1024:
                    raise ValueError("Ukuran bobot melampaui batas unduhan.")
                digest.update(chunk)
                file.write(chunk)
        if digest.hexdigest() != spec.sha256:
            raise ValueError("SHA-256 bobot unduhan tidak cocok.")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_transcriber(weights: Path, device: str, spec: ModelWeights, *, beam_size: int | None = None) -> Transcriber:
    if not weights.is_file():
        raise ValueError("Bobot belum tersedia. Jalankan subperintah download.")
    if checksum(weights) != spec.sha256:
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
    beam_options = {} if beam_size is None else {"beam_size": beam_size}

    def transcribe(samples: Samples) -> str:
        writable_samples = np.array(samples, dtype=np.float32, order="C", copy=True)
        with torch.inference_mode():
            result = model.transcribe(
                writable_samples, language="id", task="transcribe", temperature=0.0,
                fp16=cuda, condition_on_previous_text=False, verbose=None, **beam_options,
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
    spoken_code: str | None
    expected_code: str
    case_type: str = "original"


def read_manifest(path: Path) -> list[Example]:
    examples = []
    fields = ["audio_path", "spoken_code", "expected_code"]
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = csv.DictReader(file)
        if rows.fieldnames not in (fields, fields + ["case_type"]):
            raise ValueError("Header manifest harus audio_path,spoken_code,expected_code[,case_type].")
        for row in rows:
            if None in row or None in row.values() or not row["audio_path"]:
                raise ValueError(f"Baris manifest {rows.line_num} tidak lengkap atau memiliki kolom tambahan.")
            case_type = row.get("case_type", "original")
            if case_type not in {"original", "derived", "regression"}:
                raise ValueError(f"Jenis kasus pada baris manifest {rows.line_num} tidak valid.")
            try:
                spoken = require_code(row["spoken_code"]) if row["spoken_code"] else None
                expected = require_code(row["expected_code"])
            except ValueError:
                raise ValueError(f"Kode pada baris manifest {rows.line_num} harus enam digit ASCII.") from None
            examples.append(Example((path.parent / row["audio_path"]).resolve(), spoken, expected, case_type))

    originals = {}
    for index, example in enumerate(examples, start=1):
        if example.case_type == "derived":
            continue
        if example.audio_path in originals:
            raise ValueError(f"Rekaman pada kasus {index} sudah tercatat sebagai rekaman utama atau regresi.")
        originals[example.audio_path] = example
    if not originals:
        raise ValueError("Manifest harus berisi rekaman original atau regression.")
    for index, example in enumerate(examples, start=1):
        if example.case_type != "derived":
            continue
        original = originals.get(example.audio_path)
        spoken = example.spoken_code
        if (original is None or original.case_type != "original" or spoken is None
                or original.spoken_code != spoken
                or sum(a != b for a, b in zip(spoken, example.expected_code, strict=True)) != 1):
            raise ValueError(f"Kasus turunan {index} perlu rekaman original berlabel sama dan challenge beda satu digit.")
    return examples


def latency_summary(values: list[float]) -> dict:
    if not values:
        return {"p50_ms": None, "p95_ms": None}
    ordered = sorted(values)
    return {
        f"p{percentile}_ms": round(ordered[math.ceil(len(ordered) * percentile / 100) - 1], 1)
        for percentile in (50, 95)
    }


def record_challenge(totals: dict, example: Example, code: str | None) -> bool:
    accepted = matches_code(code, example.expected_code)
    positive = example.spoken_code == example.expected_code
    if positive:
        totals["true_accepts" if accepted else "false_rejects"] += 1
    else:
        totals["false_accepts" if accepted else "true_rejects"] += 1
    return accepted


def evaluate(examples: list[Example], transcribe: Transcriber, *, details: list[dict] | None = None) -> dict:
    extraction = {
        kind: dict(digit_recordings=0, exact_matches=0, no_code_recordings=0,
                   no_code_rejected=0, no_code_extracted=0)
        for kind in ("original", "regression")
    }
    challenge = {
        kind: dict(true_accepts=0, false_rejects=0, true_rejects=0, false_accepts=0)
        for kind in ("original", "derived", "regression")
    }
    timings = {kind: {"decode": [], "asr": [], "clip": []} for kind in extraction}
    codes: dict[Path, str | None] = {}
    transcripts: dict[Path, str] = {}
    decisions: dict[int, bool] = {}
    technical_errors: dict[Path, str] = {}
    error_rows = []
    for index, example in enumerate(examples, start=1):
        if example.case_type == "derived":
            continue
        counts = extraction[example.case_type]
        counts["no_code_recordings" if example.spoken_code is None else "digit_recordings"] += 1
        try:
            result = run_clip(example.audio_path, transcribe)
        except (APIError, OSError, RuntimeError, ValueError) as error:
            error_code = error.body["error_code"] if isinstance(error, APIError) else type(error).__name__
            error_rows.append({"case": index, "error": error_code})
            if details is not None:
                technical_errors[example.audio_path] = error_code
            continue
        codes[example.audio_path] = result.code
        if example.spoken_code is None:
            counts["no_code_rejected" if result.code is None else "no_code_extracted"] += 1
        else:
            counts["exact_matches"] += result.code == example.spoken_code
        accepted = record_challenge(challenge[example.case_type], example, result.code)
        if details is not None:
            transcripts[example.audio_path] = result.transcript
            decisions[index] = accepted
        timings[example.case_type]["decode"].append(result.decode_ms)
        timings[example.case_type]["asr"].append(result.asr_ms)
        timings[example.case_type]["clip"].append(result.clip_ms)

    derived_cases = derived_skipped = 0
    for index, example in enumerate(examples, start=1):
        if example.case_type != "derived":
            continue
        derived_cases += 1
        if example.audio_path in codes:
            accepted = record_challenge(challenge["derived"], example, codes[example.audio_path])
            if details is not None:
                decisions[index] = accepted
        else:
            derived_skipped += 1

    if details is not None:
        for index, example in enumerate(examples, start=1):
            path = example.audio_path
            code = codes.get(path)
            accepted = decisions.get(index)
            details.append({
                "case": index,
                "case_type": example.case_type,
                "spoken_code": example.spoken_code,
                "expected_code": example.expected_code,
                "transcript": transcripts.get(path),
                "extracted_code": code,
                "extraction_match": code == example.spoken_code if path in codes else None,
                "challenge_decision": {True: "accepted", False: "rejected"}.get(accepted),
                "technical_error": technical_errors.get(path),
            })

    for counts in extraction.values():
        total = counts["digit_recordings"]
        counts["exact_code_rate"] = counts["exact_matches"] / total if total else None
    return {
        "total": len(examples), "recordings_processed": len(codes), "errors": len(error_rows),
        "extraction": extraction, "challenge": challenge,
        "derived_cases": derived_cases, "derived_skipped": derived_skipped,
        "latency": {
            kind: {name: latency_summary(values) for name, values in measurements.items()}
            for kind, measurements in timings.items()
        },
        "error_cases": error_rows,
    }


def details_path(output: Path) -> Path:
    output = output.expanduser()
    if output.exists() or output.is_symlink():
        raise ValueError("File laporan rinci sudah ada. Pilih nama file baru.")
    output = output.resolve()
    checkout = Path(__file__).resolve().parents[2]
    if output.is_relative_to(checkout):
        raise ValueError("Laporan rinci harus disimpan di luar checkout repository.")
    if not output.parent.is_dir():
        raise ValueError("Direktori laporan rinci belum ada.")
    return output


def write_details(output: Path, details: list[dict]) -> None:
    # Exclusive creation also protects files created while inference was running.
    try:
        descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ValueError("File laporan rinci sudah ada. Pilih nama file baru.") from None
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        json.dump(details, file, ensure_ascii=False, indent=2)
        file.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=MODELS, default="small", help="Model Whisper multilingual (default: small).")
    parser.add_argument("--decoding", choices=DECODING_BEAMS, default="greedy", help="beam5 tersedia untuk small.")
    parser.add_argument("--cache-dir", type=Path, help="Direktori bobot model terpilih.")
    parser.add_argument("--device", default="cpu", help="cpu, cuda, atau cuda:N (default: cpu)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("download", help="Unduh bobot model terpilih, lalu verifikasi SHA-256.")
    single = commands.add_parser("transcribe", help="Transkripsi satu file lokal.")
    single.add_argument("audio", type=Path)
    batch = commands.add_parser("evaluate", help="Evaluasi klip berlabel dari manifest lokal.")
    batch.add_argument("manifest", type=Path)
    batch.add_argument("--details-output", type=Path, help="File JSON baru di luar checkout repository.")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"cpu|cuda(?::[0-9]+)?", args.device):
        parser.error("--device harus cpu, cuda, atau cuda:N.")
    if args.decoding == "beam5" and args.model != "small":
        parser.error("--decoding beam5 hanya tersedia untuk --model small.")

    spec = MODELS[args.model]
    beam_size = DECODING_BEAMS[args.decoding]
    cache = args.cache_dir or DEFAULT_CACHE / f"whisper-{spec.name}"
    weights = cache.expanduser() / spec.filename
    report = {"pipeline": f"whisper-{spec.name}-id-mono16k-six-digits-v2",
              "whisper_release": WHISPER_VERSION, "whisper_revision": WHISPER_REVISION,
              "model": spec.name, "weights_sha256": spec.sha256,
              "decoding_profile": args.decoding, "beam_size": beam_size}
    try:
        if args.command == "download":
            download_weights(weights, spec)
            report["download"] = "verified"
        else:
            examples = read_manifest(args.manifest) if args.command == "evaluate" else None
            output = details_path(args.details_output) if args.command == "evaluate" and args.details_output else None
            started = perf_counter()
            transcribe = load_transcriber(weights, args.device, spec, beam_size=beam_size)
            report.update(device=args.device, model_load_ms=round((perf_counter() - started) * 1000, 1))
            if examples is None:
                result = run_clip(args.audio, transcribe)
                report.update(transcript=result.transcript, code=result.code,
                              decode_ms=round(result.decode_ms, 1), asr_ms=round(result.asr_ms, 1),
                              clip_ms=round(result.clip_ms, 1))
            else:
                details = [] if output is not None else None
                report.update(evaluate(examples, transcribe, details=details))
                if output is not None and details is not None:
                    write_details(output, details)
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
