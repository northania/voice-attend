"""Local inference with the pinned SpeechBrain ECAPA-TDNN model."""

import argparse
import asyncio
import logging
from pathlib import Path
from threading import Lock

import numpy as np
from numpy.typing import NDArray

from .api import APIError
from .audio import MAX_AUDIO_BYTES, Samples, prepare_audio
from .config import Settings

MODEL_ID = "speechbrain/spkrec-ecapa-voxceleb"
MODEL_REVISION = "0f99f2d0ebe89ac095bcc5903c4dd8f72b367286"
PIPELINE_VERSION = "ecapa-mono16k-f32-l2-v1"
EMBEDDING_DIM = 192
MODEL_FILES = [
    "hyperparams.yaml", "embedding_model.ckpt", "mean_var_norm_emb.ckpt",
    "classifier.ckpt", "label_encoder.txt",
]
logger = logging.getLogger(__name__)

Embedding = NDArray[np.float32]


class ModelUnavailable(RuntimeError):
    pass


class ModelInferenceError(RuntimeError):
    pass


def model_snapshot(cache_dir: Path, *, download: bool = False) -> Path:
    from huggingface_hub import snapshot_download

    snapshot = Path(snapshot_download(
        repo_id=MODEL_ID, revision=MODEL_REVISION, cache_dir=cache_dir,
        allow_patterns=MODEL_FILES, local_files_only=not download, token=False,
    ))
    if not all((snapshot / name).is_file() for name in MODEL_FILES):
        raise ModelUnavailable("Cache model belum lengkap.")
    return snapshot


def load_classifier(device: str, cache_dir: Path):
    import torch
    from speechbrain.inference.classifiers import EncoderClassifier
    from speechbrain.utils.fetching import FetchConfig, LocalStrategy

    if device.startswith("cuda") and not torch.cuda.is_available():
        raise ModelUnavailable("CUDA tidak tersedia.")
    source = model_snapshot(cache_dir).as_posix()
    classifier = EncoderClassifier.from_hparams(
        source=source,
        overrides={"pretrained_path": source},
        run_opts={"device": device},
        local_strategy=LocalStrategy.NO_LINK,
        fetch_config=FetchConfig(allow_network=False, revision=MODEL_REVISION),
    )
    classifier.eval()
    return torch, classifier


def normalize(vector: NDArray) -> Embedding:
    if vector.shape != (EMBEDDING_DIM,) or not np.isfinite(vector).all():
        raise ModelInferenceError("Embedding model tidak valid.")
    norm = np.linalg.norm(vector.astype(np.float64))
    if not np.isfinite(norm) or norm <= 0:
        raise ModelInferenceError("Norma embedding tidak valid.")
    return (vector / norm).astype(np.float32)


class ModelService:
    def __init__(self, device: str | None, cache_dir: Path):
        self.device = device
        self.cache_dir = cache_dir
        self.status = "not_checked"
        self._lock = Lock()
        self._backend = None

    async def initialize(self) -> None:
        if self.device is not None:
            await asyncio.to_thread(self._initialize)

    def _initialize(self) -> None:
        with self._lock:
            if self.status != "not_checked":
                return
            self.status = "loading"
            try:
                self._backend = load_classifier(self.device, self.cache_dir)
            except Exception as error:
                self.status = "unavailable"
                logger.warning("Inisialisasi model gagal (%s).", type(error).__name__)
            else:
                self.status = "ready"

    async def embedding(self, samples: Samples) -> Embedding:
        return await asyncio.to_thread(self._encode, (samples,))

    async def voiceprint(self, recordings: tuple[Samples, Samples, Samples]) -> Embedding:
        if len(recordings) != 3:
            raise ValueError("Voiceprint memerlukan tepat tiga rekaman.")
        return await asyncio.to_thread(self._encode, recordings)

    def _encode(self, recordings: tuple[Samples, ...]) -> Embedding:
        if not self._lock.acquire(blocking=False):
            raise ModelUnavailable("Model sedang sibuk.")
        try:
            if self._backend is None:
                raise ModelUnavailable("Model belum siap.")
            torch, classifier = self._backend
            embeddings = []
            try:
                with torch.inference_mode():
                    for samples in recordings:
                        if samples.dtype != np.float32 or samples.ndim != 1 or not samples.size:
                            raise ModelInferenceError("Sampel PCM tidak valid.")
                        if not np.isfinite(samples).all():
                            raise ModelInferenceError("Sampel PCM tidak valid.")
                        waveform = torch.tensor(samples).unsqueeze(0)
                        vector = classifier.encode_batch(waveform).reshape(-1).cpu().numpy()
                        embeddings.append(normalize(vector))
                if len(embeddings) == 1:
                    return embeddings[0]
                return normalize(np.mean(embeddings, axis=0, dtype=np.float64))
            except ModelInferenceError:
                raise
            except Exception:
                raise ModelInferenceError("Inferensi model gagal.") from None
        finally:
            self._lock.release()


async def check_embedding(settings: Settings, path: Path) -> None:
    with path.open("rb") as file:
        audio = file.read(MAX_AUDIO_BYTES + 1)
    samples, quality = await prepare_audio(audio)
    print("Kualitas diterima", quality.accepted, "durasi_ms", quality.duration_ms, "isu", quality.issues)
    if not quality.accepted:
        raise SystemExit("Gunakan audio yang lolos pemeriksaan kualitas.")
    service = ModelService(settings.model_device, settings.model_cache_dir)
    await service.initialize()
    print("Status model", service.status)
    vector = await service.embedding(samples)
    print("Dimensi", vector.size, "finite", bool(np.isfinite(vector).all()), "norma L2", round(float(np.linalg.norm(vector)), 6))


def main() -> None:
    parser = argparse.ArgumentParser(description="Siapkan atau uji model lokal VoiceAttend.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("download", help="Simpan revisi model yang dipin ke cache.")
    embedding = commands.add_parser("embedding", help="Uji embedding dari satu audio lokal.")
    embedding.add_argument("audio", type=Path)
    args = parser.parse_args()
    try:
        settings = Settings.load()
        if args.command == "download":
            model_snapshot(settings.model_cache_dir, download=True)
            print("Cache model siap", MODEL_REVISION)
        else:
            asyncio.run(check_embedding(settings, args.audio))
    except APIError as error:
        raise SystemExit(error.body["error_code"]) from None
    except Exception as error:
        raise SystemExit(f"Uji model gagal ({type(error).__name__}).") from None


if __name__ == "__main__":
    main()
