# Movie Cutter Pro — Project Summary

Offline desktop app (Python + Tkinter + FFmpeg) that cuts a long film into equal parts (for example every 5 minutes)
and prepares each part for Facebook / YouTube upload: quality presets, Sinhala subtitles, and a "Reel" design
(logo, title, part number) with its own timeline.

Owner: Binara (Sri Lanka). He talks in Sinhala written in English letters (Singlish) — reply in the same style.
Everything runs on the local PC (Windows). No upload, no cloud.

## What it does today
1. **Cut tab**
   - Choose a film (ffprobe reads length + size).
   - Split every N minutes (default 5). A tiny leftover (< 2 s) is merged into the previous part.
   - Pick which parts to cut: click timeline blocks, click rows, or type `1-3,5,8-10`; All / None / Invert.
   - Quality presets: Original, 1080p, 720p, 480p (CRF + audio bitrate; height cap).
   - Modes: **Accurate** (re-encode, exact cut) or **Fast** (stream copy, keyframe-accurate only).
   - GPU boost auto-detected (NVIDIA h264_nvenc, Intel h264_qsv, AMD h264_amf); falls back to CPU if it fails.
   - Subtitles (.srt, UTF-8, Sinhala): cut to each part and shifted to 0, then either **burned in** or written as
     **`Part_XX.srt`** beside each part.
   - Output goes to a NEW folder `<film name>_parts` (`_2`, `_3` … if it exists). The original film is never touched.
   - Progress bar, Cancel, Open folder.
2. **Design tab** (optional, makes upload-ready reels)
   - Output canvas: 9:16 (1080×1920 / 720×1280), 4:5, 1:1, 16:9. Film is scaled to fit and placed on the canvas
     (Video size %, Video position %, background colour).
   - **Layers** = image layers (logo etc.) and text layers. Each has X %, Y %, size, colour, font, box
     (none / filled / outline), and **Start / End seconds** (visible only during that time of every part).
   - **Tracks timeline** (left): one row per layer, bar = visible time; drag a bar to move, drag its edges to
     change start/end, click the ruler to move the playhead. Row order = drawing order.
   - **Preview** (right): real ffmpeg frame of the chosen part at the playhead time. Items can be **dragged to move**,
     the **square corner resized**, **arrow keys nudge** (Shift = bigger).
   - Text placeholders: `{part}` = 3, `{part02}` = 03, `{total}`. `\n` or Enter = new line (each line centred).
   - **Different for one part**: per layer + part override of the text/image; `NONE` hides the layer on that part
     (e.g. "Last Part" label only on the final part).
   - Save / Load design as JSON (reusable for other films).
   - When "Use this design when cutting" is ticked, export is forced to Accurate mode (needs re-encode);
     output size comes from the canvas, the quality menu then only controls compression.

## Tech / requirements
- Python 3.10+ (stdlib only: tkinter, subprocess, json, dataclasses …). No pip packages.
- `ffmpeg` and `ffprobe` (put the .exe files next to `main.py` or in PATH). ffmpeg 5+ recommended
  (`force_divisible_by`, drawtext textfile, subtitles/libass, harfbuzz for Sinhala shaping).
- Windows fonts used: Nirmala UI (Sinhala + Latin), Iskoola Pota, Segoe UI, Arial, Impact (from `C:\Windows\Fonts`).

## Project layout
```
movie_cutter_pro/
├── main.py                     entry point  ->  App().mainloop()
├── README.md  PROJECT_SUMMARY.md  AGENT.md  requirements.txt
├── app/
│   ├── config.py               app name, dark palette, QUALITY_PRESETS, subtitle fonts
│   ├── utils.py                find ffmpeg/ffprobe, fmt(), unique_folder(), NOWIN (hide console windows)
│   ├── splitter.py             make_parts(duration, minutes) -> [(start, end)]
│   ├── subtitles.py            parse_srt, cut_cues (clip + shift to 0), write_srt
│   ├── ffmpeg_tools.py         probe, detect_gpu, encoder_args, subtitle_filter, build_command,
│   │                           JobControl (cancel), run_ffmpeg (progress parsing)
│   ├── design.py               Layer, Design (+JSON), resolve (placeholders/overrides), active_at,
│   │                           build_graph (filter_complex), render_preview, image_size
│   ├── job.py                  JobOptions + run_job: the export loop (no UI code)
│   └── ui/
│       ├── styles.py           ttk dark theme (clam) + button styles
│       ├── widgets.py          ScrollFrame
│       ├── main_window.py      App: tabs (Cut / Design), cut view, footer, start()/worker
│       ├── design_tab.py       DesignTab: layer props, overrides, preview canvas, mouse drag/resize
│       └── tracks.py           TrackTimeline: the multi-track bars
└── tests/  test_core.py (parts + subtitles)   test_design.py (placeholders, time window, graph, JSON)
```

## How an export works (data flow)
`App.start()` collects options -> `JobOptions` -> thread -> `job.run_job()`:
for every selected part index `i`:
1. subtitles: `cut_cues` -> write `Part_XX.srt` (into the output folder for "separate", or into a temp work dir for "burn");
2. design (if enabled and Accurate): `design.build_graph()` -> one `-filter_complex`
   (video scaled+padded onto the canvas, optional `subtitles=` inside the video area, image `overlay`s,
   `drawtext`s reading text from small UTF-8 files in the temp dir; outline box = two stacked drawtext passes);
3. `ffmpeg_tools.build_command()` -> `ffmpeg -ss start -i film [-loop 1 -i image …] -t dur … Part_XX.mp4`;
4. `run_ffmpeg()` reads `-progress pipe:1` for the progress bar; GPU failure retries on CPU; cancel terminates ffmpeg.
Output files keep the real part number (cutting only parts 2 and 4 gives `Part_02.mp4`, `Part_04.mp4`).

The preview uses the **same** `build_graph()` (`render_preview`, one frame, `at_rel` = playhead time) so what you
see is what is exported. Only subtitles are not drawn in the preview.

## Known limits / gotchas
- UI boxes for text in the preview are estimated with Tk fonts; the real drawtext size can differ by a few pixels.
- Burned subtitles + design: subtitles sit inside the film area, not on the canvas bottom.
- Fast mode cannot burn subtitles or apply a design (needs re-encode) — the app switches to Accurate automatically.
- Sinhala in drawtext needs a Sinhala font file (Nirmala UI Bold is the default); other fonts show empty boxes.
- GPU encoders are only used in Accurate mode; quality is CRF/CQ based, not a fixed bitrate.
- Tk widgets are touched from worker threads through `after(0, …)` (works in the normal mainloop).

## Ideas / next steps (not built yet)
- Background music / audio track (mix a music file at lower volume) — the "Audio Track" row from the user's mock.
- Drag the video block itself on the preview; snap guides (centre lines).
- Subtitles preview in the Design tab; separate subtitle style per canvas.
- Batch queue for several films; remember last settings (config file).
- Windows build (`pyinstaller --noconsole --onefile main.py`, keep ffmpeg.exe/ffprobe.exe beside the exe).