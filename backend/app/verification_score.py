"""VoiceAttend baseline scoring, based on the pinned Space audit."""

from dataclasses import dataclass
from uuid import UUID

import numpy as np

from .model import EMBEDDING_DIM, Embedding, ModelInferenceError


@dataclass(frozen=True)
class Decision:
    result: str
    claim_score: float
    margin: float
    reason: str


def decide(claim_score: float, margin: float) -> Decision:
    if claim_score < 0.20:
        return Decision("TOLAK", claim_score, margin, "BELOW_RETRY_THRESHOLD")
    if claim_score < 0.30:
        return Decision("ULANGI", claim_score, margin, "BELOW_ACCEPT_THRESHOLD")
    if margin < 0.05:
        return Decision("ULANGI", claim_score, margin, "COMPETITOR_TOO_CLOSE")
    return Decision("HADIR", claim_score, margin, "VOICE_MATCH")


def score_profiles(
    embedding: Embedding, student_id: UUID, profiles: list[tuple[UUID, list[float]]],
) -> Decision:
    try:
        claim_index = next(index for index, (sid, _) in enumerate(profiles) if sid == student_id)
        matrix = np.asarray([vector for _, vector in profiles], dtype=np.float64)
        query = np.asarray(embedding, dtype=np.float64)
    except (StopIteration, TypeError, ValueError):
        raise ModelInferenceError("Profil pembanding tidak valid.") from None
    if matrix.shape != (len(profiles), EMBEDDING_DIM) or query.shape != (EMBEDDING_DIM,):
        raise ModelInferenceError("Dimensi profil pembanding tidak valid.")
    norms = np.linalg.norm(matrix, axis=1)
    query_norm = np.linalg.norm(query)
    if not np.isfinite(norms).all() or not np.isfinite(query_norm) or np.any(norms <= 0) or query_norm <= 0:
        raise ModelInferenceError("Norma profil pembanding tidak valid.")

    scores = (matrix / norms[:, None]) @ (query / query_norm)
    claim = float(scores[claim_index])
    competitors = np.delete(scores, claim_index)
    margin = claim - float(competitors.max()) if competitors.size else 1.0
    return decide(claim, margin)
