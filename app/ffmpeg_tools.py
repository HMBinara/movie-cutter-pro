"""Everything that talks to ffmpeg / ffprobe."""
import json, re, subprocess, sys
from dataclasses import dataclass

from .utils import NOWIN


@dataclass
class VideoInfo:
    duration: float
    width: int
    height: int
    fps: float = 0.0
    has_audio: bool = True


def _rate(text):
    """'30000/1001' -> 29.97;  bad / '0/0' -> 0."""
    try:
        a, _, b = (text or "0").partition("/")
        return float(a) / float(b or 1) if float(b or 1) else 0.0
    except ValueError:
        return 0.0


def probe(ffprobe: str, path: str) -> VideoInfo:
    out = subprocess.check_output(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
        text=True, encoding="utf-8", errors="replace", creationflags=NOWIN)
    d = json.loads(out)
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    dur = float(d.get("format", {}).get("duration") or v.get("duration"))
    fps = _rate(v.get("avg_frame_rate")) or _rate(v.get("r_frame_rate"))
    audio = any(s.get("codec_type") == "audio" for s in d["streams"])
    return VideoInfo(dur, int(v["width"]), int(v["height"]), round(fps, 3), audio)


GPU_ENCODERS = (("NVIDIA", "h264_nvenc"), ("Intel", "h264_qsv"), ("AMD", "h264_amf"))


def detect_gpu(ffmpeg: str):
    """Return (label, encoder) of the first GPU H.264 encoder that really works, else None."""
    for label, enc in GPU_ENCODERS:
        try:
            r = subprocess.run(
                [ffmpeg, "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
                 "-c:v", enc, "-f", "null", "-"],
                capture_output=True, timeout=20, creationflags=NOWIN)
            if r.returncode == 0:
                return label, enc
        except Exception:
            pass
    return None


def encoder_args(encoder, crf, cpu_preset="veryfast"):
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "fast", "-rc", "vbr", "-cq", str(crf), "-b:v", "0"]
    if encoder == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", str(crf)]
    if encoder == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "speed", "-rc", "cqp", "-qp_i", str(crf), "-qp_p", str(crf)]
    return ["-c:v", "libx264", "-preset", cpu_preset, "-crf", str(crf)]


def subtitle_filter(name: str, font: str, size: int) -> str:
    """name must be a plain file name; ffmpeg is run with cwd = the folder that holds it."""
    style = (f"FontName={font},FontSize={size},PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
             f"BorderStyle=1,Outline=2,Shadow=0,MarginV=24")
    f = f"subtitles='{name}'"
    if sys.platform.startswith("win"):
        f += ":fontsdir='C\\:/Windows/Fonts'"
    return f + f":force_style='{style}'"


def build_command(ffmpeg, video, start, dur, out, *, mode, quality, encoder,
                  sub_name=None, sub_font="Nirmala UI", sub_size=18, graph=None, program=None):
    """graph = design.Graph (image/text overlay on a canvas) or None.
    program = timeline.Program (trim pieces + speed + join, see timeline.build_program) or None.
    With a program its inputs replace '-ss start -i video' and its [pv]/[pa] feed the rest of the filters;
    the design graph must then be built with vin=program.vlabel, img_base=program.n_inputs."""
    cmd = [ffmpeg, "-y", "-hide_banner", "-nostats", "-progress", "pipe:1"]
    cmd += program.inputs if program else ["-ss", f"{start:.3f}", "-i", video]
    if graph:
        for img in graph.images:
            cmd += ["-loop", "1", "-i", img]
    cmd += ["-t", f"{dur:.3f}"]
    if mode == "fast":
        if program:
            raise ValueError("Fast mode cannot change speed or join clips - use Accurate.")
        return cmd + ["-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-avoid_negative_ts", "make_zero", out]
    vf = []
    if not graph:
        if quality["height"]:
            vf.append(f"scale=-2:'min({quality['height']},ih)'")
        if sub_name:
            vf.append(subtitle_filter(sub_name, sub_font, sub_size))
    if program:
        if graph:
            fc, vmap = program.filter + ";" + graph.filter, graph.label
        else:
            fc, vmap = program.filter + ";" + f"{program.vlabel}{','.join(vf) or 'null'}[vout]", "[vout]"
        cmd += ["-filter_complex", fc, "-map", vmap, "-map", program.alabel]
    elif graph:
        cmd += ["-filter_complex", graph.filter, "-map", graph.label, "-map", "0:a?"]
    else:
        cmd += ["-map", "0:v:0", "-map", "0:a?"]
        if vf:
            cmd += ["-vf", ",".join(vf)]
    cmd += encoder_args(encoder, quality["crf"]) + ["-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", quality["abr"], "-movflags", "+faststart", out]
    return cmd


class JobControl:
    """Lets the UI cancel a running job."""
    def __init__(self):
        self.cancelled = False
        self.proc = None

    def cancel(self):
        self.cancelled = True
        p = self.proc
        if p and p.poll() is None:
            p.terminate()


def run_ffmpeg(cmd, dur, on_frac, cwd, ctl: JobControl):
    ctl.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", cwd=cwd, creationflags=NOWIN)
    tail = []
    for line in ctl.proc.stdout:
        line = line.strip()
        m = re.match(r"out_time_(?:us|ms)=(\d+)", line)
        if m:
            on_frac(min(1.0, int(m.group(1)) / 1e6 / max(dur, 0.1)))
        else:
            tail = (tail + [line])[-25:]
    rc = ctl.proc.wait()
    ctl.proc = None
    return rc, tail