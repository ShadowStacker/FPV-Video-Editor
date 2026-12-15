"""
FPV DVR Stitcher - short animated clips: GIF, animated WebP or MP4, straight from the recording.

No enhancing or upscaling: the frames come from the original clips (cut parts skipped, like the
lossless export), optionally made smaller, at a lower frame rate, and with light grain reduction
(analog grain changes every pixel every frame, which is what makes GIFs of FPV footage huge).
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from dataclasses import asdict, dataclass, fields

import numpy as np

import dvr_core as dc
import frame as fr

FORMATS = {"gif": ".gif", "webp": ".webp", "mp4": ".mp4"}
APP_DATA = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.local/share"),
                        "FPV DVR Stitcher")


@dataclass
class ClipSettings:
    fmt: str = "gif"          # gif | webp | mp4
    width: int = 640          # longest side in pixels (0 = original size); vertical clips stay small too
    fps: float = 15.0         # 0 = original frame rate
    loop: bool = True         # play forever (GIF / WebP)
    grain: bool = False       # light grain reduction (much smaller files)
    squeeze: int = 30         # GIF only, gifsicle: 0 = lossless optimising, 30 = looks the same, 80 = smallest
    shape: str = "orig"       # output shape and framing, as in Enhance video (frame.FrameSettings)
    fill: str = "crop"
    crop_x: float = 0.5
    crop_y: float = 0.5
    fix: str = "auto"
    rot: int = 0


SQUEEZE = {30: "Smaller - looks the same (recommended)", 80: "Smallest - faint streaks in the grain",
           0: "Standard - no lossy squeezing"}


def gifsicle() -> str | None:
    """Gifsicle (bundled next to FFmpeg): shrinks GIFs after FFmpeg has made them."""
    try:
        return dc.find_tool("gifsicle")
    except FileNotFoundError:
        return None


_GIFSICLE_NEW: dict[str, bool] = {}


def _lossy_args(exe: str, level: int) -> list[str]:
    """gifsicle 1.96 changed how --lossy measures colour errors: the same number compresses much
    less. With --gamma=1 it works like before, but more strongly, so 1.96+ gets smaller numbers
    that give the same quality as 30 / 80 did in 1.94 (measured: same PSNR and file size)."""
    if not level:
        return []
    if exe not in _GIFSICLE_NEW:
        import re
        import subprocess
        try:
            out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20,
                                 **dc._popen_kwargs()).stdout
            m = re.search(r"(\d+)\.(\d+)", out)
            _GIFSICLE_NEW[exe] = bool(m) and (int(m.group(1)), int(m.group(2))) >= (1, 96)
        except Exception:
            _GIFSICLE_NEW[exe] = False
    if _GIFSICLE_NEW[exe]:
        return [f"--lossy={16 if level <= 30 else 40}", "--gamma=1"]
    return [f"--lossy={level}"]


def _squeeze(path: str, level: int, cancel=None) -> bool:
    """Optimise a GIF with gifsicle: -O3 (lossless: only redraws what changes between frames),
    plus --lossy=level, which lets LZW compression reuse runs of nearly-matching pixels. At 30
    the difference can't be seen on analog footage; files get 20-30% smaller. False if gifsicle
    isn't there (the GIF stays as FFmpeg made it)."""
    exe = gifsicle()
    if exe is None:
        return False
    import enhance as en
    tmp = path + ".squeeze.gif"
    try:
        en._run([exe, "-O3", *_lossy_args(exe, level), "--no-warnings", path, "-o", tmp],
                cancel, "Shrinking the GIF (gifsicle)")
        if os.path.exists(tmp) and 0 < os.path.getsize(tmp) < os.path.getsize(path):
            os.replace(tmp, path)
        return True
    except RuntimeError:
        return False                  # the FFmpeg GIF is fine as it is
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


DEFAULTS = {"gif": dict(width=640, fps=15.0), "webp": dict(width=640, fps=20.0), "mp4": dict(width=0, fps=0.0)}


def _file() -> str:
    return os.path.join(APP_DATA, "clip_settings.json")


def load_settings() -> ClipSettings:
    cs = ClipSettings()
    try:
        with open(_file(), encoding="utf-8") as fh:
            d = json.load(fh)
        for f in fields(cs):
            v = d.get(f.name)
            if isinstance(getattr(cs, f.name), float) and isinstance(v, int) and not isinstance(v, bool):
                v = float(v)
            if v is not None and isinstance(v, type(getattr(cs, f.name))):
                setattr(cs, f.name, v)
    except Exception:
        pass
    if cs.fmt not in FORMATS:
        cs.fmt = "gif"
    return cs


def save_settings(cs: ClipSettings) -> None:
    try:
        os.makedirs(APP_DATA, exist_ok=True)
        with open(_file(), "w", encoding="utf-8") as fh:
            json.dump(asdict(cs), fh, indent=1)
    except Exception:
        pass


def source_fps(s: dc.Session) -> float:
    return float(np.median([c.fps for c in s.clips])) if s.clips else 30.0


def frame_of(cs: ClipSettings) -> fr.FrameSettings:
    return fr.FrameSettings(cs.shape, cs.fill, cs.crop_x, cs.crop_y, cs.fix, cs.rot).clean()


def out_size(s: dc.Session, cs: ClipSettings) -> tuple[int, int]:
    """Size of the clip: the recording's own, or smaller so its longest side is cs.width."""
    fs = frame_of(cs)
    w, h = fr.frame_size(s, fs)
    if cs.width and max(w, h) > cs.width:
        w, h = fr.frame_size(s, fs, long=cs.width)
    return w, h


def kept_range(s: dc.Session, t0: float, t1: float) -> np.ndarray:
    """The frames that go into a clip: the range, without the parts that are cut."""
    return s.keep_mask() & (s.t >= t0) & (s.t < t1)


def clip_length(s: dc.Session, t0: float, t1: float) -> float:
    keep = kept_range(s, t0, t1)
    return float(s.play_durations(keep).sum())


def _filters(s: dc.Session, cs: ClipSettings) -> str:
    fps = cs.fps or source_fps(s)
    w, h = out_size(s, cs)
    fs = frame_of(cs)
    cw, ch = fr.content_in_frame(s, fs, w, h)
    c = s.clips[0]
    g = fr.geo_filters(s, fs)
    f = ["setpts=PTS-STARTPTS", f"fps={fps:.4f}"] + g
    if g or (cw, ch) != ((c.width or cw), (c.height or ch)):
        f.append(f"scale={cw}:{ch}:flags=lanczos")
    if cs.grain:   # after resizing (cheaper): smooth the grain so less changes from frame to frame
        f += ["nlmeans=s=3:p=5:r=7", "atadenoise=p=5:s=7:0a=0.05:0b=0.12"]
    return ",".join(f + fr.frame_filters(s, fs, w, h))


def _cmd(s: dc.Session, lst: str, cs: ClipSettings, out: str, start: float | None = None,
         length: float | None = None, out_seek: bool = False) -> list[str]:
    cmd = [dc.tool("ffmpeg"), "-y", "-v", "error", "-nostdin", "-progress", "pipe:1", "-nostats"]
    seek = []
    if start is not None:
        seek += ["-ss", f"{start:.3f}"]
    if length is not None:
        seek += ["-t", f"{length:.3f}"]
    if not out_seek:              # fast: seek in the input
        cmd += seek
    cmd += ["-f", "concat", "-safe", "0", "-i", lst]
    if out_seek:                  # decode from the start (files with very few keyframes)
        cmd += seek
    vf = _filters(s, cs)
    if cs.fmt == "gif":
        # two passes in one: the best 256-colour palette for this clip, then the clip in it
        graph = (f"[0:v:0]{vf},split[a][b];[a]palettegen=max_colors=256:stats_mode=diff[p];"
                 f"[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle[out]")
        return cmd + ["-filter_complex", graph, "-map", "[out]", "-loop", "0" if cs.loop else "-1", out]
    cmd += ["-map", "0:v:0", "-an", "-sn", "-dn"]
    if cs.fmt == "webp":
        return cmd + ["-vf", vf, "-c:v", "libwebp_anim", "-lossless", "0", "-quality", "75",
                      "-compression_level", "4", "-loop", "0" if cs.loop else "1", out]
    import enhance as en
    enc = en.pick_encoder("h264")
    args = en.encoder_args(enc, 22)
    if enc == "libopenh264":       # no quality setting: a bitrate that suits the picture size
        w, h = out_size(s, cs)
        args = ["-c:v", enc, "-b:v", f"{max(1.5, 7.0 * w * h / (1280 * 720)):.1f}M"]
    return cmd + ["-vf", vf + ",format=yuv420p", *args, "-movflags", "+faststart", out]


def export(s: dc.Session, out: str, t0: float, t1: float, cs: ClipSettings, progress=None,
           cancel: threading.Event | None = None) -> dict:
    """Make the clip. Returns {"path", "size" (bytes), "duration", "dims"}."""
    keep = kept_range(s, t0, t1)
    pieces = dc.build_pieces(s, keep)
    if not pieces:
        raise RuntimeError("Nothing to export: that range is all in cut parts.")
    tmp = dc._tmpdir_for(out)
    try:
        lst = os.path.join(tmp, "concat.txt")
        dur = dc.write_concat_list(pieces, lst, tmp, cancel)
        label = f"Making the {cs.fmt.upper()}..."
        dc._run_ffmpeg_progress(_cmd(s, lst, cs, out), dur,
                                (lambda f, m: progress(0.85 * f, m)) if progress and cs.fmt == "gif" else progress,
                                cancel, label)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not os.path.exists(out) or os.path.getsize(out) == 0:
        raise RuntimeError("FFmpeg did not write the file.")
    squeezed = False
    if cs.fmt == "gif":
        if progress:
            progress(0.88, "Shrinking the GIF (gifsicle)...")
        squeezed = _squeeze(out, cs.squeeze, cancel)
    return {"path": out, "size": os.path.getsize(out), "duration": dur, "dims": out_size(s, cs),
            "squeezed": squeezed}


def estimate(s: dc.Session, t0: float, t1: float, cs: ClipSettings, cancel=None) -> float | None:
    """Expected file size in bytes, from making up to 1.5 s of the middle of the clip for real
    (analog footage compresses so differently from clip to clip that a formula would be far off)."""
    keep = kept_range(s, t0, t1)
    pieces = dc.build_pieces(s, keep)
    if not pieces:
        return None
    work = tempfile.mkdtemp(prefix="fpv_clip_est_", dir=APP_DATA if os.path.isdir(APP_DATA) else None)
    try:
        lst = os.path.join(work, "concat.txt")
        dur = dc.write_concat_list(pieces, lst, work, cancel)
        sample = min(1.5, dur)
        start = max(0.0, dur / 2 - sample / 2)
        out = os.path.join(work, "sample" + FORMATS[cs.fmt])
        try:
            dc._run_ffmpeg_progress(_cmd(s, lst, cs, out, start, sample), sample, None, cancel, "")
            ok = os.path.exists(out) and os.path.getsize(out) > 4096
        except RuntimeError:
            if cancel is not None and cancel.is_set():
                raise
            ok = False
        if not ok:      # nothing came out: seeking failed (a file with very few keyframes)
            dc._run_ffmpeg_progress(_cmd(s, lst, cs, out, start, sample, out_seek=True), sample, None, cancel, "")
        if not os.path.exists(out) or os.path.getsize(out) == 0:
            return None
        if cs.fmt == "gif":
            _squeeze(out, cs.squeeze, cancel)
        return os.path.getsize(out) * dur / max(0.1, sample)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def fmt_bytes(n: float) -> str:
    if n >= 1e9:
        return f"{n / 1e9:.1f} GB"
    if n >= 1e6:
        return f"{n / 1e6:.1f} MB"
    return f"{max(1, round(n / 1e3))} KB"
