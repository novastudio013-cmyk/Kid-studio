"""Tests for finish.py. Run: python -m pytest studio/ -q"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import kids as K          # noqa: E402

spec = importlib.util.spec_from_file_location("finish", os.path.join(HERE, "finish.py"))
F = importlib.util.module_from_spec(spec)
spec.loader.exec_module(F)

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


@pytest.mark.parametrize("w,h,secs,want", [
    (1080, 1920, 40, "short"), (1280, 720, 30, "long"),
    (1080, 1920, 240, "long"), (1000, 1000, 20, "long")])
def test_choose_format(w, h, secs, want):
    assert F.choose_format(w, h, secs)[0] == want


def test_meta_defaults_when_no_json(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "INBOX", str(tmp_path))
    meta, has = F.load_meta("my_cute-clip")
    assert has is False and meta["title"] == "My Cute Clip" and meta["end_text"]


def test_meta_reads_json(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "INBOX", str(tmp_path))
    (tmp_path / "a.json").write_text(json.dumps({"title": "T", "tags": ["x"]}))
    meta, has = F.load_meta("a")
    assert has and meta["title"] == "T" and meta["tags"] == ["x"] and meta["thumb_text"]


def test_already_done():
    assert F.already_done("a", [{"file": "a"}]) and not F.already_done("b", [{"file": "a"}])


def test_upload_description_keeps_the_ai_disclosure():
    """Regression: operator precedence once dropped the footer whenever a description existed."""
    cfg = dict(K.DEFAULTS)
    body = K.build_upload_body({"title": "T", "description": "Hello", "tags": ["a"]}, cfg, "long")
    d = body["snippet"]["description"]
    assert d.startswith("Hello") and "AI-assisted" in d
    assert body["status"]["privacyStatus"] == "private"
    assert body["status"]["containsSyntheticMedia"] is True


@needs_ffmpeg
def test_polish_and_quality_check(tmp_path, monkeypatch):
    src = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=size=640x360:rate=24", "-f", "lavfi", "-i", "sine=frequency=300",
                    "-t", "10", "-pix_fmt", "yuv420p", "-shortest", str(src)], check=True)
    meta = {"end_text": "Bye!", "thumb_text": "HI"}
    size = K.LONG
    final, dur = F.polish(str(src), str(tmp_path), meta, size)
    problems, total = F.quality_problems(final, size)
    assert problems == [] and total > dur          # end card added
    thumb = F.make_thumb(final, total, "HI", size, str(tmp_path))
    assert os.path.getsize(thumb) > 1000


@needs_ffmpeg
def test_quality_check_catches_wrong_size(tmp_path):
    src = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc=size=640x360:rate=24", "-f", "lavfi", "-i", "sine=frequency=300",
                    "-t", "10", "-pix_fmt", "yuv420p", "-shortest", str(src)], check=True)
    problems, _ = F.quality_problems(str(src), K.LONG)
    assert any("wrong size" in p for p in problems)
