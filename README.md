# FPV DVR Stitcher

A Windows app for **analog FPV DVR footage**. Add the clips your goggles or handheld receiver
recorded during a session (SD 3-minute clips or one long 720p HD-mode file) and it turns them
into one clean video:

- **Joins the clips** in order, with no seams between them.
- **Cuts out the dead static** recorded while the quad was powered off (before the first pack,
  battery swaps, after the last one) and the **post-flight Betaflight STATS screen**.
- **Keeps weak, breaking-up signal**, which is exactly what you need when looking for a crashed
  or lost quad, and **flags suspicious signal losses** (faded out = out of range or crash).
- **Keeps the original quality**: the normal export copies frames byte-for-byte, no re-encoding.
  Audio is removed.
- **Lets you fine-tune everything**: drag or type the cuts, split parts, play the result as it
  will be exported, undo.
- **GIFs and short clips**: GIF, animated WebP or MP4 of any part, straight from the recording.
- **Any picture shape**: vertical, rotated-by-flag and widescreen-flagged footage shows the right way
  round, and exports can be made vertical (9:16), square, 4:5 or 16:9, cropped or fitted.
- **Chapters**: one per flight plus your own, written into MKV / MP4 exports and saved as a list
  ready to paste into a video description.
- **Enhance video**: an optional second export that repairs breakup, cleans up the analog
  noise with AI models made for analog video, upscales (or keeps the original size), smooths to
  60 fps and encodes on the graphics card.

![Main window](docs/screenshot.png)

## Contents

- [Download](#download)
- [Quick start](#quick-start)
- [The main window](#the-main-window)
- [Editing, playing and chapters](#editing-playing-and-chapters)
- [Settings](#settings)
- [Export video (lossless)](#export-video-lossless)
- [Export GIF / clip](#export-gif--clip)
- [Enhance video](#enhance-video)
- [The AI models](#the-ai-models)
- [How static is told apart from weak signal](#how-static-is-told-apart-from-weak-signal)
- [Troubleshooting](#troubleshooting)
- [Building it yourself](#building-it-yourself)
- [Licences](#licences)

## Download

Go to **[Releases](../../releases/latest)**. The file names carry the version (for example `1.8.0`):

| File | What it is |
|---|---|
| **`FPV-DVR-Stitcher-<version>.exe`** | One file with everything built in. Download and run it. It takes a few seconds to open because it unpacks FFmpeg each time. |
| **`FPV-DVR-Stitcher-<version>-windows.zip`** | The same program with FFmpeg and the AI add-on as separate files. Starts faster. Unzip it and run `FPV DVR Stitcher.exe`, keeping the other files and the `ai` folder next to it. |
| `FPV-DVR-Stitcher-<version>-AI-addon.zip`, `model-*.onnx` | Downloaded by the program itself when needed; you don't need to download these. |

No install and no Python needed. Windows 10 or 11, 64-bit. Windows SmartScreen may warn the first
time because the .exe isn't code-signed: click **More info → Run anyway**.

The AI parts download themselves the first time they're used: the **AI add-on** (about 85 MB,
Real-ESRGAN and RIFE) for the built-in AI upscalers and smooth 60 fps, and each **model** (1-45 MB)
when you tick it. AI features need a graphics card with up-to-date drivers (Vulkan for the add-on,
DirectX 12 for the models); an NVIDIA RTX card is ideal.

## Quick start

1. **Add files...** (all the `VIDxxxxx.AVI` clips from the session) or **Add folder...**. Clips play
   in file-name order. You can also drag clips onto the .exe.
2. **1. Analyse.** A 30-minute session takes about a minute.
3. Check the timeline and the list. Press **Space** to play the result, drag a cut if you want it
   elsewhere.
4. **2. Export video...** for the original-quality video, and/or **3. Enhance video...** for a
   cleaned-up MP4 ready to upload.

## The main window

- **Timeline.** A time ruler runs along the top. The top lane is the signal: green = good, orange
  = weak / breaking up (always kept), red = no signal (static), purple = post-flight STATS screen.
  The lower lane shows what goes into the export: blue = kept, grey = cut, with each part's row
  number. ⚠ marks a signal that faded before it was lost. Flags above the lanes are chapters. Every
  boundary between two parts has a **marker** (orange = a split you made, grey = a cut found by
  Analyse). The thin black line is the playhead (the frame in the preview). The strip at the bottom
  is an overview of the whole recording. Hover over the timeline to see a small preview of that
  moment.
- **Timeline toolbar.** Split at playhead, previous / next cut, Snap, zoom out / in, Fit, Undo,
  and the playhead time.
- **List.** One row per part: start, end, length, Keep/Cut, what happened, and where it starts in
  the original files. Double-click a row (or press **X**) to switch it between Keep and Cut. For a
  loss of signal, selecting the row shows the last clear frame before it.
- **Preview.** A player (see below). Its title shows the recording's size and shape, for example
  `720x1280 · 9:16 vertical`.
- **The handle under the top row** (the grey bar between the preview and the Analyse buttons) can be
  dragged to give the preview more height. Vertical recordings start with a taller top row; each shape
  remembers its own height.
- **View > Bigger preview** (or **V**) hides the clip list and settings once you have analysed and
  gives their space to the preview.
- The summary next to the buttons shows the recorded length, the exported length, the number of
  flights and cuts.

## Editing, playing and chapters

**Preview player**
- **Space** or ▶ plays; **|◀ ▶|** step one frame (arrow keys too, Shift = 1 second).
- Speed **½× to 8×**. **As exported** plays only the kept parts, joined exactly like the export;
  **Original** plays the whole recording.
- **⤢** (or double-click the picture, or View > Preview window) opens a larger window in the video's
  shape (tall for vertical video). It remembers where you put it; **F11** makes it full screen.
- The preview always uses the shape the video is meant to be shown at: rotation flags (phones record
  sideways and flag it) and non-square pixels (a DVR's 720x480 flagged as 16:9) are applied.
- While the Enhance or GIF / clip window crops the picture, a yellow box on the preview shows what the
  export keeps.
- The list and the timeline follow the playback; a zoomed timeline scrolls along.

**Moving cuts and splits**
- **Drag any marker** (grab its tab or its line). The parts either side follow, and the preview
  shows the last frame before the cut beside the first frame after it. No part gets shorter than
  0.2 s.
- While dragging, the marker **snaps** to the playhead, chapter flags and the start of each file,
  with a dashed line saying what it snapped to. Hold **Alt** to drag freely, or untick **Snap** in
  the toolbar.
- Click a marker to select it (it turns blue): the **arrow keys** nudge it by one frame (Shift: 1
  second), **Delete** removes it and joins the two parts, **Esc** deselects it. **[** and **]** jump
  to the previous / next marker.
- **Right-click a marker** for: Remove split (join the two parts), Move it to the playhead, Move the
  playhead here, Nudge 1 frame earlier / later, Add chapter here, Play around this cut.
- **Double-click a part** on the timeline to switch it between Keep and Cut.
- Or **double-click a Start or End time** in the list and type it (like `14:35.200`), Enter to apply.
  Times outside what's possible are refused with the allowed range.
- **Mouse wheel** zooms the timeline around the mouse; **Shift+wheel** moves along it. When zoomed
  in, drag the box in the overview strip to move along the recording.

**Edit menu** (also on right-click, on the timeline or the list). Everything uses the playhead:

| Command | Key | |
|---|---|---|
| Set start here / Set end here | I / O | Move the selected part's start or end to the playhead |
| Split here | S | Split the part under the playhead in two (then cut either half) |
| Cut this part / Keep this part | X | |
| Play around this cut | P | Plays 3 s either side of the nearest cut, as it will look in the export |
| Add chapter here | C | |
| Export GIF of this part... | G | The Export GIF / clip window, set to the selected part |
| Chapters... | | The Chapters window |
| Previous cut / split, Next cut / split | [ / ] | Jumps the playhead to the marker and selects it |
| Snap to playhead, chapters and file starts | | Tick box; the same as Snap in the toolbar |
| Zoom to this part / Show the whole recording | | |
| Undo | Ctrl+Z | Every edit can be undone |
| Reset to detected cuts | | Back to what the analysis found (Undo brings your edits back) |

**Chapters.** Every flight gets a chapter automatically (green flags); your own are purple.
**Edit > Chapters...** lists them with their time in the exported video: rename any of them, delete
your own. Video sites read chapters only from the video's **description**, not from markers inside
the file, so **Copy chapter list** copies the list in that format (`00:00 Flight 1` ...) and the window
checks the usual rules: the first at 00:00, at least 3 chapters, each at least 10 s long. A chapter
placed in a part you cut moves to the next kept moment. MKV and enhanced MP4 exports get the chapter
markers, and every export saves the list next to the video as `..._chapters.txt` (switch that off with
**Save chapter list next to exports** in the settings).

**Help > Keyboard shortcuts** lists all the keys.

## Settings

| Setting | Default | What it does |
|---|---|---|
| Cut static longer than | 1 s | Only static runs at least this long are removed. Static of 5 s or more counts as the VTX being off (a new flight starts after it). |
| Keep static at each cut | 0.0 s | A short bit of static left either side of each cut as a visual break. |
| Static = snow covers at least | 95% | How much of the frame must be snow to count as no signal. Lower it if some static isn't cut. |
| Protect faint picture hidden in static | on | Static that still hides a steady picture (OSD, or a crashed quad seen through the noise) is kept as weak signal. |
| Trim post-flight STATS screen | on | Cuts the Betaflight statistics screen between disarming and unplugging. The layout is learned from the recording itself. |
| Output | AVI | AVI = same format as the originals. MKV = the same video plus chapter markers, and optionally a picture-shape or turn flag (see below). |
| Save chapter list next to exports | on | Saves `..._chapters.txt` (the chapter list ready to paste into a video description) next to every export. Remembered between runs. |
| Also save signal-loss report | off | A `report.html` with every loss of signal, the last clear frame, and for suspicious losses the frames from 8 s before and a lossless clip of the last 20 seconds. |

Changing a setting re-runs the detection; your own cut changes are reset and **Undo** brings them back.

## Export video (lossless)

**2. Export video...** copies the kept frames into one AVI or MKV with FFmpeg stream copy: no
re-encoding, byte-identical frames, done in seconds. Use this export when looking for a crashed
quad: it shows exactly what the receiver recorded.

With **MKV**, two options under it are stored as flags that players follow, still without touching a pixel:
**Show as 16:9 / Show as 4:3** (for a picture that looks squashed or stretched) and **turn** 90° / 180° /
270°. Cropping and resizing need Enhance video or Export GIF / clip.

If the files have different picture sizes, the app warns after Analyse and before a lossless export:
a lossless copy can't join them cleanly. Enhance video and GIF / clip fit every file into one frame.

## Export GIF / clip

**File > Export GIF / clip...** (or **G**, or right-click > **Export GIF of this part...**) makes a short
animated clip straight from the recording: no enhancing or upscaling, and cut parts are skipped like in
the lossless export.

- **Format:** **GIF** (plays everywhere, 256 colours, big files), **animated WebP** (full colour, much
  smaller; recommended where it's accepted) or **MP4** (smallest; Discord, Reddit and most chat apps play
  it like a GIF).
- **Range:** starts as the selected part (or 5 s from the playhead if the part is long). Type times, or use
  **Selected part**, **5 s from the playhead** or **10 s**.
- **Frame:** the same shape, fill, picture-shape and turn options as Enhance video (see
  [Frame and size](#frame-and-size)), so a vertical or square clip is one click away.
- **Size** by the longest side (original, 960, 640, 480 or 320 px, shown with the real width x height, so
  vertical clips stay small too), **frame rate** (original, 20, 15 or 10 fps) and **loop forever** (GIF /
  WebP). Each format starts at sensible settings (GIF 640 px at 15 fps).
- **Light grain reduction** (off by default): smaller files, most noticeable on steady shots. Fast camera
  motion changes every pixel anyway, so expect around 10-15% on typical flying.
- **Estimated file size**, measured by making a short piece of the clip for real, with a warning when it's
  over 10 MB (a common upload limit, e.g. Discord without Nitro).
- GIFs use a palette made for each clip (FFmpeg's two-pass palettegen / paletteuse), so colours don't band.
- **GIF compression** (gifsicle, bundled): **Smaller - looks the same** (default: lossless frame optimising
  plus light "lossy" LZW compression; 20-30% smaller, no visible difference on analog footage),
  **Smallest** (about 40% smaller; faint streaks in the grain if you look closely) or **Standard** (lossless
  optimising only).

Why GIFs of analog footage are big: GIF compression relies on parts of the picture staying the same
between frames, and analog grain and camera motion change nearly every pixel. As a guide, a moving 720p
shot is around 20 MB per second as a GIF at full size, 3 MB per second at 640 wide and 15 fps, and well
under 1 MB per second as WebP.

## Enhance video

![Enhance window](docs/enhance_window.png)

**3. Enhance video...** makes a cleaned-up MP4. Every option has a hover explanation (or click its
**?**) with what it does, its effect on quality and speed, and the recommended setting.

**Presets**

| Preset | What it does |
|---|---|
| Quick | No AI. Repair, colour-speckle clean-up, light denoise, sharpening, standard resize to 1440p. About real time. |
| **Balanced** (default) | Repair, the **BleedOut** clean-up model, then the **Fast** AI upscaler. The recommended choice for uploads. |
| Best quality | The same with the **Detailed** AI upscaler. Sharpest, slowest. |

Changing anything switches the preset to Custom.

**Repair** (built in, no download; frames without damage are left exactly as they are)
- **Replace broken frames** (only where the signal broke up). Frames that came out torn, rolled or blown out, while the frames either
  side are fine, are found by comparing each frame with its neighbours (only where the analysis saw
  weak signal) and replaced: redrawn as in-between frames with RIFE in AI / 60 fps exports, otherwise
  by the nearest good frame. Breakups longer than 6 frames are real and stay in, so a crash still shows.
- **Repair lines** (every frame). Streak lines and bands of rainbow colour noise across the picture,
  including lines that last several frames or roll through the picture, are rebuilt from the frames
  before and after, lined up with this frame first (the camera moves between frames), so the real detail
  comes back. When the neighbours have the line too or don't line up, the band is filled in from the rows
  above and below instead. Anything fixed on screen (the OSD, the black border) is left alone, and when
  the picture is completely still a steady line is only fixed for half a second, because then it may be
  part of the scene.

**Clean-up models** (every frame). Tick none, one or several; ticked models run one after another in
the order shown (the blue numbers), on the recording's own size, before anything else. See
[The AI models](#the-ai-models).

**Upscaling** (pick one)
- **No upscaling - keep the original size** (e.g. 1280×720). Repair, clean-up, denoise, sharpening and
  60 fps still apply. Doesn't need the AI add-on.
- **Standard resize** (no AI), **Fast** / **Detailed** (built-in AI, AI add-on), and the downloaded
  models: **General x4 - smooth**, **General x4 - keeps texture**, **VHS to HD x2**, **Live action video x2**,
  **Photo x4 - fast**, **UltraSharp x4**.
- **AI resolution:** full size, or 1080p then a standard resize to the output size (about 45% less AI work).

**Picture:** clean colour speckles, grain denoise (Off / Light / Medium / Strong), sharpen,
**Smooth 60 fps** (RIFE; also in the Enhance menu), **60 fps detail** (Standard or High-detail) and
**60 fps model** (RIFE 4.26, better on fast motion, or the original RIFE 4.6; if 4.26 fails on a PC the
program switches to 4.6 by itself).

<a id="frame-and-size"></a>**Frame and size** (also in Export GIF / clip):
- **Shape:** Original, 16:9, 9:16 (vertical), 1:1, 4:5 or 4:3.
- **Fill**, when the shape differs from the recording's: **Crop to fill** (drag the yellow box on the
  little picture to choose what to keep; the main preview shows it too), **Fit, black bars**, or **Fit,
  blurred background** (the whole picture over a blurred, darkened copy of itself). Bars and the background
  are added at the very end, so the slow steps (clean-up, AI, 60 fps) don't spend time on them.
- **Picture shape:** As recorded, **Stretch to 16:9** (a 16:9 camera recorded as 4:3 looks thin; round
  gates look oval) or **Squeeze to 4:3**.
- **Turn** 0° / 90° / 180° / 270°.

**Output:** the size by its **short side** (720p / 1080p / **1440p** / 4K, each shown with its real width x
height: 1080p is 1920x1080, or 1080x1920 for vertical video; 1440p is recommended because video sites
encode 1440p uploads with more bitrate, even for analog footage), and the codec (Auto, HEVC, H.264, AV1). Encoding uses NVIDIA NVENC, AMD AMF
or Intel QSV when available, with CPU fallbacks.

**Speed** (no effect on quality): **work on several steps at once** (frames are prepared, AI-processed
and encoded in parallel), **prepare frames on all processor cores**, **denoise on the graphics card**
(Medium / Strong via Vulkan; fewer parts run at once while the AI programs work, so the card doesn't
run out of memory).

**Estimated time** shows how long the export will take and what runs on the processor and on the
graphics card. Every preview and export measures this PC's speed, so the estimate (and the time left
while exporting) becomes accurate; run one **Render 10 s preview** first.

**Compare frame...** opens a window with the moment shown in the main window's preview: the original
recording and your setup side by side. Tick more setups to add them (no clean-up, each clean-up model
on its own, any upscaler, no upscaling), switch between the middle of the picture and the whole
frame, and click a tile to use that setup.

**Render 10 s preview** renders 10 seconds from that moment and plays it. **Export enhanced video...**
renders the whole session; the MP4 gets the chapter markers and `..._chapters.txt` is saved next to it.

If an AI step fails on a batch (for example the graphics card ran out of memory), that batch is tried
once more after the encoder has finished; if it fails again the message says how the program ended
(crashed, out of memory, ...).

Enhanced footage is for sharing: AI can invent detail, so use the lossless export when looking for a
crashed quad.

## The AI models

There are no AI models trained on FPV drone footage. Analog FPV video has the same faults as
other composite / analog video (rainbow colour noise, colour bleeding, dot crawl, grain, interference
lines), so these are free community models made for analog / VHS restoration, plus the standard
Real-ESRGAN models. They're compared on real FPV frames before being added.

**How they run.** The built-in Fast / Detailed upscalers and RIFE run with
[ncnn](https://github.com/Tencent/ncnn) on Vulkan from the AI add-on. The downloadable models run
with [ONNX Runtime](https://onnxruntime.ai) and DirectML on any DirectX 12 graphics card (half
precision for speed, full precision as a fallback; on the processor if there's no usable card, which
is very slow). The build converts each model from its original PyTorch file to ONNX with
[spandrel](https://github.com/chaiNNer-org/spandrel) (`tools/convert_models.py`), checks the result
against PyTorch, and attaches `model-<name>.onnx` files to each release.

### Clean-up models (1x, every frame)

| Model | What it does | Best for | Architecture | Author, licence | Download |
|---|---|---|---|---|---|
| **Rainbows & colour bleed** ([1x-BleedOut-Compact](https://openmodeldb.info/models/1x-BleedOut-Compact)) | Removes rainbow colour noise, colour bleeding and colour smear of composite video; keeps detail | **Every analog FPV export (recommended)** | Real-ESRGAN Compact | zarxrax, WTFPL | 1.2 / 2.4 MB |
| **Dot crawl & rainbows** ([1x-Dotzilla-Compact](https://openmodeldb.info/models/1x-Dotzilla-Compact)) | Removes dot crawl (crawling dots along edges and around OSD text) and rainbow patterns | Footage where edges and the OSD crawl. Trained on animation: can soften fine texture a little | Real-ESRGAN Compact | zarxrax, WTFPL | 1.2 / 2.4 MB |
| **Heavy clean-up** ([1x-Archivist_AntiLines](https://github.com/Loganavter/Archivist-Project-Denoiser)) | Strong removal of analog noise, interference lines and compression blocks | Very noisy, breaking-up footage. Smooths detail (slightly painted look) | Real-ESRGAN Compact | Loganavter, MIT | 0.7 / 1.4 MB |
| **Heavy colour noise** ([1x-Archivist_RGB](https://github.com/Loganavter/Archivist-Project-Denoiser)) | Strong removal of colour noise | Heavy colour noise. Smooths detail like Heavy clean-up | Real-ESRGAN Compact | Loganavter, MIT | 0.7 / 1.4 MB |
| **Balanced clean-up** ([1x-Archiver-Medium](https://openmodeldb.info/models/1x-Archiver-Medium)) | Balanced removal of grain, dirt and analog noise; milder than the Heavy ones. Tuned for 720p-1080p pictures | HD-mode recordings when BleedOut alone isn't enough | Real-ESRGAN Compact | Loganavter, MIT | 0.7 / 1.4 MB |
| **Dot crawl & NTSC colour** ([1x-AzuMPEG](https://openmodeldb.info/models/1x-AzuMPEG)) | Removes dot crawl, colour bleed, NTSC colour errors and old video-compression artifacts together | Crawling dots plus smeared colour. Trained on cartoons at low resolution | SPAN | ezogaming, CC0 (no restrictions) | 0.8 / 1.6 MB |

### Upscalers

| Model | What it does | Best for | Architecture | Author, licence | Download |
|---|---|---|---|---|---|
| **Fast** (built-in, realesr-animevideov3) | Small x4 model made for video; clean, slightly smooth look | Most uploads | Real-ESRGAN Compact (ncnn) | Xintao Wang et al., BSD-3-Clause | AI add-on |
| **Detailed** (built-in, [realesrgan-x4plus](https://github.com/xinntao/Real-ESRGAN)) | The strongest general x4 model; sharpest detail | Your best flights | RRDB / ESRGAN (ncnn) | Xintao Wang et al., BSD-3-Clause | AI add-on |
| **General x4 - smooth** ([realesr-general-x4v3](https://github.com/xinntao/Real-ESRGAN)) | Real-ESRGAN's general model for real-world video; removes noise, smooth clean picture | Noisy footage you want clean | Real-ESRGAN Compact | Xintao Wang et al., BSD-3-Clause | 2.4 / 4.9 MB |
| **General x4 - keeps texture** (realesr-general-wdn-x4v3) | The same model with less noise removal: keeps grass, trees and gravel | Good-signal footage | Real-ESRGAN Compact | Xintao Wang et al., BSD-3-Clause | 2.4 / 4.9 MB |
| **VHS to HD x2** ([2x-VHS2HD-RealPLKSR](https://openmodeldb.info/models/2x-VHS2HD-RealPLKSR)) | Restores VHS / analog video at twice the size; keeps detail and a natural look | 720p HD-mode recordings exported at 1440p. Much slower than the others | RealPLKSR | asterixcool, CC-BY-SA-4.0 | 15 / 30 MB |
| **Live action video x2** ([2x-LiveActionV1-SPAN](https://openmodeldb.info/models/2x-LiveActionV1-SPAN)) | Made for live-action video: fixes compression, smeared colour, rescaling blur, deinterlacing jaggies and on-screen text while staying faithful (no heavy denoise, no colour shifts) | 720p HD-mode recordings exported at 1440p, fast. **Personal use only** | SPAN | jcj83429, CC-BY-NC-SA-4.0 | 0.8 / 1.7 MB |
| **Photo x4 - fast** ([4x-LSDIRCompact-v2](https://openmodeldb.info/models/4x-LSDIRCompact-v2)) | Fast x4 upscaler trained on real photos with mild compression, noise and blur | Scenery (trees, grass, buildings) when the built-in Fast model looks too cartoon-like | Real-ESRGAN Compact | Philip Hofmann, CC-BY-4.0 | 1.3 / 2.5 MB |
| **UltraSharp x4 - most detail** ([4x-UltraSharp](https://openmodeldb.info/models/4x-UltraSharp)) | The community's most popular detail model: lots of texture and sharp edges | Good-signal footage; on noisy footage it can sharpen the noise. **Personal use only** | ESRGAN | Kim2091, CC-BY-NC-SA-4.0 | 34 / 67 MB |

Download sizes are half / full precision; both are downloaded. Models marked **personal use only**
have non-commercial licences: fine for your own videos, not for monetised ones. The window shows
"personal use only" next to them.

### Frame interpolation

| Model | What it does | Author, licence |
|---|---|---|
| **RIFE 4.26** (default; [TNTwise's rife-ncnn-vulkan fork](https://github.com/TNTwise/rife-ncnn-vulkan), built by this project's build from a pinned commit) | Makes in-between frames for **Smooth 60 fps** (the receiver records about 28 fps) and redraws replaced broken frames. Handles fast motion (flips, rolls) better than 4.6 | Zhewei Huang et al. (RIFE), TNTwise (port); MIT |
| **RIFE 4.6** ([rife-ncnn-vulkan](https://github.com/nihui/rife-ncnn-vulkan), from [RIFE](https://github.com/hzwer/ECCV2022-RIFE)) | The original model; used when chosen, or automatically if 4.26 fails on a PC | Zhewei Huang et al. (RIFE), nihui (ncnn port); MIT |

## How static is told apart from weak signal

Measured on real analog DVR recordings:

| | Pure static (VTX off) | Weak signal | Good signal |
|---|---|---|---|
| Frame regions that are fine-grained noise | 92-100% | partial | partial (detailed scenes) |
| Colour | none | receiver drops it | yes |
| About 1 s of frames averaged together | averages away (ratio ~1.0) | scene and OSD survive (~2) | strong (>10) |

A frame counts as **no signal** only when snow covers almost all of it. Weak signal is marked by
colour loss, because analog receivers drop the colour when the signal gets weak. The averaging test
is a safety net: a picture or OSD hiding under heavy noise, such as a crashed quad in the grass with a
broken antenna, is kept even if every frame looks like snow. If the picture faded through weak signal
before turning to static, the loss gets a warning; an unplugged VTX goes from a clean picture straight
to static.

The STATS screen is found from a map of OSD-like text in each frame: the program learns the STATS
layout from the frames just before the power-offs in the recording (with a built-in Betaflight pattern
as a fallback) and trims the stretch where it is showing.

Long HD-mode files are analysed in parallel chunks, which gives exactly the same result as one pass.

## Troubleshooting

| Problem | What to do |
|---|---|
| "Could not find ffmpeg.exe" | Use the single-file .exe, or keep `ffmpeg.exe` and `ffprobe.exe` next to the program. |
| Static not cut / weak signal cut | Adjust **Static = snow covers at least**, or switch individual rows with a double-click. |
| Detection looks wrong on your footage | After Analyse, **Help > Save diagnostics...** saves one zip (usually 10-25 MB) with the detector's measurements for every frame and original frames from around each start and stop of the signal, no full videos. Share it to get the detector tuned to your receiver. |
| AI upscaling / 60 fps fails | Update the graphics card driver (Vulkan is needed). Turning off **Denoise on the graphics card** frees memory for the AI. The Quick preset and No upscaling need no AI add-on. |
| Picture squashed, stretched or sideways | The preview follows the file's own flags. If the camera and recorder were set to different shapes, use **Picture shape** (Enhance, GIF / clip) or the MKV **Show as** option; **Turn** fixes sideways clips. |
| Clean-up model is very slow | It's running on the processor: the Enhance window says where models run. Update the graphics card driver (DirectX 12 is needed). |
| Model or add-on download fails | Check the internet connection; they come from this project's GitHub releases. |
| No chapters after uploading | Paste the chapter list (Edit > Chapters... > **Copy chapter list**, or `..._chapters.txt`) into the video's description. |

## Building it yourself

- `build.bat` (Windows, needs Python 3) builds `dist\FPV DVR Stitcher.exe` and downloads FFmpeg next
  to it. The AI add-on and models are downloaded by the app when first used.
- `run.bat` runs it straight from source.
- `python dvr_core.py VID*.AVI -o out.avi --report` is a command-line version. Add
  `--diagnostics diag.zip` (or `--dump frames.csv`) to save the measurements for tuning.
- `python tests/smoke_test.py` runs the end-to-end self-test. It builds a fake DVR session with
  static, flights, dropouts, STATS screens and a broken frame, then checks detection, chunked analysis,
  byte-identical export, editing, chapters, diagnostics, broken-frame replacement, the ONNX model path
  (with `pip install onnx`), No upscaling, comparison tiles, the enhance export, and picture shapes
  (vertical, rotation flags, non-square pixels, crop / bars / blurred background, mixed sizes, MKV flags).

Every push to `main` builds and tests everything on GitHub Actions (download the builds from the run's
**Artifacts**). To publish a version, create a release whose tag matches `APP_VERSION` in
`dvr_core.py` (for example `v1.8.0`); the build attaches the downloads and the models to it.

| File | Contents |
|---|---|
| `dvr_core.py` | Analysis, classification, STATS detection, editing, chapters, lossless export (FFmpeg stream copy), report, diagnostics |
| `fpv_dvr_stitcher.py` | The desktop app: timeline editing, menus, shortcuts, self-test |
| `player.py` | The preview player |
| `chapters_ui.py` | The Chapters window |
| `clip.py`, `clip_ui.py` | GIF / animated WebP / MP4 clip export and its window |
| `frame.py`, `frame_ui.py` | Output shape and size (crop, bars, blurred background, picture-shape fix, turn) and the "Frame and size" section shared by both export windows |
| `enhance.py` | Enhance video pipeline: repair stage, clean-up models, AI upscaling, 60 fps, GPU encoding, parallel stages, speed estimates, comparison tiles |
| `enhance_ui.py` | The Enhance video window and the Compare window |
| `repair.py` | Broken-frame replacement and line repair |
| `models.py` | AI model catalog, downloads, ONNX Runtime runner |
| `tools/convert_models.py` | Converts the catalog's models from PyTorch to ONNX (used by the build) |
| `tests/smoke_test.py` | End-to-end self-test |
| `.github/workflows/build.yml` | Model conversion and the newer RIFE build, then the Windows build: test, build both .exe versions, assemble the AI add-on, test the .exe files (including a real model), attach to releases |

## Licences

The bundled `ffmpeg.exe` / `ffprobe.exe` come from [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds)
(LGPL build); their licence is in the zip download as `FFMPEG-LICENSE.txt`. [Gifsicle](https://www.lcdf.org/gifsicle/)
(GPL-2.0, built from its official source release by this project's build) is bundled as a separate program; its licence is in the zip as
`GIFSICLE-LICENSE.txt`. The AI add-on contains
[Real-ESRGAN ncnn-vulkan](https://github.com/xinntao/Real-ESRGAN) (BSD-3-Clause),
[RIFE ncnn-vulkan](https://github.com/nihui/rife-ncnn-vulkan) (MIT), [TNTwise's fork](https://github.com/TNTwise/rife-ncnn-vulkan) (MIT) and [ncnn](https://github.com/Tencent/ncnn)
(BSD-3-Clause). The program uses [ONNX Runtime](https://github.com/microsoft/onnxruntime) (MIT),
[NumPy](https://numpy.org) (BSD-3-Clause) and [Pillow](https://python-pillow.org) (MIT-CMU). The
downloadable models keep their authors' licences, listed in [The AI models](#the-ai-models) and in
`MODELS-NOTICE.txt` on each release.
