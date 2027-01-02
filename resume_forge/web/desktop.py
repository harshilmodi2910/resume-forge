"""The desktop shortcut: starts resume-forge without a terminal window. Windows only."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAME = "resume-forge.lnk"
ARGUMENTS = "-m resume_forge.web.start"


def _shell():
    """Windows' own shortcut maker. This thread stays ready for it: ending that while a shortcut
    is still held makes Windows complain in the log."""
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    return win32com.client.Dispatch("WScript.Shell")


def folder() -> Path:
    """Your desktop, also when OneDrive keeps it."""
    return Path(_shell().SpecialFolders("Desktop"))


def read(link: Path) -> dict:
    s = _shell().CreateShortcut(str(link))
    return {"target": s.TargetPath, "arguments": s.Arguments, "folder": s.WorkingDirectory, "icon": s.IconLocation}


def is_there() -> bool:
    """Whether the desktop has our shortcut, for this copy of resume-forge."""
    if sys.platform != "win32":
        return False
    link = folder() / NAME
    try:
        s = read(link) if link.exists() else {}
    except Exception:       # noqa: BLE001 (COM errors: not a shortcut)
        return False
    return s.get("arguments") == ARGUMENTS and Path(s["folder"]) == ROOT


def create() -> Path:
    """Make or renew it. A different file with that name is left alone (ValueError)."""
    if sys.platform != "win32":
        raise ValueError("The desktop shortcut works on Windows only.")
    python = Path(sys.executable).with_name("pythonw.exe")
    if not python.exists():
        raise ValueError(f"{python} was not found, so no shortcut was made.")
    link = folder() / NAME
    if link.exists():
        try:
            ours = read(link)["arguments"] == ARGUMENTS
        except Exception:   # noqa: BLE001
            ours = False
        if not ours:
            raise ValueError(f"Your desktop already has a different file named {NAME}. Rename or move it first.")
    s = _shell().CreateShortcut(str(link))
    s.TargetPath, s.Arguments, s.WorkingDirectory = str(python), ARGUMENTS, str(ROOT)
    s.IconLocation = f"{ROOT / 'resume_forge' / 'web' / 'static' / 'icon.ico'},0"
    s.Description = "Open resume-forge in your browser"
    s.Save()
    return link
