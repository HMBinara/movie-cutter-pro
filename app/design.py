"""Reel / upload design: a canvas, the video placed on it, and image + text layers.
Builds the ffmpeg filter_complex used for both the live preview and the real export."""
import json, os, re, sys, subprocess, tempfile
from dataclasses import dataclass, field, asdict
from .utils import NOWIN

CANVASES = {
    "9:16 Reel  1080x1920": (1080, 1920),
    "9:16 Reel  720x1280": (720, 1280),
    "4:5 Feed  1080x1350": (1080, 1350),
    "1:1 Square  1080x1080": (1080, 1080),
    "16:9 YouTube  1920x1080": (1920, 1080),
    "16:9 YouTube  1280x720": (1280, 720),
}
DEFAULT_CANVAS = "9:16 Reel  1080x1920"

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
    video_size: float = 100.0        # video size (% of the canvas)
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
                      overrides=dict(d.get("overrides", {})))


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


def active_at(layer, t):
    """Is this layer visible t seconds into a part?"""
    return t >= max(0.0, layer.start) - 1e-6 and (layer.end <= layer.start or t <= layer.end + 1e-6)


def _enable(layer, at_rel):
    """(visible, ffmpeg 'enable' option). With at_rel (preview) the time test is done here in Python."""
    if at_rel is not None:
        return active_at(layer, at_rel), ""
    s, e = max(0.0, layer.start), layer.end
    if s <= 0 and e <= 0:
        return True, ""
    if e <= s:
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


def video_box(design, src_w, src_h):
    """(left, top, w, h) of the video on the canvas in output pixels - same maths as build_graph
    (scale into the size box keeping aspect, then pad at video_x / video_y)."""
    W, H = CANVASES[design.canvas]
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


def build_graph(design, part_index, total, workdir, sub_filter=None, preview=None, at_rel=None,
                vin="[0:v]", img_base=1):
    """vin = label of the video stream; img_base = ffmpeg input index of the first layer image
    (a timeline.Program puts its source pieces first, so then vin='[pv]' and img_base=program.n_inputs)."""
    W, H = CANVASES[design.canvas]
    k = W / 1080
    bg = _col(design.bg, "black")
    vw = max(2, int(W * design.video_size / 100) // 2 * 2)
    vh = max(2, int(H * design.video_size / 100) // 2 * 2)

    first = f"{vin}scale=w={vw}:h={vh}:force_original_aspect_ratio=decrease:force_divisible_by=2"
    if sub_filter:
        first += "," + sub_filter          # subtitles stay inside the video area
    first += f",pad={W}:{H}:(ow-iw)*{design.video_x:g}/100:(oh-ih)*{design.video_y:g}/100:color={bg}[c0]"
    chains, images, n = [first], [], 0

    for layer in design.layers:
        val = resolve(design, layer, part_index, total)
        if not val or not val.strip():
            continue
        visible, en = _enable(layer, at_rel)
        if not visible:
            continue
        cur, nxt = f"[c{n}]", f"[c{n + 1}]"
        if layer.kind == "image":
            if not os.path.isfile(val):
                continue
            images.append(val)
            idx = img_base + len(images) - 1
            iw = max(2, int(W * layer.size / 100))
            chains.append(f"[{idx}:v]format=rgba,scale=w={iw}:h=-1[im{idx}]")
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


def render_preview(ffmpeg, video, at, design, part_index, total, out_png, max_dim=600, rel_t=None):
    """One composed frame as PNG. Uses a grey dummy picture if no video is loaded yet."""
    W, H = CANVASES[design.canvas]
    s = min(1.0, max_dim / max(W, H))
    size = (int(W * s) // 2 * 2, int(H * s) // 2 * 2)
    with tempfile.TemporaryDirectory(prefix="mcp_pv_") as work:
        g = build_graph(design, part_index, total, work, preview=size, at_rel=rel_t)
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