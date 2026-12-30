"""Language of a posting (ISO 639-1) via langdetect, deterministic."""

from __future__ import annotations

MIN_CHARS = 40


def detect_language(text: str) -> str:
    """ISO 639-1 code, or "" when the text is too short or undecidable."""
    from langdetect import DetectorFactory, detect
    from langdetect.lang_detect_exception import LangDetectException

    text = (text or "").strip()
    if len(text) < MIN_CHARS:
        return ""
    DetectorFactory.seed = 0
    try:
        code = detect(text)
    except LangDetectException:
        return ""
    return code.split("-")[0]  # zh-cn -> zh
