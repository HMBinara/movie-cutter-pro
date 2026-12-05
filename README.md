# CineVerse Clips (Movie Cutter Pro)

`cineverse-clips` is an offline Python (Tkinter) + FFmpeg desktop app that splits long videos into smaller parts
(for example every 5 minutes) and turns them into upload-ready clips and reels for Facebook, YouTube or Reels.

> **Personal note:** This is my **first real desktop app**, built for my own workflow — splitting movies into
> parts, handling Sinhala subtitles, and putting a clean reel layout (logo, title, "Part 1 / Part 2 …") on every
> part without opening a heavy video editor for each clip. I learned a lot building it step by step.

## What It Does

* **Smart splitting (Cut):** choose a film (`ffprobe` reads length and size), split every `N` minutes
  (`1`, `3`, `5`, `10` quick presets), trim the start / end, change the speed, and pick parts with timeline blocks,
  checkboxes, a range like `1-3,5,8-10`, or All / None / Invert.
* **Export modes & GPU boost:** **Accurate** (re-encode, exact cuts) or **Fast** (stream copy). NVIDIA NVENC,
  Intel QSV and AMD AMF are detected automatically, with a CPU fallback. Quality presets: Original, 1080p, 720p, 480p.
* **Subtitles (`.srt`, UTF-8, Sinhala):** cut and shifted to each part (starts at `00:00`), with delay and
  speed / FPS fixes, then either **burned in** or saved as `Part_XX.srt` beside each part.
* **Reel Design:** canvas presets (`9:16` 1080×1920 / 720×1280, `4:5`, `1:1`, `16:9`), image and text layers,
  placeholders `{part}`, `{part02}`, `{total}`, per-part overrides (`NONE` hides a layer on one part) and JSON
  templates. In the live preview you can drag, **resize with 8 handles**, use **centre snap lines** (hold Shift to
  turn them off), nudge with the arrow keys, and choose a video fit (fill / fit / stretch).
* **Tracks timeline:** one bar per layer (drag to move, drag the edges to trim), a draggable **Video track bar**
  that sets which seconds of every part are kept, and a **Clips** row where you drop several clips from the
  library and reorder them. The timeline length is the total of the placed clips.
* **Cut & Save:** one click cuts every ticked part from the film *and* draws the active design on it in the same
  pass, with subtitles. A template typed as "Part 1 of 3" is numbered automatically (Part 2 of 3, Part 3 of 3 …).
* **Design already-cut parts:** after a normal cut, **Open in Design** loads the parts in order, and
  **Save All Parts** exports every ticked part with its own number into a new `Design` folder.
* **Clear finish message:** when a job ends, a small card says what ran (Cut / Cut & Save / Design export), which
  parts were saved and where, with **Open folder**. Your original files are never changed.

## How I Use It

1. **Cut** (left rail): choose the film, set minutes, and tick the parts.
2. **Subtitles:** load the `.srt` and choose burn or separate.
3. Either press **✂ CUT** for plain parts, or open **Design**, build or load a template and press
   **🎨 Cut & Save** to get finished reels straight away.
4. The finish card has **Open folder**. After a plain cut, **Open in Design** lets me design those parts later.

Output always goes to a new folder (`<film>_parts`, `_2`, `_3` …, or `Design` for design exports).

## Requirements

* **Python 3.10+** (standard library only; no `pip` packages needed)
* **`ffmpeg` and `ffprobe`** (on your `PATH`, or the `.exe` files placed next to `main.py`)

## Run & Test

```bash
python main.py
python -m unittest discover -s tests -t .
```

## What I'm Learning & Improving Next

Next on my list: background music / an audio track, a subtitle preview inside the Design tab, a batch queue for
several films, remembering my last settings, and a one-file Windows build.
