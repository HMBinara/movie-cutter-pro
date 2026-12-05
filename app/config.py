"""Constants: app name, colours, quality presets."""

APP_NAME = "Movie Cutter Pro"

# Dark studio palette - the values live in frontend/style.css (design tokens), read without Tk
from frontend.theme import TOKENS as _T

BG, PANEL, PANEL2, PANEL3, BORDER = _T["bg"], _T["surface"], _T["surface-2"], _T["surface-3"], _T["border"]
TEXT, MUTED, DIM = _T["text"], _T["muted"], _T["dim"]
ACCENT, ACCENT_HOVER, ACCENT_SOFT, ACCENT_DISABLED = (_T["accent"], _T["accent-hover"], _T["accent-soft"],
                                                      _T["accent-disabled"])
WARNING = _T["warning"]
FONT, MONO = _T["font"], _T["font-mono"]

# height=None keeps the original size. crf: lower = better quality / bigger file.
QUALITY_PRESETS = {
    "Original size - best quality": {"height": None, "crf": 20, "abr": "192k"},
    "1080p - HD upload":            {"height": 1080, "crf": 21, "abr": "160k"},
    "720p - Facebook / YouTube":    {"height": 720,  "crf": 23, "abr": "128k"},
    "480p - small file, fast upload": {"height": 480, "crf": 26, "abr": "96k"},
}
DEFAULT_QUALITY = "1080p - HD upload"

SUBTITLE_FONTS = ["Nirmala UI", "Iskoola Pota", "Arial", "Segoe UI"]  # first two support Sinhala on Windows
DEFAULT_SUB_SIZE = 18