"""Local Whisper small with one job in flight per process."""

import asyncio
import logging

from .api import APIError
from .spoken_challenge import MODELS, WHISPER_VERSION, extract_code, load_transcriber

STT_PIPELINE = f"whisper-small-{WHISPER_VERSION}-id-mono16k-beam5-t0-six-digits-v1"
STARTUP_TIMEOUT = 120
INFERENCE_TIMEOUT = 30
logger = logging.getLogger(__name__)


def stt_unavailable() -> APIError:
    return APIError(503, "STT_UNAVAILABLE", "Pemeriksaan ucapan belum tersedia.", retry_after=2)


def stt_busy() -> APIError:
    return APIError(503, "STT_BUSY", "Pemeriksaan ucapan sedang digunakan.", retry_after=2)


class STTService:
    def __init__(self, device, cache_dir):
        self.device = device
        self.cache_dir = cache_dir
        self.status = "not_configured" if device is None else "loading"
        self._started = False
        self._transcribe = None
        self._job = None

    async def _run(self, work, *args, timeout):
        if self._job is not None and not self._job.done():
            raise stt_busy()
        self._job = asyncio.create_task(asyncio.to_thread(work, *args))

        def finished(job):
            # A timed out or cancelled HTTP request cannot interrupt Torch.
            # Keep the slot occupied until the worker returns and collect its exception.
            if not job.cancelled():
                job.exception()
            if self._job is job:
                self._job = None

        self._job.add_done_callback(finished)
        return await asyncio.wait_for(asyncio.shield(self._job), timeout)

    def _load(self):
        spec = MODELS["small"]
        return load_transcriber(self.cache_dir / spec.filename, self.device, spec, beam_size=5)

    async def initialize(self):
        if self.device is None or self._started:
            return
        self._started = True
        try:
            self._transcribe = await self._run(self._load, timeout=STARTUP_TIMEOUT)
        except Exception:
            self.status = "unavailable"
            logger.warning("Inisialisasi pemeriksaan ucapan belum berhasil.")
        else:
            self.status = "ready"

    async def transcribe(self, samples) -> str:
        if self.status != "ready":
            raise stt_unavailable()
        try:
            return await self._run(self._transcribe, samples, timeout=INFERENCE_TIMEOUT)
        except APIError:
            raise
        except Exception:
            # Never propagate the transcript or library exception to a response/log.
            raise stt_unavailable() from None

    async def code(self, samples) -> str | None:
        return extract_code(await self.transcribe(samples))
