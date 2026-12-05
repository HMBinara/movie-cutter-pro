"""The edited programme: trim the film, change its speed, join more clips before / after it in any order.
Pure logic (no Tk, no ffmpeg calls) so it is unit-testable.

"Output time" = time in the finished video (what parts, the Design tab and subtitles use).
"Source time" = time inside one of the original files (what ffmpeg's -ss needs)."""
from dataclasses import dataclass, field

from .subtitles import adjust_cues, cut_cues

SPEEDS = ["0.5x", "0.75x", "1.0x", "1.25x", "1.5x", "2.0x"]
MIN_SPEED, MAX_SPEED = 0.25, 4.0


def parse_time(text) -> float:
    """'' -> 0,  '90' -> 90,  '1:30' -> 90,  '1:02:03.5' -> 3723.5.  Raises ValueError."""
    text = (text or "").strip().replace(",", ".")
    if not text:
        return 0.0
    parts = text.split(":")
    if len(parts) > 3 or any(p.strip() == "" for p in parts):
        raise ValueError(f"'{text}' is not a time (use 90, 1:30 or 1:02:03)")
    total = 0.0
    for p in parts:
        total = total * 60 + float(p)
    if total < 0:
        raise ValueError("time cannot be negative")
    return total


def parse_speed(text) -> float:
    """'1.25x' / '1.25' -> 1.25 (0.25 … 4.0). Raises ValueError."""
    t = (text or "1").strip().lower().rstrip("x").strip()
    v = float(t)
    if not MIN_SPEED <= v <= MAX_SPEED:
        raise ValueError(f"speed must be between {MIN_SPEED:g}x and {MAX_SPEED:g}x")
    return v


def atempo_chain(speed: float) -> str:
    """ffmpeg atempo only takes 0.5 … 2.0 per filter, so chain them: 4.0 -> atempo=2,atempo=2"""
    out, s = [], float(speed)
    while s > 2.0 + 1e-9:
        out.append("atempo=2"); s /= 2.0
    while s < 0.5 - 1e-9:
        out.append("atempo=0.5"); s /= 0.5
    if abs(s - 1.0) > 1e-9 or not out:
        out.append(f"atempo={round(s, 6):g}")
    return ",".join(out)


@dataclass
class Clip:
    path: str
    start: float                     # source seconds
    end: float
    has_audio: bool = True

    @property
    def dur(self):
        return self.end - self.start


@dataclass
class Layout:
    clips: list                      # Clip objects in play order
    speed: float = 1.0
    main_index: int = 0              # which clip is the main film (subtitles belong to it)
    size: tuple = (1280, 720)        # every clip is fitted to the main film's size when joining
    fps: float = 0.0                 # main film fps (0 = unknown -> no fps normalisation)

    @property
    def duration(self):
        """Length of the finished programme (output seconds)."""
        return sum(c.dur for c in self.clips) / self.speed

    @property
    def simple(self):
        """One clip at normal speed -> the old fast path (-ss / -t, stream copy allowed)."""
        return len(self.clips) == 1 and abs(self.speed - 1.0) < 1e-9

    def _spans(self):
        """[(clip, out_start, out_end)] in output time."""
        out, t = [], 0.0
        for c in self.clips:
            d = c.dur / self.speed
            out.append((c, t, t + d))
            t += d
        return out

    def spans(self):
        """Public: [(clip, out_start, out_end)] in play order (for drawing the clips lane)."""
        return self._spans()

    def pieces(self, a, b):
        """[(clip, rel_start, rel_end)] - which clip plays when inside output range [a, b], times relative to a."""
        out = []
        for c, o0, o1 in self._spans():
            lo, hi = max(a, o0), min(b, o1)
            if hi - lo > 0.01:
                out.append((c, lo - a, hi - a))
        return out

    def segments(self, a, b):
        """Source pieces [(clip, src_start, src_end)] that make up output range [a, b]."""
        segs = []
        for c, o0, o1 in self._spans():
            lo, hi = max(a, o0), min(b, o1)
            if hi - lo > 0.01:
                segs.append((c, c.start + (lo - o0) * self.speed, c.start + (hi - o0) * self.speed))
        return segs

    def source_at(self, t):
        """(clip, source seconds) shown at output time t."""
        spans = self._spans()
        for c, o0, o1 in spans:
            if t < o1:
                return c, c.start + max(0.0, t - o0) * self.speed
        c, o0, o1 = spans[-1]
        return c, c.end - 0.05

    def main_window(self):
        """(out_start, out_end) where the main film plays."""
        _, o0, o1 = self._spans()[self.main_index]
        return o0, o1


@dataclass
class MediaItem:
    """One file in the clip list. Cut tab: exactly one item is the main film (gets the trim + subtitles).
    Design tab timeline: whole clips (width / height / fps from ffprobe, 0 = unknown)."""
    path: str
    duration: float
    has_audio: bool = True
    main: bool = False
    width: int = 0
    height: int = 0
    fps: float = 0.0


def move_item(items, src, dst):
    """New list with items[src] moved to index dst (dst counted after the removal, clamped)."""
    items = list(items)
    if not 0 <= src < len(items):
        return items
    it = items.pop(src)
    items.insert(max(0, min(dst, len(items))), it)
    return items


def insert_item(items, item, index):
    """New list with item inserted at index (clamped)."""
    items = list(items)
    items.insert(max(0, min(index, len(items))), item)
    return items


# ----- Design tab timeline: whole clips placed one after another -----
def sequence_duration(items) -> float:
    """Length of the Design timeline = sum of the placed clips (independent of the Cut tab parts)."""
    return sum(max(0.0, float(it.duration)) for it in items)


def sequence_spans(items):
    """[(start, end)] of every placed clip on the Design timeline, in play order."""
    out, t = [], 0.0
    for it in items:
        d = max(0.0, float(it.duration))
        out.append((t, t + d))
        t += d
    return out


def drop_index(durations, t, src=None) -> int:
    """Where a clip dropped at timeline time t lands = how many OTHER clips have their centre before t.
    src = index of the clip being dragged (it does not count; the result is its index after removal, ready for
    move_item); None = a new clip from the clip list (ready for insert_item)."""
    n, start = 0, 0.0
    for k, d in enumerate(durations):
        if k != src and start + d / 2 < t:
            n += 1
        start += d
    return n


def drop_time(durations, dst, src=None) -> float:
    """Timeline time (in the CURRENT order) of the insertion line for drop_index result dst."""
    spans, t = [], 0.0
    for k, d in enumerate(durations):
        if k != src:
            spans.append((t, t + d))
        t += d
    if not spans:
        return 0.0
    return spans[dst - 1][1] if dst > 0 else spans[0][0]


def join_clips(items, fps=0.0) -> Layout:
    """Layout that plays whole clips one after another (Design tab timeline). Different sizes are fitted
    (letterboxed) to the biggest clip's size; fps 0 = the highest clip fps. Raises ValueError if empty."""
    items = [it for it in items if it.duration > 0.1]
    if not items:
        raise ValueError("Place at least one clip on the timeline")
    sized = [it for it in items if it.width > 0 and it.height > 0]
    big = max(sized, key=lambda it: it.width * it.height) if sized else None
    size = (big.width, big.height) if big else (1280, 720)
    fps = fps or max((it.fps for it in items), default=0.0)
    clips = [Clip(it.path, 0.0, float(it.duration), it.has_audio) for it in items]
    return Layout(clips, 1.0, 0, (max(2, int(size[0]) // 2 * 2), max(2, int(size[1]) // 2 * 2)), fps)


def fit_filter(size) -> str:
    """Fit any clip into size W x H (keep aspect, black bars) - shared by the export join and the preview."""
    W, H = size
    return (f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black"
            f",setsar=1")


def make_sequence(items, *, trim_start=0.0, trim_end=0.0, speed=1.0, size=(1280, 720), fps=0.0) -> Layout:
    """Join MediaItems in list order. The main film is trimmed (trim_end 0 = to its end); the other clips play
    whole. Raises ValueError for an impossible window / speed or a bad list."""
    mains = [k for k, it in enumerate(items) if it.main]
    if len(mains) != 1:
        raise ValueError("Choose the film first (exactly one clip must be the main film)")
    main_index = mains[0]
    m = items[main_index]
    end = m.duration if trim_end <= 0 else min(trim_end, m.duration)
    start = max(0.0, trim_start)
    if end - start < 1.0:
        raise ValueError("Trim: end must be at least 1 second after start (and inside the film)")
    if not MIN_SPEED <= speed <= MAX_SPEED:
        raise ValueError(f"speed must be between {MIN_SPEED:g}x and {MAX_SPEED:g}x")
    clips = []
    for k, it in enumerate(items):
        if k == main_index:
            clips.append(Clip(m.path, start, end, m.has_audio))
        elif it.duration > 0.1:
            clips.append(Clip(it.path, 0.0, float(it.duration), it.has_audio))
        else:
            raise ValueError(f"Clip is too short to join: {it.path}")
    return Layout(clips, float(speed), main_index, (max(2, int(size[0]) // 2 * 2), max(2, int(size[1]) // 2 * 2)), fps)


def make_layout(main_path, main_dur, *, trim_start=0.0, trim_end=0.0, speed=1.0, join_path="", join_dur=0.0,
                join_before=False, main_audio=True, join_audio=True, size=(1280, 720), fps=0.0) -> Layout:
    """One film + optional single intro / outro (kept for old callers; the UI uses make_sequence)."""
    items = [MediaItem(main_path, main_dur, main_audio, main=True)]
    if join_path and join_dur > 0.1:
        extra = MediaItem(join_path, join_dur, join_audio)
        items = [extra] + items if join_before else items + [extra]
    return make_sequence(items, trim_start=trim_start, trim_end=trim_end, speed=speed, size=size, fps=fps)


def layout_cues(layout, cues):
    """Subtitle cues (main-film source time) -> output time: only the trimmed window, sped up, after an intro."""
    if not cues or layout is None:
        return list(cues or [])
    main = layout.clips[layout.main_index]
    o0, _ = layout.main_window()
    inside = cut_cues(cues, main.start, main.end)                  # shifted so the window starts at 0
    return adjust_cues(inside, offset_sec=o0, rate=1.0 / layout.speed)


@dataclass
class Program:
    """ffmpeg inputs + the filter chains that build one part from its source pieces."""
    inputs: list = field(default_factory=list)                     # ['-ss', '1.000', '-t', '5.000', '-i', path, ...]
    filter: str = ""
    vlabel: str = "[pv]"
    alabel: str = "[pa]"
    n_inputs: int = 0


def build_program(segs, speed, size, fps=0.0) -> Program:
    """Trim every piece with input -ss/-t, change speed (setpts + atempo), fit to one size and join (concat).
    A clip without sound gets silence so concat always has audio."""
    W, H = size
    inputs, chains, pairs = [], [], []
    for k, (clip, s, e) in enumerate(segs):
        d = e - s
        inputs += ["-ss", f"{s:.3f}", "-t", f"{d:.3f}", "-i", clip.path]
        v = f"[{k}:v]setpts=(PTS-STARTPTS)/{speed:g}" if abs(speed - 1) > 1e-9 else f"[{k}:v]setpts=PTS-STARTPTS"
        v += "," + fit_filter((W, H))
        if fps and fps > 0:
            v += f",fps={fps:.6g}"
        chains.append(v + f"[v{k}]")
        if clip.has_audio:
            a = f"[{k}:a]asetpts=PTS-STARTPTS"
            if abs(speed - 1) > 1e-9:
                a += "," + atempo_chain(speed)
            a += ",aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
        else:
            a = f"aevalsrc=0:c=stereo:s=48000:d={d / speed:.3f},aformat=sample_fmts=fltp"
        chains.append(a + f"[a{k}]")
        pairs.append(f"[v{k}][a{k}]")
    chains.append("".join(pairs) + f"concat=n={len(segs)}:v=1:a=1[pv][pa]")
    return Program(inputs, ";".join(chains), "[pv]", "[pa]", len(segs))
