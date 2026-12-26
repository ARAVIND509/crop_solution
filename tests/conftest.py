"""Shared pytest fixtures for KisanAI Crop Solution test suite."""

from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UPLOADS_DIR = PROJECT_ROOT / "static" / "uploads"
AUDIO_DIR = PROJECT_ROOT / "static" / "audio"


@pytest.fixture
def client():
    """Flask test client with TESTING enabled, clean rate-limit state, and clean app import."""
    os.environ.setdefault("FLASK_ENV", "testing")
    import app as app_module

    app_module.app.config["TESTING"] = True
    app_module.app.config["RATE_LIMIT_ENABLED"] = False
    if hasattr(app_module, "reset_rate_limiter"):
        app_module.reset_rate_limiter()
    with app_module.app.test_client() as test_client:
        yield test_client
    app_module.app.config["RATE_LIMIT_ENABLED"] = True
    if hasattr(app_module, "reset_rate_limiter"):
        app_module.reset_rate_limiter()


@pytest.fixture
def valid_png_bytes() -> bytes:
    """Create a real in-memory 64x64 RGB PNG image (valid magic bytes)."""
    buf = io.BytesIO()
    img = Image.new("RGB", (64, 64), color=(34, 139, 34))
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def valid_jpeg_bytes() -> bytes:
    """Create a real in-memory 64x64 RGB JPEG image (valid magic bytes)."""
    buf = io.BytesIO()
    img = Image.new("RGB", (64, 64), color=(60, 120, 40))
    img.save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def fake_png_bytes() -> bytes:
    """Plain text masquerading as a PNG (invalid magic bytes)."""
    return b"this is plain text pretending to be a png image file"


@pytest.fixture
def corrupted_png_bytes() -> bytes:
    """Valid PNG header signature followed by truncated/corrupted body bytes."""
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x10\x00\x00\x00\x10\x08\x02\x00\x00\x00corrupt"


@pytest.fixture
def empty_bytes() -> bytes:
    """Zero-byte empty upload payload."""
    return b""


@pytest.fixture
def svg_bytes() -> bytes:
    """Minimal SVG payload (disallowed upload extension/type)."""
    return b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'


@pytest.fixture
def oversized_bytes() -> bytes:
    """Payload slightly larger than the 5 MB upload cap."""
    return b"\x00" * (5 * 1024 * 1024 + 1024)


@pytest.fixture
def existing_uploads() -> set[str]:
    """Snapshot files in static/uploads/ before a test (ignoring .gitkeep)."""
    if not UPLOADS_DIR.exists():
        return set()
    return {p.name for p in UPLOADS_DIR.iterdir() if p.is_file() and p.name != ".gitkeep"}
