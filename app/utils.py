"""Small helpers: finding ffmpeg, time formatting, output folders."""
import os, re, sys, shutil, subprocess
from pathlib import Path

NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # hide black console windows on Windows


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def find_tool(name: str):
    """Look for ffmpeg/ffprobe next to the app first, then in PATH."""
    for candidate in (app_dir() / (name + ".exe"), app_dir() / name):
        if candidate.is_file():
            return str(candidate)
    return shutil.which(name)


def fmt(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def unique_folder(root: str, name: str) -> str:
    """Create <root>/<name>, or <name>_2, <name>_3 ... if it already exists."""
    base = Path(root) / name
    folder, n = base, 2
    while folder.exists():
        folder = Path(f"{base}_{n}")
        n += 1
    folder.mkdir(parents=True)
    return str(folder)


def natural_key(path: str):
    """Sort key so Part_2.mp4 comes before Part_10.mp4 (file name only, case-insensitive)."""
    name = os.path.basename(path).lower()
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", name)]
