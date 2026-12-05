"""Reel / upload design: a canvas, the video placed on it, and image + text layers.
Builds the ffmpeg filter_complex used for both the live preview and the real export."""
import json, os, re, sys, subprocess, tempfile
from dataclasses import dataclass, field, asdict, replace
from .utils import NOWIN
from .timeline import fit_filter

CANVASES = {
    "9:16 Reel  1080x1920": (1080, 1920),
    "9:16 Reel  720x1280": (720, 1280),
    "4:5 Feed  1080x1350": (1080, 1350),
    "1:1 Square  1080x1080": (1080, 1080),
    "16:9 YouTube  1920x1080": (1920, 1080),
    "16:9 YouTube  1280x720": (1280, 720),
}
DEFAULT_CANVAS = "9:16 Reel  1080x1920"
VIDEO_FITS = ("fill", "fit", "stretch")      # how the film fills an explicit Video W x H box

FONT_FILES = {
    "Nirmala UI Bold": ["NirmalaB.ttf", "Nirmala.ttf"],
    "Nirmala UI": ["Nirmala.ttf"],
    "Iskoola Pota": ["iskpota.ttf"],
    "Segoe UI Bold": ["segoeuib.ttf"],
    "Segoe UI": ["segoeui.ttf"],
    "Arial Bold": ["arialbd.ttf"],
    "Arial": ["arial.ttf"],
    "Impact": ["impact.ttf"],
}
FONTS = list(FONT_FILES)


def _font_dirs():
    if sys.platform.startswith("win"):
        return [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")]
    return ["/usr/share/fonts/truetype/dejavu", "/Library/Fonts", "/System/Library/Fonts/Supplemental"]


def font_path(name):
    for fn in FONT_FILES.get(name, []):
        for d in _font_dirs():
            p = os.path.join(d, fn)
            if os.path.isfile(p):
                return p
    if not sys.platform.startswith("win"):           # only so it also runs on Linux/Mac
        p = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if os.path.isfile(p):
            return p
    return None


def _esc(path):  # for use inside '...' in a filter
    return path.replace("\\", "/").replace(":", "\\:")


def _col(c, default="white"):
    return re.sub(r"[^A-Za-z0-9#@._]", "", c or "") or default


@dataclass
class Layer:
    id: int
    kind: str = "text"               # "text" | "image"
    name: str = "Text"
    text: str = ""                   # may contain {part}, {part02}, {total}; new line = real line break
    path: str = ""                   # image file
    x: float = 50.0                  # % across (0 left ... 100 right)
    y: float = 50.0                  # % down
    size: float = 40.0               # text: pixels (at 1080 wide) | image: width as % of canvas
    height: float = 0.0              # image only: height as % of canvas; 0 = keep the picture's aspect
    color: str = "white"
    font: str = "Nirmala UI Bold"
    box: str = "none"                # none | filled | outline
    box_color: str = "black@0.6"     # used by 'filled'
    start: float = 0.0               # seconds from the start of each part
    end: float = 0.0                 # seconds; 0 = until the end of the part


def default_layers():
    return [
        Layer(1, "image", "Logo", x=50, y=9, size=24),
        Layer(2, "text", "Channel name", text="Channel Name", x=50, y=22, size=34),
        Layer(3, "text", "Title", text="Movie Title (2026)", x=50, y=28.5, size=40, box="outline"),
        Layer(4, "text", "Part label", text="Episode {part02}", x=50, y=70, size=44),
    ]


@dataclass
class Design:
    enabled: bool = False
    canvas: str = DEFAULT_CANVAS
    bg: str = "black"
    video_y: float = 50.0            # vertical position of the video on the canvas (%)
    video_x: float = 50.0            # horizontal position of the video on the canvas (%)
    video_size: float = 100.0        # video size (% of the canvas) - used while video_w / video_h are 0
    video_w: float = 0.0             # video box width  % of canvas; 0 = auto (video_size, keep aspect)
    video_h: float = 0.0             # video box height % of canvas; 0 = auto
    video_fit: str = "fill"          # with a W x H box: fill (crop) | fit (bars) | stretch
    video_start: float = 0.0         # Video track bar: seconds of every part that are kept ...
    video_end: float = 0.0           # ... from start to end (0 = until the part ends)
    layers: list = field(default_factory=default_layers)
    overrides: dict = field(default_factory=dict)    # "layerId:partIndex" -> text / image path / NONE

    def new_id(self):
        return max([l.id for l in self.layers] + [0]) + 1

    def layer(self, lid):
        return next((l for l in self.layers if l.id == lid), None)

    def to_json(self):
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)

    @staticmethod
    def from_json(text):
        d = json.loads(text)
        keys = Layer.__dataclass_fields__.keys()
        layers = [Layer(**{k: v for k, v in l.items() if k in keys}) for l in d.get("layers", [])]
        return Design(enabled=True, canvas=d.get("canvas", DEFAULT_CANVAS) if d.get("canvas") in CANVASES else DEFAULT_CANVAS,
                      bg=d.get("bg", "black"), video_y=float(d.get("video_y", 50)),
                      video_x=float(d.get("video_x", 50)),
                      video_size=float(d.get("video_size", 100)), layers=layers or default_layers(),
                      overrides=dict(d.get("overrides", {})),
                      video_w=float(d.get("video_w", 0)), video_h=float(d.get("video_h", 0)),
                      video_fit=d.get("video_fit") if d.get("video_fit") in VIDEO_FITS else "fill",
                      video_start=float(d.get("video_start", 0)), video_end=float(d.get("video_end", 0)))


def resolve(design, layer, part_index, total):
    """The value to use for this layer on this part (None = hidden)."""
    val = layer.path if layer.kind == "image" else layer.text
    ov = design.overrides.get(f"{layer.id}:{part_index}")
    if ov is not None:
        if ov.strip().upper() == "NONE":
            return None
        val = ov
    if layer.kind == "text":
        n = part_index + 1
        val = (val.replace("{part02}", f"{n:02d}").replace("{part}", str(n)).replace("{total}", str(total))
                  .replace("\\n", "\n"))
    return val


# ----- part numbers: file names and "Part 1" style labels (pure, unit-tested) -----
_PART_IN_NAME = re.compile(r"(?:^|[^a-z])(?:part|pt|ep|episode)[ _.\-]*0*(\d+)", re.I)
_PART_LABEL = re.compile(r"\b(part|episode|ep|pt)(\.?[ _\-]*)(\d+)(?:(\s*(?:of|/)\s*)(\d+))?\b", re.I)


def part_number_from_name(path):
    """'Part_03.mp4' -> 3, 'film_part12_edited.mp4' -> 12, 'intro.mp4' -> None (1-based, from the file name)."""
    m = _PART_IN_NAME.search(os.path.basename(path or ""))
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def templatize_parts(text, part_index, total=None):
    """Turn a typed label of THIS part into placeholders, so the template numbers every part by itself:
    on part 1: 'Part 1' -> 'Part {part}', 'Episode 01' -> 'Episode {part02}', 'Part 1 of 3' -> 'Part {part} of {total}'.
    Other numbers ('Part 2' typed on part 1) are left alone."""
    n = part_index + 1

    def sub(m):
        word, sep, num, of, tot = m.groups()
        if int(num) != n:
            return m.group(0)
        out = word + sep + ("{part02}" if len(num) >= 2 and num.startswith("0") else "{part}")
        if of is not None:                    # 'of 3' after this part's label is the part count (any film length)
            out += of + ("{total}" if int(tot) >= n else tot)
        return out
    return _PART_LABEL.sub(sub, text or "")


def normalize_part_labels(design, part_index=0, total=None):
    """templatize_parts() on every text layer of the design (in place). Returns how many layers changed."""
    changed = 0
    for layer in design.layers:
        if layer.kind == "text":
            new = templatize_parts(layer.text, part_index, total)
            if new != layer.text:
                layer.text, changed = new, changed + 1
    return changed


def active_at(layer, t):
    """Is this layer visible t seconds into a part?"""
    return t >= max(0.0, layer.start) - 1e-6 and (layer.end <= layer.start or t <= layer.end + 1e-6)


def video_window(design, dur):
    """(start, end) seconds of a part of length dur that are exported = the Video track bar.
    video_end 0 (or before the start) = until the part ends."""
    dur = max(0.0, float(dur))
    a = min(max(0.0, design.video_start), max(0.0, dur - 0.5))
    b = min(design.video_end, dur) if design.video_end > a else dur
    if b - a < 0.1:
        b = dur
    return a, b


def _enable(layer, at_rel, offset=0.0):
    """(visible, ffmpeg 'enable' option). With at_rel (preview) the time test is done here in Python.
    offset = seconds cut from the start of the part by the Video track (layer times stay in part time)."""
    if at_rel is not None:
        return active_at(layer, at_rel), ""
    open_end = layer.end <= layer.start
    s, e = max(0.0, max(0.0, layer.start) - offset), layer.end - offset
    if not open_end and e <= 0:
        return False, ""                    # the layer ends before the kept video starts
    if s <= 0 and open_end:
        return True, ""
    if open_end:
        return True, f":enable='gte(t,{s:g})'"
    return True, f":enable='between(t,{s:g},{e:g})'"


_img_cache = {}


def image_size(ffprobe, path):
    """(width, height) of an image file, or None. Cached."""
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        return None
    if key not in _img_cache:
        size = None
        if ffprobe:
            try:
                out = subprocess.check_output(
                    [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                     "-of", "csv=s=x:p=0", path], text=True, timeout=10, creationflags=NOWIN)
                w, h = out.strip().split("x")[:2]
                size = (int(w), int(h))
            except Exception:
                pass
        _img_cache[key] = size
    return _img_cache[key]


@dataclass
class Graph:
    filter: str
    label: str
    images: list


def _drawtext(fontfile, fname, color, fs, x, y_expr, extra=""):
    ff = f"fontfile='{_esc(fontfile)}':" if fontfile else ""
    return (f"drawtext={ff}textfile='{fname}':expansion=none:fontcolor={color}:fontsize={fs}:"
            f"x=(w-text_w)*{x:g}/100:y={y_expr}{extra}")


def _even(v):
    return max(2, int(v) // 2 * 2)


def video_box_size(design):
    """(w, h) of an explicit Video W x H box in output pixels, or None while it is auto (old video_size)."""
    if design.video_w <= 0 and design.video_h <= 0:
        return None
    W, H = CANVASES[design.canvas]
    pw = min(100.0, design.video_w or design.video_size)
    ph = min(100.0, design.video_h or design.video_size)
    return _even(W * pw / 100), _even(H * ph / 100)


def video_box(design, src_w, src_h):
    """(left, top, w, h) of the video on the canvas in output pixels - same maths as build_graph
    (scale into the size box keeping aspect, then pad at video_x / video_y)."""
    W, H = CANVASES[design.canvas]
    box = video_box_size(design)
    if box:                                  # explicit W x H: the box itself is placed on the canvas
        w, h = box
        return (W - w) * design.video_x / 100, (H - h) * design.video_y / 100, w, h
    bw, bh = max(2, int(W * design.video_size / 100) // 2 * 2), max(2, int(H * design.video_size / 100) // 2 * 2)
    sw, sh = max(1, src_w), max(1, src_h)
    # like ffmpeg scale=...:force_original_aspect_ratio=decrease:force_divisible_by=2:
    # the limited side is kept, the other side is rounded (av_rescale), then both are floored to even
    if bw * sh <= bh * sw:
        w, h = bw, min(bh, int(bw * sh / sw + 0.5))
    else:
        w, h = min(bw, int(bh * sw / sh + 0.5)), bh
    w, h = max(2, w // 2 * 2), max(2, h // 2 * 2)
    return (W - w) * design.video_x / 100, (H - h) * design.video_y / 100, w, h


def _video_chain(design, vin, bg):
    """Scale the film into its box: old auto mode (video_size, keep aspect) or an explicit W x H box."""
    W, H = CANVASES[design.canvas]
    box = video_box_size(design)
    if not box:
        vw, vh = _even(W * design.video_size / 100), _even(H * design.video_size / 100)
        return f"{vin}scale=w={vw}:h={vh}:force_original_aspect_ratio=decrease:force_divisible_by=2"
    bw, bh = box
    if design.video_fit == "stretch":
        return f"{vin}scale={bw}:{bh},setsar=1"
    if design.video_fit == "fit":
        return (f"{vin}scale=w={bw}:h={bh}:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,"
                f"pad={bw}:{bh}:(ow-iw)/2:(oh-ih)/2:color={bg}")
    return f"{vin}scale=w={bw}:h={bh}:force_original_aspect_ratio=increase,setsar=1,crop={bw}:{bh}"


def build_graph(design, part_index, total, workdir, sub_filter=None, preview=None, at_rel=None,
                vin="[0:v]", img_base=1, t_offset=0.0):
    """vin = label of the video stream; img_base = ffmpeg input index of the first layer image
    (a timeline.Program puts its source pieces first, so then vin='[pv]' and img_base=program.n_inputs).
    t_offset = seconds the export skips at the start of the part (Video track bar, see video_window);
    layer times are in part time, so their enable windows move back by it. The preview passes at_rel instead."""
    W, H = CANVASES[design.canvas]
    k = W / 1080
    bg = _col(design.bg, "black")

    first = _video_chain(design, vin, bg)
    if sub_filter:
        first += "," + sub_filter          # subtitles stay inside the video area
    first += f",pad={W}:{H}:(ow-iw)*{design.video_x:g}/100:(oh-ih)*{design.video_y:g}/100:color={bg}[c0]"
    chains, images, n = [first], [], 0

    for layer in design.layers:
        val = resolve(design, layer, part_index, total)
        if not val or not val.strip():
            continue
        visible, en = _enable(layer, at_rel, t_offset)
        if not visible:
            continue
        cur, nxt = f"[c{n}]", f"[c{n + 1}]"
        if layer.kind == "image":
            if not os.path.isfile(val):
                continue
            images.append(val)
            idx = img_base + len(images) - 1
            iw = max(2, int(W * layer.size / 100))
            ih = max(2, int(H * layer.height / 100)) if layer.height > 0 else -1
            chains.append(f"[{idx}:v]format=rgba,scale=w={iw}:h={ih}[im{idx}]")
            chains.append(f"{cur}[im{idx}]overlay=x=(W-w)*{layer.x:g}/100:y=(H-h)*{layer.y:g}/100{en}{nxt}")
            n += 1
        else:
            fs = max(8, int(layer.size * k))
            lh = int(fs * 1.4)
            fontfile = font_path(layer.font)
            color = _col(layer.color)
            bw = max(4, int(14 * k))
            for li, line in enumerate(val.split("\n")):
                if not line.strip():
                    continue
                fname = f"t{layer.id}_{part_index}_{li}.txt"
                with open(os.path.join(workdir, fname), "w", encoding="utf-8", newline="") as f:
                    f.write(line)
                y_expr = f"(h-text_h)*{layer.y:g}/100+{li * lh}"
                passes = []
                if layer.box == "outline":
                    passes.append(_drawtext(fontfile, fname, color, fs, layer.x, y_expr,
                                            f":box=1:boxcolor={color}:boxborderw={bw}{en}"))
                    passes.append(_drawtext(fontfile, fname, color, fs, layer.x, y_expr,
                                            f":box=1:boxcolor={bg}:boxborderw={bw - max(2, int(3 * k))}{en}"))
                elif layer.box == "filled":
                    passes.append(_drawtext(fontfile, fname, color, fs, layer.x, y_expr,
                                            f":box=1:boxcolor={_col(layer.box_color, 'black@0.6')}:boxborderw={bw}{en}"))
                else:
                    passes.append(_drawtext(fontfile, fname, color, fs, layer.x, y_expr, en))
                for p in passes:
                    chains.append(f"{cur}{p}{nxt}")
                    n += 1
                    cur, nxt = f"[c{n}]", f"[c{n + 1}]"

    final = f"scale={preview[0]}:{preview[1]}" if preview else "null"
    chains.append(f"[c{n}]{final}[out]")
    return Graph(";".join(chains), "[out]", images)


# ----- resize maths for the Design tab handles (pure, so it is unit-tested) -----
HANDLES = ("nw", "n", "ne", "e", "se", "s", "sw", "w")      # corners keep the aspect, edges stretch one side


def drag_scale(box, handle, dx, dy):
    """(fw, fh): how much the width / height of box (left, top, w, h) changes when `handle` is dragged by
    (dx, dy) output pixels. Corners scale both sides by the same factor; e / w only width, n / s only height."""
    _, _, w, h = box
    w, h = max(1e-6, w), max(1e-6, h)
    sx = (w + dx) / w if "e" in handle else ((w - dx) / w if "w" in handle else 1.0)
    sy = (h + dy) / h if "s" in handle else ((h - dy) / h if "n" in handle else 1.0)
    if len(handle) == 2:
        f = max(0.05, sx if abs(sx - 1) >= abs(sy - 1) else sy)
        return f, f
    return max(0.05, sx), max(0.05, sy)


def anchor_pct(canvas, old, new, pct, from_start, corner=False):
    """New position % on one axis after the item size changed old -> new (output px), so the opposite edge
    stays where it was. from_start = the handle is on the left / top side (then the right / bottom edge stays).
    Position formula as in ffmpeg: left = (canvas - size) * pct / 100."""
    if abs(new - old) < 1e-9 or canvas - new <= 1:
        return pct
    if canvas - old <= 1 and corner:         # e.g. a full-width video: keep it centred instead of snapping left
        return pct
    left = (canvas - old) * pct / 100 + ((old - new) if from_start else 0.0)
    return min(100.0, max(0.0, left / (canvas - new) * 100))


SNAP_TOL = 0.02                              # snap when the centre is within 2% of the canvas size


def center_snap(start0, size, canvas, den, pct0, pct, tol=SNAP_TOL):
    """Centre snap on one axis while moving. start0 = item box start (output px) at pct0, size = box size,
    den = canvas - ref size (how many px 100% moves). Returns (pct, snapped): if the box centre at `pct` is
    within tol * canvas of the canvas centre, pct is solved so the box centre is exactly on it (for a single
    text line / image / video that is pct = 50, the ffmpeg centring formula)."""
    if den <= 1:
        return pct, False
    centre = start0 + (pct - pct0) * den / 100 + size / 2
    if abs(centre - canvas / 2) > tol * canvas:
        return pct, False
    return min(100.0, max(0.0, pct0 + (canvas / 2 - size / 2 - start0) * 100 / den)), True


def render_preview(ffmpeg, video, at, design, part_index, total, out_png, max_dim=600, rel_t=None, fit=None):
    """One composed frame as PNG. Uses a grey dummy picture if no video is loaded yet.
    fit = (W, H): first fit the frame into that size like a joined timeline export does (timeline.fit_filter)."""
    W, H = CANVASES[design.canvas]
    s = min(1.0, max_dim / max(W, H))
    size = (int(W * s) // 2 * 2, int(H * s) // 2 * 2)
    with tempfile.TemporaryDirectory(prefix="mcp_pv_") as work:
        g = build_graph(design, part_index, total, work, preview=size, at_rel=rel_t,
                        vin="[fit]" if fit else "[0:v]")
        if fit:
            g = replace(g, filter=f"[0:v]{fit_filter(fit)}[fit];" + g.filter)
        cmd = [ffmpeg, "-y", "-hide_banner", "-v", "error"]
        if video and os.path.isfile(video):
            cmd += ["-ss", f"{at:.2f}", "-i", video]
        else:
            cmd += ["-f", "lavfi", "-i", "color=c=0x2a2a35:s=1280x720:d=1"]
        for p in g.images:
            cmd += ["-loop", "1", "-i", p]
        cmd += ["-filter_complex", g.filter, "-map", g.label, "-frames:v", "1", out_png]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           cwd=work, timeout=90, creationflags=NOWIN)
        if r.returncode != 0 or not os.path.isfile(out_png):
            raise RuntimeError((r.stderr or "preview failed")[-900:])