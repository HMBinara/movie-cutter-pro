# AGENT.md — instructions for AI coding agents working on Movie Cutter Pro

Read `PROJECT_SUMMARY.md` first (what the app does, layout, data flow). This file is about **how to work here**.

## The person you are helping
- Binara, final-year CS student, Sri Lanka. Writes **Singlish** (Sinhala in English letters). Answer in the same
  friendly Singlish; keep explanations short and concrete. Code, identifiers and comments stay in English.
- Works step by step: finish one feature, he tests it on his Windows PC, then asks for the next.
- Do **not** resend the whole project/zip for every change. Give only the changed files (or the exact function /
  lines) and say **which file and where** they go, ready to copy-paste.
- If something could not be tested (for example on real Windows or with Sinhala fonts), say so honestly.

## Hard rules
1. **Stdlib only.** No new pip dependencies. Tkinter + subprocess + FFmpeg/ffprobe.
2. **UI code never runs ffmpeg logic itself.** Commands live in `ffmpeg_tools.py` / `design.py` / `timeline.py`;
   the export loops are in `job.py` (`run_job`, `export_single_clip`, `run_design_batch`); `app/ui/` only collects
   options and shows state. Keep `job.py`, `design.py`, `timeline.py`, `subtitles.py`, `splitter.py`,
   `ffmpeg_tools.py` importable without Tk (so they stay unit-testable). Tk lives only in `frontend/` and `app/ui/`.
3. **Never modify the user's original files** (film, cut parts, clips). Cuts go to a new folder (`unique_folder`);
   Save writes `unique_path(<name>_edited.mp4)`; Save Copy refuses any path in `source_paths(opts)`; single-clip
   exports use `protect_source=True` (temp file, then `os.replace`).
4. Windows is the target: use `NOWIN` for `subprocess` calls, `os.path.normpath` for paths given to ffmpeg,
   forward slashes + `\:` escaping inside filter strings, UTF-8 everywhere (Sinhala).
5. Text for `drawtext` and subtitles goes through **files** (`textfile=`, `.srt`), never inline in the filter —
   avoids quoting bugs and keeps Sinhala safe. ffmpeg runs with `cwd=` the temp work dir so those are relative names.
6. The preview and the export must use the same `build_graph()`. Do not create a second rendering path.
7. Part numbers in file names are the real part numbers (`Part_%02d`), even when only some parts are selected.
8. Keep the dark theme: colour / font / size tokens live in `frontend/style.css` (read by `frontend/theme.py`,
   exposed as `config.py` constants), ttk styles in `frontend/styles.py`, rail / drawers / scroll frames in
   `frontend/widgets.py` (`app/ui/styles.py` and `app/ui/widgets.py` only re-export them). No helper-text labels
   under controls: keep panels clean.
9. Mouse/keyboard geometry in the Design tab works in **output pixels** (canvas W×H); the preview scale is
   `pv_scale = preview_width / canvas_width`. Position formulas must match ffmpeg:
   `x = (W - w) * X / 100`, `y = (H - h) * Y / 100` (same for text with `text_w / text_h`). Handle / snap maths
   (`drag_scale`, `center_snap`, `video_box`) stays pure in `design.py`.
10. **Part numbering:** design text uses `{part}` / `{part02}` / `{total}`; typed labels ("Part 1", "Episode 01 of 3")
    become placeholders through `design.normalize_part_labels`. A part exported on its own passes its real number
    with `JobOptions.part_label` / `part_total`. Cut & Save works on a **copy** of the design
    (`job.cut_and_save_options`), never on the caller's object.
11. **Finish messages:** what a finished job says is built by the pure `job.completion_summary(kind, …)`
    (`"cut"`, `"cut_design"`, `"design"`) and shown with `frontend.widgets.CompletionDialog` via `App.show_done()`.
    Record what ran in `self._done` when the job starts. Don't add new success `messagebox`es; errors still use
    `messagebox.showerror`, and Cancel only updates the status line.

## How to test
```bash
python -m py_compile <changed files>
python -m unittest discover -s tests -t .        # pure logic only (no Tk, no real ffmpeg)
```
Test files: `test_core` (parts, subtitles, natural sort), `test_design` (graph, JSON, snapping, preview fit),
`test_timeline` (layout, sequence / drop maths), `test_job` (source protection, labels), `test_batch` (per-part
numbering, design batches, **Cut & Save** pipeline), `test_theme` (style.css tokens), `test_completion` (finish
messages). To test an export loop, patch `job.ffmpeg_tools.run_ffmpeg` with a fake that writes `cmd[-1]`, and wrap
`job.build_graph` (`mock.patch.object(job, "build_graph", wraps=…)`) to check what each part draws.
Real ffmpeg smoke test (no Tk): generate a clip and run `job.run_job`:
```bash
ffmpeg -y -f lavfi -i testsrc=s=1280x720:r=25:d=20 -f lavfi -i sine=d=20 -c:v libx264 -c:a aac -shortest src.mp4
python - <<'PY'
from app.job import JobOptions, run_job
from app.ffmpeg_tools import JobControl
from app.config import QUALITY_PRESETS
o = JobOptions("ffmpeg", "src.mp4", [(0, 6), (6, 12)], "out", quality=QUALITY_PRESETS["720p - Facebook / YouTube"])
import os; os.makedirs("out", exist_ok=True); print(run_job(o, JobControl(), lambda p, t: None, print))
PY
```
UI test **with a real Tk** (headless): use a Python that has Tk (for example `micromamba create -p env -c conda-forge
python=3.12 tk`), start `Xvfb :99`, set `DISPLAY=:99`, then drive the app **inside `mainloop()`** (worker threads
call `after()`, so `app.update()` loops are not enough): schedule steps with `app.after(...)`, call handlers such as
`design_tab._pv_down/_pv_move/_pv_up` with a tiny fake event object (`x`, `y`, `state`), and screenshot with
`import -window root shot.png` (ImageMagick). Emoji and ▲▼ show as boxes under Xvfb — that is only the sandbox font.

On **Windows** (the real target) the same `app.after(...)` driving works with the normal Tk. Patch
`filedialog.askopenfilename(s)` and `messagebox.*` in the script (a call to `askopenfilenames` during Cut & Save is
a bug). Screenshot with PowerShell `System.Drawing` (`Graphics.CopyFromScreen` on the window's `winfo_rootx/rooty`);
PIL is not installed. Extract frames from outputs with the bundled `ffmpeg.exe -ss 2 -i Part_01.mp4 -frames:v 1 f.png`.
Set `PYTHONIOENCODING=utf-8` when printing UI text (emoji) from a script.

## Conventions
- Small functions, type-light dataclasses (`Layer`, `Design`, `JobOptions`, `Graph`, `VideoInfo`).
- New design settings: add a field with a default to `Layer`/`Design` (old saved JSON must still load —
  `Design.from_json` ignores unknown keys and defaults missing ones), expose it in `design_tab.py`, use it in
  `build_graph`, add a test in `tests/test_design.py`.
- New export option: add to `JobOptions`, pass it from `App.start()`, use it in `job.py`/`ffmpeg_tools.py`.
- New look (colour, font, width): a token in `frontend/style.css` (+ default in `frontend/theme.py`), exposed as a
  `config.py` constant; new shared widget in `frontend/widgets.py` and re-exported from `app/ui/widgets.py`.
- Add user-visible text in English (the UI is English); keep messages short.
- After changing a file, run `python -m py_compile` on it and the unit tests.

## Typical tasks (where to edit)
| Task | Files |
|---|---|
| New quality preset / font | `config.py`, `design.py` (`FONT_FILES`) |
| New canvas size | `design.py` (`CANVASES`) |
| New layer property (e.g. shadow, opacity) | `design.py` (`Layer`, `build_graph`), `ui/design_tab.py` (props rows, `_select_layer`, `_layer_changed`) |
| Audio / background music track | `design.py` (new field), `ffmpeg_tools.build_command` (extra `-i`, `amix`/`volume`), a row in `tracks.py` |
| Change what the Cut tab shows | `ui/main_window.py` (Cut drawer pages: film / subs / export) |
| Rail tools / drawers | `ui/main_window.py` (`TOOLS`, `RAIL_ITEMS`, `open_tool`), `frontend/widgets.py` |
| Design timeline (Clips / Video / layer rows) | `ui/tracks.py`, sequence maths in `timeline.py` |
| Cut & Save / Add Design / Save All Parts flow | `job.py` (`cut_and_save_options`, `design_batch_jobs`), `ui/main_window.py`, `ui/design_tab.py` (`mode()`) |
| Finish message text | `job.py` (`completion_summary`), card look in `frontend/widgets.py` (`CompletionDialog`) |
| New ffmpeg flag / encoder | `ffmpeg_tools.py` |

## Don'ts
- Don't add network calls, telemetry, uploads (the app is intentionally offline; it does not post to Facebook).
- Don't use `shell=True`; pass argument lists.
- Don't block the Tk thread with ffmpeg (use threads like `App.start()` and `DesignTab.refresh_preview()`).
- Don't rewrite unrelated files while fixing one thing; keep diffs small so Binara can paste them easily.