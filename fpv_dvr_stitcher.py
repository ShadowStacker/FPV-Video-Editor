"""
FPV DVR Stitcher - Windows desktop app (Tkinter).

Select the DVR clips from a flying session, let it find the dead static
between batteries, review the result on a timeline, and export one video.
"""
from __future__ import annotations

import io
import json
import os
import queue
import shutil
import sys
import threading
import time
import traceback
import webbrowser
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageTk

import chapters_ui
import clip_ui
import dvr_core as dc
import enhance as en
import enhance_ui
import player as pl

VIDEO_EXT = (".avi", ".mp4", ".mov", ".mkv", ".ts", ".m4v", ".3gp", ".mpg", ".mpeg", ".wmv")

COL_GOOD = "#2e9e44"
COL_WEAK = "#f0a020"
COL_SNOW = "#c8352b"
COL_KEEP = "#2f6fd6"
COL_CUT = "#d9d9d9"
COL_STATS = "#8e6cc9"
COL_BG = "#ffffff"
COL_FLAG = "#1e6b2f"
COL_FLAG_MINE = "#6f42c1"
COL_EDGE = "#005fb8"
COL_EDGE_HOVER = "#3d8fe0"
COL_SPLIT = "#e8620c"        # marker of a split you made
COL_MARK = "#6d6d6d"         # marker of a cut found by Analyse
COL_GOOD_PALE, COL_WEAK_PALE, COL_SNOW_PALE = "#97cea2", "#f7cf8f", "#e39a95"
PREVIEW_W, PREVIEW_H = 320, 240     # smallest preview box
PREVIEW_MAX_W = 560                  # widest preview box beside the settings (Bigger preview has no limit)
PREVIEW_BG = (32, 32, 32)
MKV_SHAPES = {"auto": "As recorded", "169": "Show as 16:9", "43": "Show as 4:3"}
X0 = 10                    # timeline margin (px)
RULER_H = 20               # time ruler at the top of the timeline
Y_FLAG, Y_GRIP = 22, 36    # chapter flags, marker grips
Y_SIG, Y_EXP, LANE_H = 48, 92, 22
Y_OV, OV_H = 134, 10       # overview strip of the whole recording
TIMELINE_H = 148
MARK_GRAB = 6              # px either side of a marker that grabs it
SNAP_PX = 8                # markers snap to things this close (px)
TIP_W = 176                # hover preview width (px)
RULER_STEPS = (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)
SPEED_LABELS = {"½×": 0.5, "1×": 1.0, "2×": 2.0, "4×": 4.0, "8×": 8.0}
MODES = ("As exported", "Original")
EDIT_KEYS = {"i": "start", "o": "end", "s": "split", "x": "toggle", "p": "around", "c": "chapter", "g": "gif",
             "v": "bigprev"}


def shape_name(w: int, h: int) -> str:
    """'16:9', '4:3', '9:16 vertical'... for the preview's title."""
    a = w / max(1, h)
    for name, v in (("16:9", 16 / 9), ("4:3", 4 / 3), ("3:2", 1.5), ("1:1 square", 1.0), ("9:16 vertical", 9 / 16),
                    ("3:4 vertical", 0.75), ("4:5 vertical", 0.8), ("21:9", 21 / 9)):
        if abs(a - v) / v < 0.03:
            return name
    return "vertical" if a < 1 else f"{a:.2f}:1"


def _ui_file() -> str:
    return os.path.join(en.APP_DATA, "window.json")


def load_ui() -> dict:
    try:
        with open(_ui_file(), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_ui(d: dict) -> None:
    try:
        os.makedirs(en.APP_DATA, exist_ok=True)
        with open(_ui_file(), "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=1)
    except Exception:
        pass


def parse_time(text: str) -> float | None:
    """'14:35.2', '1:02:03.5' or '95.5' -> seconds (None if it isn't a time)."""
    try:
        parts = [float(p) for p in text.strip().replace(",", ".").split(":")]
    except ValueError:
        return None
    if not 1 <= len(parts) <= 3 or any(p < 0 for p in parts):
        return None
    t = 0.0
    for p in parts:
        t = t * 60 + p
    return t


def _enable_dpi_awareness():
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title(f"{dc.APP_NAME} {dc.APP_VERSION}")
        root.geometry("1180x880")
        root.minsize(900, 640)
        self.files: list[str] = []
        self.session: dc.Session | None = None
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.sel_seg: int | None = None
        self.thumb_req = 0
        self.preview_t: float | None = None          # moment shown in the preview (used by Enhance)
        self.play_t = 0.0                            # playhead (session time)
        self.view: tuple[float, float] | None = None # zoomed timeline range (None = whole recording)
        self.ui = load_ui()                          # window layout remembered between runs
        self.prev_box = (PREVIEW_W, PREVIEW_H)       # size of the preview picture area (pixels)
        self.frame_overlay = None                    # crop of an open export window, drawn on the preview
        self.v_big = tk.BooleanVar(value=False)      # Bigger preview: clip list and settings hidden
        self._box_job = None
        self.sel_mark: int | None = None             # selected marker k (start of part k), nudged by arrows
        self.hover_mark: int | None = None
        self.snap_guide = None                       # (time, what) while a dragged marker is snapped
        self.v_snap = tk.BooleanVar(value=True)
        self.tip = None                              # hover preview window
        self.tip_req = 0
        self._tip_job = None
        self._tip_img = None
        self.drag = None
        self.history: list = []                      # undo snapshots
        self.player: pl.Player | None = None
        self.stop_out: float | None = None           # "play around this cut" stops here (export time)
        self.pop = None                              # larger preview window
        self.chapters_win = None
        self.clip_dialog = None
        self._last_img: Image.Image | None = None
        self._img_main = None
        self._img_pop = None
        self._drag_preview_job = None
        self._chapters_cache = None
        self.time_edit = None
        self.enh_settings = en.load_settings()       # remembered between runs
        self.v_fps60 = tk.BooleanVar(value=self.enh_settings.fps60)   # "Smooth 60 fps" (menu + Enhance window)
        self.v_fps60.trace_add("write", self._fps60_changed)
        self.enh_dialog = None
        self.enh_busy = False

        style = ttk.Style()
        try:
            style.theme_use("vista" if os.name == "nt" else "clam")
        except tk.TclError:
            pass
        style.configure("Big.TButton", font=("Segoe UI", 11, "bold"), padding=(14, 6))
        style.configure("Tool.TButton", padding=(2, 1))
        try:
            from tkinter import font as tkfont
            line = tkfont.nametofont("TkDefaultFont").metrics("linespace")
        except Exception:
            line = 16
        style.configure("Treeview", rowheight=max(22, line + 8))   # scales with Windows display zoom

        self._build()
        root.bind_all("<KeyPress>", self._on_key, add="+")
        root.bind_all("<Control-z>", lambda e: self._key_undo(e), add="+")
        root.bind_all("<Control-Z>", lambda e: self._key_undo(e), add="+")
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.after(100, self._poll)
        self.root.after(300, self._check_ffmpeg)
        self.root.after(150, self._restore_layout)

    def _restore_layout(self):
        self._set_top_height(self.ui.get("top_h"))
        if self.ui.get("big"):
            self.v_big.set(True)
            self._big_changed()

    def quit(self):
        self.pause()
        shutil.rmtree(pl.player_dir(), ignore_errors=True)
        self.root.destroy()

    # ------------------------------------------------------------------ UI
    def _build_menu(self):
        mb = tk.Menu(self.root)
        fm = tk.Menu(mb, tearoff=0)
        fm.add_command(label="Add files...", command=self.add_files)
        fm.add_command(label="Add folder...", command=self.add_folder)
        fm.add_separator()
        fm.add_command(label="Export GIF / clip...", command=self.open_clip)
        fm.add_separator()
        fm.add_command(label="Exit", command=self.quit)
        mb.add_cascade(label="File", menu=fm)
        self.menu_edit = tk.Menu(mb, tearoff=0, postcommand=lambda: self._menu_items(self.menu_edit))
        self._fill_edit_menu(self.menu_edit)
        mb.add_cascade(label="Edit", menu=self.menu_edit)
        em = tk.Menu(mb, tearoff=0)
        em.add_command(label="Enhance video...", command=self.open_enhance)
        em.add_checkbutton(label="Smooth 60 fps (AI frame interpolation)", variable=self.v_fps60,
                           onvalue=True, offvalue=False)
        em.add_separator()
        em.add_command(label="Download AI add-on...", command=self.download_ai)
        mb.add_cascade(label="Enhance", menu=em)
        vm = tk.Menu(mb, tearoff=0)
        vm.add_checkbutton(label="Bigger preview", accelerator="V", variable=self.v_big,
                           command=self._big_changed)
        vm.add_command(label="Preview window", command=self.open_pop)
        mb.add_cascade(label="View", menu=vm)
        hm = tk.Menu(mb, tearoff=0)
        hm.add_command(label="Save diagnostics...", command=self.save_diag)
        hm.add_command(label="Keyboard shortcuts", command=self.show_keys)
        hm.add_command(label="About", command=lambda: messagebox.showinfo(
            dc.APP_NAME, f"{dc.APP_NAME} {dc.APP_VERSION}\n\nhttps://github.com/ShadowStacker/FPV-Video-Editor"))
        mb.add_cascade(label="Help", menu=hm)
        self.menu_enh, self.menu_help = em, hm
        self.ctx_menu = tk.Menu(self.root, tearoff=0, postcommand=lambda: self._menu_items(self.ctx_menu))
        self._fill_edit_menu(self.ctx_menu)
        self.mark_menu = tk.Menu(self.root, tearoff=0)
        self.root.config(menu=mb)

    def _fill_edit_menu(self, m: tk.Menu):
        m.add_command(label="Set start here", accelerator="I", command=lambda: self.act("start"))
        m.add_command(label="Set end here", accelerator="O", command=lambda: self.act("end"))
        m.add_command(label="Split here", accelerator="S", command=lambda: self.act("split"))
        m.add_command(label="Cut this part", accelerator="X", command=lambda: self.act("toggle"))
        m.add_command(label="Play around this cut", accelerator="P", command=lambda: self.act("around"))
        m.add_separator()
        m.add_command(label="Previous cut / split", accelerator="[", command=lambda: self.jump_mark(-1))
        m.add_command(label="Next cut / split", accelerator="]", command=lambda: self.jump_mark(1))
        m.add_checkbutton(label="Snap to playhead, chapters and file starts", variable=self.v_snap)
        m.add_separator()
        m.add_command(label="Add chapter here", accelerator="C", command=lambda: self.act("chapter"))
        m.add_command(label="Chapters...", command=lambda: self.act("chapters"))
        m.add_separator()
        m.add_command(label="Export GIF of this part...", accelerator="G", command=self.open_clip)
        m.add_separator()
        m.add_command(label="Zoom to this part", command=lambda: self.act("zoomsel"))
        m.add_command(label="Show the whole recording", command=lambda: self.act("zoomall"))
        m.add_separator()
        m.add_command(label="Undo", accelerator="Ctrl+Z", command=lambda: self.act("undo"))
        m.add_command(label="Reset to detected cuts", command=lambda: self.act("reset"))

    def _menu_items(self, m: tk.Menu):
        s = self.session
        ok = s is not None and not self.busy
        edit = ok and not self.enh_busy
        sg = s.segments[self.sel_seg] if ok and self.sel_seg is not None and self.sel_seg < len(s.segments) else None
        try:
            for i in range(m.index("end") + 1):
                if m.type(i) != "command":
                    continue
                label = m.entrycget(i, "label")
                if label in ("Cut this part", "Keep this part"):
                    m.entryconfigure(i, label="Keep this part" if sg is not None and sg.action == "cut"
                                     else "Cut this part")
                want = ok
                if label in ("Set start here", "Set end here", "Split here", "Cut this part", "Keep this part",
                             "Add chapter here", "Reset to detected cuts"):
                    want = edit and sg is not None
                elif label == "Undo":
                    want = edit and bool(self.history)
                elif label == "Show the whole recording":
                    want = ok and self.view is not None
                m.entryconfigure(i, state="normal" if want else "disabled")
        except tk.TclError:
            pass

    def _menu_states(self):
        ready = "normal" if (self.session is not None and not self.busy and not self.enh_busy) else "disabled"
        try:
            self.menu_enh.entryconfigure(0, state=ready)
            self.menu_help.entryconfigure(0, state=ready)
        except (tk.TclError, AttributeError):
            pass

    def _build(self):
        r = self.root
        self._build_menu()
        top = ttk.Frame(r, padding=(10, 8, 10, 0))
        top.pack(fill="x")
        ttk.Button(top, text="Add files...", command=self.add_files).pack(side="left")
        ttk.Button(top, text="Add folder...", command=self.add_folder).pack(side="left", padx=(6, 0))
        ttk.Button(top, text="Remove", command=self.remove_files).pack(side="left", padx=(6, 0))
        ttk.Button(top, text="Clear", command=self.clear_files).pack(side="left", padx=(6, 0))
        self.files_lbl = ttk.Label(top, text="No files added")
        self.files_lbl.pack(side="left", padx=12)

        # the top row (clips, settings, preview) and the rest, with a handle between them to drag
        self.paned = tk.PanedWindow(r, orient="vertical", sashwidth=8, sashrelief="flat", bd=0,
                                    bg="#d6d6d6", opaqueresize=True)
        self.paned.pack(fill="both", expand=True)
        mid = ttk.Frame(self.paned, padding=(10, 6))
        lower = ttk.Frame(self.paned)
        self.mid, self.lower = mid, lower
        self.paned.add(mid, minsize=230, stretch="never")
        self.paned.add(lower, minsize=300, stretch="always")
        self.paned.bind("<ButtonRelease-1>", lambda e: self._sash_moved())
        # file list
        lf = ttk.LabelFrame(mid, text="DVR clips (played in name order)", padding=4)
        lf.pack(side="left", fill="both", expand=True)
        self.lf = lf
        self.lb = tk.Listbox(lf, selectmode="extended", height=9, activestyle="none")
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.lb.yview)
        self.lb.configure(yscrollcommand=sb.set)
        self.lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")

        # settings
        sf = ttk.LabelFrame(mid, text="Settings", padding=8)
        sf.pack(side="left", fill="y", padx=8)
        self.sf = sf
        defaults = dc.Settings()
        self.v_min = tk.StringVar(value=f"{defaults.min_cut:g}")
        self.v_pad = tk.StringVar(value=f"{defaults.pad:.1f}")
        self.v_cover = tk.StringVar(value=f"{defaults.snow_cover * 100:.0f}")
        self.v_fmt = tk.StringVar(value=".avi")
        self.v_report = tk.BooleanVar(value=False)
        self.v_faint = tk.BooleanVar(value=defaults.faint_protect)
        self.v_trim = tk.BooleanVar(value=defaults.trim_stats)
        row = 0
        ttk.Label(sf, text="Cut static longer than").grid(row=row, column=0, sticky="w")
        e = ttk.Spinbox(sf, from_=0.5, to=120, increment=0.5, width=6, textvariable=self.v_min,
                        command=self.reapply)
        e.grid(row=row, column=1, padx=4)
        e.bind("<Return>", lambda ev: self.reapply())
        e.bind("<FocusOut>", lambda ev: self.reapply())
        ttk.Label(sf, text="seconds").grid(row=row, column=2, sticky="w")
        row += 1
        ttk.Label(sf, text="Keep static at each cut").grid(row=row, column=0, sticky="w")
        e = ttk.Spinbox(sf, from_=0, to=5, increment=0.1, width=6, textvariable=self.v_pad,
                        command=self.reapply)
        e.grid(row=row, column=1, padx=4)
        e.bind("<Return>", lambda ev: self.reapply())
        e.bind("<FocusOut>", lambda ev: self.reapply())
        ttk.Label(sf, text="seconds").grid(row=row, column=2, sticky="w")
        row += 1
        ttk.Label(sf, text="Static = snow covers at least").grid(row=row, column=0, sticky="w")
        e = ttk.Spinbox(sf, from_=50, to=100, increment=5, width=6, textvariable=self.v_cover,
                        command=self.reapply)
        e.grid(row=row, column=1, padx=4)
        e.bind("<Return>", lambda ev: self.reapply())
        e.bind("<FocusOut>", lambda ev: self.reapply())
        ttk.Label(sf, text="% of frame").grid(row=row, column=2, sticky="w")
        row += 1
        ttk.Checkbutton(sf, text="Protect faint picture hidden in static (crash finding)",
                        variable=self.v_faint, command=self.reapply).grid(row=row, column=0, columnspan=3,
                                                                           sticky="w", pady=(4, 0))
        row += 1
        ttk.Checkbutton(sf, text="Trim post-flight STATS screen (landed -> unplugged)",
                        variable=self.v_trim, command=self.reapply).grid(row=row, column=0, columnspan=3,
                                                                          sticky="w")
        row += 1
        ttk.Separator(sf).grid(row=row, column=0, columnspan=3, sticky="ew", pady=6)
        row += 1
        ttk.Label(sf, text="Output:").grid(row=row, column=0, sticky="w")
        row += 1
        ttk.Radiobutton(sf, text="AVI - same format as the originals", value=".avi",
                        variable=self.v_fmt, command=self._fmt_changed).grid(row=row, column=0, columnspan=3,
                                                                             sticky="w")
        row += 1
        ttk.Radiobutton(sf, text="MKV - adds a chapter marker for each flight", value=".mkv",
                        variable=self.v_fmt, command=self._fmt_changed).grid(row=row, column=0, columnspan=3,
                                                                             sticky="w")
        row += 1
        mk = ttk.Frame(sf)
        mk.grid(row=row, column=0, columnspan=3, sticky="w", padx=(22, 0))
        self.v_mkv_shape = tk.StringVar(value=MKV_SHAPES["auto"])
        self.v_mkv_rot = tk.StringVar(value="0°")
        self.cb_mkv_shape = ttk.Combobox(mk, values=list(MKV_SHAPES.values()), textvariable=self.v_mkv_shape,
                                         state="disabled", width=13)
        self.cb_mkv_shape.pack(side="left")
        ttk.Label(mk, text="turn").pack(side="left", padx=(6, 3))
        self.cb_mkv_rot = ttk.Combobox(mk, values=["0°", "90°", "180°", "270°"], textvariable=self.v_mkv_rot,
                                       state="disabled", width=5)
        self.cb_mkv_rot.pack(side="left")
        row += 1
        ttk.Checkbutton(sf, text="Also save signal-loss report (snapshots + clips)",
                        variable=self.v_report).grid(row=row, column=0, columnspan=3, sticky="w", pady=(4, 0))
        row += 1
        self.v_chtxt = tk.BooleanVar(value=self.enh_settings.chapters_txt)
        self.v_chtxt.trace_add("write", self._chtxt_changed)
        ttk.Checkbutton(sf, text="Save chapter list next to exports (..._chapters.txt)",
                        variable=self.v_chtxt).grid(row=row, column=0, columnspan=3, sticky="w")

        # preview (a small player)
        pf = ttk.LabelFrame(mid, text="Preview", padding=4)
        pf.pack(side="left", fill="y")
        self.pf = pf
        # the picture area takes the height of the top row; its width follows the video's shape
        self.prev_area = tk.Frame(pf, bg="#202020", width=PREVIEW_W, height=PREVIEW_H)
        self.prev_area.pack_propagate(False)
        self._blank = tk.PhotoImage(width=PREVIEW_W, height=PREVIEW_H)
        self.prev = tk.Label(self.prev_area, image=self._blank, bg="#202020", fg="#bbbbbb", bd=0,
                             text="Click the timeline or\na segment to preview", compound="center")
        self.prev.pack(fill="both", expand=True)
        self.prev_area.bind("<Configure>", self._area_resized)
        self.prev.bind("<Double-Button-1>", lambda e: self.open_pop())
        ctl = ttk.Frame(pf)
        ctl.pack(fill="x", pady=(3, 0))
        ttk.Button(ctl, text="|◀", width=3, style="Tool.TButton", command=lambda: self.step(-1)).pack(side="left")
        self.btn_play = ttk.Button(ctl, text="▶", width=3, style="Tool.TButton", command=self.toggle_play)
        self.btn_play.pack(side="left", padx=2)
        ttk.Button(ctl, text="▶|", width=3, style="Tool.TButton", command=lambda: self.step(1)).pack(side="left")
        self.v_speed = tk.StringVar(value="1×")
        cb = ttk.Combobox(ctl, values=list(SPEED_LABELS), textvariable=self.v_speed, state="readonly", width=4)
        cb.pack(side="left", padx=(6, 2))
        cb.bind("<<ComboboxSelected>>", lambda e: self._restart_play())
        self.v_mode = tk.StringVar(value=MODES[0])
        cb = ttk.Combobox(ctl, values=MODES, textvariable=self.v_mode, state="readonly", width=11)
        cb.pack(side="left", padx=2)
        cb.bind("<<ComboboxSelected>>", lambda e: (self._restart_play(), self._caption()))
        ttk.Button(ctl, text="⤢", width=3, style="Tool.TButton", command=self.open_pop).pack(side="right")
        self.prev_cap = ttk.Label(pf, text="", width=46, anchor="center", justify="center")
        self.prev_cap.pack(side="bottom", fill="x")
        ctl.pack_forget()
        ctl.pack(side="bottom", fill="x", pady=(3, 0))
        self.prev_area.pack(side="top", fill="both", expand=True)

        # analyse / export bar
        bar = ttk.Frame(lower, padding=(10, 2))
        bar.pack(fill="x")
        self.btn_an = ttk.Button(bar, text="1.  Analyse", style="Big.TButton", command=self.analyse)
        self.btn_an.pack(side="left")
        self.btn_ex = ttk.Button(bar, text="2.  Export video...", style="Big.TButton",
                                 command=self.export, state="disabled")
        self.btn_ex.pack(side="left", padx=8)
        self.btn_cancel = ttk.Button(bar, text="Cancel", command=self.do_cancel, state="disabled")
        self.btn_cancel.pack(side="left")
        self.btn_enh = ttk.Button(bar, text="3.  Enhance video...", style="Big.TButton",
                                  command=self.open_enhance, state="disabled")
        self.btn_enh.pack(side="left", padx=(0, 8), before=self.btn_cancel)
        self.summary = ttk.Label(bar, text="", font=("Segoe UI", 10, "bold"))
        self.summary.pack(side="left", padx=14)

        # timeline
        tf = ttk.Frame(lower, padding=(10, 4))
        tf.pack(fill="x")
        tb = ttk.Frame(tf)
        tb.pack(fill="x", pady=(0, 3))
        for txt, cmd in (("✂ Split at playhead", lambda: self.act("split")),
                         ("◀ Prev cut", lambda: self.jump_mark(-1)), ("Next cut ▶", lambda: self.jump_mark(1)),
                         ("−", lambda: self.zoom(1.6)), ("+", lambda: self.zoom(1 / 1.6)),
                         ("Fit", lambda: self.act("zoomall")), ("↶ Undo", lambda: self.act("undo"))):
            kw = {"width": 3 if len(txt) == 1 else 0}
            ttk.Button(tb, text=txt, style="Tool.TButton", command=cmd, **kw).pack(side="left", padx=(0, 4))
            if txt == "Next cut ▶":
                ttk.Checkbutton(tb, text="Snap", variable=self.v_snap).pack(side="left", padx=(6, 12))
        self.timecode = ttk.Label(tb, text="", font=("Segoe UI", 9, "bold"))
        self.timecode.pack(side="right")
        self.cv = tk.Canvas(tf, height=TIMELINE_H, bg=COL_BG, highlightthickness=1, highlightbackground="#bbbbbb",
                            takefocus=1)
        self.cv.pack(fill="x")
        self.cv.bind("<Configure>", lambda e: self.draw_timeline())
        self.cv.bind("<ButtonPress-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_drag)
        self.cv.bind("<ButtonRelease-1>", self.on_release)
        self.cv.bind("<Motion>", self.on_hover)
        self.cv.bind("<Leave>", self.on_leave)
        self.cv.bind("<Double-Button-1>", self.on_timeline_double)
        self.cv.bind("<Button-3>", self.on_timeline_menu)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.cv.bind("<Shift-MouseWheel>", lambda e: self.on_wheel(e, pan=True))
        self.cv.bind("<Button-4>", lambda e: self.on_wheel(e, delta=120))
        self.cv.bind("<Button-5>", lambda e: self.on_wheel(e, delta=-120))
        self.cv.bind("<Shift-Button-4>", lambda e: self.on_wheel(e, delta=120, pan=True))
        self.cv.bind("<Shift-Button-5>", lambda e: self.on_wheel(e, delta=-120, pan=True))
        leg = ttk.Frame(tf)
        leg.pack(fill="x", pady=(2, 0))
        for col, txt in ((COL_GOOD, "Good signal"), (COL_WEAK, "Weak / breaking up (always kept)"),
                         (COL_SNOW, "No signal (static)"), (COL_STATS, "STATS screen"), (COL_KEEP, "Exported"),
                         (COL_CUT, "Cut out")):
            c = tk.Canvas(leg, width=14, height=14, highlightthickness=0)
            c.create_rectangle(1, 1, 13, 13, fill=col, outline="#888888")
            c.pack(side="left", padx=(8, 3))
            ttk.Label(leg, text=txt).pack(side="left")
        ttk.Label(leg, text="     ⚠ = signal faded before it was lost").pack(side="left")

        # segments table
        tb = ttk.Frame(lower, padding=(10, 4, 10, 4))
        tb.pack(fill="both", expand=True)
        cols = ("n", "start", "end", "len", "action", "what", "src")
        self.tv = ttk.Treeview(tb, columns=cols, show="headings", selectmode="browse")
        for c, txt, w, anc in (("n", "#", 40, "e"), ("start", "Start", 90, "e"), ("end", "End", 90, "e"),
                               ("len", "Length", 70, "e"), ("action", "Action", 70, "center"),
                               ("what", "What happened  (double-click a row to switch Keep / Cut, "
                                        "a Start or End time to type it)", 520, "w"),
                               ("src", "Starts in file", 170, "w")):
            self.tv.heading(c, text=txt)
            self.tv.column(c, width=w, anchor=anc, stretch=(c == "what"))
        self.tv.tag_configure("cut", foreground="#888888")
        self.tv.tag_configure("warn", background="#ffe9c7")
        self.tv.tag_configure("weak", background="#fff7e0")
        sb2 = ttk.Scrollbar(tb, orient="vertical", command=self.tv.yview)
        self.tv.configure(yscrollcommand=sb2.set)
        self.tv.pack(side="left", fill="both", expand=True)
        sb2.pack(side="left", fill="y")
        self.tv.bind("<<TreeviewSelect>>", self.on_select)
        self.tv.bind("<Double-1>", self.on_table_double)
        self.tv.bind("<Button-3>", self.on_table_menu)
        self.tv.bind("<space>", lambda e: (self.toggle_play(), "break")[1])

        # status
        st = ttk.Frame(r, padding=(10, 0, 10, 8))
        st.pack(fill="x")
        self.pb = ttk.Progressbar(st, mode="determinate", maximum=1000)
        self.pb.pack(fill="x")
        self.status = ttk.Label(st, text="Add your DVR clips, then press Analyse.")
        self.status.pack(fill="x")

    # --------------------------------------------------------------- files
    def _fmt_changed(self):
        st = "readonly" if self.v_fmt.get() == ".mkv" else "disabled"
        self.cb_mkv_shape.configure(state=st)
        self.cb_mkv_rot.configure(state=st)

    def _set_files(self, files):
        seen, out = set(), []
        for f in sorted(files, key=dc.natural_key):
            k = os.path.normcase(os.path.abspath(f))
            if k not in seen:
                seen.add(k)
                out.append(os.path.abspath(f))
        self.files = out
        self.lb.delete(0, "end")
        for f in self.files:
            self.lb.insert("end", os.path.basename(f) + "    (" + os.path.dirname(f) + ")")
        n = len(self.files)
        self.files_lbl.configure(text=f"{n} file{'s' if n != 1 else ''}" if n else "No files added")
        self._invalidate()

    def _invalidate(self):
        self.pause()
        self.session = None
        self.sel_seg = None
        self.history = []
        self.view = None
        self.sel_mark = None
        self.pf.configure(text="Preview")
        self.play_t = 0.0
        self._chapters_cache = None
        self.btn_ex.configure(state="disabled")
        self.btn_enh.configure(state="disabled")
        self._menu_states()
        self.tv.delete(*self.tv.get_children())
        self.summary.configure(text="")
        if self.chapters_win is not None:
            self.chapters_win.close()
        self.draw_timeline()

    def add_files(self):
        if self.busy:
            return
        fs = filedialog.askopenfilenames(
            title="Select DVR clips",
            filetypes=[("Video files", " ".join("*" + e for e in VIDEO_EXT) + " " +
                        " ".join("*" + e.upper() for e in VIDEO_EXT)), ("All files", "*.*")])
        if fs:
            self._set_files(self.files + list(fs))

    def add_folder(self):
        if self.busy:
            return
        d = filedialog.askdirectory(title="Select the folder with the DVR clips")
        if d:
            fs = [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(VIDEO_EXT)]
            if not fs:
                messagebox.showinfo(dc.APP_NAME, "No video files found in that folder.")
            self._set_files(self.files + fs)

    def remove_files(self):
        if self.busy:
            return
        sel = set(self.lb.curselection())
        self._set_files([f for i, f in enumerate(self.files) if i not in sel])

    def clear_files(self):
        if not self.busy:
            self._set_files([])

    # ------------------------------------------------------------ settings
    def _settings(self) -> dc.Settings:
        def num(v, d, lo, hi):
            try:
                x = float(v.get())
            except ValueError:
                x = d
            x = min(hi, max(lo, x))
            return x
        d = dc.Settings()
        return dc.Settings(min_cut=num(self.v_min, d.min_cut, 0.5, 600),
                           pad=num(self.v_pad, d.pad, 0.0, 10),
                           faint_protect=bool(self.v_faint.get()),
                           snow_cover=num(self.v_cover, d.snow_cover * 100, 30, 100) / 100.0,
                           trim_stats=bool(self.v_trim.get()))

    def reapply(self):
        if self.session is None or self.busy or self.enh_busy:
            return
        st = self._settings()
        old = self.session.settings
        if (st.min_cut, st.pad, st.faint_protect, st.snow_cover, st.trim_stats) == \
                (old.min_cut, old.pad, old.faint_protect, old.snow_cover, old.trim_stats):
            return
        had_edits = self.session.edited
        self.push_undo()
        dc.classify(self.session, st)
        self.session.edited = False
        self.after_edit()
        self.status.configure(text="Settings applied." + ("  Your own cut changes were reset (Edit > Undo brings "
                                                         "them back)." if had_edits else ""))

    # ------------------------------------------------------------- workers
    def _set_busy(self, busy: bool):
        self.busy = busy
        self.btn_an.configure(state="disabled" if busy else "normal")
        self.btn_ex.configure(state="disabled" if busy or self.session is None else "normal")
        self.btn_enh.configure(state="disabled" if busy or self.session is None else "normal")
        self._menu_states()
        self.btn_cancel.configure(state="normal" if busy else "disabled")
        self.root.configure(cursor="watch" if busy else "")

    def do_cancel(self):
        self.cancel.set()
        self.status.configure(text="Cancelling...")

    def _check_ffmpeg(self):
        try:
            dc.tool("ffmpeg")
            dc.tool("ffprobe")
        except FileNotFoundError as e:
            messagebox.showerror(dc.APP_NAME, str(e) + "\n\nSee README.txt for how to get FFmpeg.")

    def analyse(self):
        if self.busy:
            return
        if not self.files:
            messagebox.showinfo(dc.APP_NAME, "Add some DVR clips first.")
            return
        self._invalidate()
        self.cancel.clear()
        self._set_busy(True)
        files, st = list(self.files), self._settings()

        def work():
            try:
                s = dc.analyze_files(files, lambda f, m: self.q.put(("progress", f, m)), self.cancel, st)
                self.q.put(("analysed", s))
            except dc.Cancelled:
                self.q.put(("cancelled",))
            except Exception as e:
                self.q.put(("error", f"{e}", traceback.format_exc()))
        threading.Thread(target=work, daemon=True).start()

    def _chtxt_changed(self, *_):
        self.enh_settings.chapters_txt = bool(self.v_chtxt.get())
        en.save_settings(self.enh_settings)

    def _fps60_changed(self, *_):
        self.enh_settings.fps60 = bool(self.v_fps60.get())
        en.save_settings(self.enh_settings)

    def open_enhance(self):
        if self.session is None or self.busy:
            messagebox.showinfo(dc.APP_NAME, "Analyse your clips first.")
            return
        if self.enh_dialog is not None and self.enh_dialog.winfo_exists():
            self.enh_dialog.lift()
            return
        self.enh_dialog = enhance_ui.EnhanceDialog(self)

    def lock_for_enhance(self, busy: bool):
        """While the Enhance window is working, the session must not change underneath it."""
        self.enh_busy = busy
        st = "disabled" if busy else "normal"
        self.btn_an.configure(state=st)
        self.btn_ex.configure(state="disabled" if busy or self.session is None else "normal")
        self._menu_states()

    def download_ai(self):
        if en.ai_installed() and en.rife_new_installed():
            messagebox.showinfo(dc.APP_NAME, "The AI add-on is already installed.")
            return
        if self.session is None:
            messagebox.showinfo(dc.APP_NAME, "Open the Enhance window (after Analyse) to download the AI add-on.")
            return
        self.open_enhance()
        if self.enh_dialog is not None:
            self.enh_dialog.download_ai()

    def save_diag(self):
        """Measurements + sample frames in one zip, for tuning the detector on this footage."""
        s = self.session
        if self.busy or s is None:
            return
        first = os.path.splitext(os.path.basename(s.clips[0].path))[0]
        last = os.path.splitext(os.path.basename(s.clips[-1].path))[0]
        name = f"{first}-{last}_diagnostics.zip" if first != last else f"{first}_diagnostics.zip"
        out = filedialog.asksaveasfilename(
            title="Save diagnostics as", initialdir=os.path.dirname(s.clips[0].path),
            initialfile=name, defaultextension=".zip", filetypes=[("Zip file", "*.zip")])
        if not out:
            return
        self.cancel.clear()
        self._set_busy(True)

        def work():
            try:
                info = dc.save_diagnostics(s, out, lambda f, m: self.q.put(("progress", f, m)), self.cancel)
                self.q.put(("diag_saved", info))
            except dc.Cancelled:
                for f in (out, out + ".part"):
                    try:
                        os.remove(f)
                    except OSError:
                        pass
                self.q.put(("cancelled",))
            except Exception as e:
                self.q.put(("error", f"{e}", traceback.format_exc()))
        threading.Thread(target=work, daemon=True).start()

    def export(self):
        s = self.session
        if self.busy or s is None:
            return
        if not s.keep_mask().any():
            messagebox.showinfo(dc.APP_NAME, "Everything is marked as Cut - nothing to export.")
            return
        ext = self.v_fmt.get()
        first = os.path.splitext(os.path.basename(s.clips[0].path))[0]
        last = os.path.splitext(os.path.basename(s.clips[-1].path))[0]
        name = f"{first}-{last}_stitched{ext}" if first != last else f"{first}_stitched{ext}"
        out = filedialog.asksaveasfilename(
            title="Save stitched video as", initialdir=os.path.dirname(s.clips[0].path),
            initialfile=name, defaultextension=ext,
            filetypes=[("AVI video", "*.avi"), ("Matroska video", "*.mkv")] if ext == ".avi"
            else [("Matroska video", "*.mkv"), ("AVI video", "*.avi")])
        if not out:
            return
        if os.path.splitext(out)[1].lower() not in (".avi", ".mkv"):
            out += ext
        srcs = {os.path.normcase(os.path.abspath(c.path)) for c in s.clips}
        if os.path.normcase(os.path.abspath(out)) in srcs:
            messagebox.showerror(dc.APP_NAME, "Choose a different file name - that is one of the original clips.")
            return
        odd = s.shapes()
        if odd and not messagebox.askyesno(dc.APP_NAME, (
                "These files have a different picture size from the first one "
                f"({s.display_size[0]}x{s.display_size[1]}):\n\n"
                + "\n".join(f"  {n}: {w}x{h}" for n, (w, h) in odd[:8])
                + "\n\nA lossless export copies the pictures as they are, so most players show the joined "
                  "file badly. Enhance video and Export GIF / clip fit every file into one frame instead.\n\n"
                  "Export losslessly anyway?")):
            return
        mkv_shape = next((k for k, v in MKV_SHAPES.items() if v == self.v_mkv_shape.get()), "auto")
        mkv_rot = int(self.v_mkv_rot.get().rstrip("°") or 0)
        self.pause()
        self.cancel.clear()
        self._set_busy(True)
        want_report = bool(self.v_report.get())
        chtxt = bool(self.v_chtxt.get())

        def work():
            try:
                info = dc.export_video(s, out, lambda f, m: self.q.put(("progress", f, m)), self.cancel,
                                       chapters_txt=chtxt, shape=mkv_shape, rotate=mkv_rot)
                rep = None
                if want_report:
                    rep = dc.write_report(s, out, lambda f, m: self.q.put(("progress", f, m)), self.cancel)
                self.q.put(("exported", out, rep, info))
            except dc.Cancelled:
                try:
                    if os.path.exists(out):
                        os.remove(out)
                except OSError:
                    pass
                self.q.put(("cancelled",))
            except Exception as e:
                self.q.put(("error", f"{e}", traceback.format_exc()))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "progress":
                    self.pb.configure(value=int(msg[1] * 1000))
                    self.status.configure(text=msg[2])
                elif kind == "analysed":
                    self._set_busy(False)
                    self.pb.configure(value=1000)
                    self.show_session(msg[1])
                elif kind == "diag_saved":
                    info = msg[1]
                    self._set_busy(False)
                    self.pb.configure(value=1000)
                    self.status.configure(text=f"Saved {info['path']}")
                    if messagebox.askyesno(
                            dc.APP_NAME,
                            f"Diagnostics saved ({info['size'] / 1e6:.1f} MB, {info['frames']} sample frames):\n"
                            f"{info['path']}\n\nUpload this zip file in your chat with Claude so the "
                            f"detector can be tuned to your footage.\n\nOpen the folder now?"):
                        self._open_path(os.path.dirname(info["path"]))
                elif kind == "exported":
                    _, out, rep, info = msg
                    self._set_busy(False)
                    self.pb.configure(value=1000)
                    self.status.configure(text=f"Saved {out}")
                    text = f"Saved:\n{out}\n\nLength {dc.fmt_time(info['duration'])}, no re-encoding (original quality)."
                    if info.get("chapters_txt"):
                        text += f"\n\nChapter list (to paste into a video description):\n{info['chapters_txt']}"
                    if rep:
                        text += f"\n\nSignal-loss report:\n{rep}"
                    text += "\n\nOpen the folder now?"
                    if messagebox.askyesno(dc.APP_NAME, text):
                        self._open_path(os.path.dirname(out))
                        if rep:
                            webbrowser.open("file:///" + rep.replace("\\", "/"))
                elif kind == "cancelled":
                    self._set_busy(False)
                    self.pb.configure(value=0)
                    self.status.configure(text="Cancelled.")
                elif kind == "error":
                    self._set_busy(False)
                    self.pb.configure(value=0)
                    self.status.configure(text="Error: " + msg[1].splitlines()[0][:150])
                    messagebox.showerror(dc.APP_NAME, msg[1][:3000])
                elif kind == "thumb":
                    _, req, png = msg
                    if req == self.thumb_req and self.player is None:
                        self._show_png(png)
                elif kind == "pair":
                    _, req, img, cap = msg
                    if req == self.thumb_req and self.player is None and img is not None:
                        self._show_img(img)
                        self.prev_cap.configure(text=cap)
                elif kind == "tip":
                    _, req, img, text, xr = msg
                    if req == self.tip_req and self.drag is None:
                        self._show_tip(img, text, xr)
        except queue.Empty:
            pass
        self.root.after(80, self._poll)

    def show_session(self, s: dc.Session):
        self.session = s
        self._chapters_cache = None
        self._set_busy(False)
        self.fill_table()
        self.draw_timeline()
        n_warn = sum(1 for g in s.segments if g.warn)
        txt = ("Analysis done. Space plays the preview. Drag a marker on the timeline to move a cut, double-click "
               "a Start or End time to type it, or right-click for more.")
        if n_warn:
            txt = f"⚠ {n_warn} suspicious signal loss{'es' if n_warn > 1 else ''} found.  " + txt
        odd = s.shapes()
        if odd:
            txt = (f"⚠ {len(odd)} file{'s' if len(odd) > 1 else ''} with a different picture size "
                   f"({odd[0][0]}: {odd[0][1][0]}x{odd[0][1][1]}). Enhance video and GIF / clip fit them into one "
                   f"frame; the lossless export can't join them cleanly.  ") + txt
        self.status.configure(text=txt)
        w, h = s.display_size
        self.pf.configure(text=f"Preview  ·  {w}x{h}  ·  {shape_name(w, h)}" + ("  (mixed sizes)" if odd else ""))
        if not self.v_big.get():      # vertical video gets a taller top row (each shape remembers its own)
            self._set_top_height(self.ui.get(self._top_key(), 470 if h > w else None))
        self._fit_area()
        warn_rows = [i for i, g in enumerate(s.segments) if g.warn]
        first = warn_rows[0] if warn_rows else next((i for i, g in enumerate(s.segments) if g.action == "keep"), 0)
        if s.segments:
            self.tv.selection_set(str(first))
            self.tv.see(str(first))

    @staticmethod
    def _open_path(p):
        try:
            if os.name == "nt":
                os.startfile(p)  # noqa
            else:
                webbrowser.open("file://" + p)
        except Exception:
            pass

    def show_keys(self):
        messagebox.showinfo("Keyboard shortcuts", (
            "Space\tplay / pause the preview\n"
            "← →\tone frame back / forward (Shift: 1 second)\n"
            "\twhile a marker is selected (blue), move that marker instead\n"
            "[ / ]\tjump to the previous / next cut or split and select its marker\n"
            "Delete\tremove the selected marker (joins the two parts)\n"
            "Esc\tdeselect the marker\n"
            "I / O\tset the start / end of the selected part at the playhead\n"
            "S\tsplit at the playhead\n"
            "X\tcut / keep the selected part\n"
            "P\tplay 3 seconds either side of the nearest cut\n"
            "C\tadd a chapter at the playhead\n"
            "G\texport a GIF (or WebP / MP4 clip) of the selected part\n"
            "Ctrl+Z\tundo\n\n"
            "Timeline: every cut has a marker (orange = your split, grey = found by Analyse). Drag a marker to "
            "move it; it snaps to the playhead, chapters and file starts (hold Alt to drag freely). Right-click "
            "a marker for its options. Double-click a part to cut / keep it. Scroll to zoom, Shift+scroll to "
            "move sideways, or drag the box in the overview strip at the bottom."))

    # ------------------------------------------------------------- table
    def fill_table(self):
        s = self.session
        self.tv.delete(*self.tv.get_children())
        if s is None:
            return
        for i, sg in enumerate(s.segments):
            c, ts = s.locate(sg.t0)
            tags = []
            if sg.action == "cut":
                tags.append("cut")
            if sg.warn:
                tags.append("warn")
            elif sg.kind == "signal" and sg.weak_pct >= 10:
                tags.append("weak")
            what = ("⚠ " if sg.warn else "") + sg.label
            self.tv.insert("", "end", iid=str(i), tags=tags, values=(
                i + 1, dc.fmt_time(sg.t0, True), dc.fmt_time(sg.t1, True), f"{sg.duration:.1f}s",
                "KEEP" if sg.action == "keep" else "CUT", what,
                f"{os.path.basename(c.path)} @ {dc.fmt_time(ts)}"))
        if self.sel_seg is not None and self.sel_seg < len(s.segments):
            self._select_row(self.sel_seg)
        self._update_summary()

    def _select_row(self, i: int):
        """Select a row without moving the playhead (on_select ignores the row that is already sel_seg)."""
        self.tv.selection_set(str(i))
        self.tv.see(str(i))

    def _update_summary(self):
        s = self.session
        if s is None:
            self.summary.configure(text="")
            return
        flights = len({sg.flight for sg in s.segments if sg.kind == "signal" and sg.action == "keep"})
        cuts = sum(1 for sg in s.segments if sg.action == "cut")
        self.summary.configure(text=f"Recorded {dc.fmt_time(s.duration)}   →   output {dc.fmt_time(s.kept_duration())}"
                                    f"     ({flights} flight{'s' if flights != 1 else ''}, {cuts} cut{'s' if cuts != 1 else ''})")

    def on_select(self, event=None):
        s = self.session
        sel = self.tv.selection()
        if s is None or not sel:
            return
        i = int(sel[0])
        if i == self.sel_seg:
            return
        self.sel_seg = i
        self.sel_mark = None
        self.pause()
        self.draw_timeline()
        sg = s.segments[i]
        if sg.kind == "nosignal" and i > 0:
            lc = dc.last_clear_frame(s, i)
            if lc is not None:
                self.show_at(float(s.t[lc]), "Last clear frame before loss")
                return
        self.show_at(min(sg.t0 + min(1.0, sg.duration / 2), sg.t1 - 0.05))

    def on_table_double(self, ev):
        s = self.session
        row = self.tv.identify_row(ev.y)
        if s is None or not row:
            return "break"
        col = self.tv.identify_column(ev.x)
        i = int(row)
        if col in ("#2", "#3"):
            self.edit_time(i, "start" if col == "#2" else "end")
        else:
            self.sel_seg = i
            self.act("toggle")
        return "break"

    def on_table_menu(self, ev):
        row = self.tv.identify_row(ev.y)
        if self.session is None or not row:
            return
        if int(row) != self.sel_seg:
            self.tv.selection_set(row)
            self.on_select()
        self.ctx_menu.tk_popup(ev.x_root, ev.y_root)

    def edit_time(self, i: int, which: str):
        s = self.session
        if self._locked():
            return
        lim = dc.edge_limits(s, i, which)
        if lim is None:
            self.status.configure(text="The recording's own start and end can't move.")
            return
        self.pause()
        self.sel_seg = i
        self.sel_mark = None
        self._select_row(i)
        bbox = self.tv.bbox(str(i), "#2" if which == "start" else "#3")
        if not bbox:
            return
        x, y, w, h = bbox
        sg = s.segments[i]
        var = tk.StringVar(value=dc.fmt_time(sg.t0 if which == "start" else sg.t1, True))
        e = tk.Entry(self.tv, textvariable=var, font=("Consolas", 10), justify="right", relief="solid", bd=1)
        e.place(x=x, y=y, width=max(w, 100), height=h)
        e.focus_set()
        e.select_range(0, "end")
        self.time_edit = e
        self.status.configure(text="Type a time like 14:35.200 and press Enter (Esc cancels).")

        def done(apply: bool):
            if self.time_edit is not e:
                return
            if apply:
                t = parse_time(var.get())
                if t is None or t < lim[0] - 1e-3 or t > lim[1] + 1e-3:
                    e.configure(bg="#fff1f0", fg="#b3261e")
                    self.status.configure(text=(f"{which.capitalize()} must be between {dc.fmt_time(lim[0], True)} "
                                                f"and {dc.fmt_time(lim[1], True)}." if t is not None else
                                                "Type a time like 14:35.200 or 1:02:03.5"))
                    return
                self.push_undo()
                got = dc.move_edge(s, i, which, t)
                self.status.configure(text=f"{which.capitalize()} of row {i + 1} set to {dc.fmt_time(got, True)}.")
                self.show_edge(i, which)
            self.time_edit = None
            e.destroy()
            self.after_edit()

        e.bind("<Return>", lambda ev: (done(True), "break")[1])
        e.bind("<KP_Enter>", lambda ev: (done(True), "break")[1])
        e.bind("<Escape>", lambda ev: (done(False), "break")[1])
        e.bind("<FocusOut>", lambda ev: done(False))

    # ------------------------------------------------------------- editing
    def _locked(self) -> bool:
        if self.session is None or self.busy:
            return True
        if self.enh_busy:
            self.status.configure(text="Editing is locked while the Enhance window is exporting.")
            return True
        return False

    def push_undo(self):
        if self.session is not None:
            self.history.append(dc.snapshot(self.session))
            del self.history[:-80]

    def after_edit(self, refresh_chapters: bool = True):
        s = self.session
        if s is None:
            return
        if self.sel_seg is not None:
            self.sel_seg = min(self.sel_seg, len(s.segments) - 1)
        self._chapters_cache = None
        self.fill_table()
        self.draw_timeline()
        self._caption()
        if refresh_chapters and self.chapters_win is not None:
            self.chapters_win.refresh()
        if self.enh_dialog is not None:
            try:
                if self.enh_dialog.winfo_exists():
                    self.enh_dialog._update_estimate()
            except tk.TclError:
                pass

    def act(self, a: str):
        s = self.session
        if s is None or self.busy:
            return
        if a == "bigprev":
            self.v_big.set(not self.v_big.get())
            self._big_changed()
            return
        if a in ("chapters", "zoomsel", "zoomall", "around", "gif"):
            pass
        elif self._locked():
            return
        i = self.sel_seg if self.sel_seg is not None else s.segment_at(self.play_t)
        i = min(max(0, i), len(s.segments) - 1)
        self.sel_seg = i
        sg = s.segments[i]
        if a in ("start", "end"):
            lim = dc.edge_limits(s, i, a)
            if lim is None:
                self.status.configure(text="The recording's own start and end can't move.")
                return
            if not lim[0] - 1e-3 <= self.play_t <= lim[1] + 1e-3:
                self.status.configure(text=f"The playhead ({dc.fmt_time(self.play_t, True)}) is outside the range "
                                           f"this {a} can move to ({dc.fmt_time(lim[0], True)} - "
                                           f"{dc.fmt_time(lim[1], True)}). Click inside or next to the part first.")
                return
            self.pause()
            self.push_undo()
            got = dc.move_edge(s, i, a, self.play_t)
            self.sel_mark = i if a == "start" else i + 1
            self.status.configure(text=f"{a.capitalize()} of row {i + 1} at {dc.fmt_time(got, True)}. Arrow keys "
                                       f"nudge it one frame (Shift: 1 s); Esc to stop.")
            self.after_edit()
        elif a == "split":
            self.pause()
            self.push_undo()
            i = s.segment_at(self.play_t)              # always the part under the playhead
            if dc.split_segment(s, i, self.play_t):
                self.sel_seg = i + 1
                self.sel_mark = i + 1
                self.status.configure(text=f"Split at {dc.fmt_time(s.segments[i + 1].t0, True)}. Drag its orange "
                                           f"marker to move it; double-click either part to cut it.")
                self.after_edit()
            else:
                self.history.pop()
                self.status.configure(text="Put the playhead inside the selected part (not at its edge) to split it.")
        elif a == "toggle":
            self.push_undo()
            dc.toggle_segment(s, i)
            self.status.configure(text=f"Row {i + 1} is now {'kept' if sg.action == 'keep' else 'cut'}. "
                                       f"Output {dc.fmt_time(s.kept_duration())}.")
            self.after_edit()
        elif a == "around":
            self.play_around_cut()
        elif a == "chapter":
            self.push_undo()
            ch = dc.add_chapter(s, self.play_t)
            self.status.configure(text=f"Chapter added at {dc.fmt_time(ch.t, True)}. Rename it in Edit > Chapters...")
            self.after_edit()
        elif a == "chapters":
            self.open_chapters()
        elif a == "gif":
            self.open_clip()
        elif a == "zoomsel":
            pad = max(1.0, sg.duration * 0.08)
            self.set_view(sg.t0 - pad, sg.t1 + pad)
        elif a == "zoomall":
            self.view = None
            self.draw_timeline()
        elif a == "undo":
            if not self.history:
                self.status.configure(text="Nothing to undo.")
                return
            self.pause()
            dc.restore(s, self.history.pop())
            self.sel_mark = None
            self.status.configure(text="Undone.")
            self.after_edit()
        elif a == "reset":
            self.pause()
            self.push_undo()
            dc.reset_edits(s)
            self.sel_mark = None
            self.status.configure(text="Back to the detected cuts (Undo brings your edits back).")
            self.after_edit()

    def open_clip(self):
        """GIF / animated WebP / MP4 of the selected part (or any range), straight from the recording."""
        if self.session is None or self.busy:
            messagebox.showinfo(dc.APP_NAME, "Analyse your clips first.")
            return
        self.pause()
        if self.clip_dialog is not None and self.clip_dialog.winfo_exists():
            self.clip_dialog.lift()
            return
        self.clip_dialog = clip_ui.ClipDialog(self)

    def open_chapters(self):
        if self.session is None:
            return
        if self.chapters_win is not None and self.chapters_win.winfo_exists():
            self.chapters_win.refresh()
            self.chapters_win.lift()
            return
        self.chapters_win = chapters_ui.ChaptersWindow(self)

    # ------------------------------------------------------------- keys
    def _typing(self, w) -> bool:
        try:
            cls = w.winfo_class()
        except (tk.TclError, AttributeError):
            return True
        return cls in ("Entry", "TEntry", "Spinbox", "TSpinbox", "Text", "TCombobox", "Listbox")

    def _our_window(self, w) -> bool:
        try:
            top = w.winfo_toplevel()
        except (tk.TclError, AttributeError):
            return False
        return top is self.root or (self.pop is not None and top is self.pop)

    def _key_undo(self, ev):
        if self._typing(ev.widget) or not self._our_window(ev.widget):
            return None
        self.act("undo")
        return "break"

    def _on_key(self, ev):
        if self.session is None or not self._our_window(ev.widget):
            return None
        if ev.keysym == "Escape":
            if self.sel_mark is not None:
                self.sel_mark = None
                self.draw_timeline()
            return None
        if self._typing(ev.widget) or ev.state & 0x4:        # Ctrl held: leave it to other shortcuts
            return None
        k = ev.keysym
        if k == "space":
            try:
                if ev.widget.winfo_class() in ("TButton", "Button", "TCheckbutton", "TRadiobutton"):
                    return None
            except (tk.TclError, AttributeError):
                return None
            self.toggle_play()
            return "break"
        if k in ("Left", "Right"):
            if ev.widget is self.tv:
                return None if self.sel_mark is None else self._nudge(k, ev)
            return self._nudge(k, ev)
        if k in ("bracketleft", "bracketright"):
            self.jump_mark(-1 if k == "bracketleft" else 1)
            return "break"
        if k == "Delete" and self.sel_mark is not None:
            self.join_mark(self.sel_mark)
            return "break"
        a = EDIT_KEYS.get(k.lower()) if len(k) == 1 else None
        if a:
            self.act(a)
            return "break"
        return None

    def _nudge(self, k, ev):
        s = self.session
        d = -1 if k == "Left" else 1
        big = bool(ev.state & 0x1)
        if self.sel_mark is not None and 0 < self.sel_mark < len(s.segments):
            if big:
                self.nudge_mark(self.sel_mark, seconds=float(d))
            else:
                self.nudge_mark(self.sel_mark, frames=d)
        else:
            self.step(d * (int(round(s.frames_for(1.0))) if big else 1))
        return "break"

    # ------------------------------------------------------------- preview
    def _caption(self, note: str | None = None, out: tuple[float, float] | None = None):
        s = self.session
        if s is None:
            self.prev_cap.configure(text="")
            return
        t = self.play_t
        sg = s.segments[s.segment_at(t)]
        name = (note or sg.label.split("  ")[0]) + (" (cut)" if sg.action == "cut" and not note else "")
        if out is not None:                     # while playing "as exported": times from the player
            where = f"{dc.fmt_time(out[0])} / {dc.fmt_time(out[1])} in the export"
        elif self.v_mode.get() == MODES[0]:
            keep = s.keep_mask()
            where = (f"{dc.fmt_time(s.session_to_out(t, keep))} / {dc.fmt_time(s.kept_duration())} in the export"
                     if keep[s.frame_at(t)] else "not in the export")
        else:
            where = f"{dc.fmt_time(t)} / {dc.fmt_time(s.duration)} of the recording"
        c, ts = s.locate(t)
        self.prev_cap.configure(text=f"{dc.fmt_time(t, True)}  -  {name}\n{where}   ({os.path.basename(c.path)} "
                                     f"@ {dc.fmt_time(ts)})")
        if self.pop is not None:
            self.pop_cap.configure(text=f"{dc.fmt_time(t, True)}  -  {name}  -  {where}")

    def show_at(self, t: float, note: str | None = None):
        """Move the playhead to session time t and show that frame."""
        s = self.session
        if s is None:
            return
        self.play_t = float(min(max(0.0, t), s.duration - 1e-3))
        self.preview_t = self.play_t
        self._caption(note)
        self._draw_playhead()
        self.thumb_req += 1
        req = self.thumb_req
        width = self._grab_w()
        tt = self.play_t

        def work():
            try:
                png = dc.grab_frame_png(s, tt + 0.001, width)
            except Exception:
                png = b""
            self.q.put(("thumb", req, png))
        threading.Thread(target=work, daemon=True).start()

    def request_thumb(self, t: float, caption: str = ""):       # kept for older callers
        self.show_at(t)

    def show_edge(self, i: int, which: str):
        """Preview the first frame of a part (start) or the last frame before its end."""
        s = self.session
        sg = s.segments[i]
        t = sg.t0 if which == "start" else float(s.t[max(sg.f0, sg.f1 - 1)])
        if self._drag_preview_job is not None:
            self.root.after_cancel(self._drag_preview_job)
        self._drag_preview_job = self.root.after(60, lambda: (setattr(self, "_drag_preview_job", None),
                                                               self.show_at(t)))

    def _show_png(self, png: bytes):
        if not png:
            self.prev.configure(image=self._blank, text="(preview unavailable)")
            return
        try:
            self._show_img(Image.open(io.BytesIO(png)).convert("RGB"))
        except Exception:
            self.prev.configure(image=self._blank, text="(preview unavailable)")

    def _show_img(self, img: Image.Image):
        self._last_img = img
        bw, bh = self.prev_box
        w, h = pl.fit(img.width, img.height, bw, bh)
        small = img if (img.width, img.height) == (w, h) else img.resize((w, h), Image.BILINEAR)
        box = Image.new("RGB", (bw, bh), PREVIEW_BG)
        x0, y0 = (bw - w) // 2, (bh - h) // 2
        box.paste(small, (x0, y0))
        if self.frame_overlay is not None:      # what the open export window keeps
            fx, fy, fw, fh = self.frame_overlay
            rx, ry, rw, rh = x0 + round(fx * w), y0 + round(fy * h), max(2, round(fw * w)), max(2, round(fh * h))
            inner = box.crop((rx, ry, rx + rw, ry + rh))
            box.paste(ImageEnhance.Brightness(box.crop((x0, y0, x0 + w, y0 + h))).enhance(0.45), (x0, y0))
            box.paste(inner, (rx, ry))
            ImageDraw.Draw(box).rectangle((rx, ry, rx + rw - 1, ry + rh - 1), outline="#ffd400", width=2)
        if self._img_main is not None and (self._img_main.width(), self._img_main.height()) == (bw, bh):
            self._img_main.paste(box)
        else:
            self._img_main = ImageTk.PhotoImage(box)
            self.prev.configure(image=self._img_main, text="")
        if self.pop is not None:
            pw, ph = self._pop_size()
            w2, h2 = pl.fit(img.width, img.height, pw, ph)
            big = img if (img.width, img.height) == (w2, h2) else img.resize((w2, h2), Image.BILINEAR)
            if self._img_pop is not None and (self._img_pop.width(), self._img_pop.height()) == (w2, h2):
                self._img_pop.paste(big)
            else:
                self._img_pop = ImageTk.PhotoImage(big)
                self.pop_img.configure(image=self._img_pop)

    # ---- the preview box: its size follows the top row and the video's shape --------
    def _grab_w(self) -> int:
        """Width to grab still frames at, so they fill the preview (or the preview window)."""
        bw, bh = self._pop_size() if self.pop is not None else self.prev_box
        if self.session is None:
            return bw
        dw, dh = self.session.display_size
        return max(160, pl.fit(dw, dh, bw, bh)[0])

    def _area_resized(self, ev):
        box = (max(PREVIEW_W // 2, ev.width), max(PREVIEW_H // 2, ev.height))
        if box == self.prev_box:
            return
        self.prev_box = box
        self._blank.configure(width=box[0], height=box[1])
        if self._img_main is not None and (self._img_main.width(), self._img_main.height()) != box:
            self._img_main = None
            self.prev.configure(image=self._blank)
        if self._last_img is not None:
            self._show_img(self._last_img)
        self._fit_area()
        if self._box_job is not None:
            self.root.after_cancel(self._box_job)
        self._box_job = self.root.after(250, self._box_settled)

    def _box_settled(self):
        """Grab or play again at the new size once the box stops changing."""
        self._box_job = None
        if self.pop is not None or self.session is None:
            return
        if self.player is not None:
            self.play(keep_stop=True)
        elif self._last_img is not None:
            self.show_at(self.play_t)

    def _fit_area(self):
        """Beside the settings, the preview is as wide as the video's shape needs at this height."""
        if self.v_big.get() or self.session is None:
            return
        dw, dh = self.session.display_size
        want = int(min(PREVIEW_MAX_W, max(PREVIEW_W, round(self.prev_box[1] * dw / dh))))
        if abs(int(self.prev_area.cget("width")) - want) > 3:
            self.prev_area.configure(width=want)

    def _big_changed(self):
        """Bigger preview: the clip list and settings make room for the preview."""
        big = bool(self.v_big.get())
        if big:
            self.lf.pack_forget()
            self.sf.pack_forget()
            self.pf.pack_configure(fill="both", expand=True)
            self._normal_top = self._top_height()
            portrait = self.session is not None and self.session.display_size[1] > self.session.display_size[0]
            self._set_top_height(max(self._normal_top, self.ui.get(self._top_key(), 560 if portrait else 440)))
        else:
            self.lf.pack(side="left", fill="both", expand=True, before=self.pf)
            self.sf.pack(side="left", fill="y", padx=8, before=self.pf)
            self.pf.pack_configure(fill="y", expand=False)
            self._set_top_height(getattr(self, "_normal_top", None) or self.ui.get(self._top_key()))
            self._fit_area()
        self.ui["big"] = big
        save_ui(self.ui)

    def _top_height(self) -> int:
        try:
            return int(self.paned.sash_coord(0)[1])
        except (tk.TclError, IndexError):
            return self.mid.winfo_height()

    def _set_top_height(self, h):
        if not h:
            return
        if self.paned.winfo_height() < 400:       # not laid out yet
            self.root.after(100, lambda: self._set_top_height(h))
            return
        avail = self.paned.winfo_height() - 300 - 8
        h = int(max(230, min(h, avail if avail > 230 else h)))
        self.root.after_idle(lambda: self.paned.sash_place(0, 0, h))

    def _top_key(self) -> str:
        s = self.session
        portrait = s is not None and s.display_size[1] > s.display_size[0]
        return ("big_h" if self.v_big.get() else "top_h") + ("_vert" if portrait else "")

    def _sash_moved(self):
        self.ui[self._top_key()] = self._top_height()
        save_ui(self.ui)

    def set_frame_overlay(self, rect):
        """An export window's crop (fractions x, y, w, h of the frame), drawn on the preview; None hides it."""
        self.frame_overlay = rect
        if self._last_img is not None and self.player is None:
            self._show_img(self._last_img)

    def step(self, frames: int):
        s = self.session
        if s is None:
            return
        self.pause()
        g = s.frame_at(self.play_t)
        if self.v_mode.get() == MODES[0]:
            keep = s.keep_mask()
            kept = np.flatnonzero(keep)
            if len(kept):
                k = int(np.searchsorted(kept, g))
                k = int(np.clip(k + frames if (k < len(kept) and kept[k] == g) else k + (frames if frames < 0 else 0),
                                0, len(kept) - 1))
                g = int(kept[k])
        else:
            g = int(np.clip(g + frames, 0, s.n - 1))
        self.sel_seg = s.segment_at(float(s.t[g]))
        self._select_row(self.sel_seg)
        self.draw_timeline()
        self.show_at(float(s.t[g]))

    # ---- playing ---------------------------------------------------------
    def _play_size(self) -> tuple[int, int]:
        dw, dh = self.session.display_size
        bw, bh = self._pop_size() if self.pop is not None else self.prev_box
        return pl.fit(dw, dh, bw, bh)

    def toggle_play(self):
        if self.player is not None:
            self.pause()
        else:
            self.play()

    def play(self, keep_stop: bool = False):
        s = self.session
        if s is None or self.busy:
            return
        self.pause(keep_stop=keep_stop)
        exported = self.v_mode.get() == MODES[0]
        t = self.play_t
        if t >= s.duration - 0.05:
            t = 0.0
        try:
            p = pl.Player(s, exported, SPEED_LABELS.get(self.v_speed.get(), 1.0), self._play_size())
            started = p.start(t)
            if not started and t > 0:
                started = p.start(0.0)
        except Exception as e:      # noqa: BLE001
            self.status.configure(text=f"Can't play: {e}")
            return
        if not started:
            self.status.configure(text="Nothing to play: every part is cut." if exported else "Nothing to play.")
            return
        self.player = p
        self.sel_mark = None
        self.btn_play.configure(text="❚❚")
        if self.pop is not None:
            self.pop_btn.configure(text="❚❚")
        self.root.after(10, self._tick)

    def pause(self, keep_stop: bool = False):
        p = self.player
        self.player = None
        if not keep_stop:
            self.stop_out = None
        if p is not None:
            p.stop()
            self.btn_play.configure(text="▶")
            if self.pop is not None:
                self.pop_btn.configure(text="▶")
            self.draw_timeline()

    def _restart_play(self):
        if self.player is not None:
            self.play(keep_stop=True)

    def _tick(self):
        p = self.player
        if p is None:
            return
        r = p.due()
        if r == "end":
            self.pause()
            self.status.configure(text="Reached the end of the export." if p.tl.exported else
                                       "Reached the end of the recording.")
            return
        if r is not None:
            k, buf = r
            w, h = p.size
            self._show_img(Image.frombuffer("RGB", (w, h), buf, "raw", "RGB", 0, 1))
            o = p.out_time(k)
            s = self.session
            self.play_t = p.tl.to_session(o)
            self.preview_t = self.play_t
            i = s.segment_at(self.play_t)
            if i != self.sel_seg:
                self.sel_seg = i
                self._select_row(i)
                self.draw_timeline()
            if self.view is not None:
                a, b = self.view
                if not a <= self.play_t <= b:
                    span = b - a
                    self.set_view(self.play_t - 0.1 * span, self.play_t + 0.9 * span)
            self._draw_playhead()
            self._caption(out=(o, p.tl.total) if p.tl.exported else None)
            if self.stop_out is not None and o >= self.stop_out:
                self.pause()
                return
        self.root.after(8, self._tick)

    def play_around_cut(self):
        s = self.session
        i = self.sel_seg if self.sel_seg is not None else s.segment_at(self.play_t)
        sg = s.segments[i]
        if i == 0:
            edge = sg.t1
        elif i == len(s.segments) - 1:
            edge = sg.t0
        else:
            edge = sg.t0 if abs(self.play_t - sg.t0) <= abs(self.play_t - sg.t1) else sg.t1
        self.v_mode.set(MODES[0])
        tl = pl.Timeline(s, True)
        o = tl.to_out(edge)
        if o is None:
            o = tl.total
        self.pause()
        self.play_t = tl.to_session(max(0.0, o - 3.0))
        self.stop_out = min(tl.total, o + 3.0)
        self.status.configure(text=f"Playing 3 s either side of the cut at {dc.fmt_time(edge, True)} "
                                   f"({dc.fmt_time(o)} in the export).")
        self.play(keep_stop=True)

    # ---- larger preview window ------------------------------------------
    def _pop_size(self) -> tuple[int, int]:
        if self.pop is None:
            return self.prev_box
        self.pop.update_idletasks()
        return max(320, self.pop_img.winfo_width() - 4), max(180, self.pop_img.winfo_height() - 4)

    def open_pop(self):
        if self.session is None:
            return
        if self.pop is not None:
            self.pop.lift()
            return
        top = tk.Toplevel(self.root)
        top.title("Preview")
        dw, dh = self.session.display_size
        self._pop_key = "pop_vert" if dh > dw else "pop_land"
        geom = self.ui.get(self._pop_key)
        if not geom:                  # first time: the video's shape, sized to the screen
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            if dh > dw:
                ph = int(sh * 0.75)
                geom = f"{int((ph - 44) * dw / dh) + 8}x{ph}"
            else:
                pw = int(min(1000, sw * 0.6))
                geom = f"{pw}x{int((pw - 8) * dh / dw) + 48}"
        try:
            top.geometry(geom)
        except tk.TclError:
            top.geometry("1000x640")
        top.configure(bg="#101010")
        top.bind("<F11>", lambda e: top.attributes("-fullscreen", not top.attributes("-fullscreen")))
        top.bind("<Escape>", lambda e: top.attributes("-fullscreen", False))
        self.pop_img = tk.Label(top, bg="#101010")
        self.pop_img.pack(fill="both", expand=True)
        bar = ttk.Frame(top, padding=4)
        bar.pack(fill="x")
        self.pop_btn = ttk.Button(bar, text="❚❚" if self.player else "▶", width=3, command=self.toggle_play)
        self.pop_btn.pack(side="left")
        self.pop_cap = ttk.Label(bar, text="")
        self.pop_cap.pack(side="left", padx=8)
        ttk.Label(bar, text="F11 full screen", foreground="#777777").pack(side="right", padx=4)
        self.pop = top
        self._img_pop = None
        top.protocol("WM_DELETE_WINDOW", self.close_pop)
        self.pop_img.bind("<Double-Button-1>", lambda e: self.close_pop())
        top.bind("<Configure>", lambda e: self._pop_resized() if e.widget is top else None)
        self._caption()
        self.root.after(150, self._refresh_frame)

    def _pop_resized(self):
        if getattr(self, "_pop_job", None):
            self.root.after_cancel(self._pop_job)
        self._pop_job = self.root.after(250, self._refresh_frame)

    def _refresh_frame(self):
        self._pop_job = None
        if self.player is not None:
            self.play(keep_stop=True)            # decode at the new size
        elif self.session is not None:
            self.show_at(self.play_t)

    def close_pop(self):
        top = self.pop
        self.pop = None
        self._img_pop = None
        if top is not None:
            try:
                if not top.attributes("-fullscreen"):
                    self.ui[getattr(self, "_pop_key", "pop_land")] = top.geometry()
                    save_ui(self.ui)
            except tk.TclError:
                pass
            top.destroy()
        if self.player is not None:
            self.play(keep_stop=True)

    # ------------------------------------------------------------- timeline
    def _view(self) -> tuple[float, float]:
        s = self.session
        if self.view is None or s is None:
            return 0.0, (s.duration if s is not None else 1.0)
        return self.view

    def set_view(self, a: float, b: float):
        s = self.session
        if s is None:
            return
        span = min(s.duration, max(2.0, b - a))
        a = max(0.0, min(s.duration - span, a))
        self.view = None if span >= s.duration - 1e-6 else (a, a + span)
        self.draw_timeline()

    def _tx(self, t: float) -> float:
        a, b = self._view()
        w = max(1, self.cv.winfo_width() - 2 * X0)
        return X0 + (t - a) / max(1e-9, b - a) * w

    def _xt(self, x: float) -> float:
        a, b = self._view()
        w = max(1, self.cv.winfo_width() - 2 * X0)
        s = self.session
        return float(min(max(0.0, a + (x - X0) / w * (b - a)), s.duration - 1e-3))

    # ---- markers (the boundaries between parts) ------------------------
    def _mark_at(self, x: float, y: float) -> int | None:
        """Index k of the part whose start boundary is under (x, y), or None."""
        s = self.session
        if s is None or not Y_GRIP - 3 <= y <= Y_EXP + LANE_H + 4:
            return None
        grab = MARK_GRAB + (2 if y < Y_SIG else 0)
        best, bd = None, grab + 0.5
        a, b = self._view()
        for k in range(1, len(s.segments)):
            t = s.segments[k].t0
            if a <= t <= b:
                d = abs(self._tx(t) - x)
                if d < bd:
                    best, bd = k, d
        return best

    def _mark_name(self, k: int) -> str:
        return "Your split" if self.session.segments[k].split else "Cut"

    def _snap(self, k: int, t: float, free: bool) -> float:
        """Pull a marker being dragged onto the playhead, a chapter or the start of a file."""
        s = self.session
        self.snap_guide = None
        if free or not self.v_snap.get():
            return t
        lim = dc.edge_limits(s, k, "start")
        if lim is None:
            return t
        cands = [(self.play_t, "the playhead")]
        cands += [(c["at"], f"chapter \"{c['name']}\"") for c in self._chapters()]
        cands += [(c.offset, f"the start of {os.path.basename(c.path)}") for c in s.clips[1:]]
        best, bd = None, SNAP_PX + 0.5
        x = self._tx(t)
        for ct, what in cands:
            d = abs(self._tx(ct) - x)
            if d < bd and lim[0] - 1e-3 <= ct <= lim[1] + 1e-3:
                best, bd = (ct, what), d
        if best is None:
            return t
        self.snap_guide = best
        return best[0]

    def move_mark(self, k: int, t: float) -> float | None:
        """Move marker k (the start of part k, the end of part k - 1) to t, with Undo."""
        s = self.session
        if s is None or self._locked() or not 0 < k < len(s.segments):
            return None
        self.pause()
        self.push_undo()
        before = s.segments[k].t0
        got = dc.move_edge(s, k, "start", t)
        if got is None or abs(got - before) < 1e-9:
            self.history.pop()
            return got
        self.sel_mark = k
        self.status.configure(text=f"{self._mark_name(k)} at {dc.fmt_time(got, True)} (between rows {k} and {k + 1}). "
                                   f"Arrow keys nudge it one frame (Shift: 1 s), Delete removes it, Esc to stop.")
        self.after_edit()
        self.show_pair(k)
        return got

    def nudge_mark(self, k: int, frames: int = 0, seconds: float = 0.0):
        s = self.session
        if s is None or not 0 < k < len(s.segments):
            return
        cur = s.segments[k].t0
        if seconds:
            target = cur + seconds
        else:
            g = int(np.clip(s.nearest_frame_start(cur) + frames, 0, s.n - 1))
            target = float(s.t[g])
        self.move_mark(k, target)

    def join_mark(self, k: int):
        """Remove marker k: the two parts either side become one."""
        s = self.session
        if s is None or self._locked() or not 0 < k < len(s.segments):
            return
        self.pause()
        self.push_undo()
        was_split = s.segments[k].split
        dc.join_segments(s, k)
        sg = s.segments[k - 1]
        self.sel_mark = None
        self.sel_seg = k - 1
        self.status.configure(text=f"{'Split removed' if was_split else 'Cut removed'}: rows {k} and {k + 1} are now "
                                   f"one part ({dc.fmt_time(sg.t0, True)} - {dc.fmt_time(sg.t1, True)}), "
                                   f"{'kept' if sg.action == 'keep' else 'cut'}. Ctrl+Z brings it back.")
        self.after_edit()

    def jump_mark(self, d: int):
        """Move the playhead to the previous (-1) or next (+1) marker and select it."""
        s = self.session
        if s is None or len(s.segments) < 2:
            return
        ks = range(1, len(s.segments))
        if d > 0:
            k = next((k for k in ks if s.segments[k].t0 > self.play_t + 1e-3), None)
        else:
            k = next((k for k in reversed(ks) if s.segments[k].t0 < self.play_t - 1e-3), None)
        if k is None:
            self.status.configure(text="No more cuts in that direction.")
            return
        self.pause()
        t = s.segments[k].t0
        self.sel_mark = k
        a, b = self._view()
        if self.view is not None and not a <= t <= b:
            self.set_view(t - (b - a) / 2, t + (b - a) / 2)
        self.show_at(t)
        self.draw_timeline()
        self.status.configure(text=f"{self._mark_name(k)} {k} of {len(s.segments) - 1} at {dc.fmt_time(t, True)}. "
                                   f"Arrow keys nudge it, Delete removes it, [ and ] jump to the others.")

    def show_pair(self, k: int):
        """Preview: the last frame before marker k beside the first frame after it."""
        s = self.session
        if s is None or not 0 < k < len(s.segments):
            return
        if self._drag_preview_job is not None:
            self.root.after_cancel(self._drag_preview_job)
        self._drag_preview_job = self.root.after(50, lambda: self._pair_now(k))

    def _pair_now(self, k: int):
        self._drag_preview_job = None
        s = self.session
        if s is None or not 0 < k < len(s.segments):
            return
        f = s.segments[k].f0
        tb, ta = float(s.t[max(0, f - 1)]), float(s.t[f])
        self.thumb_req += 1
        req = self.thumb_req
        cap = (f"{self._mark_name(k)} at {dc.fmt_time(ta, True)}  (rows {k} | {k + 1})\n"
               f"left: last frame before   -   right: first frame after")
        width = self._grab_w()

        def work():
            try:
                img = pair_image([dc.grab_frame_png(s, tb + 0.001, width // 2),
                                  dc.grab_frame_png(s, ta + 0.001, width // 2)])
            except Exception:
                img = None
            self.q.put(("pair", req, img, cap))
        threading.Thread(target=work, daemon=True).start()

    # ---- hover preview ----------------------------------------------------
    def _hide_tip(self):
        self.tip_req += 1
        if self._tip_job is not None:
            self.root.after_cancel(self._tip_job)
            self._tip_job = None
        if self.tip is not None:
            self.tip.withdraw()

    def _want_tip(self, ev):
        self._hide_tip()
        s = self.session
        if s is None or self.player is not None or self.busy:
            return
        k = self._mark_at(ev.x, ev.y)
        if k is not None:
            f = s.segments[k].f0
            times = [float(s.t[max(0, f - 1)]), float(s.t[f])]
            text = (f"{self._mark_name(k)} at {dc.fmt_time(times[1], True)}  -  drag to move it, "
                    f"right-click for options")
        elif Y_SIG <= ev.y <= Y_EXP + LANE_H:
            t = self._xt(ev.x)
            i = s.segment_at(t)
            sg = s.segments[i]
            times = [t]
            text = (f"{dc.fmt_time(t, True)}  -  row {i + 1}: {sg.label.split('  ')[0]}, "
                    f"{'KEEP' if sg.action == 'keep' else 'CUT'}")
        else:
            return
        req = self.tip_req
        xr = ev.x_root
        self._tip_job = self.root.after(250, lambda: self._tip_fetch(req, times, text, xr))

    def _tip_fetch(self, req, times, text, xr):
        self._tip_job = None
        s = self.session
        if req != self.tip_req or s is None:
            return
        w = TIP_W if len(times) == 1 else TIP_W * 3 // 4

        def work():
            try:
                img = pair_image([dc.grab_frame_png(s, t + 0.001, w) for t in times])
            except Exception:
                img = None
            self.q.put(("tip", req, img, text, xr))
        threading.Thread(target=work, daemon=True).start()

    def _show_tip(self, img, text, xr):
        if self.tip is None:
            self.tip = tk.Toplevel(self.root)
            self.tip.overrideredirect(True)
            try:
                self.tip.attributes("-topmost", True)
            except tk.TclError:
                pass
            self.tip_lbl = tk.Label(self.tip, bg="#1f1f1f", fg="#ffffff", font=("Segoe UI", 8), compound="top",
                                    padx=5, pady=4, justify="left")
            self.tip_lbl.pack()
        self._tip_img = ImageTk.PhotoImage(img) if img is not None else None
        self.tip_lbl.configure(image=self._tip_img or "", text=text)
        self.tip.update_idletasks()
        w = self.tip.winfo_reqwidth()
        x = int(min(max(self.cv.winfo_rootx(), xr - w / 2), self.cv.winfo_rootx() + self.cv.winfo_width() - w))
        y = self.cv.winfo_rooty() + self.cv.winfo_height() + 4
        self.tip.geometry(f"+{x}+{y}")
        self.tip.deiconify()
        self.tip.lift()

    # ---- mouse --------------------------------------------------------------
    def on_hover(self, ev):
        if self.drag is not None or self.session is None:
            return
        k = self._mark_at(ev.x, ev.y)
        if k != self.hover_mark:
            self.hover_mark = k
            self.draw_timeline()
        if k is not None:
            cur = "sb_h_double_arrow"
        elif ev.y >= Y_OV - 2 and self.view is not None:
            cur = "hand2"
        else:
            cur = ""
        self.cv.configure(cursor=cur)
        self._want_tip(ev)

    def on_leave(self, ev=None):
        self._hide_tip()
        if self.hover_mark is not None and self.drag is None:
            self.hover_mark = None
            self.draw_timeline()

    def on_press(self, ev):
        s = self.session
        self.cv.focus_set()
        self._hide_tip()
        if s is None or s.n == 0:
            return
        if ev.y >= Y_OV - 2:
            self.drag = ("overview",)
            self._pan_overview(ev.x)
            return
        k = self._mark_at(ev.x, ev.y)
        if k is not None and not self._locked():
            self.pause()
            self.drag = ("mark", k, dc.snapshot(s), s.segments[k].t0)
            self.sel_mark = k
            self.status.configure(text=f"{self._mark_name(k)} between rows {k} and {k + 1}: drag to move it "
                                       f"(it snaps to the playhead, chapters and file starts; hold Alt to drag freely).")
            self.draw_timeline()
            self.show_pair(k)
            return
        self.drag = ("scrub",)
        self.sel_mark = None
        self._scrub(ev.x)

    def _pan_overview(self, x):
        s = self.session
        if s is None or self.view is None:
            return
        a, b = self.view
        w = max(1, self.cv.winfo_width() - 2 * X0)
        t = (x - X0) / w * s.duration
        self.set_view(t - (b - a) / 2, t + (b - a) / 2)

    def _scrub(self, x):
        s = self.session
        self.pause()
        t = self._xt(x)
        i = s.segment_at(t)
        if i != self.sel_seg:
            self.sel_seg = i
            self._select_row(i)
        self.play_t = t
        self.draw_timeline()
        if self._drag_preview_job is not None:
            self.root.after_cancel(self._drag_preview_job)
        g = s.frame_at(t)
        lab = ("good signal", "weak signal", "no signal")[int(s.labels[g])]
        self._drag_preview_job = self.root.after(40, lambda: (setattr(self, "_drag_preview_job", None),
                                                               self.show_at(t, None), self._caption_lab(lab)))

    def _caption_lab(self, lab):
        txt = self.prev_cap.cget("text")
        first, _, rest = txt.partition("\n")
        if " - " in first and lab not in first:
            self.prev_cap.configure(text=f"{first}  ({lab})\n{rest}")

    def on_drag(self, ev):
        s = self.session
        if s is None or self.drag is None:
            return
        if self.drag[0] == "mark":
            k = self.drag[1]
            alt = bool(ev.state & (0x20000 if os.name == "nt" else 0x8))
            t = self._snap(k, self._xt(ev.x), alt)
            before = s.segments[k].t0
            got = dc.move_edge(s, k, "start", t)
            if got is not None:
                self._chapters_cache = None
                snapped = f" - snapped to {self.snap_guide[1]}" if self.snap_guide else ""
                self.status.configure(text=f"{self._mark_name(k)} at {dc.fmt_time(got, True)}{snapped}. "
                                           f"Hold Alt to drag freely.")
                if abs(got - before) > 1e-9:
                    self.fill_table()
                    self.show_pair(k)
                self.draw_timeline()
        elif self.drag[0] == "overview":
            self._pan_overview(ev.x)
        else:
            self._scrub(ev.x)

    def on_release(self, ev):
        d, self.drag = self.drag, None
        if d is not None and d[0] == "mark":
            s = self.session
            k = d[1]
            guide, self.snap_guide = self.snap_guide, None
            if abs(s.segments[k].t0 - d[3]) > 1e-9:
                self.history.append(d[2])
                del self.history[:-80]
                self.status.configure(text=f"{self._mark_name(k)} moved to {dc.fmt_time(s.segments[k].t0, True)}"
                                           f"{' (snapped to ' + guide[1] + ')' if guide else ''}. Arrow keys nudge it "
                                           f"one frame (Shift: 1 s), Delete removes it, Esc to stop.")
                self.after_edit()
                self.show_pair(k)
            else:
                self.draw_timeline()

    def on_timeline_double(self, ev):
        s = self.session
        if s is None:
            return
        if ev.y < Y_GRIP:
            for c in self._chapters():
                if abs(self._tx(c["at"]) - ev.x) < 7:
                    self.open_chapters()
                    return
        elif Y_SIG <= ev.y <= Y_EXP + LANE_H and self._mark_at(ev.x, ev.y) is None:
            self.sel_seg = s.segment_at(self._xt(ev.x))
            self.act("toggle")

    def on_timeline_menu(self, ev):
        s = self.session
        if s is None or s.n == 0:
            return
        self._hide_tip()
        k = self._mark_at(ev.x, ev.y)
        if k is not None:
            self.sel_mark = k
            self.draw_timeline()
            self._fill_mark_menu(k)
            self.mark_menu.tk_popup(ev.x_root, ev.y_root)
            return
        self.sel_mark = None
        self._scrub(ev.x)
        self.ctx_menu.tk_popup(ev.x_root, ev.y_root)

    def _fill_mark_menu(self, k: int):
        s = self.session
        m = self.mark_menu
        m.delete(0, "end")
        st = "normal" if not (self.busy or self.enh_busy) else "disabled"
        t = s.segments[k].t0
        fps = 1
        m.add_command(label="Remove split (join the two parts)" if s.segments[k].split
                      else "Remove this cut (join the two parts)", accelerator="Del", state=st,
                      command=lambda: self.join_mark(k))
        m.add_command(label="Move it to the playhead", state=st, command=lambda: self.move_mark(k, self.play_t))
        m.add_command(label="Move the playhead here", command=lambda: (self.show_at(t), self.draw_timeline()))
        m.add_separator()
        m.add_command(label="Nudge 1 frame earlier", accelerator="←", state=st,
                      command=lambda: self.nudge_mark(k, frames=-fps))
        m.add_command(label="Nudge 1 frame later", accelerator="→", state=st,
                      command=lambda: self.nudge_mark(k, frames=fps))
        m.add_separator()
        m.add_command(label="Add chapter here", state=st, command=lambda: self._chapter_at(t))
        m.add_command(label="Play around this cut", accelerator="P", command=lambda: self._around_mark(k))

    def _chapter_at(self, t: float):
        s = self.session
        if s is None or self._locked():
            return
        self.push_undo()
        ch = dc.add_chapter(s, t)
        self.status.configure(text=f"Chapter added at {dc.fmt_time(ch.t, True)}. Rename it in Edit > Chapters...")
        self.after_edit()

    def _around_mark(self, k: int):
        s = self.session
        self.sel_seg = k
        self.play_t = s.segments[k].t0
        self.act("around")

    def on_wheel(self, ev, delta=None, pan=False):
        s = self.session
        if s is None or s.n == 0:
            return
        self._hide_tip()
        d = delta if delta is not None else ev.delta
        if not d:
            return
        a, b = self._view()
        if pan or (ev.state & 0x1):
            shift = -(1 if d > 0 else -1) * 0.1 * (b - a)
            self.set_view(a + shift, b + shift)
        else:
            t = self._xt(ev.x)
            f = 0.8 if d > 0 else 1.25
            self.zoom(f, t)
        return "break"

    def zoom(self, f: float, at: float | None = None):
        s = self.session
        if s is None or s.n == 0:
            return
        a, b = self._view()
        t = self.play_t if at is None else at
        if not a <= t <= b:
            t = (a + b) / 2
        span = min(s.duration, max(2.0, (b - a) * f))
        na = t - (t - a) * span / (b - a)
        self.set_view(na, na + span)

    def _chapters(self) -> list[dict]:
        if self._chapters_cache is None and self.session is not None:
            self._chapters_cache = dc.chapter_list(self.session)
        return self._chapters_cache or []

    def _draw_playhead(self):
        cv = self.cv
        cv.delete("playhead")
        s = self.session
        if s is None:
            self.timecode.configure(text="")
            return
        self.timecode.configure(text=f"{dc.fmt_time(self.play_t, True)} / {dc.fmt_time(s.duration, True)}")
        x = self._tx(self.play_t)
        if X0 - 1 <= x <= cv.winfo_width() - X0 + 1:
            xr = round(x) + 0.5
            cv.create_line(xr, RULER_H - 7, xr, Y_EXP + LANE_H + 4, fill="#000000", width=1, tags="playhead")
            cv.create_polygon(xr - 5, RULER_H - 8, xr + 5, RULER_H - 8, xr, RULER_H - 1, fill="#000000",
                              outline="", tags="playhead")
        a, b = self._view()
        if self.view is not None:
            w = max(1, cv.winfo_width() - 2 * X0)
            xo = X0 + self.play_t / s.duration * w
            cv.create_line(round(xo) + 0.5, Y_OV, round(xo) + 0.5, Y_OV + OV_H, fill="#000000", tags="playhead")

    def _draw_ruler(self, a: float, b: float, x1: float):
        cv = self.cv
        span = max(1e-6, b - a)
        want = span / max(2.0, (x1 - X0) / 90)
        step = next((st for st in RULER_STEPS if st >= want), RULER_STEPS[-1])
        minor = step / (5 if step not in (15, 30, 900, 1800) else 3)
        t = np.floor(a / minor) * minor
        while t <= b + 1e-9:
            x = round(self._tx(t)) + 0.5
            major = abs(t / step - round(t / step)) < 1e-6
            if X0 - 1 <= x <= x1 + 1:
                cv.create_line(x, RULER_H - (8 if major else 4), x, RULER_H, fill="#999999")
                if major:
                    txt = dc.fmt_time(t) if step >= 1 else dc.fmt_time(t, True)[:-2]
                    anc = "w" if x < X0 + 20 else ("e" if x > x1 - 20 else "center")
                    cv.create_text(x, 6, text=txt, anchor=anc, fill="#555555", font=("Segoe UI", 7))
            t += minor
        cv.create_line(X0, RULER_H + 0.5, x1, RULER_H + 0.5, fill="#cccccc")

    def _lane_labels(self, a: float, b: float, npx: int):
        """Signal label per pixel column for the time range a..b (the "worst" label wins)."""
        s = self.session
        ts = np.linspace(a, b, npx, endpoint=False)
        gi = np.clip(np.searchsorted(s.t, ts, side="right") - 1, 0, s.n - 1)
        labs = s.labels[gi].astype(np.int8)
        edges = np.clip(np.searchsorted(s.t, np.linspace(a, b, npx + 1)), 0, s.n - 1)
        if s.n > 1 and (edges[-1] - edges[0]) > npx:
            # take the "worst" label in each pixel so short dropouts stay visible
            mx = np.maximum.reduceat(s.labels, edges[:-1])
            labs = np.where(edges[1:] > edges[:-1], mx, labs).astype(np.int8)
        return gi, labs

    def draw_timeline(self):
        cv = self.cv
        cv.delete("all")
        W = max(50, cv.winfo_width())
        x1 = W - X0
        s = self.session
        if s is None or s.n == 0:
            cv.create_text(X0, Y_FLAG + 6, text="Signal", anchor="w", fill="#555", font=("Segoe UI", 8))
            cv.create_text(X0, Y_EXP - 9, text="Exported video", anchor="w", fill="#555", font=("Segoe UI", 8))
            cv.create_rectangle(X0, Y_SIG, x1, Y_SIG + LANE_H, outline="#cccccc")
            cv.create_rectangle(X0, Y_EXP, x1, Y_EXP + LANE_H, outline="#cccccc")
            cv.create_text((X0 + x1) / 2, Y_SIG + LANE_H / 2, text="Run Analyse to see the session timeline",
                           fill="#999999")
            self._draw_playhead()
            return
        a, b = self._view()
        npx = max(1, x1 - X0)
        gi, labs = self._lane_labels(a, b, npx)
        keep_all = s.keep_mask()
        keep = keep_all[gi]
        self._draw_ruler(a, b, x1)
        cv.create_text(X0, Y_EXP - 9, text="Exported video", anchor="w", fill="#555", font=("Segoe UI", 8))
        self._draw_runs(labs, X0, Y_SIG, LANE_H, {0: COL_GOOD, 1: COL_WEAK, 2: COL_SNOW})
        for sg in s.segments:                  # post-flight STATS screens in their own colour
            if sg.kind == "stats" and sg.t1 > a and sg.t0 < b:
                cv.create_rectangle(max(X0, self._tx(sg.t0)), Y_SIG, max(self._tx(sg.t0) + 1,
                                    min(x1, self._tx(sg.t1))), Y_SIG + LANE_H, fill=COL_STATS, outline="")
        self._draw_runs(keep.astype(np.int8), X0, Y_EXP, LANE_H, {1: COL_KEEP, 0: COL_CUT})
        # part numbers (the table's # column)
        for i, sg in enumerate(s.segments):
            if sg.t1 <= a or sg.t0 >= b:
                continue
            xa, xb = max(X0, self._tx(sg.t0)), min(x1, self._tx(sg.t1))
            if xb - xa > 24:
                cv.create_text((xa + xb) / 2, Y_EXP + LANE_H / 2, text=str(i + 1), font=("Segoe UI", 7),
                               fill="#ffffff" if sg.action == "keep" else "#777777")
        # file boundaries and names
        for c in s.clips[1:]:
            if a < c.offset < b:
                x = self._tx(c.offset)
                cv.create_line(x, Y_SIG - 3, x, Y_EXP + LANE_H + 3, fill="#444444", dash=(2, 2))
        for c in s.clips:
            xa, xb = max(X0, self._tx(c.offset)), min(x1, self._tx(c.offset + c.length))
            if xb - xa > 70:
                cv.create_text(xa + 3, Y_EXP + LANE_H + 9, text=os.path.splitext(os.path.basename(c.path))[0],
                               anchor="w", fill="#666666", font=("Segoe UI", 7))
        # warnings
        for sg in s.segments:
            if sg.warn and a <= sg.t0 <= b:
                cv.create_text(self._tx(sg.t0), Y_SIG + LANE_H / 2, text="⚠", fill="#000000",
                               font=("Segoe UI", 11, "bold"))
        # chapter flags above the Signal lane
        cv.create_text(X0, Y_FLAG + 6, text="Signal", anchor="w", fill="#555", font=("Segoe UI", 8), tags="siglabel")
        bb = cv.bbox("siglabel")
        for c in self._chapters():
            x = self._tx(c["at"])
            if not X0 - 2 <= x <= x1 + 2:
                continue
            col = COL_FLAG_MINE if c["mine"] else COL_FLAG
            cv.create_line(round(x) + 0.5, Y_FLAG, round(x) + 0.5, Y_FLAG + 13, fill=col, width=2)
            cv.create_polygon(x + 1.5, Y_FLAG, x + 8, Y_FLAG + 3, x + 1.5, Y_FLAG + 6, fill=col, outline="")
            if self.view is not None or c["mine"]:
                name = c["name"] if len(c["name"]) <= 16 else c["name"][:15] + "…"
                cv.create_text(x + 10, Y_FLAG + 5, text=name, anchor="w", fill=col, font=("Segoe UI", 7))
        if bb:
            cv.create_rectangle(bb[0] - 2, bb[1], bb[2] + 2, bb[3], fill=COL_BG, outline="")
            cv.tag_raise("siglabel")
        # selected part
        if self.sel_seg is not None and self.sel_seg < len(s.segments):
            sg = s.segments[self.sel_seg]
            xa = max(X0 - 3, self._tx(sg.t0))
            xb = max(xa + 2, min(x1 + 3, self._tx(sg.t1)))
            cv.create_rectangle(xa, Y_SIG - 2, xb, Y_EXP + LANE_H + 2, outline="#000000", width=2)
        # markers: one on every boundary between parts (orange = your split, grey = cut found by Analyse)
        if self.sel_mark is not None and self.sel_mark >= len(s.segments):
            self.sel_mark = None
        dragging = self.drag[1] if self.drag is not None and self.drag[0] == "mark" else None
        for k in range(1, len(s.segments)):
            sg = s.segments[k]
            if not a <= sg.t0 <= b:
                continue
            x = round(self._tx(sg.t0)) + 0.5
            hot = k in (self.sel_mark, dragging)
            col = COL_EDGE if hot else (COL_EDGE_HOVER if k == self.hover_mark else
                                        (COL_SPLIT if sg.split else COL_MARK))
            wid = 3 if hot or k == self.hover_mark else (2 if sg.split else 1)
            if s.segments[k - 1].action == "keep" and sg.action == "keep":
                cv.create_rectangle(x - 2, Y_EXP, x + 2, Y_EXP + LANE_H, fill="#ffffff", outline="")
            cv.create_line(x, Y_GRIP + 8, x, Y_EXP + LANE_H + 3, fill=col, width=wid)
            gw = 6 if hot else 5
            cv.create_polygon(x - gw, Y_GRIP, x + gw, Y_GRIP, x + gw, Y_GRIP + 6, x, Y_GRIP + 10, x - gw,
                              Y_GRIP + 6, fill=col, outline="")
            if sg.split:
                cv.create_line(x - 2.5, Y_GRIP + 3, x + 3, Y_GRIP + 3, fill="#ffffff", width=1)
        # snap guide while dragging
        if self.snap_guide is not None and a <= self.snap_guide[0] <= b:
            x = round(self._tx(self.snap_guide[0])) + 0.5
            cv.create_line(x, Y_FLAG, x, Y_EXP + LANE_H + 6, fill=COL_EDGE, dash=(4, 3))
            lbl = cv.create_text(x, Y_EXP + LANE_H + 9, text=f" snapped to {self.snap_guide[1]} ",
                                 fill="#ffffff", font=("Segoe UI", 7, "bold"))
            bx = cv.bbox(lbl)
            if bx:
                dx = max(X0 - bx[0], 0) + min(x1 - bx[2], 0)
                cv.move(lbl, dx, 0)
                bx = cv.bbox(lbl)
                cv.tag_lower(cv.create_rectangle(bx[0], bx[1], bx[2], bx[3], fill=COL_EDGE, outline=""), lbl)
        # overview of the whole recording (drag the box to move along when zoomed in)
        _, labs_all = self._lane_labels(0.0, s.duration, npx)
        self._draw_runs(labs_all, X0, Y_OV, OV_H - 4, {0: COL_GOOD_PALE, 1: COL_WEAK_PALE, 2: COL_SNOW_PALE})
        gi_all = np.clip(np.searchsorted(s.t, np.linspace(0, s.duration, npx, endpoint=False), side="right") - 1,
                         0, s.n - 1)
        self._draw_runs(keep_all[gi_all].astype(np.int8), X0, Y_OV + OV_H - 3, 3, {1: COL_KEEP, 0: "#e6e6e6"})
        if self.view is not None:
            w = max(1, x1 - X0)
            va, vb = X0 + a / s.duration * w, X0 + b / s.duration * w
            cv.create_rectangle(va, Y_OV - 1, max(va + 4, vb), Y_OV + OV_H + 1, outline="#000000", width=2)
        else:
            cv.create_rectangle(X0, Y_OV - 1, x1, Y_OV + OV_H + 1, outline="#bbbbbb")
        self._draw_playhead()

    def _draw_runs(self, vals, x0, y, h, colors):
        start = 0
        n = len(vals)
        for i in range(1, n + 1):
            if i == n or vals[i] != vals[start]:
                self.cv.create_rectangle(x0 + start, y, x0 + i, y + h, fill=colors[int(vals[start])], outline="")
                start = i


def pair_image(pngs: list[bytes]) -> Image.Image | None:
    """Frames side by side with a small gap (the hover preview and the before | after view at a marker)."""
    imgs = []
    for p in pngs:
        if p:
            try:
                imgs.append(Image.open(io.BytesIO(p)).convert("RGB"))
            except Exception:
                pass
    if not imgs:
        return None
    if len(imgs) == 1:
        return imgs[0]
    gap = 4
    h = max(i.height for i in imgs)
    out = Image.new("RGB", (sum(i.width for i in imgs) + gap * (len(imgs) - 1), h), (40, 40, 40))
    x = 0
    for i in imgs:
        out.paste(i, (x, (h - i.height) // 2))
        x += i.width + gap
    return out

def selftest(report_path: str, clips: list[str]) -> int:
    """Used by the automated build: checks that the packaged .exe starts its window,
    finds FFmpeg, and can analyse + export the given clips. Writes the result to a file
    (a windowed .exe has no console)."""
    lines = []
    ok = True
    try:
        root = tk.Tk()
        app = App(root)
        root.update()
        lines.append(f"gui: ok ({dc.APP_NAME} {dc.APP_VERSION})")
        lines.append(f"ffmpeg: {dc.tool('ffmpeg')}")
        lines.append(f"ffprobe: {dc.tool('ffprobe')}")
        if clips:
            app._set_files(clips)
            s = dc.analyze_files(app.files, settings=app._settings())
            lines.append(dc.summary_table(s))
            app.show_session(s)
            root.update()
            # editing, chapters and the player, through the window's own actions
            first = next(i for i, g in enumerate(s.segments) if g.kind == "signal")
            app.sel_seg = first
            app.play_t = s.segments[first].t0 + 1.0
            app.act("start")
            app.act("chapter")
            app.act("undo")
            app.act("chapter")
            app.open_chapters()
            root.update()
            n_ch = len(dc.chapter_list(s))
            app.play()
            t_end = time.time() + 2.5
            while time.time() < t_end:
                root.update()
                time.sleep(0.01)
            played = app.play_t
            app.pause()
            lines.append(f"edit/chapters/player: {n_ch} chapters, playhead moved to {played:.2f}s")
            gui_ok = n_ch >= 2 and played > s.segments[first].t0 + 0.5 and app.history
            # split markers: split, drag-style move, remove (joins the parts again)
            n_parts = len(s.segments)
            sgf = s.segments[first]
            app.play_t = sgf.t0 + sgf.duration / 2
            app.act("split")
            k = first + 1
            moved = app.move_mark(k, s.segments[k].t0 + 0.5)
            mark_ok = s.segments[k].split and moved is not None and app.sel_mark == k
            app.jump_mark(-1)
            app.join_mark(k)
            mark_ok = mark_ok and len(s.segments) == n_parts and not any(g.split for g in s.segments)
            app.draw_timeline()
            root.update()
            lines.append(f"markers: split, move and join {'ok' if mark_ok else 'FAILED'}")
            gui_ok = gui_ok and mark_ok
            out = os.path.join(os.path.dirname(os.path.abspath(report_path)), "selftest_export.mkv")
            info = dc.export_video(s, out)
            lines.append(f"export: {info['duration']:.2f}s in {info['pieces']} pieces -> {out}")
            dz = os.path.join(os.path.dirname(os.path.abspath(report_path)), "selftest_diagnostics.zip")
            d = dc.save_diagnostics(s, dz)
            lines.append(f"diagnostics: {d['size']} bytes, {d['frames']} frames -> {dz}")
            es = en.EnhanceSettings()
            en.apply_preset(es, "quick")
            es.height = 1080
            ye = os.path.join(os.path.dirname(os.path.abspath(report_path)), "selftest_enhanced.mp4")
            t0 = next(g.t0 for g in s.segments if g.kind == "signal")
            r = en.enhance(s, ye, es, t_range=(t0, t0 + 4.0))
            lines.append(f"enhance: {r['size'][0]}x{r['size'][1]} via {r['encoder']} -> {ye}")
            import clip
            for fmt in ("gif", "webp"):
                gp = os.path.join(os.path.dirname(os.path.abspath(report_path)), f"selftest_clip.{fmt}")
                cs = clip.ClipSettings(fmt, 320, 10.0, True, True)
                if fmt == "webp":           # also the framing filters: square, blurred background
                    cs.shape, cs.fill = "1:1", "blur"
                gr = clip.export(s, gp, t0, t0 + 2.0, cs)
                lines.append(f"{fmt}: {gr['dims'][0]}x{gr['dims'][1]}, {clip.fmt_bytes(gr['size'])}"
                             + (f", shrunk by gifsicle ({clip.gifsicle()})" if gr.get("squeezed") else "")
                             + f" -> {gp}")
                gui_ok = gui_ok and gr["size"] > 0 and (fmt != "webp" or gr["dims"] == (320, 320))
            lines.append(f"AI add-on: {'found' if en.ai_installed() else 'not installed'}")
            import models as mdl
            lines.append(f"ONNX Runtime providers: {', '.join(mdl.providers()) or 'none'}")
            if mdl.installed("bleedout"):           # the build puts the converted models here (FPV_MODEL_DIR)
                m = mdl.OnnxModel("bleedout")
                frame = np.asarray(Image.open(io.BytesIO(dc.grab_frame_png(s, t0 + 1.0, 640))).convert("RGB"))
                m.run(frame)
                t1 = time.perf_counter()
                y = m.run(frame)
                ms = (time.perf_counter() - t1) * 1000
                good = y.shape == frame.shape and float(np.abs(y.astype(int) - frame).mean()) < 40
                lines.append(f"clean-up model: {'ok' if good else 'WRONG OUTPUT'} on the {m.device} "
                             f"({m.precision}), {ms:.0f} ms for a {frame.shape[1]}x{frame.shape[0]} frame")
                gui_ok = gui_ok and good
            ok = (os.path.getsize(out) > 0 and sum(1 for g in s.segments if g.action == "cut") > 0
                  and d["frames"] > 0 and os.path.getsize(ye) > 0 and bool(gui_ok))
        root.destroy()
    except Exception:
        ok = False
        lines.append(traceback.format_exc())
    lines.append("SELFTEST " + ("OK" if ok else "FAILED"))
    with open(report_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return 0 if ok else 1


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2], sys.argv[3:]))
    _enable_dpi_awareness()
    root = tk.Tk()
    try:
        root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
    except Exception:
        pass
    app = App(root)
    dropped = [a for a in sys.argv[1:] if os.path.isfile(a)]   # clips dropped onto the .exe icon
    if dropped:
        app._set_files(dropped)
    root.mainloop()


if __name__ == "__main__":
    main()
