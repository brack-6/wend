"""
wend/state.py — persist window positions between sessions.
Saves to ~/.local/share/wend/state.json on dissolve, loads on materialize.
"""

import json
from pathlib import Path

STATE_DIR  = Path.home() / ".local" / "share" / "wend"
STATE_FILE = STATE_DIR / "state.json"


def load() -> dict:
    """Load saved state. Returns {} if no state file exists."""
    try:
        if STATE_FILE.exists():
            with open(STATE_FILE) as f:
                return json.load(f)
    except Exception as e:
        print(f"[wend] state load error: {e}")
    return {}


def save(state: dict):
    """Save state dict to disk."""
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        print(f"[wend] state save error: {e}")


def get_window_state(wend_id: int) -> dict | None:
    """Get saved position/size for a wend window."""
    s = load()
    return s.get("windows", {}).get(str(wend_id))


def save_window_state(wend_id: int, x: int, y: int, w: int, h: int):
    """Save position/size for a wend window."""
    s = load()
    s.setdefault("windows", {})[str(wend_id)] = {
        "x": x, "y": y, "width": w, "height": h
    }
    save(s)


def save_all_windows(windows: dict):
    """Save all window positions at once. windows = {id: WendWindow}"""
    s = load()
    s["windows"] = {}
    for wid, win in windows.items():
        x, y = win.get_position()
        w, h = win.get_size()
        s["windows"][str(wid)] = {
            "x": x, "y": y, "width": w, "height": h
        }
    save(s)
