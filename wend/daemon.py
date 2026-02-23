"""
wend/daemon.py — X11 edition
Manages all Wend windows, global hotkeys, and IPC socket.
"""

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib

import os, sys, json, socket, tomllib, threading, signal
from pathlib import Path
from Xlib import X, XK, display as xdisplay

from .window import WendWindow
from . import state as wend_state

__version__  = "0.2.0"
SOCKET_PATH  = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "wend.sock"
CONFIG_PATH  = Path.home() / ".config" / "wend" / "config.toml"

DEFAULT_CONFIG = {
    "global": {
        "idle_opacity": 0.15,
        "bg_alpha":     0.96,
        "font_family":  "JetBrains Mono",
        "font_size":    13,
        "scrollback":   10000,
        "shell":        os.environ.get("SHELL", "/bin/bash"),
        "hotkeys": {
            "toggle_1":    "alt+1",
            "toggle_2":    "alt+2",
            "toggle_3":    "alt+3",
            "quick":       "alt+grave",
            "dissolve_all":"alt+Escape",
        }
    },
    "windows": {
        "1": {"x": 80,  "y": 80,  "width": 900, "height": 550},
        "2": {"x": 240, "y": 160, "width": 800, "height": 480},
        "3": {"x": 400, "y": 240, "width": 700, "height": 420},
    }
}

MOD_MAP = {
    "super": X.Mod4Mask, "ctrl":  X.ControlMask,
    "shift": X.ShiftMask, "alt":  X.Mod1Mask,
}

def load_config():
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "rb") as f:
            user = tomllib.load(f)
        cfg = {
            "global":  {**DEFAULT_CONFIG["global"]},
            "windows": {**DEFAULT_CONFIG["windows"]},
        }
        cfg["global"].update(user.get("global", {}))
        # Support both [ghosts.N] and [windows.N] in config for compatibility
        win_cfg = user.get("windows", user.get("ghosts", {}))
        for wid, wcfg in win_cfg.items():
            cfg["windows"].setdefault(str(wid), {}).update(wcfg)
        return cfg
    return DEFAULT_CONFIG

def parse_hotkey(spec):
    parts = [p.strip().lower() for p in spec.split("+")]
    mods, key = 0, None
    for p in parts:
        if p in MOD_MAP: mods |= MOD_MAP[p]
        else: key = p
    return mods, key


class HotkeyManager:
    def __init__(self, bindings):
        self._disp    = xdisplay.Display()
        self._root    = self._disp.screen().root
        self._actions = []
        self._running = False

        for spec, cb in bindings.items():
            mods, key_str = parse_hotkey(spec)
            keysym = (XK.string_to_keysym(key_str) or
                      XK.string_to_keysym(key_str.capitalize()))
            if not keysym:
                print(f"[wendd] WARNING: unknown key '{key_str}'"); continue
            keycode = self._disp.keysym_to_keycode(keysym)
            self._actions.append((mods, keycode, cb))
            # Try to grab each modifier combo, skip silently if already taken
            for extra in (0, X.Mod2Mask, X.LockMask, X.Mod2Mask|X.LockMask):
                try:
                    self._root.grab_key(keycode, mods|extra, True,
                                        X.GrabModeAsync, X.GrabModeAsync)
                except Exception:
                    pass
        try:
            self._disp.flush()
        except Exception:
            pass

    def start(self):
        self._running = True
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        import time
        while self._running:
            try:
                while self._disp.pending_events():
                    ev = self._disp.next_event()
                    if ev.type == X.KeyPress:
                        state = ev.state & ~(X.Mod2Mask | X.LockMask)
                        for mods, keycode, cb in self._actions:
                            if ev.detail == keycode and state == mods:
                                GLib.idle_add(cb); break
            except Exception:
                pass
            time.sleep(0.01)


class WendDaemon:
    def __init__(self):
        self.config   = load_config()
        self.windows  : dict[int, WendWindow] = {}
        self._next_id = 4

    def run(self):
        self._init_windows()
        self._init_hotkeys()
        self._start_ipc()
        self._setup_signals()
        print(f"[wendd] v{__version__}  socket={SOCKET_PATH}", flush=True)
        Gtk.main()

    def _setup_signals(self):
        signal.signal(signal.SIGTERM, self._on_exit)
        signal.signal(signal.SIGINT,  self._on_exit)

    def _on_exit(self, *_):
        wend_state.save_all_windows(self.windows)
        Gtk.main_quit()

    def _init_windows(self):
        gcfg = self.config["global"]
        for wid_str, pos in self.config["windows"].items():
            wid = int(wid_str)
            win = WendWindow(wid, {**gcfg, **pos})
            self.windows[wid] = win
            print(f"[wendd] wend {wid} ready", flush=True)

    def _init_hotkeys(self):
        hk = self.config["global"].get(
            "hotkeys", DEFAULT_CONFIG["global"]["hotkeys"])

        def make_toggle(wid):
            return lambda: self.windows[wid].toggle() if wid in self.windows else None

        bindings = {}
        for key, spec in hk.items():
            if key.startswith("toggle_"):
                bindings[spec] = make_toggle(int(key.split("_")[1]))
            elif key == "quick":
                bindings[spec] = make_toggle(1)
            elif key == "dissolve_all":
                bindings[spec] = self._dissolve_all

        try:
            hm = HotkeyManager(bindings)
            hm.start()
            print(f"[wendd] hotkeys: {list(bindings.keys())}", flush=True)
        except Exception as e:
            print(f"[wendd] hotkeys unavailable: {e}", flush=True)
            print(f"[wendd] use 'wend toggle N' from CLI instead", flush=True)

    def _dissolve_all(self):
        for w in self.windows.values(): w.dissolve()

    def _start_ipc(self):
        if SOCKET_PATH.exists(): SOCKET_PATH.unlink()
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(SOCKET_PATH))
        srv.listen(8)
        GLib.io_add_watch(srv.fileno(), GLib.IO_IN, self._on_conn, srv)

    def _on_conn(self, fd, cond, srv):
        try:
            conn, _ = srv.accept()
            data     = conn.recv(1024).decode().strip()
            conn.send((self._dispatch(data) + "\n").encode())
            conn.close()
        except Exception as e:
            print(f"[wendd] IPC error: {e}", flush=True)
        return True

    def _dispatch(self, raw):
        try: cmd = json.loads(raw)
        except: return "error: invalid JSON"

        a   = cmd.get("action")
        wid = cmd.get("id")

        if a == "ping":         return f"pong v{__version__}"
        if a == "version":      return __version__
        if a == "dissolve_all": GLib.idle_add(self._dissolve_all); return "ok"
        if a == "list":         return self._cmd_list()
        if a == "new":          return self._cmd_new(cmd)

        if wid is not None:
            w = self.windows.get(int(wid))
            if not w: return f"error: no window {wid}"
            if a == "toggle":   GLib.idle_add(w.toggle);      return "ok"
            if a == "summon":   GLib.idle_add(w.materialize); return "ok"
            if a == "dissolve": GLib.idle_add(w.dissolve);    return "ok"

        return f"error: unknown command '{a}'"

    def _cmd_list(self):
        return json.dumps({
            str(wid): {
                "visible":  w._visible_state,
                "focused":  w._focused,
                "position": list(w.get_position()),
                "size":     list(w.get_size()),
            }
            for wid, w in self.windows.items()
        })

    def _cmd_new(self, cmd):
        wid  = self._next_id; self._next_id += 1
        gcfg = self.config["global"]
        pos  = {
            "x":      cmd.get("x",      100 + wid * 30),
            "y":      cmd.get("y",      100 + wid * 30),
            "width":  cmd.get("width",  900),
            "height": cmd.get("height", 550),
        }
        def _create():
            win = WendWindow(wid, {**gcfg, **pos})
            self.windows[wid] = win
            win.materialize()
            print(f"[wendd] wend {wid} created", flush=True)
        GLib.idle_add(_create)
        return str(wid)


def main():
    WendDaemon().run()
