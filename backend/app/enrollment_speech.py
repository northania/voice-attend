"""Server-owned enrollment prompts and experimental transcript matching."""

import re
import unicodedata

IDENTITY_START = "Nama saya"
IDENTITY_BRIDGE = "nomor induk mahasiswa saya"
COURSE = "Deep Learning"
COUNT_WORDS = ("satu", "dua", "tiga", "empat", "lima", "enam", "tujuh", "delapan", "sembilan", "sepuluh")
COUNT_ALIASES = {str(index): word for index, word in enumerate(COUNT_WORDS, start=1)}
PROMPTS = {
    "K01": f"{IDENTITY_START} {{name}}, {IDENTITY_BRIDGE} {{nim}}.",
    "K02": f"Saya mengikuti mata kuliah {COURSE} dan hadir di kelas hari ini.",
    "K03": ", ".join(COUNT_WORDS).capitalize() + ".",
}

# Experimental server policy. Calibrate with human speech before wider use.
MAX_WORD_ERROR_RATE = 0.20
MIN_ORDERED_COVERAGE = 0.85


def words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())


def word_scores(expected: list[str], observed: list[str]) -> tuple[float, float]:
    """Word edit rate and fraction of expected words matched in order."""
    edits = list(range(len(observed) + 1))
    common = [0] * (len(observed) + 1)
    for index, word in enumerate(expected, start=1):
        next_edits, next_common = [index], [0]
        for column, actual in enumerate(observed, start=1):
            same = word == actual
            next_edits.append(min(edits[column] + 1, next_edits[-1] + 1, edits[column - 1] + (not same)))
            next_common.append(common[column - 1] + 1 if same else max(common[column], next_common[-1]))
        edits, common = next_edits, next_common
    return edits[-1] / len(expected), common[-1] / len(expected)


def close_enough(expected: list[str], observed: list[str]) -> bool:
    error_rate, coverage = word_scores(expected, observed)
    return error_rate <= MAX_WORD_ERROR_RATE and coverage >= MIN_ORDERED_COVERAGE


def has_identity_frame(observed: list[str]) -> bool:
    start = words(IDENTITY_START)
    bridge = words(IDENTITY_BRIDGE)
    found_start = found_first_fill = found_bridge = False
    index = 0
    while index < len(observed):
        # A repeated guide phrase does not count as a spoken fill.
        if observed[index:index + len(start)] == start:
            found_start = True
            index += len(start)
            continue
        phrase = observed[index:index + len(bridge)]
        # Keep both boundary words and tolerate one substitution inside the bridge.
        if (len(phrase) == len(bridge) and phrase[0] == bridge[0] and phrase[-1] == bridge[-1]
                and sum(actual != expected for actual, expected in zip(phrase, bridge, strict=True)) <= 1):
            if found_start and not found_first_fill:
                return False
            found_bridge = found_start
            index += len(bridge)
            continue
        if found_bridge:
            return True
        if found_start:
            found_first_fill = True
        index += 1
    return False


def speech_issue(slot: str, transcript: str) -> str | None:
    observed = words(transcript)
    if not observed:
        return "SPEECH_EMPTY"
    if slot == "K01":
        return None if has_identity_frame(observed) else "SPEECH_TEXT_MISMATCH"
    if slot == "K03":
        count = tuple(COUNT_ALIASES.get(word, word) for word in observed)
        return None if count == COUNT_WORDS else "SPEECH_NUMBERS_MISMATCH"

    course = words(COURSE)
    mentions_course = any(observed[i:i + len(course)] == course for i in range(len(observed)))
    if mentions_course and close_enough(words(PROMPTS[slot]), observed):
        return None
    return "SPEECH_TEXT_MISMATCH"
