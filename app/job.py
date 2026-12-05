"""The export job: cut the chosen parts (+ subtitles, + design) one by one. No UI code in here."""
import copy, os, tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from . import ffmpeg_tools
from .ffmpeg_tools import build_command, subtitle_filter, JobControl
from .subtitles import adjust_cues, cut_cues, write_srt
from .design import build_graph, video_window, normalize_part_labels
from .timeline import build_program, layout_cues


@dataclass
class JobOptions:
    ffmpeg: str
    video: str
    parts: list                     # [(start, end), ...] for ALL parts
    folder: str
    mode: str = "accurate"          # "accurate" (re-encode) | "fast" (stream copy)
    quality: dict = None
    encoder: str = None             # None = CPU (libx264), or h264_nvenc / h264_qsv / h264_amf
    cues: list = None               # parsed subtitle cues (or None)
    sub_mode: str = "none"          # "none" | "burn" | "srt"
    sub_font: str = "Nirmala UI"
    sub_size: int = 18
    sub_offset: float = 0.0         # seconds; + = subtitles later, - = earlier
    sub_rate: float = 1.0           # timestamp multiplier (fps sync), e.g. 23.976/25
    selected: list = None           # indices (0-based) of parts to cut; None = all
    design: object = None           # design.Design or None
    layout: object = None           # timeline.Layout (trim / speed / join) or None = the whole film as it is
                                    # NOTE: parts are in OUTPUT time of the layout
    part_label: int = None          # Design tab clips: 0-based number used for {part} / {part02} (None = part index)
    part_total: int = None          # ... and for {total} (None = len(parts))


@dataclass
class PartClip:
    """One cut part loaded into the Design tab, with its REAL part number (not its position in a list)."""
    path: str
    duration: float
    index: int                      # 0-based part number -> {part} = index + 1
    total: int                      # parts in the whole film -> {total}
    srt: str = ""                   # its "Separate .srt" file ("" = none); carried next to the designed part


def _silent_remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _check_video(o: JobOptions) -> str:
    video = os.path.normpath(o.video)
    if not os.path.isfile(video):
        raise RuntimeError(f"Film file not found:\n{video}\n\nIt may have been moved, renamed or deleted "
                           "(or the drive is disconnected). Choose the video again.")
    for c in (o.layout.clips if o.layout is not None else []):
        if not os.path.isfile(c.path):
            raise RuntimeError(f"Clip to join not found:\n{os.path.normpath(c.path)}\n\nChoose it again.")
    return video


def source_paths(o: JobOptions) -> list:
    """Every original file the export reads (the film + all clips of its layout)."""
    return [o.video] + [c.path for c in (o.layout.clips if o.layout is not None else [])]


def same_file(a: str, b: str) -> bool:
    """True if a and b are the same file (works before b exists)."""
    try:
        if os.path.exists(a) and os.path.exists(b):
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def unique_path(path: str) -> str:
    """path, or 'name (2).ext', 'name (3).ext' ... if it already exists."""
    p = Path(path)
    cand, n = p, 2
    while cand.exists():
        cand = p.with_name(f"{p.stem} ({n}){p.suffix}")
        n += 1
    return str(cand)


def edited_name(video: str, part_index: int, n_parts: int) -> str:
    """Default file name for an edited clip: <stem>_edited.mp4, or <stem>_part03_edited.mp4 for a film in parts."""
    stem = Path(video).stem
    return f"{stem}_edited.mp4" if n_parts <= 1 else f"{stem}_part{part_index + 1:02d}_edited.mp4"


def _export_part(o: JobOptions, i: int, out: str, work: str, ctl: JobControl, frac_cb, on_status,
                 encoder, srt_path=None):
    """Encode part i to `out` with the shared build_graph() + build_command() pipeline.
    Returns (rc, tail, encoder_used). srt_path = where to write the .srt in "srt" subtitle mode."""
    video = os.path.normpath(o.video)
    s, e = o.parts[i]
    offset = 0.0
    if o.design and o.mode == "accurate":            # Video track bar: keep only its window of the part
        a, b = video_window(o.design, e - s)
        s, e, offset = s + a, s + b, a
    dur = e - s
    srt_name = f"Part_{i + 1:02d}.srt"

    burn_name = None
    if o.cues and o.sub_mode in ("burn", "srt"):
        part_cues = cut_cues(o.cues, s, e)
        if o.sub_mode == "srt":
            write_srt(part_cues, srt_path or os.path.join(o.folder, srt_name))
        elif part_cues:
            write_srt(part_cues, os.path.join(work, srt_name))
            burn_name = srt_name

    # where the part comes from: one plain range of the film (old fast path) or trim pieces + speed + join
    program, src_start = None, s
    if o.layout is not None:
        segs = o.layout.segments(s, e)
        if not segs:
            raise RuntimeError(f"Part {i + 1} is outside the edited video.")
        if o.layout.simple:
            video, src_start = os.path.normpath(segs[0][0].path), segs[0][1]
        else:
            program = build_program(segs, o.layout.speed, o.layout.size, o.layout.fps)

    graph = None
    if o.design and o.mode == "accurate":
        sub = subtitle_filter(burn_name, o.sub_font, o.sub_size) if burn_name else None
        kw = dict(vin=program.vlabel, img_base=program.n_inputs) if program else {}
        label = o.part_label if o.part_label is not None else i
        graph = build_graph(o.design, label, o.part_total or len(o.parts), work, sub_filter=sub, t_offset=offset,
                            **kw)

    def attempt(enc):
        cmd = build_command(o.ffmpeg, video, src_start, dur, out, mode=o.mode, quality=o.quality, encoder=enc,
                            sub_name=burn_name, sub_font=o.sub_font, sub_size=o.sub_size, graph=graph,
                            program=program)
        return ffmpeg_tools.run_ffmpeg(cmd, dur, frac_cb, work, ctl)

    rc, tail = attempt(encoder)
    if rc != 0 and not ctl.cancelled and encoder and o.mode == "accurate":
        on_status("GPU encoder failed - switching to CPU...")
        encoder = None
        rc, tail = attempt(None)
    return rc, tail, encoder


def _prepared(o: JobOptions) -> JobOptions:
    """Done ONCE before any cut_cues, so burn-in and .srt files both get it:
    1) the subtitle timing fix (delay / fps sync), 2) moving the cues into the layout's output time
    (trim window, speed, intro). A layout that needs re-encoding forces "accurate"."""
    if o.cues and (o.sub_offset or o.sub_rate != 1.0):
        o = replace(o, cues=adjust_cues(o.cues, o.sub_offset, o.sub_rate), sub_offset=0.0, sub_rate=1.0)
    if o.layout is not None:
        if o.cues:
            o = replace(o, cues=layout_cues(o.layout, o.cues))
        if not o.layout.simple and o.mode != "accurate":
            o = replace(o, mode="accurate")
    return o


def _part_outputs(o: JobOptions) -> list:
    """[(part_index, output_path)] that run_job writes for already-prepared options (real part numbers)."""
    ext = ".mp4" if o.mode == "accurate" else (Path(o.video).suffix or ".mp4")
    return [(i, os.path.normpath(os.path.join(o.folder, f"Part_{i + 1:02d}{ext}")))
            for i in range(len(o.parts)) if o.selected is None or i in o.selected]


def exported_parts(o: JobOptions) -> list:
    """The parts run_job(o) will write, ready for the Design tab:
    [PartClip(path, duration, index, total, srt)] in part order (srt = the "Separate .srt" file, else "")."""
    o = _prepared(o)
    out = []
    for i, path in _part_outputs(o):
        s, e = o.parts[i]
        srt = str(Path(path).with_suffix(".srt")) if (o.cues and o.sub_mode == "srt") else ""
        out.append(PartClip(path, e - s, i, len(o.parts), srt))
    return out


def run_job(o: JobOptions, ctl: JobControl, on_progress, on_status):
    """Returns "done" or "cancelled"; raises RuntimeError if ffmpeg fails."""
    o = _prepared(o)
    encoder = o.encoder
    video = _check_video(o)
    todo = _part_outputs(o)
    total = len(todo)

    with tempfile.TemporaryDirectory(prefix="mcp_") as work:      # srt / text files for ffmpeg live here
        for k, (i, out) in enumerate(todo):
            if ctl.cancelled:
                return "cancelled"

            def frac_cb(f, k=k, i=i):
                on_progress((k + f) / total * 100, f"Cutting part {i + 1}  ({k + 1} of {total})...  {int(f * 100)}%")

            rc, tail, encoder = _export_part(o, i, out, work, ctl, frac_cb, on_status, encoder)
            if ctl.cancelled:
                _silent_remove(out)
                return "cancelled"
            if rc != 0:
                raise RuntimeError(f"Part {i + 1} failed:\n" + "\n".join(tail))
    return "done"


def export_single_clip(opts: JobOptions, part_index: int, out_path: str, ctl: JobControl, on_progress, on_status,
                       protect_source: bool = False):
    """Export ONE part (or the whole clip if it is a single part) to out_path - used by Save / Save Copy.
    ffmpeg always writes a temp file in the target folder first, then os.replace() moves it over out_path,
    so the source is never read and written at the same time and a failed / cancelled export leaves
    any existing file untouched. A design forces "accurate" mode. Returns "done" or "cancelled".
    protect_source=True refuses an out_path that is any source video (film or a timeline clip) - originals are
    never replaced."""
    _check_video(opts)
    if protect_source and any(same_file(out_path, src) for src in source_paths(opts)):
        raise RuntimeError("The original video is never replaced - choose another file name.")
    if not (0 <= part_index < len(opts.parts)):
        raise RuntimeError(f"Part {part_index + 1} does not exist.")
    o = _prepared(opts)
    if o.design and o.mode != "accurate":
        o = replace(o, mode="accurate")

    out_path = os.path.normpath(os.path.abspath(out_path))
    folder = os.path.dirname(out_path)
    os.makedirs(folder, exist_ok=True)
    p = Path(out_path)
    tmp = str(p.with_name(f".{p.stem}.mcp_tmp{p.suffix or '.mp4'}"))
    srt_path = str(p.with_suffix(".srt"))

    def frac_cb(f):
        on_progress(f * 100, f"Saving {p.name}...  {int(f * 100)}%")

    try:
        with tempfile.TemporaryDirectory(prefix="mcp_") as work:
            rc, tail, _ = _export_part(o, part_index, tmp, work, ctl, frac_cb, on_status, o.encoder, srt_path)
        if ctl.cancelled:
            return "cancelled"
        if rc != 0:
            raise RuntimeError(f"Saving failed:\n" + "\n".join(tail))
        if not os.path.isfile(tmp):
            raise RuntimeError("ffmpeg finished but no output file was written.")
        try:
            os.replace(tmp, out_path)
        except OSError as ex:
            raise RuntimeError(f"Could not write\n{out_path}\n\nIs the file open in a video player? Close it "
                               f"and try again.\n({ex})")
        return "done"
    finally:
        _silent_remove(tmp)


# ----- completion message (pure: the UI only shows it) -----
@dataclass
class Completion:
    kind: str                       # "cut" | "cut_design" | "design"
    title: str
    headline: str
    details: list                   # [(label, value)] rows
    folder: str = ""                # what "Open folder" opens
    file: str = ""                  # a single saved file (Save / Save Copy), else ""


SUB_TEXT = {"burn": "Burned into the video", "srt": "Separate .srt per part", "none": "None"}


def part_ranges(indices) -> str:
    """0-based part indices -> '1–3, 5, 8–9' (real part numbers, ranges compressed)."""
    nums = sorted({int(i) + 1 for i in indices})
    out, k = [], 0
    while k < len(nums):
        j = k
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[k]) if j == k else f"{nums[k]}–{nums[j]}")
        k = j + 1
    return ", ".join(out)


def completion_summary(kind, indices, folder="", *, total=None, mode="accurate", sub_mode="none", quality="",
                       canvas="", file="", clip="", srt_count=0) -> Completion:
    """What finished, for the completion dialog. kind:
    "cut"        - Cut only: parts cut from the film (+ subtitles), no design;
    "cut_design" - Cut & Save: parts cut AND designed in one pass, each with its own Part 1, Part 2 ...;
    "design"     - Design only: Save All Parts / Save / Save Copy of clips that were already cut.
    indices = 0-based part numbers that were written (real numbers, not list positions);
    clip = what a single Save / Save Copy exported (e.g. 'Part 02', 'Timeline · 3 clips') instead of Parts."""
    n = len(indices)
    s = "s" if n != 1 else ""
    canvas = " ".join(canvas.split())                      # "9:16 Reel  1080x1920" -> single spaces
    parts = f"Part {part_ranges(indices)}" + (f" of {total}" if total else "")
    subs = SUB_TEXT.get(sub_mode, "None")
    rows = []
    if kind == "cut":
        title, head = "Cut finished", f"{n} part{s} cut from the film"
        rows += [("Parts", parts),
                 ("Mode", "Accurate (re-encoded)" if mode == "accurate" else "Fast (stream copy)"),
                 ("Subtitles", subs)]
        if quality:
            rows.append(("Quality", quality))
    elif kind == "cut_design":
        title, head = "Cut & Save finished", f"{n} part{s} cut and designed"
        rows += [("Parts", parts), ("Numbering", "Each part shows its own number"), ("Subtitles", subs)]
        if canvas:
            rows.append(("Canvas", canvas))
        if quality:
            rows.append(("Quality", quality))
    elif kind == "design":
        title = "Design export finished"
        head = "Edited clip saved" if file else f"{n} part{s} designed"
        rows.append(("Clip", clip) if clip else ("Parts", parts))
        if canvas:
            rows.append(("Canvas", canvas))
        if srt_count:
            rows.append(("Subtitles", f"{srt_count} .srt file{'s' if srt_count != 1 else ''} saved beside the parts"))
    else:
        raise ValueError(f"unknown completion kind: {kind}")
    rows.append(("Saved to", file or folder))
    rows.append(("Originals", "Untouched"))
    return Completion(kind, title, head, rows, folder or (os.path.dirname(file) if file else ""), file)


# ----- Cut & Save: cut the film AND draw the design on every part in one ffmpeg pass per part -----
def cut_and_save_options(o: JobOptions, design, shown_part: int = 0) -> JobOptions:
    """run_job options for Cut & Save: every selected part is cut from the film (trim / speed / subtitles as set)
    and gets the design in the same pass (build_graph with the part's own index -> {part} / {part02} / {total}).
    Works on a COPY of the design in which labels typed for the shown part ('Part 1', 'Episode 01 of 3') become
    placeholders, so Part 2, Part 3 ... are numbered by themselves. Forces "accurate"; o is not changed."""
    d = copy.deepcopy(design)
    d.enabled = True
    normalize_part_labels(d, shown_part, len(o.parts))
    return replace(o, design=d, mode="accurate")


# ----- Design tab: Save All Parts (one design, every part numbered by itself) -----
def design_batch_jobs(base: JobOptions, clips, folder: str) -> list:
    """[(JobOptions, out_path)] - one job per PartClip, in part order. Every job exports the whole clip with the
    design; part_label / part_total give each part its own {part} / {part02} / {total}. A part's "Separate .srt"
    is cut along (sub_mode "srt") so Part_03.srt lands next to the designed Part_03.mp4. Output names keep the
    real part number. The film's trim / speed / subtitle settings are NOT applied again (the parts have them)."""
    from .subtitles import parse_srt
    jobs, used = [], set()
    for c in sorted(clips, key=lambda c: c.index):
        cues = None
        if c.srt and os.path.isfile(c.srt):
            try:
                cues = parse_srt(c.srt) or None
            except Exception:
                cues = None
        o = replace(base, video=c.path, parts=[(0.0, float(c.duration))], folder=folder, mode="accurate",
                    layout=None, cues=cues, sub_mode="srt" if cues else "none", sub_offset=0.0, sub_rate=1.0,
                    selected=None, part_label=c.index, part_total=c.total)
        name, n = f"Part_{c.index + 1:02d}", 2
        while name.lower() in used:                               # the same part twice -> Part_03 (2)
            name, n = f"Part_{c.index + 1:02d} ({n})", n + 1
        used.add(name.lower())
        jobs.append((o, os.path.normpath(os.path.join(folder, name + ".mp4"))))
    return jobs


def run_design_batch(jobs, ctl: JobControl, on_progress, on_status):
    """Export every (JobOptions, out_path) of design_batch_jobs() in turn with export_single_clip (temp file,
    then replace; an original is never the target). Returns "done" or "cancelled"; raises RuntimeError."""
    total = len(jobs)
    for k, (o, out) in enumerate(jobs):
        if ctl.cancelled:
            return "cancelled"
        n = (o.part_label if o.part_label is not None else k) + 1

        def prog(pct, _txt, k=k, n=n):
            on_progress((k + pct / 100) / total * 100, f"Designing part {n}  ({k + 1} of {total})...  {int(pct)}%")
        try:
            r = export_single_clip(o, 0, out, ctl, prog, on_status, protect_source=True)
        except RuntimeError as ex:
            raise RuntimeError(f"Part {n}: {ex}")
        if r == "cancelled":
            return "cancelled"
    return "done"
