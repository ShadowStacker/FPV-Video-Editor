"""
FPV DVR Stitcher - the shape and size of re-encoded exports (Enhance video, GIF / clip).

The picture goes through these steps, all as FFmpeg filters:
  1. square pixels: non-square pixels (a DVR's 720x480 flagged as 16:9) become the shape they're shown at
     (rotation flags are applied by FFmpeg while decoding);
  2. files of a different size are fitted into the first file's frame (black bars), so they can be joined;
  3. "picture shape" correction: stretch to 16:9 or squeeze to 4:3 (a camera and recorder set differently);
  4. rotation by 90 / 180 / 270 degrees;
  5. crop to the output shape (Crop to fill) at the chosen position;
  ... the export's own steps (repair, clean-up, upscaling) run on that picture ...
  6. at the very end, Fit modes put the picture in the output frame with black bars or a blurred copy of
     itself behind it. Doing this last keeps the slow steps from working on the bars.
"""
from __future__ import annotations

from dataclasses import dataclass

import dvr_core as dc

SHAPES = {"orig": None, "16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:5": 4 / 5, "4:3": 4 / 3}
SHAPE_LABELS = {"orig": "Original", "16:9": "16:9", "9:16": "9:16", "1:1": "1:1", "4:5": "4:5", "4:3": "4:3"}
FILLS = {"crop": "Crop to fill", "bars": "Fit, black bars", "blur": "Fit, blurred background"}
FIXES = {"auto": "As recorded", "169": "Stretch to 16:9 (16:9 camera on a 4:3 recorder)",
         "43": "Squeeze to 4:3 (4:3 camera on a 16:9 recorder)"}
ROTATIONS = (0, 90, 180, 270)


@dataclass
class FrameSettings:
    shape: str = "orig"      # key of SHAPES
    fill: str = "crop"       # crop | bars | blur (when the shape differs from the picture's)
    cx: float = 0.5          # crop position, 0 = left / top edge, 1 = right / bottom edge
    cy: float = 0.5
    fix: str = "auto"        # auto | 169 | 43
    rot: int = 0             # degrees clockwise

    def clean(self) -> "FrameSettings":
        self.shape = self.shape if self.shape in SHAPES else "orig"
        self.fill = self.fill if self.fill in FILLS else "crop"
        self.fix = self.fix if self.fix in FIXES else "auto"
        self.rot = self.rot if self.rot in ROTATIONS else 0
        self.cx = min(1.0, max(0.0, float(self.cx)))
        self.cy = min(1.0, max(0.0, float(self.cy)))
        return self

    @property
    def plain(self) -> bool:
        return self.shape == "orig" and self.fix == "auto" and not self.rot


def even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def fit(aspect: float, box_w: int, box_h: int) -> tuple[int, int]:
    """Largest even size of this shape that fits in the box."""
    if box_w / box_h > aspect:
        return min(box_w, even(box_h * aspect)), box_h
    return box_w, min(box_h, even(box_w / aspect))


def picture_size(s: dc.Session, fs: FrameSettings) -> tuple[int, int]:
    """The whole picture after shape correction and rotation, at the recording's own resolution."""
    w, h = s.display_size
    if fs.fix == "169":
        w = even(h * 16 / 9) if w >= h else w
        h = h if w >= h else even(w * 16 / 9)
    elif fs.fix == "43":
        w = even(h * 4 / 3) if w >= h else w
        h = h if w >= h else even(w * 4 / 3)
    if fs.rot % 180:
        w, h = h, w
    return w, h


def out_aspect(s: dc.Session, fs: FrameSettings) -> float:
    a = SHAPES.get(fs.shape)
    if a is None:
        w, h = picture_size(s, fs)
        return w / h
    return a


def crops(s: dc.Session, fs: FrameSettings) -> bool:
    """True when the output shape differs from the picture's and the picture is cropped to it."""
    pw, ph = picture_size(s, fs)
    return fs.fill == "crop" and abs(out_aspect(s, fs) - pw / ph) > 0.01


def fits(s: dc.Session, fs: FrameSettings) -> bool:
    """True when the picture is fitted into a frame of another shape (bars or a blurred background)."""
    pw, ph = picture_size(s, fs)
    return fs.fill != "crop" and abs(out_aspect(s, fs) - pw / ph) > 0.01


def content_size(s: dc.Session, fs: FrameSettings) -> tuple[int, int]:
    """The part of the picture that ends up in the export, at the recording's own resolution."""
    pw, ph = picture_size(s, fs)
    if not crops(s, fs):
        return pw, ph
    return fit(out_aspect(s, fs), pw, ph)


def frame_size(s: dc.Session, fs: FrameSettings, short: int | None = None, long: int | None = None) -> tuple[int, int]:
    """Output size: its short side is `short` (or its long side is `long`); neither = the
    recording's own resolution (the picture is not made bigger or smaller)."""
    a = out_aspect(s, fs)
    if short is None and long is None:
        cw, ch = content_size(s, fs)
        if not fits(s, fs):
            return cw, ch
        short = min(cw, ch)         # a frame of another shape: the same short side as the recording
    if long is not None:
        return (even(long), even(long / a)) if a >= 1 else (even(long * a), even(long))
    return (even(short * a), even(short)) if a >= 1 else (even(short), even(short / a))


def content_in_frame(s: dc.Session, fs: FrameSettings, W: int, H: int) -> tuple[int, int]:
    """Size of the picture inside a W x H output frame (smaller than the frame with Fit modes)."""
    if not fits(s, fs):
        return W, H
    pw, ph = picture_size(s, fs)
    return fit(pw / ph, W, H)


def zero_pts(s: dc.Session) -> str:
    """Timestamps from 0. FFmpeg's joining already starts at 0; the extra reset is kept for recordings
    whose files all have the same size, but dropped when sizes differ: FFmpeg rebuilds its filters when the
    size changes, and the reset would then start again from 0 and swallow the later files."""
    return "setpts=PTS" if s.shapes() else "setpts=PTS-STARTPTS"


def geo_filters(s: dc.Session, fs: FrameSettings) -> list[str]:
    """Steps 1-5: from a decoded frame to the picture that is exported (at the recording's resolution)."""
    f = []
    if any(abs(c.sar - 1.0) > 0.01 for c in s.clips):
        f.append(dc.SQUARE_PIXELS)
    if s.shapes():                # every file in the first one's frame
        dw, dh = s.display_size
        f.append(f"scale={dw}:{dh}:force_original_aspect_ratio=decrease,"
                 f"pad={dw}:{dh}:(ow-iw)/2:(oh-ih)/2,setsar=1")
    if fs.fix != "auto":
        dw, dh = s.display_size
        rot0 = FrameSettings(fix=fs.fix)
        w, h = picture_size(s, rot0)
        if (w, h) != (dw, dh):
            f.append(f"scale={w}:{h},setsar=1")
    if fs.rot == 90:
        f.append("transpose=clock")
    elif fs.rot == 180:
        f.append("hflip,vflip")
    elif fs.rot == 270:
        f.append("transpose=cclock")
    if crops(s, fs):
        cw, ch = content_size(s, fs)
        f.append(f"crop={cw}:{ch}:'(iw-ow)*{fs.cx:.4f}':'(ih-oh)*{fs.cy:.4f}'")
    return f


def frame_filters(s: dc.Session, fs: FrameSettings, W: int, H: int) -> list[str]:
    """Step 6: the picture (already scaled to content_in_frame) into the W x H output frame."""
    if not fits(s, fs):
        return []
    cw, ch = content_in_frame(s, fs, W, H)
    if fs.fill == "bars":
        return [f"pad={W}:{H}:{(W - cw) // 2}:{(H - ch) // 2}:black"]
    # a blurred, darkened copy of the picture fills the frame behind it (blurred small, then enlarged)
    bw, bh = even(W / 4), even(H / 4)
    return [f"split[fg][bg0];[bg0]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
            f"gblur=sigma=10,colorchannelmixer=rr=0.6:gg=0.6:bb=0.6,scale={W}:{H}:flags=bicubic[bg];"
            f"[bg][fg]overlay={(W - cw) // 2}:{(H - ch) // 2}:format=auto,format=yuv420p"]


def describe(s: dc.Session, fs: FrameSettings, W: int, H: int) -> str:
    """One line for the window: size, shape and what happens to the picture."""
    a = W / H
    shape = ("vertical" if a < 0.95 else "square" if a < 1.05 else "")
    parts = [f"{W}x{H}" + (f" ({shape})" if shape else "")]
    if crops(s, fs):
        pw, ph = picture_size(s, fs)
        cw, ch = content_size(s, fs)
        lost = 1 - (cw * ch) / (pw * ph)
        parts.append(f"cropped ({lost:.0%} of the picture left out)")
    elif fits(s, fs):
        parts.append("black bars" if fs.fill == "bars" else "blurred background")
    if fs.fix != "auto":
        parts.append("shape corrected")
    if fs.rot:
        parts.append(f"turned {fs.rot}°")
    return "  ·  ".join(parts)


def overlay_rect(s: dc.Session, fs: FrameSettings) -> tuple[float, float, float, float] | None:
    """The cropped area as fractions (x, y, w, h) of the frame shown in the main preview, or None."""
    if not crops(s, fs):
        return None
    pw, ph = picture_size(s, fs)
    cw, ch = content_size(s, fs)
    u, v, w, h = (pw - cw) * fs.cx / pw, (ph - ch) * fs.cy / ph, cw / pw, ch / ph
    if fs.rot == 90:          # map back from the turned picture to the recording
        return v, 1 - u - w, h, w
    if fs.rot == 270:
        return 1 - v - h, u, h, w
    if fs.rot == 180:
        return 1 - u - w, 1 - v - h, w, h
    return u, v, w, h
