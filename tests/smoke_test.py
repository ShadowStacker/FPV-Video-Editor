"""
End-to-end self-test for FPV DVR Stitcher.

Builds a fake DVR session the way an analog receiver records it (MJPEG .AVI,
640x480, 27.25 fps, 8 kHz mono audio, split into numbered clips) containing
static, flights with an OSD, a brief dropout, battery swaps, and a Betaflight-style
post-flight STATS screen before two of the three power-offs. Then it checks that:
  * the static and STATS screens are found at the right times and cut correctly,
  * chunked (parallel) analysis gives exactly the same result as one pass,
  * the exported video contains exactly the kept frames, byte-for-byte
    identical to the originals (no re-encoding),
  * MKV export gets one chapter per flight and the report is written,
  * the diagnostics zip is complete and its sample frames are exact copies,
  * editing (moving a cut, splitting, Keep/Cut, undo) and chapters (flights, your own,
    renamed, description text) work, and chapters reach MKV and MP4 exports,
  * "Enhance video" produces a video of the right size and length, replaces the
    broken frame planted in the fake footage, runs ONNX models (tiny stand-in models)
    (and, off Windows, that the AI path works with stand-in AI tools).

Needs ffmpeg + ffprobe (next to dvr_core.py, in ./ffmpeg, or on the PATH).
Run:  python tests/smoke_test.py [folder-to-keep-the-fake-clips-in]
"""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import numpy as np  # noqa: E402

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="dvr_appdata_")   # keep test runs out of real settings
import dvr_core as dc  # noqa: E402
import enhance as en  # noqa: E402

FPS = "109/4"   # 27.25 fps, like the real receiver
# (kind, seconds) laid end to end
PLAN = [("snow", 6), ("good", 10), ("snow", 1.5), ("good", 5), ("stats", 3), ("snow", 9),
        ("good", 8), ("snow", 6), ("good", 6), ("stats", 3), ("snow", 4)]
EXPECT_ACTIONS = ["cut", "keep", "cut", "keep", "cut", "cut", "keep", "cut", "keep", "cut", "cut"]
GLITCH_PART, GLITCH_FRAME = 6, 100   # one broken frame (blown-out streaks) planted in the third flight
FAILURES: list[str] = []


def check(cond: bool, what: str) -> None:
    print(("  ok    " if cond else "  FAIL  ") + what)
    if not cond:
        FAILURES.append(what)


def ff(*args: str, data: bytes | None = None) -> None:
    cmd = [dc.tool("ffmpeg"), "-v", "error", "-y"] + (["-nostdin"] if data is None else [])
    subprocess.run(cmd + list(args), check=True, input=data)


def osd_overlay(path: str, cells: dict, w: int = 640, h: int = 480) -> None:
    """Draw OSD-like text (white strokes with a black outline) into the given grid cells."""
    img = np.zeros((h, w, 4), np.uint8)
    cw, ch = w / 32, h / 18
    for (r, c), dense in cells.items():
        x0, y0 = int(c * cw), int(r * ch)
        rows = [0.25, 0.5, 0.75] if dense else [0.5]
        strokes = [(x0 + 3, y0 + int(ch * f), x0 + int(cw) - 3, y0 + int(ch * f) + 2) for f in rows]
        strokes.append((x0 + int(cw / 2) - 1, y0 + 4, x0 + int(cw / 2) + 1, y0 + int(ch) - 4))
        for xa, ya, xb, yb in strokes:
            img[max(0, ya - 2):yb + 2, max(0, xa - 2):xb + 2] = (0, 0, 0, 255)
        for xa, ya, xb, yb in strokes:
            img[ya:yb, xa:xb] = (255, 255, 255, 255)
    ff("-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-i", "-", "-frames:v", "1", path,
       data=img.tobytes())


def make_session(d: str) -> list[str]:
    # STATS screen: drawn after the layout of Betaflight's post-flight statistics
    t = np.frombuffer(bytes.fromhex(dc._STATS_TEMPLATE_HEX), np.uint8).reshape(18, 32).astype(float)
    osd_overlay(os.path.join(d, "stats.png"), {(r, c): t[r, c] >= 36 for r in range(18) for c in range(32)
                                               if t[r, c] > 18})
    # normal flight OSD: RSSI / battery / timer in the corners
    osd_overlay(os.path.join(d, "osd.png"), {(r, c): False for r in (15, 16) for c in (1, 2, 3, 4, 26, 27, 28, 29, 30)}
                | {(1, c): False for c in (27, 28, 29, 30)})
    parts = []
    for i, (kind, sec) in enumerate(PLAN):
        p = os.path.join(d, f"part{i:02d}.avi")
        if kind == "snow":   # harsh black/white grain, new every frame, no colour - like real static
            src = ["-f", "lavfi", "-i", f"color=c=0x808080:s=320x240:r={FPS},noise=c0s=100:c0f=t+u,"
                   "lutyuv=y='if(gt(val,128),235,16)':u=128:v=128,scale=640:480:flags=neighbor"]
        elif i == GLITCH_PART:   # flight with one broken frame: white with black streaks, no colour
            src = ["-f", "lavfi", "-i", f"testsrc2=s=640x480:r={FPS}",
                   "-i", os.path.join(d, "osd.png"),
                   "-f", "lavfi", "-i", f"color=c=white:s=640x480:r={FPS},noise=c0s=90:c0f=u+t,"
                   "lutyuv=y='if(lt(val,120),16,235)':u=128:v=128",
                   "-filter_complex", f"[0:v][1:v]overlay[a];[a][2:v]overlay=enable='eq(n,{GLITCH_FRAME})'"]
        else:                # moving, coloured picture with the flight OSD or the STATS screen on top
            src = ["-f", "lavfi", "-i", f"testsrc2=s=640x480:r={FPS}",
                   "-i", os.path.join(d, "stats.png" if kind == "stats" else "osd.png"),
                   "-filter_complex", "[0:v][1:v]overlay"]
        ff(*src, "-t", str(sec), "-pix_fmt", "yuvj420p", "-c:v", "mjpeg", "-q:v", "3", p)
        parts.append(p)
    lst = os.path.join(d, "parts.txt")
    with open(lst, "w", encoding="utf-8") as fh:
        for p in parts:
            fh.write(f"file '{p.replace(os.sep, '/')}'\n")
    clips = os.path.join(d, "clips")
    os.makedirs(clips)
    ff("-f", "concat", "-safe", "0", "-i", lst, "-f", "lavfi", "-i", "anoisesrc=r=8000:a=0.03",
       "-map", "0:v", "-map", "1:a", "-shortest", "-c:v", "copy", "-c:a", "pcm_s16le", "-ac", "1",
       "-f", "segment", "-segment_time", "12", "-reset_timestamps", "1",
       os.path.join(clips, "VID%05d.AVI"))
    ff("-f", "concat", "-safe", "0", "-i", lst, "-c:v", "copy", os.path.join(d, "single.avi"))
    return sorted((os.path.join(clips, f) for f in os.listdir(clips)), key=dc.natural_key)


def packet_hashes(path: str) -> list[str]:
    out = subprocess.run([dc.tool("ffmpeg"), "-v", "error", "-nostdin", "-i", path, "-map", "0:v:0",
                          "-c", "copy", "-f", "framemd5", "-"], capture_output=True, text=True, check=True).stdout
    return [ln.split(",")[-1].strip() for ln in out.splitlines() if ln and not ln.startswith("#")]


def probe(path: str) -> dict:
    out = subprocess.run([dc.tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,avg_frame_rate:format=duration", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    j = json.loads(out)
    st = j["streams"][0]
    a, b = st["avg_frame_rate"].split("/")
    return {"w": st["width"], "h": st["height"], "fps": float(a) / float(b), "dur": float(j["format"].get("duration") or 0)}


def tiny_models(d: str) -> str | None:
    """Stand-in ONNX models with the catalog's names: a 1x 'clean-up' (identity) and a 2x upscaler."""
    try:
        import onnx
        from onnx import TensorProto, helper
    except ImportError:
        return None
    root = os.path.join(d, "models")
    os.makedirs(root, exist_ok=True)
    inp = helper.make_tensor_value_info("input", TensorProto.FLOAT, [1, 3, None, None])
    out = helper.make_tensor_value_info("output", TensorProto.FLOAT, [1, 3, None, None])
    w = np.zeros((3, 3, 3, 3), np.float32)
    for c in range(3):
        w[c, c, 1, 1] = 1.0
    ident = helper.make_graph([helper.make_node("Conv", ["input", "w"], ["output"], pads=[1, 1, 1, 1])],
                              "clean", [inp], [out], [helper.make_tensor("w", TensorProto.FLOAT, w.shape, w.ravel())])
    up2 = helper.make_graph([helper.make_node("Resize", ["input", "", "scales"], ["output"], mode="nearest")],
                            "up2", [inp], [out],
                            [helper.make_tensor("scales", TensorProto.FLOAT, [4], [1, 1, 2, 2])])
    for g, mid in ((ident, "bleedout"), (ident, "dotzilla"), (up2, "vhs2hd")):
        m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 17)])
        m.ir_version = 8
        onnx.save(m, os.path.join(root, f"model-{mid}.onnx"))
    return root


def frame_jumps(path: str) -> np.ndarray:
    """Mean change from each frame to the next of a video (small grey frames)."""
    raw = subprocess.run([dc.tool("ffmpeg"), "-v", "error", "-nostdin", "-i", path, "-vf", "scale=64:48,format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    f = np.frombuffer(raw, np.uint8).reshape(-1, 48, 64).astype(np.float32)
    return np.abs(np.diff(f, axis=0)).mean(axis=(1, 2))


def fake_ai_tools(d: str) -> str:
    """Stand-ins with the same command lines as realesrgan-ncnn-vulkan / rife-ncnn-vulkan."""
    root = os.path.join(d, "fakeai")
    py = sys.executable
    for name, body in {
        "realesrgan": (
            "import sys, os, subprocess\n"
            "a = sys.argv[1:]; g = lambda k, v=None: a[a.index(k) + 1] if k in a else v\n"
            "i, o, sc, fmt = g('-i'), g('-o'), int(g('-s', '4')), g('-f', 'png')\n"
            "os.makedirs(o, exist_ok=True)\n"
            f"subprocess.run([{dc.tool('ffmpeg')!r}, '-v', 'error', '-y', '-start_number', '1', '-i',"
            " os.path.join(i, '%08d.jpg'), '-vf', f'scale=iw*{sc}:ih*{sc}', '-q:v', '2', '-start_number', '1',"
            " os.path.join(o, '%08d.' + fmt)], check=True)\n"),
        "rife": (
            "import sys, os, shutil\n"
            "a = sys.argv[1:]; g = lambda k, v=None: a[a.index(k) + 1] if k in a else v\n"
            "i, o, pat = g('-i'), g('-o'), g('-f', '%08d.png')\n"
            "src = sorted(os.listdir(i)); n = int(g('-n', str(2 * len(src))))\n"
            "os.makedirs(o, exist_ok=True)\n"
            "for k in range(n): shutil.copy(os.path.join(i, src[min(len(src) - 1, k * len(src) // n)]),"
            " os.path.join(o, pat % (k + 1)))\n"),
    }.items():
        for folder in ([os.path.join(root, name)] + ([os.path.join(root, "rife-new")] if name == "rife" else [])):
            _fake_tool(folder, name, body, py)
    return root


def _fake_tool(folder: str, name: str, body: str, py: str) -> None:
    for sub in ("models", en.RIFE_MODEL, en.RIFE_NEW_MODEL):
        os.makedirs(os.path.join(folder, sub), exist_ok=True)
    with open(os.path.join(folder, "impl.py"), "w") as fh:
        fh.write(body)
    exe = os.path.join(folder, en.AI_TOOLS[name])
    with open(exe, "w") as fh:
        fh.write(f"#!/bin/sh\nexec {py} {os.path.join(folder, 'impl.py')} \"$@\"\n")
    os.chmod(exe, 0o755)


def main() -> int:
    print(f"ffmpeg:  {dc.tool('ffmpeg')}\nffprobe: {dc.tool('ffprobe')}")
    with tempfile.TemporaryDirectory(prefix="dvr_smoke_") as d:
        print("Building fake DVR session...")
        files = make_session(d)
        print(f"  {len(files)} clips: " + ", ".join(os.path.basename(f) for f in files))
        if len(sys.argv) > 1:        # keep a copy of the fake clips (used to test the built .exe)
            os.makedirs(sys.argv[1], exist_ok=True)
            for f in files:
                shutil.copy2(f, sys.argv[1])

        print("Analysing...")
        s = dc.analyze_files(files)
        print(dc.summary_table(s))
        check(s.settings.min_cut == 1.0 and s.settings.pad == 0.0 and s.settings.snow_cover == 0.95
              and s.settings.trim_stats, "default settings: cut >1 s, keep 0.0 s, 95% snow, trim STATS")

        # ---- detection -----------------------------------------------------
        truth, t = [], 0.0
        for kind, sec in PLAN:
            truth.append((kind, t, t + sec))
            t += sec
        check(len(s.segments) == len(PLAN), f"{len(PLAN)} segments found (got {len(s.segments)})")
        if len(s.segments) == len(PLAN):
            for sg, (kind, t0, t1) in zip(s.segments, truth):
                want = {"snow": "nosignal", "good": "signal", "stats": "stats"}[kind]
                check(sg.kind == want and abs(sg.t0 - t0) < 0.25 and abs(sg.t1 - t1) < 0.25,
                      f"{want:8} {t0:5.1f}-{t1:5.1f}s detected as {sg.kind} {sg.t0:5.2f}-{sg.t1:5.2f}s")
            actions = [sg.action for sg in s.segments]
            check(actions == EXPECT_ACTIONS, f"keep/cut decisions {actions}")
            check(sum(1 for sg in s.segments if sg.kind == "signal" and "(continued)" not in sg.label) == 3,
                  "three flights (the 1.5 s dropout does not start a new flight)")
        check(not any(sg.warn for sg in s.segments), "no false crash warnings on clean power-offs")
        check(float((s.labels == dc.LABEL_WEAK).mean()) < 0.01, "colourful clean footage is not labelled weak")

        # ---- chunked analysis == one pass ----------------------------------
        single = os.path.join(d, "single.avi")
        old = dc.CHUNK_MIN_S
        dc.CHUNK_MIN_S = 10.0
        try:
            a = dc.analyze_files([single], chunking=False)
            b = dc.analyze_files([single], chunking=True, workers=3)
            nchunks = len(dc._chunks_for(b.clips[0], 3) or [])
        finally:
            dc.CHUNK_MIN_S = old
        same = all(np.array_equal(a.f[k], b.f[k], equal_nan=True) for k in a.f) and np.array_equal(a.osd, b.osd)
        check(nchunks >= 2 and same and np.array_equal(a.labels, b.labels),
              f"chunked analysis ({nchunks} chunks) identical to one pass")

        # ---- lossless export -------------------------------------------------
        keep = s.keep_mask()
        src = {f: packet_hashes(f) for f in files}
        expected = [src[s.clips[s.clip_idx[g]].path][s.frame_idx[g]] for g in range(s.n) if keep[g]]
        for ext in (".avi", ".mkv"):
            out = os.path.join(d, "stitched" + ext)
            print(f"Exporting {ext}...")
            dc.export_video(s, out)
            got = packet_hashes(out)
            check(got == expected, f"{ext}: {len(got)} frames, byte-identical to the {len(expected)} kept source frames")
        chap = subprocess.run([dc.tool("ffprobe"), "-v", "error", "-show_chapters", "-of", "csv=p=0",
                               os.path.join(d, "stitched.mkv")], capture_output=True, text=True).stdout
        check(len([c for c in chap.splitlines() if c.strip()]) == 3, "MKV has 3 flight chapters")
        txt = os.path.join(d, "stitched_chapters.txt")
        check(os.path.isfile(txt) and open(txt, encoding="utf-8").read().startswith("00:00 Flight 1"),
              "chapter list saved next to the video")

        # ---- editing by hand -------------------------------------------------
        print("Editing cuts and chapters...")
        before = [(g.kind, g.f0, g.f1, g.action) for g in s.segments]
        snap = dc.snapshot(s)
        t_orig = s.segments[1].t0
        t_new = dc.move_edge(s, 1, "start", t_orig + 1.0)
        check(t_new is not None and abs(t_new - (t_orig + 1.0)) < 0.04 and s.segments[0].f1 == s.segments[1].f0
              and abs(s.segments[0].t1 - s.segments[1].t0) < 1e-6, f"move a cut: flight 1 now starts at {t_new:.3f}s")
        lim = dc.edge_limits(s, 1, "start")
        dc.move_edge(s, 1, "start", -5.0)
        check(abs(s.segments[1].t0 - lim[0]) < 0.04 and s.segments[0].duration >= dc.MIN_PART_S - 0.04,
              "a cut can't be dragged past the part before it")
        dc.move_edge(s, 1, "start", t_orig)
        n0 = len(s.segments)
        mid = (s.segments[1].t0 + s.segments[1].t1) / 2
        check(dc.split_segment(s, 1, mid) and len(s.segments) == n0 + 1
              and "(continued)" in s.segments[2].label, "split a flight in two")
        check(s.segments[2].split and not s.segments[1].split, "a hand split is marked as yours")
        js = dc.snapshot(s)
        f_end = s.segments[2].f1
        check(dc.join_segments(s, 2) and len(s.segments) == n0 and s.segments[1].f1 == f_end
              and "(continued)" not in s.segments[1].label, "remove the split: the two halves join again")
        k_det = next(k for k in range(1, len(s.segments)) if s.segments[k].kind == "nosignal"
                     and s.segments[k - 1].kind == "signal")
        f_end = s.segments[k_det].f1
        check(dc.join_segments(s, k_det) and s.segments[k_det - 1].f1 == f_end
              and s.segments[k_det - 1].kind == "signal", "remove a detected cut: it joins the flight before it")
        check(not dc.join_segments(s, 0), "the recording's own start can't be removed")
        dc.restore(s, js)
        dc.toggle_segment(s, 2)
        keep2 = s.keep_mask()
        check(not keep2[s.segments[2].f0:s.segments[2].f1].any() and keep2[s.segments[1].f0:s.segments[1].f1].all(),
              "cut the second half of the split flight")
        c_cut = dc.add_chapter(s, (s.segments[2].t0 + s.segments[2].t1) / 2, "In a cut part")
        dc.add_chapter(s, s.segments[-4].t0 + 2.0, "Mine")
        s.flight_names[2] = "Second pack"
        cl = dc.chapter_list(s)
        names = [c["name"] for c in cl]
        check(cl[0]["out"] == 0.0 and names[0] == "Flight 1" and "Second pack" in names and "Mine" in names,
              f"chapter list {names}")
        moved = [c for c in cl if c["id"] == c_cut.id]
        check(bool(moved) and moved[0]["moved"], "a chapter in a cut part moves to the next kept moment")
        yt = dc.description_text(cl).splitlines()
        check(yt[0].startswith("00:00 ") and len(yt) == len(cl), f"description text: {yt}")
        check(any(not ok for ok, _ in dc.description_checks(cl)), "description checks flag short/moved chapters")
        out = os.path.join(d, "edited.mkv")
        dc.export_video(s, out)
        chap = subprocess.run([dc.tool("ffprobe"), "-v", "error", "-show_chapters", "-show_entries",
                               "chapter_tags=title", "-of", "csv=p=0", out], capture_output=True, text=True).stdout
        check("Second pack" in chap and "Mine" in chap, "renamed and added chapters are in the MKV")
        check(abs(probe(out)["dur"] - s.kept_duration()) < 0.1, "edited export has the edited length")
        dc.restore(s, snap)
        check([(g.kind, g.f0, g.f1, g.action) for g in s.segments] == before and not s.chapters, "undo restores everything")
        dc.toggle_segment(s, 3)
        dc.reset_edits(s)
        check([(g.kind, g.f0, g.f1, g.action) for g in s.segments] == before and not s.edited,
              "reset goes back to the detected cuts")
        t_o = s.session_to_out(s.segments[6].t0 + 1.0)
        check(abs(s.out_to_session(t_o) - (s.segments[6].t0 + 1.0)) < 0.04, "session <-> export time mapping")

        print("GIF / WebP / MP4 clips...")
        import clip
        f1, f2 = s.segments[1], s.segments[3]           # flight 1 and its continuation, a cut between
        t0, t1 = f1.t1 - 1.5, f2.t0 + 1.5               # the 1.5 s dropout in the middle is cut
        want = clip.clip_length(s, t0, t1)
        check(abs(want - 3.0) < 0.15, f"clip range skips the cut part ({want:.2f}s of {t1 - t0:.2f}s)")
        for fmt, width, fps in (("gif", 320, 10.0), ("webp", 320, 15.0), ("mp4", 0, 0.0)):
            cs = clip.ClipSettings(fmt, width, fps, True, fmt == "webp")
            est = clip.estimate(s, t0, t1, cs)
            r = clip.export(s, os.path.join(d, "clip." + fmt), t0, t1, cs)
            out = subprocess.run([dc.tool("ffprobe"), "-v", "error", "-count_frames", "-select_streams", "v:0",
                                  "-show_entries", "stream=width,height,nb_read_frames", "-of", "csv=p=0", r["path"]],
                                 capture_output=True, text=True).stdout.strip().split(",")
            w, h, n = (int(x) for x in out[:3])
            exp_n = round(want * (fps or 27.25))
            check((w, h) == ((320, 240) if width else (640, 480)) and abs(n - exp_n) <= 2
                  and est and 0.5 < est / r["size"] < 2.0,
                  f"{fmt}: {w}x{h}, {n} frames (expected about {exp_n}), {clip.fmt_bytes(r['size'])} "
                  f"(estimated {clip.fmt_bytes(est or 0)})")
        with open(os.path.join(d, "clip.gif"), "rb") as fh:
            check(b"NETSCAPE2.0" in fh.read(), "the GIF loops forever")
        if clip.gifsicle():
            sizes = {}
            for lv in (0, 30, 80):
                r = clip.export(s, os.path.join(d, f"sq{lv}.gif"), t0, t1, clip.ClipSettings("gif", 320, 10.0, True,
                                                                                         False, lv))
                sizes[lv] = r["size"]
            check(r["squeezed"] and sizes[30] < 0.9 * sizes[0] and sizes[80] < sizes[30],
                  f"gifsicle shrinks the GIF: {clip.fmt_bytes(sizes[0])} -> {clip.fmt_bytes(sizes[30])} (looks the same) "
                  f"-> {clip.fmt_bytes(sizes[80])} (smallest)")
        else:
            print("  skip  gifsicle not found (the GIF stays as FFmpeg makes it)")

        print("Writing report...")
        rep = dc.write_report(s, os.path.join(d, "stitched.avi"))
        check(os.path.isfile(rep) and os.path.getsize(rep) > 500, "signal-loss report written")

        print("Saving diagnostics...")
        dz = os.path.join(d, "diagnostics.zip")
        info = dc.save_diagnostics(s, dz)
        with zipfile.ZipFile(dz) as z:
            names = z.namelist()
            check(all(n in names for n in ("info.txt", "README.txt", "measurements.csv", "blocks.npy", "osd.npy")),
                  "diagnostics zip has info, measurements, block grid and OSD map")
            rows = z.read("measurements.csv").decode().splitlines()
            check(len(rows) == s.n + 1, f"measurements.csv has a row for every frame ({len(rows) - 1} of {s.n})")
            blocks = np.load(io.BytesIO(z.read("blocks.npy")))
            check(blocks.shape == (s.n, 48), f"blocks.npy shape {blocks.shape}")
            frames = [n for n in names if n.startswith("frames/")]
            check(len(frames) == info["frames"] and len(frames) >= 20, f"{len(frames)} sample frames saved")
            by_name = {os.path.splitext(os.path.basename(f))[0]: f for f in files}
            exact = 0
            for n in frames:
                stem = os.path.basename(n)[:-4]
                clip, fi = stem.rsplit("_", 2)[-2], int(stem.rsplit("_f", 1)[1])
                if hashlib.md5(z.read(n)).hexdigest() == src[by_name[clip]][fi]:
                    exact += 1
            check(exact == len(frames), f"sample frames byte-identical to the originals ({exact}/{len(frames)})")

        # ---- enhance video -------------------------------------------------
        print("Enhance (quick, no AI, parallel parts)...")
        es = en.EnhanceSettings()
        en.apply_preset(es, "quick")
        es.height = 1080                      # smaller than the default 1440p to keep the test quick
        check(es.overlap and es.all_cores and es.gpu_denoise and en.match_preset(es) == "quick",
              "Quick preset with all speed options on")
        e = en.estimate(s, es)
        check(e["total"] > 0 and e["frames"] > 0, f"time estimate works ({en.fmt_minutes(e['total'])})")
        r = en.enhance(s, os.path.join(d, "enhanced.mp4"), es)
        p = probe(r["path"])
        check(p["w"] == 1440 and p["h"] == 1080 and abs(p["dur"] - s.kept_duration()) < 0.2,
              f"enhanced video {p['w']}x{p['h']}, {p['dur']:.2f}s (kept {s.kept_duration():.2f}s) via {r['encoder']}, "
              f"{en.quick_parts(es, en.pick_encoder())} parts")
        chap = subprocess.run([dc.tool("ffprobe"), "-v", "error", "-show_chapters", "-of", "csv=p=0", r["path"]],
                              capture_output=True, text=True).stdout
        check(len([c for c in chap.splitlines() if c.strip()]) == 3, "enhanced MP4 has the 3 flight chapters")
        png = en.compare_frame(s, s.segments[1].t0 + 2, es)
        check(png[:8] == b"\x89PNG\r\n\x1a\n", "before/after comparison picture made")

        # ---- repair: the planted broken frame ------------------------------
        g0 = s.segments[GLITCH_PART]
        t_glitch = g0.t0 + GLITCH_FRAME / 27.25
        es_r = en.EnhanceSettings()
        en.apply_preset(es_r, "quick")
        es_r.height = 480
        for fix in (False, True):
            es_r.fix_broken = es_r.fix_lines = fix
            r = en.enhance(s, os.path.join(d, f"repair{int(fix)}.mp4"), es_r, t_range=(t_glitch - 2, t_glitch + 2))
            jumps = frame_jumps(r["path"])
            ratio = float(jumps.max() / (np.median(jumps) + 1e-6))
            if fix:
                check(r.get("replaced", 0) >= 1 and ratio < 4,
                      f"broken frame replaced ({r.get('replaced', 0)} frame(s); biggest jump {ratio:.1f}x normal)")
            else:
                check(ratio > 6, f"(without repair the broken frame stands out: {ratio:.1f}x normal)")

        import repair
        rng = np.random.default_rng(5)
        scene = (np.cumsum(np.cumsum(rng.normal(0, 1, (700, 1200, 3)), 0), 1) % 256).astype(np.uint8)
        frames = [scene[20 + 2 * i:380 + 2 * i, 30 + 7 * i:670 + 7 * i].copy() for i in range(5)]
        truth = frames[2].copy()
        frames[2][150:154] = 250                                          # a streak line
        lr = repair.LineRepair()
        outs = [f for fr in frames for f in lr.push(fr)] + lr.flush()
        e_fix = float(np.abs(outs[2].astype(int) - truth).mean())
        e_bad = float(np.abs(frames[2].astype(int) - truth).mean())
        check(len(outs) == 5 and lr.aligned_bands >= 1 and e_fix < 0.25 * e_bad,
              f"streak line rebuilt from the lined-up neighbouring frames (error {e_bad:.2f} -> {e_fix:.2f})")
        frames = [scene[20 + 2 * i:380 + 2 * i, 30 + 7 * i:670 + 7 * i].copy() for i in range(12)]
        truth = [f.copy() for f in frames]
        for k in range(3, 9):                                             # a line rolling down for 6 frames
            frames[k][100 + 4 * k:103 + 4 * k] = 15
        lr = repair.LineRepair()
        outs = [f for fr in frames for f in lr.push(fr)] + lr.flush()
        fixed = sum(float(np.abs(outs[k].astype(int) - truth[k]).mean()) < 0.5 * float(
            np.abs(frames[k].astype(int) - truth[k]).mean()) for k in range(3, 9))
        check(fixed == 6, f"a line lasting 6 frames is repaired in every frame ({fixed}/6)")
        frames = [scene[20 + 2 * i:380 + 2 * i, 30 + 7 * i:670 + 7 * i].copy() for i in range(8)]
        for f in frames:                                                  # OSD-like text fixed on screen
            f[300:310, 60:560] = np.where(np.arange(60, 560) % 4 < 2, 250, 10)[None, :, None]
        ref = [f.copy() for f in frames]
        lr = repair.LineRepair()
        outs = [f for fr in frames for f in lr.push(fr)] + lr.flush()
        check(all(np.array_equal(outs[k][300:310, 60:560], ref[k][300:310, 60:560]) for k in range(2, 8)),
              "something fixed on screen (like the OSD) is left alone")

        mdir = tiny_models(d)
        if mdir:
            os.environ["FPV_MODEL_DIR"] = mdir
            import models as mdl
            check(mdl.installed("bleedout") and mdl.installed("vhs2hd"), "stand-in ONNX models found")
            es_m = en.EnhanceSettings()
            en.apply_preset(es_m, "quick")
            es_m.cleanup, es_m.height = "bleedout", 480
            r = en.enhance(s, os.path.join(d, "clean.mp4"), es_m, t_range=(t_glitch - 2, t_glitch + 2))
            p = probe(r["path"])
            check(p["h"] == 480 and abs(p["dur"] - r["duration"]) < 0.15 and r.get("cleanup_device"),
                  f"clean-up model ({r.get('cleanup_device')}): {p['w']}x{p['h']}, {p['dur']:.2f}s")
            png = en.compare_frame(s, t_glitch - 1, es_m)
            check(png[:8] == b"\x89PNG\r\n\x1a\n", "comparison picture with the clean-up model")
            e = en.estimate(s, es_m)
            check(e["clean"] > 0, f"estimate includes the clean-up model ({en.fmt_minutes(e['clean'])})")
            es_m.cleanup = "dotzilla,bleedout"
            check(en.cleanups(es_m) == ["bleedout", "dotzilla"], "several clean-up models, run in the list's order")
            r = en.enhance(s, os.path.join(d, "clean2.mp4"), es_m, t_range=(t_glitch - 2, t_glitch + 2))
            p = probe(r["path"])
            check(abs(p["dur"] - r["duration"]) < 0.15, f"two clean-up models in a row: {p['dur']:.2f}s")
            from PIL import Image
            tiles = [en.compare_tile(s, t_glitch - 1, v) for v in (None, es_m, dataclasses.replace(es_m, cleanup=""))]
            sizes = {Image.open(io.BytesIO(t)).size for t in tiles}
            check(len(sizes) == 1 and next(iter(sizes))[0] == en.TILE_W, f"comparison tiles all the same size {sizes}")
        else:
            print("  skip  ONNX model tests (pip install onnx to run them)")

        es_k = en.EnhanceSettings()
        en.apply_preset(es_k, "balanced")
        es_k.keep_size, es_k.cleanup, es_k.sharpen = True, "", 1
        r = en.enhance(s, os.path.join(d, "keep_size.mp4"), es_k, t_range=(t_glitch - 2, t_glitch + 2))
        p = probe(r["path"])
        check((p["w"], p["h"]) == (640, 480) and abs(p["dur"] - r["duration"]) < 0.15,
              f"No upscaling keeps the original size: {p['w']}x{p['h']} (AI add-on not needed)")
        check("crashed" in en.exit_text(-1073741819) and "crashed" in en.exit_text(0xC0000005),
              f"crash exit codes are explained ({en.exit_text(0xC0000005)})")
        back = en.settings_from_dict(en.settings_dict(es))
        check(back == es, "enhance settings survive saving and loading")

        if en.gpu_denoise_works():
            es.denoise = 3
            t0 = s.segments[1].t0 + 1
            r = en.enhance(s, os.path.join(d, "enhanced_gpudn.mp4"), es, t_range=(t0, t0 + 3))
            p = probe(r["path"])
            check(r["gpu_denoise"] and abs(p["dur"] - 3) < 0.15, f"graphics-card denoise: {p['dur']:.2f}s")
        else:
            print("  skip  graphics-card denoise (no Vulkan device here; the processor is used instead)")

        if os.name != "nt":
            print("Enhance (AI upscale + 60 fps, stand-in AI tools)...")
            os.environ["FPV_AI_DIR"] = fake_ai_tools(d)
            old_chunk, en.CHUNK_FRAMES = en.CHUNK_FRAMES, 90     # several batches, so the overlap is exercised
            t0 = s.segments[1].t0 + 1
            for name, kw in (("overlapping", {}), ("one step at a time", {"overlap": False, "all_cores": False}),
                             ("AI at 1080p, Best", {"ai_res": "1080", "preset": "best"})):
                es = en.EnhanceSettings()
                en.apply_preset(es, kw.pop("preset", "balanced"))
                es.fps60, es.height = True, 1440
                for k, v in kw.items():
                    setattr(es, k, v)
                r = en.enhance(s, os.path.join(d, "enhanced_ai.mp4"), es, t_range=(t0, t0 + 25))
                p = probe(r["path"])
                want = r["duration"]
                check(p["w"] == 1920 and p["h"] == 1440 and abs(p["fps"] - 60) < 0.01 and abs(p["dur"] - want) < 0.15,
                      f"AI path ({name}): {p['w']}x{p['h']} at {p['fps']:.0f} fps, {p['dur']:.2f}s of {want:.2f}s")
            one = os.path.join(d, "rife1")
            os.makedirs(one, exist_ok=True)
            shutil.copy(os.path.join(d, "stats.png"), os.path.join(one, "00000001.jpg"))
            en._interpolate(one, os.path.join(d, "rife1_out"), 3, False)
            check(sorted(os.listdir(os.path.join(d, "rife1_out"))) == ["00000001.jpg", "00000002.jpg", "00000003.jpg"],
                  "a one-frame batch never goes to RIFE (it crashes on one picture)")
            check(en.rife_tool("new")[2] == "RIFE 4.26" and en.rife_tool("classic")[2] == "RIFE 4.6",
                  "60 fps model: RIFE 4.26, or 4.6 when chosen")
            two = os.path.join(d, "rife2")
            os.makedirs(two, exist_ok=True)
            for k in (1, 2):
                shutil.copy(os.path.join(d, "stats.png"), os.path.join(two, f"{k:08d}.jpg"))
            new_exe = en.find_ai("rife-new")
            with open(new_exe, "w") as fh:            # a newer RIFE that crashes on this PC
                fh.write("#!/bin/sh\nexit 3\n")
            en._interpolate(two, os.path.join(d, "rife2_out"), 4, False)
            check(en._RIFE_NEW_FAILED and len(os.listdir(os.path.join(d, "rife2_out"))) == 4,
                  "if RIFE 4.26 fails, RIFE 4.6 takes over")
            en._RIFE_NEW_FAILED = False
            if mdir:
                es = en.EnhanceSettings()
                en.apply_preset(es, "balanced")
                es.ai_model, es.cleanup, es.height = "vhs2hd", "bleedout", 960
                r = en.enhance(s, os.path.join(d, "enhanced_onnx.mp4"), es, t_range=(t_glitch - 8, t_glitch + 8))
                p = probe(r["path"])
                check(p["w"] == 1280 and p["h"] == 960 and abs(p["dur"] - r["duration"]) < 0.15
                      and r.get("replaced", 0) >= 1,
                      f"AI path with an ONNX upscaler + clean-up + RIFE-redrawn broken frame: {p['w']}x{p['h']}, "
                      f"{p['dur']:.2f}s, {r.get('replaced', 0)} replaced")
            en.CHUNK_FRAMES = old_chunk
            del os.environ["FPV_AI_DIR"]

        # ---- picture shapes: vertical, rotation flag, non-square pixels, mixed sizes ------------------
        print("Picture shapes...")
        import clip
        vert, wide, land, rot = (os.path.join(d, n) for n in ("vert.avi", "wide.avi", "land.mkv", "rot.mkv"))
        ff("-f", "lavfi", "-i", "testsrc2=s=360x640:r=30:d=3", "-c:v", "mjpeg", "-q:v", "5", vert)
        ff("-f", "lavfi", "-i", "testsrc2=s=720x480:r=30:d=3", "-vf", "setsar=32/27", "-c:v", "mjpeg", "-q:v", "5",
           wide)
        ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=3", "-c:v", "mjpeg", "-q:v", "5", land)
        ff("-display_rotation", "90", "-i", land, "-c", "copy", rot)
        sv, sw, sr = (dc.analyze_files([f]) for f in (vert, wide, rot))
        check(sv.display_size == (360, 640) and sw.display_size == (854, 480) and sr.display_size == (360, 640)
              and sr.clips[0].rotation % 180 == 90,
              f"shown sizes: vertical {sv.display_size}, widescreen-flagged 720x480 {sw.display_size}, "
              f"rotation flag {sr.display_size}")
        from PIL import Image
        g1 = Image.open(io.BytesIO(dc.grab_frame_png(sw, 1.0, 320))).size
        g2 = Image.open(io.BytesIO(dc.grab_frame_png(sr, 1.0, 180))).size
        check(g1 == (320, 180) and g2 == (180, 320), f"preview frames in the right shape: {g1}, {g2}")
        for sess, kw, want in ((sw, dict(shape="9:16"), (480, 854)), (sv, {}, (480, 854)),
                               (sr, dict(shape="1:1", fill="blur"), (480, 480)),
                               (sw, dict(shape="4:5", fill="bars", rot=90), (480, 600)),
                               (sw, dict(fix="43"), (640, 480))):
            es = en.EnhanceSettings()
            en.apply_preset(es, "quick")
            es.height, es.fix_broken, es.fix_lines = 480, False, False
            for k, v in kw.items():
                setattr(es, k, v)
            r = en.enhance(sess, os.path.join(d, "shape.mp4"), es, t_range=(0.5, 2.0))
            p = probe(r["path"])
            check((p["w"], p["h"]) == want == r["size"],
                  f"Enhance {os.path.basename(sess.clips[0].path)} {kw or 'as it is'}: {p['w']}x{p['h']}")
        for sess, cs, want in ((sv, clip.ClipSettings("gif", 320, 10.0, True, False), (180, 320)),
                               (sw, clip.ClipSettings("webp", 320, 10.0, True, False, shape="1:1", fill="bars"),
                                (320, 320))):
            r = clip.export(sess, os.path.join(d, "shape." + cs.fmt), 0.5, 2.0, cs)
            p = probe(r["path"])
            check((p["w"], p["h"]) == want == r["dims"], f"{cs.fmt} by the longest side / square: {p['w']}x{p['h']}")
        mk = os.path.join(d, "flags.mkv")
        dc.export_video(sw, mk, shape="43", rotate=90, chapters=False)
        c = dc.probe_clip(mk)
        check(c.display_size == (480, 640) and packet_hashes(mk) == packet_hashes(wide),
              f"lossless MKV with shape and turn flags: shown {c.display_size}, pixels untouched")
        sm = dc.analyze_files([vert, wide])
        es = en.EnhanceSettings()
        en.apply_preset(es, "quick")
        es.height, es.fix_broken, es.fix_lines = 480, False, False
        r = en.enhance(sm, os.path.join(d, "mixed.mp4"), es)
        p = probe(r["path"])
        check(bool(sm.shapes()) and (p["w"], p["h"]) == (480, 854) and abs(p["dur"] - sm.kept_duration()) < 0.2,
              f"files of different sizes fitted into one frame: {p['w']}x{p['h']}, {p['dur']:.2f}s")

    print()
    if FAILURES:
        print(f"{len(FAILURES)} CHECK(S) FAILED")
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
