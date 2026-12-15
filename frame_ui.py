"""FPV DVR Stitcher - the "Frame and size" section shared by Enhance video and Export GIF / clip."""
from __future__ import annotations

import io
import threading
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageTk

import dvr_core as dc
import frame as fr

PREVIEW = (300, 170)          # the little picture with the crop box (pixels)
CROP_COL = "#ffd400"


class FramePanel(ttk.LabelFrame):
    """Output shape, fill, picture-shape fix and rotation, with a picture of the result.

    `obj` is any settings object with shape, fill, crop_x, crop_y, fix and rot attributes
    (EnhanceSettings, ClipSettings); `on_change()` is called after every change."""

    def __init__(self, parent, app, obj, on_change, title="Frame and size", help_attach=None):
        super().__init__(parent, text=title, padding=(10, 4))
        self.app = app
        self.s: dc.Session = app.session
        self.obj = obj
        self.on_change = on_change
        self._img = None
        self._tk = None
        self._geom = None              # where the crop box is drawn (for dragging)
        self._drag = None
        self.v_shape = tk.StringVar(value=obj.shape if obj.shape in fr.SHAPES else "orig")
        self.v_fill = tk.StringVar(value=obj.fill if obj.fill in fr.FILLS else "crop")
        self.v_fix = tk.StringVar(value=fr.FIXES.get(obj.fix, fr.FIXES["auto"]))
        self.v_rot = tk.IntVar(value=obj.rot if obj.rot in fr.ROTATIONS else 0)

        left = ttk.Frame(self)
        left.grid(row=0, column=0, sticky="nw")
        ttk.Label(left, text="Shape").grid(row=0, column=0, sticky="w", padx=(0, 8))
        sh = ttk.Frame(left)
        sh.grid(row=0, column=1, sticky="w", pady=1)
        for k, txt in fr.SHAPE_LABELS.items():
            ttk.Radiobutton(sh, text=txt, value=k, variable=self.v_shape, style="Toolbutton",
                            command=self._changed).pack(side="left")
        ttk.Label(left, text="Fill").grid(row=1, column=0, sticky="nw", padx=(0, 8), pady=(3, 0))
        fl = ttk.Frame(left)
        fl.grid(row=1, column=1, sticky="w", pady=(3, 0))
        self.fill_rbs = []
        for k, txt in fr.FILLS.items():
            rb = ttk.Radiobutton(fl, text=txt, value=k, variable=self.v_fill, command=self._changed)
            rb.pack(anchor="w")
            self.fill_rbs.append(rb)
        ttk.Label(left, text="Picture shape").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(3, 0))
        cb = ttk.Combobox(left, values=list(fr.FIXES.values()), textvariable=self.v_fix, state="readonly", width=40)
        cb.grid(row=2, column=1, sticky="w", pady=(3, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self._changed())
        ttk.Label(left, text="Turn").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=(3, 0))
        rt = ttk.Frame(left)
        rt.grid(row=3, column=1, sticky="w", pady=(3, 0))
        for d in fr.ROTATIONS:
            ttk.Radiobutton(rt, text=f"{d}°", value=d, variable=self.v_rot, style="Toolbutton",
                            command=self._changed).pack(side="left")
        if help_attach:
            help_attach(sh, "shape")
            help_attach(fl, "fill")
            help_attach(cb, "fix")
            help_attach(rt, "rot")

        right = ttk.Frame(self)
        right.grid(row=0, column=1, sticky="ne", padx=(12, 0))
        self.cv = tk.Canvas(right, width=PREVIEW[0], height=PREVIEW[1], bg="#202020", highlightthickness=0)
        self.cv.pack()
        self.lbl = ttk.Label(right, text="", foreground="#444444", wraplength=PREVIEW[0], justify="left")
        self.lbl.pack(anchor="w", pady=(2, 0))
        self.columnconfigure(0, weight=1)
        self.cv.bind("<ButtonPress-1>", self._press)
        self.cv.bind("<B1-Motion>", self._move)
        self.cv.bind("<ButtonRelease-1>", lambda e: self._release())
        self.cv.bind("<Motion>", self._hover)
        self._fetch()
        self._sync()

    # ------------------------------------------------------------ settings
    def settings(self) -> fr.FrameSettings:
        o = self.obj
        return fr.FrameSettings(o.shape, o.fill, o.crop_x, o.crop_y, o.fix, o.rot).clean()

    def _changed(self):
        o = self.obj
        new_shape = self.v_shape.get()
        if new_shape != o.shape or self.v_rot.get() != o.rot:
            o.crop_x = o.crop_y = 0.5           # a new shape starts centred
        o.shape = new_shape
        o.fill = self.v_fill.get()
        o.fix = next((k for k, v in fr.FIXES.items() if v == self.v_fix.get()), "auto")
        o.rot = int(self.v_rot.get())
        self._sync()
        self.on_change()

    def load(self):
        """Show the settings object's values again (after the caller changed it)."""
        o = self.obj
        self.v_shape.set(o.shape if o.shape in fr.SHAPES else "orig")
        self.v_fill.set(o.fill if o.fill in fr.FILLS else "crop")
        self.v_fix.set(fr.FIXES.get(o.fix, fr.FIXES["auto"]))
        self.v_rot.set(o.rot if o.rot in fr.ROTATIONS else 0)
        self._sync()

    def _sync(self):
        fs = self.settings()
        pw, ph = fr.picture_size(self.s, fs)
        other = abs(fr.out_aspect(self.s, fs) - pw / ph) > 0.01
        for rb in self.fill_rbs:
            rb.configure(state="normal" if other else "disabled")
        self.draw()
        try:
            self.app.set_frame_overlay(fr.overlay_rect(self.s, fs))
        except AttributeError:
            pass

    def describe(self, w: int, h: int):
        fs = self.settings()
        self.lbl.configure(text=fr.describe(self.s, fs, w, h)
                           + ("\nDrag the yellow box to choose what to keep." if fr.crops(self.s, fs) else ""))

    # ------------------------------------------------------------- picture
    def _fetch(self):
        s = self.s
        t = self.app.preview_t if self.app.preview_t is not None else self.app.play_t

        box: list = []

        def work():
            try:
                png = dc.grab_frame_png(s, t + 0.001, 480)
                box.append(Image.open(io.BytesIO(png)).convert("RGB"))
            except Exception:
                box.append(None)
        threading.Thread(target=work, daemon=True).start()

        def wait():                  # Tk may only be used from the main thread
            if not self.winfo_exists():
                return
            if box:
                self._got(box[0])
            else:
                self.after(60, wait)
        self.after(60, wait)

    def _got(self, img):
        if not self.winfo_exists():
            return
        if img is None:
            w, h = self.s.display_size
            img = Image.new("RGB", (480, max(2, round(480 * h / w))), (90, 90, 90))
        self._img = img
        self.draw()

    def _picture(self, fs: fr.FrameSettings, box_w: int, box_h: int) -> Image.Image:
        """The frame after shape fix and rotation, fitted in the box."""
        pw, ph = fr.picture_size(self.s, fs)
        k = min(box_w / pw, box_h / ph)
        w, h = max(2, round(pw * k)), max(2, round(ph * k))
        src = self._img
        if fs.rot % 180:
            src = src.resize((h, w), Image.BILINEAR)
        else:
            src = src.resize((w, h), Image.BILINEAR)
        if fs.rot == 90:
            src = src.transpose(Image.Transpose.ROTATE_270)
        elif fs.rot == 180:
            src = src.transpose(Image.Transpose.ROTATE_180)
        elif fs.rot == 270:
            src = src.transpose(Image.Transpose.ROTATE_90)
        return src

    def draw(self):
        cv = self.cv
        cv.delete("all")
        self._geom = None
        if self._img is None:
            cv.create_text(PREVIEW[0] / 2, PREVIEW[1] / 2, text="Loading the picture...", fill="#bbbbbb")
            return
        s, fs = self.s, self.settings()
        BW, BH = PREVIEW
        canvas = Image.new("RGB", (BW, BH), (32, 32, 32))
        if fr.crops(s, fs):
            pic = self._picture(fs, BW - 8, BH - 8)
            x0, y0 = (BW - pic.width) // 2, (BH - pic.height) // 2
            canvas.paste(ImageEnhance.Brightness(pic).enhance(0.4), (x0, y0))
            pw, ph = fr.picture_size(s, fs)
            cw, ch = fr.content_size(s, fs)
            rw, rh = round(pic.width * cw / pw), round(pic.height * ch / ph)
            rx = x0 + round((pic.width - rw) * fs.cx)
            ry = y0 + round((pic.height - rh) * fs.cy)
            canvas.paste(pic.crop((rx - x0, ry - y0, rx - x0 + rw, ry - y0 + rh)), (rx, ry))
            d = ImageDraw.Draw(canvas)
            d.rectangle((rx, ry, rx + rw - 1, ry + rh - 1), outline=CROP_COL, width=2)
            self._geom = (x0, y0, pic.width, pic.height, rx, ry, rw, rh)
        elif fr.fits(s, fs):
            a = fr.out_aspect(s, fs)
            fw, fh = fr.fit(a, BW - 8, BH - 8)
            frame = Image.new("RGB", (fw, fh), (0, 0, 0))
            pic = self._picture(fs, fw, fh)
            if fs.fill == "blur":
                k = max(fw / pic.width, fh / pic.height)
                bg = pic.resize((max(1, round(pic.width * k)), max(1, round(pic.height * k))), Image.BILINEAR)
                bg = bg.crop(((bg.width - fw) // 2, (bg.height - fh) // 2, (bg.width - fw) // 2 + fw,
                              (bg.height - fh) // 2 + fh)).filter(ImageFilter.GaussianBlur(6))
                frame = ImageEnhance.Brightness(bg).enhance(0.6)
            frame.paste(pic, ((fw - pic.width) // 2, (fh - pic.height) // 2))
            x0, y0 = (BW - fw) // 2, (BH - fh) // 2
            canvas.paste(frame, (x0, y0))
            ImageDraw.Draw(canvas).rectangle((x0, y0, x0 + fw - 1, y0 + fh - 1), outline=CROP_COL, width=1)
        else:
            pic = self._picture(fs, BW - 8, BH - 8)
            canvas.paste(pic, ((BW - pic.width) // 2, (BH - pic.height) // 2))
        self._tk = ImageTk.PhotoImage(canvas)
        cv.create_image(0, 0, image=self._tk, anchor="nw")

    # -------------------------------------------------------------- crop drag
    def _inside(self, x, y) -> bool:
        g = self._geom
        return bool(g) and g[4] <= x <= g[4] + g[6] and g[5] <= y <= g[5] + g[7]

    def _hover(self, ev):
        self.cv.configure(cursor="fleur" if self._inside(ev.x, ev.y) else "")

    def _press(self, ev):
        if self._inside(ev.x, ev.y):
            self._drag = (ev.x, ev.y, self.obj.crop_x, self.obj.crop_y)

    def _move(self, ev):
        if not self._drag or not self._geom:
            return
        x0, y0, pw, ph, rx, ry, rw, rh = self._geom
        sx, sy, cx, cy = self._drag
        if pw - rw > 1:
            self.obj.crop_x = min(1.0, max(0.0, cx + (ev.x - sx) / (pw - rw)))
        if ph - rh > 1:
            self.obj.crop_y = min(1.0, max(0.0, cy + (ev.y - sy) / (ph - rh)))
        self.draw()
        try:
            self.app.set_frame_overlay(fr.overlay_rect(self.s, self.settings()))
        except AttributeError:
            pass

    def _release(self):
        if self._drag:
            self._drag = None
            self.on_change()

    def destroy(self):
        try:
            self.app.set_frame_overlay(None)
        except AttributeError:
            pass
        super().destroy()
