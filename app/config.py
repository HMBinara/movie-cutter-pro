"""Constants: app name, colours, quality presets."""

APP_NAME = "Movie Cutter Pro"

# Dark "video editor" palette
BG, PANEL, PANEL2, BORDER = "#14141a", "#1d1d25", "#272732", "#343442"
TEXT, MUTED = "#e8e8ef", "#8b8b9a"
ACCENT, ACCENT_HOVER, DIM = "#6d5efc", "#8277ff", "#3a3a48"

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