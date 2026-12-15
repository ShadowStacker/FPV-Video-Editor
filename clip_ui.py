"""FPV DVR Stitcher - the "Export GIF / clip" window."""
from __future__ import annotations

import dataclasses
import os
import queue
import threading
import traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import clip
import dvr_core as dc
import frame_ui

FORMAT_LABELS = {
    "gif": "GIF - plays everywhere; big files, 256 colours",
    "webp": "Animated WebP - full colour, much smaller (recommended)",
    "mp4": "MP4 - smallest; most sites and chat apps play it like a GIF",
}
FPS_CHOICES = {"Original": 0.0, "20 fps": 20.0, "15 fps": 15.0, "10 fps": 10.0}
LIMIT = 10e6              # common upload limit (e.g. Discord without Nitro)
DEFAULT_MAX_S = 15.0      # a longer selected part starts as 5 s around the playhead


class ClipDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        s = app.session
        self.s = s
        self.cs = clip.load_settings()
        self.title("Export GIF / clip")
        self.transient(app.root)
        self.resizable(False, False)
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.est_cancel = threading.Event()
        self.busy = False
        self._est_job = None
        self._est_gen = 0
        self.protocol("WM_DELETE_WINDOW", self.close)

        f = ttk.Frame(self, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Straight from the recording: no enhancing or upscaling. Cut parts are skipped.",
                  foreground="#555555").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))

        r = 1
        ttk.Label(f, text="Format").grid(row=r, column=0, sticky="nw", padx=(0, 10))
        self.v_fmt = tk.StringVar(value=self.cs.fmt)
        for k, txt in FORMAT_LABELS.items():
            ttk.Radiobutton(f, text=txt, value=k, variable=self.v_fmt, command=self._fmt_changed).grid(
                row=r, column=1, columnspan=3, sticky="w")
            r += 1

        ttk.Separator(f).grid(row=r, column=0, columnspan=4, sticky="ew", pady=8)
        r += 1
        t0, t1 = self._default_range()
        self.v_start = tk.StringVar(value=dc.fmt_time(t0, True))
        self.v_end = tk.StringVar(value=dc.fmt_time(t1, True))
        ttk.Label(f, text="From").grid(row=r, column=0, sticky="w")
        rf = ttk.Frame(f)
        rf.grid(row=r, column=1, columnspan=3, sticky="w")
        e1 = ttk.Entry(rf, textvariable=self.v_start, width=12)
        e1.pack(side="left")
        ttk.Label(rf, text="to").pack(side="left", padx=8)
        e2 = ttk.Entry(rf, textvariable=self.v_end, width=12)
        e2.pack(side="left")
        for e in (e1, e2):
            e.bind("<Return>", lambda ev: self._changed())
            e.bind("<FocusOut>", lambda ev: self._changed())
        r += 1
        bf = ttk.Frame(f)
        bf.grid(row=r, column=1, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Button(bf, text="Selected part", command=self._use_part).pack(side="left")
        ttk.Button(bf, text="5 s from the playhead", command=lambda: self._use_playhead(5)).pack(side="left", padx=4)
        ttk.Button(bf, text="10 s", command=lambda: self._use_playhead(10)).pack(side="left")
        r += 1
        self.lbl_len = ttk.Label(f, text="", foreground="#555555")
        self.lbl_len.grid(row=r, column=1, columnspan=3, sticky="w", pady=(2, 0))

        r += 1
        self.frame_panel = frame_ui.FramePanel(f, app, self.cs, self._changed, title="Frame")
        self.frame_panel.grid(row=r, column=0, columnspan=4, sticky="ew", pady=(8, 0))
        r += 1
        ttk.Separator(f).grid(row=r, column=0, columnspan=4, sticky="ew", pady=8)
        r += 1
        self.sizes: dict[str, int] = {}
        self.v_size = tk.StringVar()
        ttk.Label(f, text="Size").grid(row=r, column=0, sticky="w")
        self.cb_size = cb = ttk.Combobox(f, values=[], textvariable=self.v_size, state="readonly", width=30)
        cb.grid(row=r, column=1, columnspan=3, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda e: self._changed())
        self._refresh_sizes(self.cs.width)
        r += 1
        fps0 = clip.source_fps(self.s)
        self.fpss = {f"Original ({fps0:.0f} fps)": 0.0, **{k: v for k, v in FPS_CHOICES.items() if v}}
        self.v_fps = tk.StringVar(value=self._fps_label(self.cs.fps))
        ttk.Label(f, text="Frame rate").grid(row=r, column=0, sticky="w", pady=(4, 0))
        cb = ttk.Combobox(f, values=list(self.fpss), textvariable=self.v_fps, state="readonly", width=22)
        cb.grid(row=r, column=1, columnspan=3, sticky="w", pady=(4, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self._changed())
        r += 1
        self.v_loop = tk.BooleanVar(value=self.cs.loop)
        self.cb_loop = ttk.Checkbutton(f, text="Loop forever", variable=self.v_loop, command=self._changed)
        self.cb_loop.grid(row=r, column=1, columnspan=3, sticky="w", pady=(6, 0))
        r += 1
        ttk.Label(f, text="GIF compression").grid(row=r, column=0, sticky="w", pady=(4, 0))
        self.v_squeeze = tk.StringVar(value=clip.SQUEEZE.get(self.cs.squeeze, clip.SQUEEZE[30]))
        self.cb_squeeze = ttk.Combobox(f, values=list(clip.SQUEEZE.values()), textvariable=self.v_squeeze,
                                       state="readonly", width=36)
        self.cb_squeeze.grid(row=r, column=1, columnspan=3, sticky="w", pady=(4, 0))
        self.cb_squeeze.bind("<<ComboboxSelected>>", lambda e: self._changed())
        self.have_gifsicle = clip.gifsicle() is not None
        r += 1
        self.v_grain = tk.BooleanVar(value=self.cs.grain)
        ttk.Checkbutton(f, text="Light grain reduction (smaller file; most noticeable on steady shots)",
                        variable=self.v_grain, command=self._changed).grid(row=r, column=1, columnspan=3, sticky="w")

        r += 1
        ttk.Separator(f).grid(row=r, column=0, columnspan=4, sticky="ew", pady=8)
        r += 1
        self.lbl_est = ttk.Label(f, text="", font=("Segoe UI", 11, "bold"))
        self.lbl_est.grid(row=r, column=0, columnspan=4, sticky="w")
        r += 1
        self.lbl_note = ttk.Label(f, text="", foreground="#9a5b00", wraplength=460, justify="left")
        self.lbl_note.grid(row=r, column=0, columnspan=4, sticky="w")
        r += 1
        bb = ttk.Frame(f)
        bb.grid(row=r, column=0, columnspan=4, sticky="ew", pady=(10, 0))
        self.btn_go = ttk.Button(bb, text="Export...", style="Big.TButton", command=self.export)
        self.btn_go.pack(side="left")
        self.btn_cancel = ttk.Button(bb, text="Cancel", command=self.cancel.set, state="disabled")
        self.btn_cancel.pack(side="left", padx=6)
        ttk.Button(bb, text="Close", command=self.close).pack(side="right")
        r += 1
        self.pb = ttk.Progressbar(f, mode="determinate", maximum=1000, length=460)
        self.pb.grid(row=r, column=0, columnspan=4, sticky="ew", pady=(8, 2))
        r += 1
        self.status = ttk.Label(f, text="")
        self.status.grid(row=r, column=0, columnspan=4, sticky="w")

        self.after(100, self._poll)
        self._changed()

    # ------------------------------------------------------------ settings
    def _size_label(self, w: int) -> str:
        return next((k for k, v in self.sizes.items() if v == w), next(iter(self.sizes)))

    def _refresh_sizes(self, want: int):
        """Size choices by the longest side, with the real width x height for the chosen frame."""
        cs = dataclasses.replace(self.cs, width=0)
        w0, h0 = clip.out_size(self.s, cs)
        self.sizes = {f"Original ({w0}x{h0})": 0}
        for L in (960, 640, 480, 320):
            if L < max(w0, h0):
                w, h = clip.out_size(self.s, dataclasses.replace(cs, width=L))
                self.sizes[f"{w}x{h}  ({L} px longest side)"] = L
        self.cb_size.configure(values=list(self.sizes))
        if want not in self.sizes.values():    # the nearest that exists (or the original)
            want = max((v for v in self.sizes.values() if v and v <= (want or 10 ** 6)), default=0)
        self.v_size.set(self._size_label(want))

    def _fps_label(self, fps: float) -> str:
        return next((k for k, v in self.fpss.items() if v == fps), next(iter(self.fpss)))

    def _default_range(self) -> tuple[float, float]:
        app, s = self.app, self.s
        i = app.sel_seg if app.sel_seg is not None else s.segment_at(app.play_t)
        sg = s.segments[min(max(0, i), len(s.segments) - 1)]
        if sg.action == "keep" and sg.duration <= DEFAULT_MAX_S:
            return sg.t0, sg.t1
        t0 = app.play_t if sg.t0 <= app.play_t < sg.t1 else sg.t0
        return t0, min(sg.t1 if sg.action == "keep" else s.duration, t0 + 5.0)

    def _use_part(self):
        app, s = self.app, self.s
        i = app.sel_seg if app.sel_seg is not None else s.segment_at(app.play_t)
        sg = s.segments[i]
        self.v_start.set(dc.fmt_time(sg.t0, True))
        self.v_end.set(dc.fmt_time(sg.t1, True))
        self._changed()

    def _use_playhead(self, sec: float):
        t0 = self.app.play_t
        self.v_start.set(dc.fmt_time(t0, True))
        self.v_end.set(dc.fmt_time(min(self.s.duration, t0 + sec), True))
        self._changed()

    def _range(self) -> tuple[float, float] | None:
        from fpv_dvr_stitcher import parse_time
        a, b = parse_time(self.v_start.get()), parse_time(self.v_end.get())
        if a is None or b is None or b <= a:
            return None
        return max(0.0, a), min(self.s.duration, b)

    def _read(self) -> clip.ClipSettings:
        cs = self.cs
        cs.fmt = self.v_fmt.get()
        cs.width = self.sizes.get(self.v_size.get(), cs.width)
        cs.fps = self.fpss.get(self.v_fps.get(), 0.0)
        cs.loop = bool(self.v_loop.get())
        cs.grain = bool(self.v_grain.get())
        cs.squeeze = next((k for k, v in clip.SQUEEZE.items() if v == self.v_squeeze.get()), 30)
        return cs

    def _fmt_changed(self):
        d = clip.DEFAULTS[self.v_fmt.get()]     # sensible size / frame rate for each format
        self._refresh_sizes(d["width"])
        self.v_fps.set(self._fps_label(d["fps"]))
        self._changed()

    def _changed(self):
        cs = self._read()
        self._refresh_sizes(cs.width)            # the frame's shape changes the sizes
        cs = self._read()
        clip.save_settings(cs)
        self.cb_loop.configure(state="disabled" if cs.fmt == "mp4" else "normal")
        self.cb_squeeze.configure(state="readonly" if (cs.fmt == "gif" and self.have_gifsicle) else "disabled")
        rng = self._range()
        if rng is None:
            self.lbl_len.configure(text="Type times like 14:35.2; the end must be after the start.")
            self.lbl_est.configure(text="")
            self.btn_go.configure(state="disabled")
            return
        length = clip.clip_length(self.s, *rng)
        w, h = clip.out_size(self.s, cs)
        self.frame_panel.describe(w, h)
        self.lbl_len.configure(text=f"{length:.1f} s in the clip" + (" (cut parts skipped)" if
                                                                     length < rng[1] - rng[0] - 0.05 else ""))
        self.btn_go.configure(state="disabled" if (length <= 0 or self.busy) else "normal")
        if length <= 0:
            self.lbl_est.configure(text="That range is all in cut parts.")
            self.lbl_note.configure(text="")
            return
        self.lbl_est.configure(text=f"{w}x{h}  ·  estimating the file size...")
        self.lbl_note.configure(text="")
        if self._est_job is not None:
            self.after_cancel(self._est_job)
        self._est_job = self.after(400, lambda: self._estimate(rng, cs, w, h, length))

    def _estimate(self, rng, cs, w, h, length):
        self._est_job = None
        self.est_cancel.set()
        self.est_cancel = threading.Event()
        self._est_gen += 1
        gen, cancel = self._est_gen, self.est_cancel
        settings = dataclasses.replace(cs)

        def work():
            try:
                n = clip.estimate(self.s, rng[0], rng[1], settings, cancel)
            except Exception:       # noqa: BLE001 - the estimate is only a guide
                n = None
            self.q.put(("est", gen, n, w, h, length, settings.fmt))
        threading.Thread(target=work, daemon=True).start()

    # -------------------------------------------------------------- export
    def export(self):
        if self.busy:
            return
        rng = self._range()
        if rng is None:
            return
        cs = self._read()
        s = self.s
        base = os.path.splitext(os.path.basename(s.clips[0].path))[0]
        name = f"{base}_{dc.fmt_time(rng[0]).replace(':', '-')}{clip.FORMATS[cs.fmt]}"
        out = filedialog.asksaveasfilename(parent=self, title="Save clip as", initialdir=os.path.dirname(s.clips[0].path),
                                           initialfile=name, defaultextension=clip.FORMATS[cs.fmt],
                                           filetypes=[(cs.fmt.upper(), "*" + clip.FORMATS[cs.fmt])])
        if not out:
            return
        if not out.lower().endswith(clip.FORMATS[cs.fmt]):
            out += clip.FORMATS[cs.fmt]
        self.busy = True
        self.cancel.clear()
        self.btn_go.configure(state="disabled")
        self.btn_cancel.configure(state="normal")
        settings = dataclasses.replace(cs)

        def work():
            try:
                r = clip.export(s, out, rng[0], rng[1], settings, lambda f, m: self.q.put(("progress", f, m)),
                                self.cancel)
                self.q.put(("done", r))
            except dc.Cancelled:
                try:
                    os.remove(out)
                except OSError:
                    pass
                self.q.put(("cancelled",))
            except Exception as e:      # noqa: BLE001
                self.q.put(("error", str(e), traceback.format_exc()))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                m = self.q.get_nowait()
                if m[0] == "est":
                    _, gen, n, w, h, length, fmt = m
                    if gen != self._est_gen:
                        continue
                    if n is None:
                        self.lbl_est.configure(text=f"{w}x{h}  ·  size unknown")
                        continue
                    self.lbl_est.configure(text=f"{w}x{h}  ·  about {clip.fmt_bytes(n)} for {length:.1f} s")
                    notes = []
                    if n > LIMIT:
                        notes.append("Over 10 MB, a common upload limit (Discord without Nitro, many forums).")
                        if fmt == "gif":
                            notes.append("Animated WebP or MP4 would be much smaller; so would a smaller size, "
                                         "a lower frame rate or a shorter range.")
                        else:
                            notes.append("A smaller size, a lower frame rate or a shorter range makes it smaller.")
                    self.lbl_note.configure(text=" ".join(notes))
                elif m[0] == "progress":
                    self.pb.configure(value=int(m[1] * 1000))
                    self.status.configure(text=m[2])
                elif m[0] in ("done", "cancelled", "error"):
                    self.busy = False
                    self.btn_cancel.configure(state="disabled")
                    self.btn_go.configure(state="normal")
                    if m[0] == "done":
                        r = m[1]
                        self.pb.configure(value=1000)
                        self.status.configure(text=f"Saved {r['path']} ({clip.fmt_bytes(r['size'])}).")
                        if messagebox.askyesno("Export GIF / clip", f"Saved:\n{r['path']}\n\n"
                                               f"{r['dims'][0]}x{r['dims'][1]}, {r['duration']:.1f} s, "
                                               f"{clip.fmt_bytes(r['size'])}.\n\nOpen the folder now?", parent=self):
                            self.app._open_path(os.path.dirname(r["path"]))
                    elif m[0] == "cancelled":
                        self.pb.configure(value=0)
                        self.status.configure(text="Cancelled.")
                    else:
                        self.pb.configure(value=0)
                        self.status.configure(text="Error: " + m[1].splitlines()[0][:120])
                        messagebox.showerror("Export GIF / clip", m[1][:3000], parent=self)
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(100, self._poll)

    def close(self):
        if self.busy:
            if not messagebox.askyesno("Export GIF / clip", "Stop making the clip and close?", parent=self):
                return
            self.cancel.set()
        self.est_cancel.set()
        self.app.clip_dialog = None
        self.destroy()
