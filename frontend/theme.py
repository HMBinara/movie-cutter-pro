"""Design tokens read from frontend/style.css (CSS custom properties). Pure stdlib, no Tk - unit-testable."""
import os, re

STYLE_CSS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "style.css")

DEFAULTS = {
    "bg": "#0e1016", "surface": "#151821", "surface-2": "#1c2030", "surface-3": "#252a3c", "border": "#262b3a",
    "text": "#e7e9f2", "muted": "#8a90a6", "dim": "#343a4e",
    "accent": "#7468f2", "accent-hover": "#8d82ff", "accent-soft": "#24214a", "accent-disabled": "#353163",
    "warning": "#f5a524",
    "font": "Segoe UI", "font-mono": "Consolas",
    "rail-width": "78px", "drawer-width": "340px",
}

_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_TOKEN = re.compile(r"--([A-Za-z0-9_-]+)\s*:\s*([^;}]+)")
_HEX = re.compile(r"#[0-9a-fA-F]{6}")


def parse_tokens(css: str) -> dict:
    """{'bg': '#0e1016', 'font': 'Segoe UI', ...} from '--name: value;' declarations (comments ignored)."""
    out = {}
    for name, value in _TOKEN.findall(_COMMENT.sub("", css or "")):
        out[name] = value.strip().strip("\"'")
    return out


def load_tokens(path: str = STYLE_CSS) -> dict:
    """DEFAULTS overlaid with style.css. A colour token that is not '#rrggbb' keeps its default (Tk needs hex)."""
    tokens = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            found = parse_tokens(f.read())
    except OSError:
        return tokens
    for k, v in found.items():
        if k in DEFAULTS and DEFAULTS[k].startswith("#") and not _HEX.fullmatch(v):
            continue
        tokens[k] = v
    return tokens


def size(value, default=0) -> int:
    """'78px' / '78' -> 78."""
    m = re.match(r"\s*(-?\d+(?:\.\d+)?)", str(value))
    return int(round(float(m.group(1)))) if m else default


TOKENS = load_tokens()
