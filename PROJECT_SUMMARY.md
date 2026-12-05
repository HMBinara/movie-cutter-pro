# Movie Cutter Pro (CineVerse Clips) — Project Summary

Offline desktop app (Python + Tkinter + FFmpeg) that cuts a long film into equal parts (for example every 5 minutes)
and prepares each part for Facebook / YouTube upload: quality presets, Sinhala subtitles, and a "Reel" design
(logo, title, part number) with its own multi-track timeline. Cutting and designing can run as one step (Cut & Save).

Owner: Binara (Sri Lanka). He talks in Sinhala written in English letters (Singlish) — reply in the same style.
Everything runs on the local PC (Windows). No upload, no cloud.

## UI shell (studio layout)
- **Left rail** (`frontend/widgets.Rail`): Cut · Subtitles · Export | Design · Clips. A click opens that tool's
  **drawer** (collapsible side panel, `frontend/widgets.Drawer`); clicking the active tool again or `‹` closes it so
  the workspace gets the room. Cut / Subtitles / Export drawers belong to the Cut view; Design / Clips to the Design view.
- **Footer**: status text, progress bar, Open folder, Cancel and the view's actions — `✂ CUT N PARTS` and
  `🎨 Cut & Save` on Cut; `💾 Save`, `Save Copy…`, `Save All Parts` (reads `🎨 Cut & Save` while Design shows the
  film's own parts) on Design.
- **Completion card** (`frontend/widgets.CompletionDialog`) when a job ends, tailored to the flow (see below).
- Dark theme with a violet accent; tokens in `frontend/style.css`. Panels have no helper-text labels.

## What it does today
1. **Cut**
   - Choose a film (ffprobe reads length + size). Split every N minutes (1 / 3 / 5 / 10 presets). A tiny leftover
     (< 2 s) is merged into the previous part. Trim start / end and Speed apply before splitting.
   - Pick parts: timeline blocks, rows, a range `1-3,5,8-10` (Apply), All / None / Invert.
   - Quality presets (Original, 1080p, 720p, 480p — CRF + audio bitrate + height cap).
   - Modes: **Accurate** (re-encode, exact) or **Fast** (stream copy, keyframe-accurate). GPU boost auto-detected
     (h264_nvenc / h264_qsv / h264_amf) with CPU fallback.
   - Subtitles (.srt, UTF-8, Sinhala): delay + speed/FPS fix, cut to each part and shifted to 0, then **burned in**
     or written as **`Part_XX.srt`**.
   - Output: a NEW folder `<film>_parts` (`_2`, `_3` … if it exists). Real part numbers in names (`Part_02.mp4`).
2. **Design**
   - Canvas presets 9:16 (1080×1920 / 720×1280), 4:5, 1:1, 16:9; background colour; **video fit** fill / fit / stretch.
   - Layers: image + text (X %, Y %, size, colour, font, box none / filled / outline, start / end seconds).
     Placeholders `{part}`, `{part02}`, `{total}`; `\n` / Enter = new line. Per layer + part overrides (`NONE` hides).
   - **Preview** = a real ffmpeg frame at the playhead. Drag to move, **8-handle resize** (corners keep the aspect,
     edges stretch one side), **centre snap lines** (cyan guides; Shift = no snap), arrow-key nudge (Shift = bigger).
     The video itself is a draggable / resizable box too.
   - **Tracks timeline**: row 0 **Clips** (drop clips from the library, drag blocks before / after each other with an
     insertion marker), row 1 **Video** (draggable bar = which seconds of every part are kept: `video_start/end`),
     rows 2+ = layers (drag to move, drag the edges to trim; row order = drawing order). Ruler click = playhead.
   - Three sources, chosen automatically (`DesignTab.mode()`):
     - **film** — the Cut tab's parts, not cut yet (after Export → Add Design before cutting). Export checkboxes
       mirror the Cut selection; the batch button is Cut & Save.
     - **timeline** — clips placed on the Clips row; the length is the sum of the clips (independent of the Cut split).
     - **parts** — part files loaded after a cut (or picked by hand); each keeps its real number and total.
   - Templates: Save / Load JSON. Loading (and `# Auto part numbers`) turns typed labels into placeholders:
     "Part 1", "Episode 01 of 3" → `Part {part}`, `Episode {part02} of {total}` (`normalize_part_labels`).
   - Save (`<name>_edited.mp4`, never overwrites) · Save Copy (refuses any source path) · Save All Parts (new `Design`
     folder next to the parts, sidecar `.srt` kept per part).
3. **Cut & Save** (Cut footer, or Design footer in film mode): every ticked part is cut from the film with
   subtitles AND gets the design in the same ffmpeg pass; each part numbers itself. Works on a copy of the design
   (`job.cut_and_save_options`), forces Accurate. No "upload clips" prompt anywhere in this flow.
4. **Completion message** (`job.completion_summary` → `CompletionDialog`):
   - **Cut finished** — parts (ranges, real numbers), mode, subtitles, quality, folder; extra button **Open in Design**.
   - **Cut & Save finished** — parts, per-part numbering, subtitles, canvas, quality, folder.
   - **Design export finished** — parts or the single edited clip, canvas, .srt count, folder / file.
   - Every card: "Originals: Untouched", **Open folder**, **Done** (Enter / Esc). Cancel and errors keep using the
     status line / error box.

## Tech / requirements
- Python 3.10+ (stdlib only: tkinter, subprocess, json, dataclasses, re …). No pip packages.
- `ffmpeg` and `ffprobe` next to `main.py` (bundled `.exe` files in the repo root) or in PATH. ffmpeg 5+ recommended
  (`force_divisible_by`, drawtext `textfile`, subtitles/libass, harfbuzz for Sinhala shaping).
- Windows fonts: Nirmala UI (Sinhala + Latin), Iskoola Pota, Segoe UI, Arial, Impact (`C:\Windows\Fonts`).

## Project layout
```
movie-cutter-pro/
├── main.py                     entry point  ->  App().mainloop()
├── README.md  PROJECT_SUMMARY.md  AGENT.md  requirements.txt  ffmpeg.exe  ffprobe.exe
├── frontend/                   look & shared widgets (Tk only here + app/ui)
│   ├── style.css               design tokens: colours, fonts, rail / drawer widths (CSS custom properties)
│   ├── theme.py                parse style.css -> TOKENS (bad values fall back to DEFAULTS)
│   ├── styles.py               ttk styles (clam): buttons, entries, treeview, checkbuttons …
│   └── widgets.py              px (DPI), ScrollFrame, Rail, Drawer, CompletionDialog
├── app/                        core logic: importable WITHOUT Tk
│   ├── config.py               app name, palette constants (from frontend TOKENS), QUALITY_PRESETS, fonts
│   ├── utils.py                find ffmpeg, fmt(), unique_folder(), natural_key(), NOWIN
│   ├── splitter.py             make_parts(duration, minutes) -> [(start, end)]
│   ├── subtitles.py            parse_srt, cut_cues, adjust_cues, write_srt
│   ├── timeline.py             trim / speed Layout, MediaItem + sequence helpers (insert / move / drop index,
│   │                           duration), join_clips, fit_filter, build_program (concat)
│   ├── ffmpeg_tools.py         probe, detect_gpu, encoder_args, subtitle_filter, build_command, JobControl, run_ffmpeg
│   ├── design.py               Layer, Design (+JSON), placeholders / overrides, snapping & handle maths,
│   │                           part-label helpers, build_graph (filter_complex), render_preview
│   ├── job.py                  JobOptions, run_job, export_single_clip (+ same_file / unique_path / edited_name),
│   │                           exported_parts / PartClip,
│   │                           design_batch_jobs / run_design_batch, cut_and_save_options, completion_summary
│   └── ui/
│       ├── main_window.py      App: rail, drawers, Cut view, footer, start / cut_and_save / save_* + workers
│       ├── design_tab.py       DesignTab: props, library + export list, preview canvas, mouse / keys, modes
│       ├── tracks.py           TrackTimeline: Clips / Video / layer rows
│       └── styles.py, widgets.py   re-export shims of frontend/ (old imports keep working)
└── tests/   test_core · test_design · test_timeline · test_job · test_batch · test_theme · test_completion
```

## How an export works (data flow)
`App.start(with_design=…)` collects options -> `JobOptions` -> worker thread -> `job.run_job()`; for each selected part `i`:
1. subtitles: `cut_cues` -> `Part_XX.srt` (output folder for "separate", temp work dir for "burn");
2. design (Accurate only): `design.build_graph(design, label, total, work)` -> one `-filter_complex` (video scaled /
   fitted onto the canvas, optional `subtitles=`, image `overlay`s, `drawtext`s reading UTF-8 text files);
   `label` / `total` come from `part_label` / `part_total` when set (design batches), else the part index / count;
3. `ffmpeg_tools.build_command()` -> `ffmpeg -ss … -i film … -t dur … Part_XX.mp4`;
4. `run_ffmpeg()` parses `-progress pipe:1`; GPU failure retries on CPU; Cancel terminates ffmpeg.
Then `_finish` → `show_done()` → `completion_summary(kind, …)` → `CompletionDialog`.

Other paths: Save / Save Copy → `export_single_clip(protect_source=True)` (temp file, then `os.replace`);
Save All Parts → `design_batch_jobs` + `run_design_batch`; Cut & Save = `run_job` with `cut_and_save_options`.
The preview uses the **same** `build_graph()` (`render_preview`, one frame), so what you see is what is exported.
Only subtitles are not drawn in the preview.

## Tests
`python -m unittest discover -s tests -t .` — **76 tests, all OK** (core, design graph / JSON / snapping, timeline
sequence maths, job protection + labels, batch + Cut & Save pipeline with a faked `run_ffmpeg`, theme tokens,
completion messages). Real ffmpeg and real Tk runs were also done on Windows during development (cut, Cut & Save
with burned subtitles, Save All Parts, all three completion cards). Sinhala font rendering was not checked automatically.

## Known limits / gotchas
- Text boxes in the preview are estimated with Tk fonts; real drawtext size can differ by a few pixels.
- Burned subtitles + design: subtitles sit inside the film area, not on the canvas bottom.
- Fast mode cannot burn subtitles or apply a design — the app switches to Accurate automatically.
- Loading a template JSON switches "Use this design when cutting" on (then plain CUT also draws the design).
- Sinhala in drawtext needs a Sinhala font file (Nirmala UI Bold default); other fonts show empty boxes.
- GPU encoders are only used in Accurate mode; quality is CRF/CQ based, not a fixed bitrate.
- Worker threads update Tk only through `after(0, …)`.

## Ideas / next steps (not built yet)
- Background music / audio track row (mix a music file at a lower volume).
- Subtitle preview in the Design tab; separate subtitle style per canvas.
- Batch queue for several films; remember last settings (config file).
- Windows build (`pyinstaller --noconsole --onefile main.py`, keep ffmpeg.exe / ffprobe.exe beside the exe).
