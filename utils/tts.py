"""
Safe Audio / TTS Service
Generates audio with content-hashed caching and automatic storage cleanup.
"""

import os
import hashlib
import logging
from gtts import gTTS

logger = logging.getLogger(__name__)

AUDIO_DIR = os.path.join(os.path.dirname(__file__), "..", "static", "audio")
MAX_CACHED_FILES = 40


def _cleanup_old_audio_files():
    """Removes older cached audio files if limit is exceeded."""
    try:
        if not os.path.exists(AUDIO_DIR):
            return
        files = [
            os.path.join(AUDIO_DIR, f)
            for f in os.listdir(AUDIO_DIR)
            if f.endswith(".mp3")
        ]
        if len(files) > MAX_CACHED_FILES:
            # Sort by modification time ascending (oldest first)
            files.sort(key=lambda x: os.path.getmtime(x))
            for f in files[:-MAX_CACHED_FILES]:
                try:
                    os.remove(f)
                except Exception:
                    pass
    except Exception as e:
        logger.debug("Audio cleanup error: %s", e)


def get_or_create_tts(text: str, lang: str = "te") -> str:
    """
    Returns the relative URL path of the synthesized audio file.
    Uses MD5 hash of text and lang for instant cached retrieval.
    """
    if not text or not text.strip():
        return ""

    os.makedirs(AUDIO_DIR, exist_ok=True)
    _cleanup_old_audio_files()

    text_clean = text.strip()
    file_hash = hashlib.md5(f"{lang}_{text_clean}".encode("utf-8")).hexdigest()[:16]
    filename = f"{lang}_{file_hash}.mp3"
    filepath = os.path.join(AUDIO_DIR, filename)

    if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
        return f"static/audio/{filename}"

    try:
        # Generate with gTTS
        tts = gTTS(text=text_clean, lang=lang, slow=False)
        tts.save(filepath)
        return f"static/audio/{filename}"
    except Exception as e:
        logger.warning("gTTS audio generation error (%s): %s", lang, e)
        return ""
