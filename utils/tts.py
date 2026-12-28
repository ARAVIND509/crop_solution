"""
Safe Audio / TTS Service
Generates bilingual (Telugu/English) MP3 audio with MD5 content-hashed caching,
thread-safe atomic temp-file writes, and automatic storage cleanup.
Never leaves 0-byte corrupt files on disk.
"""

import os
import hashlib
import logging
import tempfile
from gtts import gTTS

logger = logging.getLogger(__name__)

AUDIO_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "static", "audio"))
MAX_CACHED_FILES = 40
MAX_TEXT_LENGTH = 900
SUPPORTED_LANGS = ("te", "en")


def _cleanup_old_audio_files() -> None:
    """Removes stale temp/0-byte files and trims cached MP3s beyond MAX_CACHED_FILES."""
    try:
        if not os.path.exists(AUDIO_DIR):
            return
        mp3_files = []
        for name in os.listdir(AUDIO_DIR):
            path = os.path.join(AUDIO_DIR, name)
            if not os.path.isfile(path):
                continue
            if name.endswith(".tmp"):
                try:
                    os.remove(path)
                except OSError:
                    pass
                continue
            if name.endswith(".mp3"):
                try:
                    if os.path.getsize(path) == 0:
                        os.remove(path)
                    else:
                        mp3_files.append(path)
                except OSError:
                    pass

        if len(mp3_files) > MAX_CACHED_FILES:
            mp3_files.sort(key=lambda x: os.path.getmtime(x))
            for f in mp3_files[:-MAX_CACHED_FILES]:
                try:
                    os.remove(f)
                except OSError:
                    pass
    except Exception as e:
        logger.debug("Audio cleanup error: %s", e)


def get_or_create_tts(text: str, lang: str = "te") -> str:
    """
    Returns the relative URL path ('static/audio/<lang>_<hash>.mp3') of the
    synthesized audio file, or '' if TTS generation fails.
    Uses MD5 hash of lang + text for instant cached retrieval.
    Writes via a unique temp file and os.replace() so concurrent workers
    never collide and 0-byte corrupt files are never exposed.
    """
    if not text or not str(text).strip():
        return ""
    lang = str(lang).lower().strip()
    if lang not in SUPPORTED_LANGS:
        return ""

    os.makedirs(AUDIO_DIR, exist_ok=True)
    _cleanup_old_audio_files()

    text_clean = str(text).strip()[:MAX_TEXT_LENGTH]
    file_hash = hashlib.md5(f"{lang}:{text_clean}".encode("utf-8")).hexdigest()[:16]
    filename = f"{lang}_{file_hash}.mp3"
    filepath = os.path.join(AUDIO_DIR, filename)

    if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
        return f"static/audio/{filename}"

    # Remove stale 0-byte file if present
    if os.path.exists(filepath):
        try:
            os.remove(filepath)
        except OSError:
            pass

    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=f"{lang}_", suffix=".tmp", dir=AUDIO_DIR)
        os.close(fd)
        tts = gTTS(text=text_clean, lang=lang, slow=False)
        tts.save(tmp_path)
        if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
            os.replace(tmp_path, filepath)
            tmp_path = None
            return f"static/audio/{filename}"
    except Exception as e:
        logger.warning("gTTS audio generation error (%s): %s", lang, e)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return ""
