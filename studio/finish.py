"""finish.py - polish a finished clip (made in the Gemini app or anywhere else) and upload it PRIVATE.

    python finish.py --list                       # what is waiting in inbox/
    python finish.py --name toothbrush --dry-run  # polish + check, never upload
    python finish.py --name toothbrush --upload   # polish + check + private upload

What it does to a clip: scale to Full HD (keeping the shape), even out the loudness, add a short
"See you next time" end card, make a thumbnail, run quality checks, then upload as PRIVATE with
"made for kids" and the AI-content flag set. It never publishes anything.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

import kids

HERE = os.path.dirname(os.path.abspath(__file__))
INBOX = os.path.join(HERE, "inbox")
HISTORY = os.path.join(HERE, "history.json")
CARD_SECONDS = 2.5


def choose_format(w, h, seconds):
    """Portrait and up to 3 minutes -> a Short. Anything else -> a normal 16:9 video."""
    if h > w and seconds <= 180:
        return "short", kids.SHORT
    return "long", kids.LONG


def stream_info(path):
    out = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
         "-show_entries", "format=duration", "-of", "json", path]))
    v = next((s for s in out["streams"] if s["codec_type"] == "video"), None)
    has_audio = any(s["codec_type"] == "audio" for s in out["streams"])
    if not v:
        raise RuntimeError("no video stream in " + path)
    return int(v["width"]), int(v["height"]), float(out["format"]["duration"]), has_audio


def load_meta(name):
    p = os.path.join(INBOX, name + ".json")
    meta = json.load(open(p)) if os.path.exists(p) else {}
    meta.setdefault("title", name.replace("_", " ").replace("-", " ").title())
    meta.setdefault("description", "")
    meta.setdefault("tags", [])
    meta.setdefault("thumb_text", "WATCH ME")
    meta.setdefault("end_text", "See you next time!")
    return meta, os.path.exists(p)


def mean_volume(path):
    r = subprocess.run(["ffmpeg", "-i", path, "-af", "volumedetect", "-vn", "-f", "null", "-"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    for line in r.stderr.decode(errors="ignore").splitlines():
        if "mean_volume:" in line:
            try:
                return float(line.split("mean_volume:")[1].split("dB")[0])
            except ValueError:
                pass
    return None


def quality_problems(path, target):
    w, h, dur, has_audio = stream_info(path)
    problems = []
    if (w, h) != tuple(target):
        problems.append("wrong size %dx%d, expected %dx%d" % (w, h, *target))
    if not has_audio:
        problems.append("no audio")
    if dur < 8:
        problems.append("too short (%.1fs)" % dur)
    if os.path.getsize(path) < 200_000:
        problems.append("file is tiny")
    mv = mean_volume(path)
    if has_audio and mv is not None and mv < -45:
        problems.append("audio is nearly silent (%.0f dB)" % mv)
    return problems, dur


def polish(src, out_dir, meta, size):
    """Scale, level the sound, append an end card. Returns the finished file."""
    from PIL import Image, ImageEnhance
    w, h = size
    main = os.path.join(out_dir, "main.mp4")
    _, _, dur, has_audio = stream_info(src)
    vf = ("scale=%d:%d:force_original_aspect_ratio=decrease:flags=lanczos,"
          "pad=%d:%d:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=30,format=yuv420p" % (w, h, w, h))
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", src]
    if has_audio:
        cmd += ["-vf", vf, "-af", "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000"]
    else:                                                    # silent clip: add our own music
        music = kids.make_music(os.path.join(out_dir, "music.wav"), dur, 1234)
        cmd += ["-i", music, "-vf", vf, "-map", "0:v", "-map", "1:a", "-t", "%.2f" % dur,
                "-af", "volume=0.6,aresample=48000"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", main]
    kids.run(cmd)

    # end card: the last frame, dimmed, with the closing words on top
    last = os.path.join(out_dir, "last.png")
    kids.run(["ffmpeg", "-y", "-loglevel", "error", "-sseof", "-0.2", "-i", main,
              "-frames:v", "1", last])
    img = ImageEnhance.Brightness(Image.open(last).convert("RGB")).enhance(0.55)
    card_png = os.path.join(out_dir, "card_bg.png")
    img.save(card_png)
    txt = kids.overlay_png(meta["end_text"], size, os.path.join(out_dir, "card_txt.png"), 0)
    card = os.path.join(out_dir, "card.mp4")
    kids.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", "30",
              "-t", "%.2f" % CARD_SECONDS, "-i", card_png,
              "-loop", "1", "-framerate", "30", "-t", "%.2f" % CARD_SECONDS, "-i", txt,
              "-f", "lavfi", "-t", "%.2f" % CARD_SECONDS, "-i",
              "anullsrc=channel_layout=stereo:sample_rate=48000",
              "-filter_complex", "[0:v][1:v]overlay=0:0,fade=in:d=0.3,format=yuv420p[v]",
              "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
              "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", card])

    final = os.path.join(out_dir, "final.mp4")
    kids.run(["ffmpeg", "-y", "-loglevel", "error", "-i", main, "-i", card,
              "-filter_complex", "[0:v][0:a][1:v][1:a]concat=n=2:v=1:a=1[v][a]",
              "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
              "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
              final])
    return final, dur


def make_thumb(video, dur, text, size, out_dir):
    still = os.path.join(out_dir, "thumb_src.png")
    kids.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "%.2f" % (dur * 0.35), "-i", video,
              "-frames:v", "1", still])
    thumb = os.path.join(out_dir, "thumb.jpg")
    kids.thumbnail(still, text, size, thumb)
    return thumb


def already_done(name, history):
    return any(h.get("file") == name for h in history)


def finish(name, cfg, upload_it, force=False):
    src = os.path.join(INBOX, name + ".mp4")
    if not os.path.exists(src):
        raise SystemExit("STOPPED: inbox/%s.mp4 not found" % name)
    history = json.load(open(HISTORY)) if os.path.exists(HISTORY) else []
    if upload_it and already_done(name, history) and not force:
        raise SystemExit("STOPPED: '%s' was already uploaded (use --force to do it again)" % name)
    meta, has_meta = load_meta(name)
    if upload_it and not has_meta:
        raise SystemExit("STOPPED: inbox/%s.json is missing (title, description, tags). "
                         "Nothing was uploaded." % name)

    w, h, secs, _ = stream_info(src)
    fmt, size = choose_format(w, h, secs)
    out_dir = os.path.join(HERE, "output", "finish-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    print("[1/4] %s: %dx%d, %.1fs -> %s %dx%d" % (name, w, h, secs, fmt, *size))
    print("[2/4] Polish (scale, loudness, end card)")
    final, dur = polish(src, out_dir, meta, size)
    print("[3/4] Thumbnail + checks")
    thumb = make_thumb(final, dur, meta["thumb_text"], size, out_dir)
    problems, total = quality_problems(final, size)
    print("  length %.1fs, problems: %s" % (total, problems or "none"))
    if problems:
        raise SystemExit("STOPPED: quality check failed: " + "; ".join(problems) +
                         ". Nothing was uploaded.")
    print("VIDEO:", final)
    print("THUMB:", thumb)
    if not upload_it:
        print("[4/4] Not uploading (dry run)")
        return
    print("[4/4] Upload (%s)" % cfg["privacy"])
    kids.check_credentials()
    story = {"title": meta["title"], "description": meta["description"], "tags": meta["tags"]}
    vid = kids.upload(final, thumb, story, cfg, fmt)
    print("Uploaded: https://studio.youtube.com/video/%s/edit" % vid)
    history.append({"title": meta["title"], "kind": "clip", "id": vid, "file": name,
                    "date": time.strftime("%Y%m%d-%H%M%S"), "format": fmt,
                    "seconds": round(total, 1)})
    json.dump(history, open(HISTORY, "w"), indent=2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--name", help="clip name in inbox/ without .mp4")
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    cfg = kids.load_cfg()
    clips = sorted(f[:-4] for f in os.listdir(INBOX) if f.endswith(".mp4")) if os.path.isdir(INBOX) else []
    if a.list:
        print("\n".join(clips) or "inbox is empty")
        return
    name = a.name or (clips[0] if len(clips) == 1 else None)
    if not name:
        raise SystemExit("STOPPED: say which clip with --name (waiting: %s)" % (", ".join(clips) or "none"))
    finish(name, cfg, upload_it=a.upload and not a.dry_run, force=a.force)


if __name__ == "__main__":
    main()
