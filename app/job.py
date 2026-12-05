"""The export job: cut the chosen parts (+ subtitles, + design) one by one. No UI code in here."""
import os, tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from . import ffmpeg_tools
from .ffmpeg_tools import build_command, subtitle_filter, JobControl
from .subtitles import adjust_cues, cut_cues, write_srt
from .design import build_graph, video_window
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
        graph = build_graph(o.design, i, len(o.parts), work, sub_filter=sub, t_offset=offset, **kw)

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


def run_job(o: JobOptions, ctl: JobControl, on_progress, on_status):
    """Returns "done" or "cancelled"; raises RuntimeError if ffmpeg fails."""
    o = _prepared(o)
    encoder = o.encoder
    video = _check_video(o)
    todo = [i for i in range(len(o.parts)) if o.selected is None or i in o.selected]
    total = len(todo)

    with tempfile.TemporaryDirectory(prefix="mcp_") as work:      # srt / text files for ffmpeg live here
        for k, i in enumerate(todo):
            if ctl.cancelled:
                return "cancelled"
            ext = ".mp4" if o.mode == "accurate" else (Path(video).suffix or ".mp4")
            out = os.path.normpath(os.path.join(o.folder, f"Part_{i + 1:02d}{ext}"))   # keeps the real part number

            def frac_cb(f, k=k, i=i):
                on_progress((k + f) / total * 100, f"Cutting part {i + 1}  ({k + 1} of {total})...  {int(f * 100)}%")

            rc, tail, encoder = _export_part(o, i, out, work, ctl, frac_cb, on_status, encoder)
            if ctl.cancelled:
                _silent_remove(out)
                return "cancelled"
            if rc != 0:
                raise RuntimeError(f"Part {i + 1} failed:\n" + "\n".join(tail))
    return "done"


def export_single_clip(opts: JobOptions, part_index: int, out_path: str, ctl: JobControl, on_progress, on_status):
    """Export ONE part (or the whole clip if it is a single part) to out_path - used by Save / Save Copy.
    ffmpeg always writes a temp file in the target folder first, then os.replace() moves it over out_path,
    so the source is never read and written at the same time and a failed / cancelled export leaves
    any existing file untouched. A design forces "accurate" mode. Returns "done" or "cancelled"."""
    _check_video(opts)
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
