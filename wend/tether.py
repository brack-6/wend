"""
wend/tether.py — attach a wend window to any X11 window.

The tether watches a target window's position and size via X11,
then repositions the wend window to stay snapped to it in real time.

Snap positions:
  right   wend sits to the right of the target, same height
  left    wend sits to the left,  same height
  below   wend sits below,        same width
  above   wend sits above,        same width
  free    wend doesn't reposition (just tracks for future use)

Usage (from CLI):
  wend tether 1              # click a window to attach to (crosshair cursor)
  wend tether 1 geany        # attach by window name
  wend tether 1 geany --snap left --gap 6
  wend tether 1 code --snap below --no-resize
  wend untether 1
  wend tethers               # list active tethers
"""

import threading
import time
from typing import Optional

from Xlib import X, display as xdisplay, error as xerror
from gi.repository import GLib


class WindowNotFound(Exception):
    pass


def find_window_by_name(disp, name: str):
    """
    Search X11 windows for one whose WM_NAME or WM_CLASS contains `name`
    (case-insensitive). Returns the window object or None.

    Strategy: collect all top-level children of root that are mapped and
    have real geometry, match against those first. This avoids accidentally
    returning an internal child widget (e.g. a GtkDrawingArea inside Geany)
    instead of the actual application window.
    """
    root  = disp.screen().root
    name  = name.lower()

    def _matches(win) -> bool:
        try:
            wm_name = win.get_wm_name()
            if wm_name and name in wm_name.lower():
                return True
        except Exception:
            pass
        try:
            wm_class = win.get_wm_class()
            if wm_class:
                for part in wm_class:
                    if part and name in part.lower():
                        return True
        except Exception:
            pass
        return False

    def _is_real(win) -> bool:
        """True if window is mapped and large enough to be an app window."""
        try:
            attrs = win.get_attributes()
            if attrs.map_state != X.IsViewable:
                return False
            geom = win.get_geometry()
            return geom.width > 50 and geom.height > 50
        except Exception:
            return False

    # Pass 1: direct children of root (true top-level windows)
    try:
        for child in root.query_tree().children:
            if _is_real(child) and _matches(child):
                return child
    except Exception:
        pass

    # Pass 2: one level deeper (some WMs reparent into a frame)
    try:
        for child in root.query_tree().children:
            try:
                for grandchild in child.query_tree().children:
                    if _is_real(grandchild) and _matches(grandchild):
                        return grandchild
            except Exception:
                pass
    except Exception:
        pass

    return None


def get_window_geometry(disp, win_id: int) -> tuple[int, int, int, int]:
    """
    Return (x, y, width, height) of the window in absolute screen coordinates.
    Handles WM reparenting by translating coords relative to root.
    """
    win  = disp.create_resource_object("window", win_id)
    geom = win.get_geometry()

    # Walk up to find the outermost frame (handles reparenting WMs like openbox)
    current = win
    try:
        while True:
            parent = current.query_tree().parent
            if parent.id == disp.screen().root.id:
                break
            current = parent
        # Use the frame's geometry for position, original window's for size
        frame_geom = current.get_geometry()
        translated = current.translate_coords(disp.screen().root, 0, 0)
        x = translated.x
        y = translated.y
    except Exception:
        translated = win.translate_coords(disp.screen().root, 0, 0)
        x = translated.x
        y = translated.y

    return x, y, geom.width, geom.height


def compute_snap_geometry(
    tx: int, ty: int, tw: int, th: int,
    gw: int, gh: int,
    snap: str,
    gap: int,
    match_size: bool,
) -> tuple[int | None, int | None, int, int]:
    """
    Compute where the wend window should go given the target's geometry.
    Returns (new_x, new_y, new_w, new_h).
    x/y are None if snap == "free" (don't reposition).
    """
    if snap == "right":
        return tx + tw + gap, ty, gw, (th if match_size else gh)
    elif snap == "left":
        return tx - gw - gap, ty, gw, (th if match_size else gh)
    elif snap == "below":
        return tx, ty + th + gap, (tw if match_size else gw), gh
    elif snap == "above":
        return tx, ty - gh - gap, (tw if match_size else gw), gh
    else:  # free
        return None, None, gw, gh


class Tether:
    """
    Watches one X11 window and keeps a WendWindow snapped to it.
    Runs a lightweight background polling thread.
    """
    POLL_MS = 80   # ~12 polls/sec — smooth, not heavy

    def __init__(
        self,
        wend_win,
        target_win_id: int,
        snap:       str  = "right",
        gap:        int  = 4,
        match_size: bool = True,
    ):
        self.wend       = wend_win
        self.target_id  = target_win_id
        self.snap       = snap
        self.gap        = gap
        self.match_size = match_size
        self._running   = False
        self._thread    = None
        self._disp      = xdisplay.Display()
        self._last_geom = None

    def start(self):
        self._running = True
        self._thread  = threading.Thread(
            target=self._loop,
            daemon=True,
            name=f"wend-tether-{self.target_id:#x}"
        )
        self._thread.start()
        print(f"[tether] watching {self.target_id:#x}  snap={self.snap}",
              flush=True)

    def stop(self):
        self._running = False
        print(f"[tether] detached from {self.target_id:#x}", flush=True)

    def _loop(self):
        errors = 0
        while self._running:
            try:
                geom = get_window_geometry(self._disp, self.target_id)
                if geom != self._last_geom:
                    self._last_geom = geom
                    self._apply(*geom)
                errors = 0
            except xerror.BadWindow:
                print(f"[tether] target window closed, detaching", flush=True)
                GLib.idle_add(self.stop)
                break
            except Exception as e:
                errors += 1
                if errors > 10:
                    print(f"[tether] too many errors: {e}", flush=True)
                    break
            time.sleep(self.POLL_MS / 1000.0)

    def _apply(self, tx, ty, tw, th):
        """Schedule a position/size update on the GTK main thread."""
        gw, gh = self.wend.get_size()
        gx, gy, nw, nh = compute_snap_geometry(
            tx, ty, tw, th, gw, gh, self.snap, self.gap, self.match_size)

        def _move():
            if not self.wend._visible_state:
                return
            if gx is not None:
                self.wend.move(gx, gy)
            if self.match_size and (nw != gw or nh != gh):
                self.wend.resize(nw, nh)

        GLib.idle_add(_move)


class TetherManager:
    """
    Manages all active tethers. Lives in WendDaemon.
    """

    def __init__(self):
        self._tethers: dict[int, Tether] = {}   # wend_id → Tether
        self._disp = xdisplay.Display()

    def tether(
        self,
        wend_win,
        target_name: str,
        snap:       str  = "right",
        gap:        int  = 4,
        match_size: bool = True,
    ) -> str:
        """Attach wend_win to the first window matching target_name."""
        wid = wend_win.wend_id
        self.untether(wid)   # detach any existing tether first

        win = find_window_by_name(self._disp, target_name)
        if win is None:
            return f"error: no window matching '{target_name}'"

        try:
            tx, ty, tw, th = get_window_geometry(self._disp, win.id)
        except Exception as e:
            return f"error: couldn't read window geometry: {e}"

        self._snap_and_start(wend_win, win.id, tx, ty, tw, th,
                             snap, gap, match_size)

        wm_name = win.get_wm_name() or target_name
        return f"ok: wend {wid} tethered to '{wm_name}'  snap={snap}"

    def tether_by_click(
        self,
        wend_win,
        snap:       str  = "right",
        gap:        int  = 4,
        match_size: bool = True,
    ) -> str:
        """
        Grab the pointer (crosshair cursor), wait for a click,
        then tether to whichever window was clicked.
        Runs in a thread so it doesn't block GTK.
        """
        wid = wend_win.wend_id

        def _grab():
            try:
                d    = xdisplay.Display()
                root = d.screen().root

                # Crosshair cursor
                font   = d.open_font("cursor")
                cursor = font.create_glyph_cursor(
                    font, 34, 35,
                    (0, 0, 0), (65535, 65535, 65535)
                )
                root.grab_pointer(
                    True, X.ButtonPressMask,
                    X.GrabModeAsync, X.GrabModeAsync,
                    X.NONE, cursor, X.CurrentTime
                )
                d.flush()

                # Wait for click
                while True:
                    ev = d.next_event()
                    if ev.type == X.ButtonPress:
                        clicked = ev.child or root
                        d.ungrab_pointer(X.CurrentTime)
                        d.flush()
                        break

                # Walk up to top-level window
                try:
                    while True:
                        parent = clicked.query_tree().parent
                        if parent.id == root.id:
                            break
                        clicked = parent
                except Exception:
                    pass

                win_id  = clicked.id
                wm_name = clicked.get_wm_name() or f"{win_id:#x}"

                self.untether(wid)
                tx, ty, tw, th = get_window_geometry(d, win_id)
                self._snap_and_start(wend_win, win_id, tx, ty, tw, th,
                                     snap, gap, match_size)
                print(f"[tether] wend {wid} tethered to '{wm_name}'",
                      flush=True)

            except Exception as e:
                print(f"[tether] click-grab error: {e}", flush=True)

        threading.Thread(target=_grab, daemon=True).start()
        return "ok: click a window to tether to..."

    def _snap_and_start(self, wend_win, win_id, tx, ty, tw, th,
                        snap, gap, match_size):
        """Do the initial snap move, then start the polling tether."""
        gw, gh = wend_win.get_size()
        gx, gy, nw, nh = compute_snap_geometry(
            tx, ty, tw, th, gw, gh, snap, gap, match_size)

        def _initial():
            if gx is not None:
                wend_win.move(gx, gy)
            if match_size and (nw != gw or nh != gh):
                wend_win.resize(nw, nh)
            if not wend_win._visible_state:
                wend_win.materialize()

        GLib.idle_add(_initial)

        t = Tether(wend_win, win_id, snap=snap, gap=gap, match_size=match_size)
        t.start()
        self._tethers[wend_win.wend_id] = t

    def untether(self, wend_id: int) -> str:
        t = self._tethers.pop(wend_id, None)
        if t:
            t.stop()
            return f"ok: wend {wend_id} untethered"
        return f"ok: wend {wend_id} was not tethered"

    def untether_all(self):
        for t in self._tethers.values():
            t.stop()
        self._tethers.clear()

    def list_tethers(self) -> dict:
        return {
            str(wid): {
                "target_id": t.target_id,
                "snap":      t.snap,
                "gap":       t.gap,
                "running":   t._running,
            }
            for wid, t in self._tethers.items()
        }
