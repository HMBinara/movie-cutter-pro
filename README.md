# CineVerse Clips (Movie Cutter Pro)

An offline Python (Tkinter) and FFmpeg desktop app that splits long videos into smaller parts (for example every 5 minutes) and prepares clips for Facebook, YouTube, or Reels[cite: 5].

> **Personal note:** This is my **first real desktop app**, built for my own personal workflow—splitting movies/videos into parts, handling subtitles, and creating clean reel layouts without needing heavy editing software on every clip[cite: 4, 5].

## What It Does

* **Smart Video Splitting:** Choose a video (auto-detects duration and resolution via `ffprobe`), split every `N` minutes (`1`, `3`, `5`, `10` min quick presets), pick specific parts (`1-3,5,8-10`, timeline blocks, or checkboxes), and export into a separate `<video>_parts` folder without touching the original file[cite: 5].
* **Export Modes & GPU Boost:** Supports **Accurate** mode (re-encode) and **Fast** mode (stream copy), auto-detects GPU encoders (NVIDIA NVENC, Intel QSV, AMD AMF) with CPU fallback, and gives progress, cancel, and open-folder controls[cite: 5].
* **Subtitles (`.srt`):** Cuts and shifts subtitle timings per part (`00:00` start), supporting UTF-8 text (including Sinhala fonts) either burned into the video or saved as `Part_XX.srt`[cite: 5].
* **Reel Design Tab:** Canvas presets (`9:16` `1080×1920`, `4:5`, `1:1`, `16:9`), image/text layers with placeholders (`{part}`, `{part02}`, `{total}`), per-part text/image overrides (`NONE` to hide), JSON template save/load, interactive preview drag/resize, and a multi-track timeline[cite: 5].

## Requirements

* **Python 3.10+** (standard library only—no external `pip` packages required)[cite: 5]
* **`ffmpeg` and `ffprobe`** (in your system `PATH` or placed alongside `main.py`)[cite: 5]

## Run & Test

```bash
python main.py
python -m unittest discover -s tests -t .
```[cite: 4, 5]

## What I'm Learning & Improving Next

Because this is my first full app, I'm building and learning step by step—next up are smoother multi-track timeline controls, save/save-copy workflows for edited clips, subtitle timing adjustments, and video trim/merge features[cite: 4, 5].