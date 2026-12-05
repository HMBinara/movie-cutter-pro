"""Read an .srt file, fix its timing (delay / fps drift), cut it to a time range, shift it to start at 0,
write it back."""
import re
from dataclasses import dataclass

TIME_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


@dataclass
class Cue:
    start: float
    end: float
    text: str


def read_text(path: str) -> str:
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _secs(h, m, s, frac):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(frac.ljust(3, "0")[:3]) / 1000


def parse_srt(path: str):
    text = read_text(path).replace("\r\n", "\n").replace("\r", "\n")
    cues = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = TIME_RE.search(line)
            if m:
                g = m.groups()
                body = "\n".join(lines[i + 1:]).strip()
                if body:
                    cues.append(Cue(_secs(*g[:4]), _secs(*g[4:]), body))
                break
    return cues


FPS_23976 = 24000 / 1001
# label -> timestamp multiplier. "A → B": the .srt was timed for an A fps video, the film plays at B fps.
SYNC_PRESETS = {
    "1.000  (none)": 1.0,
    "23.976 → 25": FPS_23976 / 25,
    "25 → 23.976": 25 / FPS_23976,
    "24 → 25": 24 / 25,
    "25 → 24": 25 / 24,
    "23.976 → 24": FPS_23976 / 24,
    "24 → 23.976": 24 / FPS_23976,
}


def parse_rate(text: str) -> float:
    """A SYNC_PRESETS label or a custom multiplier like '1.001' / '0.95904'. Raises ValueError."""
    text = (text or "").strip()
    if text in SYNC_PRESETS:
        return SYNC_PRESETS[text]
    rate = float(text.split()[0]) if text else 1.0
    if not 0.5 <= rate <= 2.0:
        raise ValueError("speed must be between 0.5 and 2.0")
    return rate


def adjust_cues(cues, offset_sec: float = 0.0, rate: float = 1.0):
    """Fix subtitle timing: new_time = old_time * rate + offset_sec.
    offset > 0 shows subtitles later (delay), offset < 0 earlier. Cues that end at or before 0 are dropped,
    a cue that starts before 0 but ends after it is clamped to start at 0. Returns new Cue objects."""
    if rate <= 0:
        raise ValueError("rate must be > 0")
    if offset_sec == 0 and rate == 1.0:
        return list(cues)
    out = []
    for c in cues:
        a, b = c.start * rate + offset_sec, c.end * rate + offset_sec
        if b <= 0:
            continue
        out.append(Cue(max(0.0, a), b, c.text))
    return out


def short_time(t: float) -> str:
    """0:04.2  /  1:02:03.5  (tenths of a second, for the UI)."""
    sign, t = ("-" if t < 0 else ""), abs(t)
    tenths = int(round(t * 10))
    s, d = divmod(tenths, 10)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{sign}{h}:{m:02d}:{s:02d}.{d}" if h else f"{sign}{m}:{s:02d}.{d}"


def cut_cues(cues, start: float, end: float):
    """Keep cues that overlap [start, end] and shift them so the part starts at 0."""
    out = []
    for c in cues:
        if c.end > start and c.start < end:
            a, b = max(c.start, start) - start, min(c.end, end) - start
            if b - a >= 0.05:
                out.append(Cue(a, b, c.text))
    return out


def _ts(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{(ms % 3600000) // 60000:02d}:{(ms % 60000) // 1000:02d},{ms % 1000:03d}"


def write_srt(cues, path: str):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for i, c in enumerate(cues, 1):
            f.write(f"{i}\n{_ts(c.start)} --> {_ts(c.end)}\n{c.text}\n\n")
