"""
wend/window.py  —  e-ink edition

Keybinds:
  Ctrl+Shift+T          new tab
  Ctrl+Shift+W          close tab
  Ctrl+PgUp/PgDn        switch tabs
  Ctrl+Shift+Left/Right switch tabs
  Ctrl+Shift+H          split horizontal
  Ctrl+Shift+E          split vertical
  Ctrl+Shift+C          copy
  Ctrl+Shift+V          paste
  Ctrl+Shift+F          search bar
  Ctrl+=/-/0            font zoom
  Ctrl+Scroll           font zoom
  Ctrl+Shift+O          toggle full opacity
  F11                   fullscreen toggle
  Ctrl+Click URL        open in browser
  Right-click           context menu
  Click+drag            move window
"""

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import Gtk, Vte, GLib, Gdk, Pango
import cairo, os, random, time, subprocess, threading, math
from pathlib import Path
from . import state as wend_state
from .semantic import SemanticModel, SignalInterceptor

# ── Sound ─────────────────────────────────────────────────────────────────────
SOUND_DIR         = Path.home() / ".local" / "share" / "wend" / "sounds"
SOUND_MATERIALIZE = SOUND_DIR / "wend_materialize.wav"
SOUND_DISSOLVE    = SOUND_DIR / "wend_dissolve.wav"

def _find_player():
    for cmd in ["paplay", "aplay", "ffplay", "pw-play", "mpv"]:
        if subprocess.run(["which", cmd], capture_output=True).returncode == 0:
            return cmd
    return None

_PLAYER = _find_player()

def play_sound(path: Path):
    if not path.exists() or _PLAYER is None:
        return
    def _play():
        try:
            if _PLAYER == "ffplay":
                subprocess.run(["ffplay", "-nodisp", "-autoexit",
                                "-loglevel", "quiet", str(path)],
                               capture_output=True)
            else:
                subprocess.run([_PLAYER, str(path)], capture_output=True)
        except Exception:
            pass
    threading.Thread(target=_play, daemon=True).start()


# ── Palette ───────────────────────────────────────────────────────────────────
COLORS = {
    "bg":        (0.949, 0.937, 0.910),
    "fg":        "#1a1612",
    "cursor":    "#3d2b1f",
    "cursor_fg": "#f2efe8",
    "black":     "#1a1612",  "red":       "#7a3030",
    "green":     "#3a5240",  "yellow":    "#7a6030",
    "blue":      "#2d3f5a",  "magenta":   "#5a3050",
    "cyan":      "#2d5050",  "white":     "#c8c0b0",
    "brblack":   "#4a4038",  "brred":     "#9a5040",
    "brgreen":   "#5a7260",  "bryellow":  "#9a8050",
    "brblue":    "#4d6080",  "brmagenta": "#7a5070",
    "brcyan":    "#4d7070",  "brwhite":   "#f2efe8",
}
VTE_PALETTE = [
    COLORS["black"],    COLORS["red"],       COLORS["green"],    COLORS["yellow"],
    COLORS["blue"],     COLORS["magenta"],   COLORS["cyan"],     COLORS["white"],
    COLORS["brblack"],  COLORS["brred"],     COLORS["brgreen"],  COLORS["bryellow"],
    COLORS["brblue"],   COLORS["brmagenta"], COLORS["brcyan"],   COLORS["brwhite"],
]

def aged_paper_color(birth_time: float) -> tuple:
    age_t = min((time.time() - birth_time) / (48 * 3600), 1.0)
    return (
        0.949 - 0.031 * age_t,
        0.937 - 0.039 * age_t,
        0.910 - 0.052 * age_t,
    )

CORNER_RADIUS = 12

CSS = """
* { -GtkWidget-focus-line-width: 0; }
window { background-color: transparent; }

.wend-header {
    background-color: transparent;
    border-bottom: 1px solid rgba(26, 22, 18, 0.08);
    padding: 0px 12px;
    min-height: 30px;
}
.wend-header.dim { border-bottom-color: rgba(26, 22, 18, 0.03); }

.wend-id {
    font-family: "JetBrains Mono", "Courier New", monospace;
    font-size: 10px;
    font-weight: bold;
    color: rgba(50, 42, 36, 0.70);
    letter-spacing: 4px;
    padding: 0 2px;
}
.wend-id.dim { color: rgba(74, 64, 56, 0.18); }

.wend-glyph {
    font-family: "JetBrains Mono", monospace;
    font-size: 11px;
    color: transparent;
    background: transparent;
    border: none;
    border-radius: 0;
    padding: 0 6px;
    min-height: 0;
    min-width: 0;
    box-shadow: none;
    transition: color 180ms ease;
}
.wend-header:hover .wend-glyph { color: rgba(74, 64, 56, 0.35); }
.wend-glyph:hover {
    color: rgba(26, 22, 18, 0.70);
    background: rgba(26, 22, 18, 0.05);
}
.wend-glyph.dim { color: transparent; }

.wend-tab {
    font-family: "JetBrains Mono", "Courier New", monospace;
    font-size: 12px;
    color: rgba(74, 64, 56, 0.40);
    letter-spacing: 1px;
    padding: 3px 14px;
    border: none;
    border-bottom: 1px solid transparent;
    background: transparent;
    min-height: 0;
    border-radius: 0;
    box-shadow: none;
    transition: color 150ms ease;
}
.wend-tab:hover  { color: rgba(74, 64, 56, 0.70); }
.wend-tab.active {
    color: rgba(26, 22, 18, 0.88);
    border-bottom-color: rgba(26, 22, 18, 0.38);
}
.wend-tab.dim { color: rgba(74, 64, 56, 0.14); }

.wend-search {
    background-color: rgba(26, 22, 18, 0.03);
    border-top: 1px solid rgba(26, 22, 18, 0.08);
    padding: 4px 12px;
}
.wend-search entry {
    font-family: "JetBrains Mono", monospace;
    font-size: 11px;
    background: transparent;
    border: none;
    border-bottom: 1px solid rgba(26, 22, 18, 0.25);
    border-radius: 0;
    color: #1a1612;
    padding: 2px 4px;
    box-shadow: none;
}
.wend-search entry:focus { border-bottom-color: #1a1612; }
.wend-search-label {
    font-family: "JetBrains Mono", monospace;
    font-size: 9px;
    color: rgba(74, 64, 56, 0.45);
    letter-spacing: 2px;
    padding-right: 8px;
}

.wend-menu {
    background-color: #f2efe8;
    border: 1px solid rgba(26, 22, 18, 0.18);
    border-radius: 4px;
    padding: 4px 0;
    box-shadow: 1px 2px 8px rgba(26, 22, 18, 0.12);
}
.wend-menu menuitem {
    font-family: "JetBrains Mono", monospace;
    font-size: 11px;
    color: #1a1612;
    padding: 5px 16px;
    border-radius: 0;
}
.wend-menu menuitem:hover { background-color: rgba(26, 22, 18, 0.06); }
.wend-menu separator {
    background-color: rgba(26, 22, 18, 0.10);
    margin: 3px 8px;
    min-height: 1px;
}

scrollbar {
    background: transparent;
    border: none;
    min-width: 3px;
    min-height: 3px;
}
scrollbar slider {
    background-color: rgba(26, 22, 18, 0.14);
    border-radius: 2px;
    min-width: 3px;
    min-height: 20px;
    border: none;
    transition: background-color 150ms ease;
}
scrollbar slider:hover { background-color: rgba(26, 22, 18, 0.30); }
scrollbar.vertical { margin-left: 1px; }

vte-terminal { padding: 8px 14px; }
"""


def rgba(hex_str, alpha=1.0):
    c = Gdk.RGBA()
    c.parse(hex_str)
    c.alpha = alpha
    return c

# ── Easing ────────────────────────────────────────────────────────────────────

def ease_out_expo(t):
    """Very fast start, long gentle tail — great for appear."""
    return 1.0 - math.pow(2, -10 * t) if t > 0 else 0.0

def ease_in_expo(t):
    """Slow start, explosive end — good for disappear."""
    return math.pow(2, 10 * t - 10) if t < 1 else 1.0

def ease_out_cubic(t):
    return 1 - (1 - t) ** 3

def ease_out_back(t, overshoot=1.3):
    """Spring overshoot — slides in and slightly bounces past target."""
    c1 = overshoot
    c3 = c1 + 1
    return 1 + c3 * math.pow(t - 1, 3) + c1 * math.pow(t - 1, 2)


# ── Rounded rect ──────────────────────────────────────────────────────────────

def rounded_rect(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + r,     y + r,     r, math.pi,       3 * math.pi / 2)
    cr.arc(x + w - r, y + r,     r, 3 * math.pi / 2, 2 * math.pi)
    cr.arc(x + w - r, y + h - r, r, 0,             math.pi / 2)
    cr.arc(x + r,     y + h - r, r, math.pi / 2,   math.pi)
    cr.close_path()


# ── Window animator ───────────────────────────────────────────────────────────

class ScanlineAnimator:
    """
    Reveals the window by animating its width from 0 → full.
    The right edge of the growing window IS the scanline beam.
    No compositor tricks, no overlay transparency — pure X11 window resizing.

    Reveal:  width 0 → full_w over REVEAL_MS, beam draws on the right edge.
    Dissolve: width full_w → 0 over DISSOLVE_MS, then window hides.
    """
    REVEAL_MS   = 420
    DISSOLVE_MS = 280

    def __init__(self, win: "WendWindow"):
        self._win      = win
        self._timer_id = None
        self._start_us = 0
        self._phase    = "idle"
        self._on_done  = None
        self._full_w   = 0    # target width, captured at animation start
        self._full_h   = 0

        # Beam overlay — thin DrawingArea that draws the phosphor edge
        self._beam = _BeamEdge()

    def get_beam_widget(self):
        return self._beam

    def reveal(self, on_done=None):
        if self._timer_id:
            GLib.source_remove(self._timer_id)
        self._on_done = on_done
        self._phase   = "reveal"
        # get_size() is correct after realize + WM framing
        self._full_w, self._full_h = self._win.get_size()
        # Fallback if WM hasn't framed yet
        if self._full_w < 10:
            self._full_w = self._win.config.get("width", 900)
            self._full_h = self._win.config.get("height", 550)
        self._start_us = GLib.get_monotonic_time()
        self._win.resize(1, self._full_h)
        self._beam.show()
        # 16ms delay so resize takes effect before first tick
        self._timer_id = GLib.timeout_add(16, self._tick)

    def dissolve(self, on_done=None):
        if self._timer_id:
            GLib.source_remove(self._timer_id)
        self._on_done  = on_done
        self._phase    = "dissolve"
        self._full_w, self._full_h = self._win.get_size()
        self._start_us = GLib.get_monotonic_time()
        self._beam.show()
        self._timer_id = GLib.timeout_add(8, self._tick)

    def _tick(self):
        dur = self.REVEAL_MS if self._phase == "reveal" else self.DISSOLVE_MS
        t   = min((GLib.get_monotonic_time() - self._start_us) / 1000.0 / dur,
                  1.0)
        # Cubic in-out
        ep  = 4*t*t*t if t < 0.5 else 1 - (-2*t+2)**3 / 2

        if self._phase == "reveal":
            new_w = max(1, int(ep * self._full_w))
            self._win.resize(new_w, self._full_h)
            self._beam.set_phase("reveal", ep)
        else:
            new_w = max(1, int((1.0 - ep) * self._full_w))
            self._win.resize(new_w, self._full_h)
            self._beam.set_phase("dissolve", ep)

        if t >= 1.0:
            self._timer_id = None
            self._phase    = "idle"
            self._beam.hide()
            if self._on_done:
                GLib.idle_add(self._on_done)
            return False
        return True


class _BeamEdge(Gtk.DrawingArea):
    """
    Thin overlay that draws the phosphor beam on the right edge of the window.
    Sits in an Overlay above the terminal — it's narrow so it doesn't
    interfere with the terminal content.
    """
    def __init__(self):
        super().__init__()
        self._phase    = "idle"
        self._progress = 0.0
        self.set_can_focus(False)
        self.set_events(0)
        self.connect("draw", self._on_draw)

    def set_phase(self, phase, progress):
        self._phase    = phase
        self._progress = progress
        self.queue_draw()

    def _on_draw(self, widget, cr):
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        bg   = COLORS["bg"]

        # Beam: bright phosphor slice on right edge
        beam_w = max(4, w * 0.06)
        x0     = w - beam_w

        grad = cairo.LinearGradient(x0, 0, w, 0)
        grad.add_color_stop_rgba(0.0,  bg[0],  bg[1],  bg[2],  0.0)
        grad.add_color_stop_rgba(0.35, 0.85,   0.75,   0.50,   0.15)
        grad.add_color_stop_rgba(0.70, 0.98,   0.94,   0.82,   0.60)
        grad.add_color_stop_rgba(0.88, 1.00,   0.99,   0.95,   0.90)
        grad.add_color_stop_rgba(1.0,  1.00,   0.99,   0.96,   1.00)
        cr.set_source(grad)
        cr.rectangle(x0, 0, beam_w, h)
        cr.fill()

        # Afterglow — warm amber trail behind beam
        glow_w = min(x0, w * 0.18)
        if glow_w > 2:
            glow = cairo.LinearGradient(x0 - glow_w, 0, x0, 0)
            glow.add_color_stop_rgba(0.0, 0.82, 0.65, 0.35, 0.0)
            glow.add_color_stop_rgba(1.0, 0.82, 0.65, 0.35, 0.07)
            cr.set_source(glow)
            cr.rectangle(x0 - glow_w, 0, glow_w, h)
            cr.fill()

        # Paper grain in revealed area
        cr.set_source_rgba(0.10, 0.08, 0.05, 0.013)
        rng = random.Random(99)
        x = 0.0
        while x < x0:
            cr.rectangle(x, rng.uniform(0, h), rng.uniform(3, 35), 0.6)
            x += rng.uniform(1.5, 4.0)
        cr.fill()


# ── Focus halo ────────────────────────────────────────────────────────────────

class FocusHalo:
    """Screen dims briefly on materialize — spotlight effect."""
    DURATION_MS = 280

    def __init__(self):
        self._win      = None
        self._timer_id = None
        self._start_us = 0

    def fire(self):
        if self._win is None:
            self._win = Gtk.Window()
            self._win.set_decorated(False)
            self._win.set_skip_taskbar_hint(True)
            self._win.set_skip_pager_hint(True)
            self._win.set_keep_above(True)
            self._win.set_app_paintable(True)
            screen = self._win.get_screen()
            vis    = screen.get_rgba_visual()
            if vis: self._win.set_visual(vis)
            geo = screen.get_monitor_geometry(0)
            self._win.set_default_size(geo.width, geo.height)
            self._win.move(0, 0)
            self._win.connect("draw", self._draw)
            self._win.set_events(0)
        self._start_us = GLib.get_monotonic_time()
        self._win.show_all()
        if self._timer_id:
            GLib.source_remove(self._timer_id)
        self._timer_id = GLib.timeout_add(12, self._tick)

    def _tick(self):
        phase = min((GLib.get_monotonic_time() - self._start_us) / 1000.0
                    / self.DURATION_MS, 1.0)
        self._win.queue_draw()
        if phase >= 1.0:
            self._win.hide()
            self._timer_id = None
            return False
        return True

    def _draw(self, widget, cr):
        phase = min((GLib.get_monotonic_time() - self._start_us) / 1000.0
                    / self.DURATION_MS, 1.0)
        alpha = 0.22 * (1.0 - abs(phase * 2 - 1.0))
        cr.set_source_rgba(0.07, 0.05, 0.03, max(0, alpha))
        cr.paint()


# ── Terminal pane ─────────────────────────────────────────────────────────────

class TermPane(Gtk.Box):
    def __init__(self, config, on_title_change=None, cwd=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.config           = config
        self._on_title_change = on_title_change
        self._font_size       = float(config.get("font_size", 13))
        self._cwd             = cwd or config.get("cwd", os.path.expanduser("~"))
        self.vte = Vte.Terminal()
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_hexpand(True); sw.set_vexpand(True)
        sw.add(self.vte)
        self.pack_start(sw, True, True, 0)
        # Semantic model — tracks command boundaries via OSC 133
        self.model        = SemanticModel(on_command=self._on_command_done)
        self._interceptor = SignalInterceptor(self.vte, self.model)
        self._setup_vte()

    def _setup_vte(self):
        cfg     = self.config
        palette = [rgba(c) for c in VTE_PALETTE]
        self.vte.set_colors(rgba(COLORS["fg"]),
                            rgba("#f2efe8", cfg.get("bg_alpha", 0.96)),
                            palette)
        self.vte.set_color_cursor(rgba(COLORS["cursor"]))
        self.vte.set_color_cursor_foreground(rgba(COLORS["cursor_fg"]))
        self._apply_font()
        self.vte.set_cursor_blink_mode(Vte.CursorBlinkMode.ON)
        self.vte.set_cursor_shape(Vte.CursorShape.BLOCK)
        self.vte.set_scrollback_lines(cfg.get("scrollback", 10000))
        self.vte.set_allow_hyperlink(True)
        self.vte.set_audible_bell(False)
        self.vte.connect("selection-changed",    self._on_selection)
        self.vte.connect("window-title-changed", self._on_title)
        try:
            tag = self.vte.match_add_regex(
                GLib.Regex.new(r"https?://[^\s]+", 0, 0), 0)
            self.vte.match_set_cursor_name(tag, "pointer")
            self._url_tag = tag
        except Exception:
            self._url_tag = None
        self.vte.connect("scroll-event",       self._on_scroll)
        self.vte.connect("button-press-event", self._on_button_press)
        self._spawn()

    def _apply_font(self):
        fd = Pango.FontDescription()
        fd.set_family(self.config.get("font_family", "JetBrains Mono"))
        fd.set_size(int(self._font_size * Pango.SCALE))
        self.vte.set_font(fd)

    def _spawn(self):
        shell  = self.config.get("shell", os.environ.get("SHELL", "/bin/bash"))
        env    = [f"{k}={v}" for k, v in os.environ.items()]
        env   += ["WEND_INTEGRATION=1", "TERM_PROGRAM=wend"]
        self.vte.spawn_async(
            Vte.PtyFlags.DEFAULT, self._cwd, [shell], env,
            GLib.SpawnFlags.DEFAULT, None, None, -1, None, self._on_spawned)

    def _on_spawned(self, vte, pid, err):
        if err:
            print(f"[wend] spawn error: {err}", flush=True)
            return
        # Attach PTY interceptor after shell is running
        GLib.timeout_add(150, self._attach_interceptor)

    def _attach_interceptor(self):
        self._interceptor.attach()
        return False  # don't repeat

    def _on_selection(self, vte):
        if vte.get_has_selection():
            vte.copy_clipboard_format(Vte.Format.TEXT)

    def _on_title(self, vte):
        if self._on_title_change:
            self._on_title_change(vte.get_window_title() or "")

    def _on_scroll(self, vte, event):
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            if event.direction == Gdk.ScrollDirection.UP:
                self.font_zoom(+1); return True
            elif event.direction == Gdk.ScrollDirection.DOWN:
                self.font_zoom(-1); return True
            elif event.direction == Gdk.ScrollDirection.SMOOTH:
                _, dy = event.get_scroll_deltas()
                self.font_zoom(-1 if dy > 0 else +1); return True
        return False

    def _on_button_press(self, vte, event):
        if (event.button == 1 and
                event.state & Gdk.ModifierType.CONTROL_MASK and
                self._url_tag is not None):
            url, _ = vte.match_check_event(event)
            if url:
                Gtk.show_uri_on_window(None, url, event.time)
                return True
        if event.button == 3:
            self._show_context_menu(event)
            return True
        return False

    def _show_context_menu(self, event):
        menu = Gtk.Menu()
        menu.get_style_context().add_class("wend-menu")
        def item(label, cb):
            mi = Gtk.MenuItem(label=label)
            mi.connect("activate", lambda _: cb())
            menu.append(mi); return mi
        has_sel   = self.vte.get_has_selection()
        copy_item = item("Copy", lambda: self.vte.copy_clipboard_format(
            Vte.Format.TEXT))
        copy_item.set_sensitive(has_sel)
        item("Paste", self.vte.paste_clipboard)
        menu.append(Gtk.SeparatorMenuItem())
        item("Zoom in",    lambda: self.font_zoom(+1))
        item("Zoom out",   lambda: self.font_zoom(-1))
        item("Reset zoom", self.font_reset)
        menu.append(Gtk.SeparatorMenuItem())
        item("New tab",   self._request_new_tab)
        item("Close tab", self._request_close_tab)
        menu.show_all()
        menu.popup_at_pointer(event)

    def _request_new_tab(self):   pass
    def _request_close_tab(self): pass

    def current_cwd(self) -> str:
        try:
            pid = self.vte.get_pty().get_fd()
            result = subprocess.run(
                ["bash", "-c",
                 f"ls -l /proc/$(pgrep -P $(fuser {pid} 2>/dev/null | "
                 f"awk '{{print $1}}') 2>/dev/null | head -1)/cwd "
                 f"2>/dev/null | awk '{{print $NF}}'"],
                capture_output=True, text=True, timeout=0.2)
            cwd = result.stdout.strip()
            if cwd and os.path.isdir(cwd): return cwd
        except Exception:
            pass
        return self._cwd

    def font_zoom(self, delta):
        self._font_size = max(6, min(32, self._font_size + delta))
        self._apply_font()

    def font_reset(self):
        self._font_size = float(self.config.get("font_size", 13))
        self._apply_font()

    def search(self, query, forward=True):
        try:
            regex = GLib.Regex.new(GLib.regex_escape_string(query), 0, 0)
            self.vte.search_set_gregex(regex, 0)
            self.vte.search_set_wrap_around(True)
            if forward: self.vte.search_find_next()
            else:       self.vte.search_find_previous()
        except Exception as e:
            print(f"[wend] search: {e}")

    def _on_command_done(self, cmd):
        """Called on GTK thread after each command finishes."""
        if self._on_title_change:
            # Append exit indicator to tab title if command failed
            indicator = " ✗" if cmd.failed else ""
            title = self.vte.get_window_title() or ""
            if indicator and not title.endswith(indicator):
                self._on_title_change(title + indicator)

    def jump_to_prompt(self, direction: int = -1):
        """Scroll to previous (-1) or next (+1) prompt mark."""
        cmds = self.model.commands()
        if not cmds:
            return
        row = self.vte.get_cursor_position()[1]
        rows = [c.prompt_row for c in cmds]
        if direction == -1:
            targets = [r for r in rows if r < row - 2]
            if targets: self.vte.set_scrollback_lines(-1)  # ensure scroll
            target = targets[-1] if targets else rows[0]
        else:
            targets = [r for r in rows if r > row + 2]
            target = targets[0] if targets else rows[-1]
        # Scroll VTE to that row
        adj = self.vte.get_vadjustment()
        if adj:
            adj.set_value(target)

    def grab(self):
        self.vte.grab_focus()


# ── Wend tab ──────────────────────────────────────────────────────────────────

class WendTab:
    _counter = 0

    def __init__(self, config, on_update=None, cwd=None):
        WendTab._counter += 1
        self.index        = WendTab._counter
        self.config       = config
        self._on_update   = on_update
        self.title        = str(self.index)
        self._cwd         = cwd or config.get("cwd", os.path.expanduser("~"))
        self._root_pane   = TermPane(config, self._title_changed, cwd=self._cwd)
        self.widget       = self._root_pane
        self._active_pane = self._root_pane
        self._wire_pane(self._root_pane)

    def _wire_pane(self, pane):
        pane._request_new_tab   = self._on_update
        pane._request_close_tab = self._on_update

    def _title_changed(self, t):
        self.title = t or str(self.index)
        if self._on_update: self._on_update()

    def split(self, horizontal=True):
        new_cwd  = self._active_pane.current_cwd()
        new_pane = TermPane(self.config, self._title_changed, cwd=new_cwd)
        self._wire_pane(new_pane)
        orientation = (Gtk.Orientation.HORIZONTAL if horizontal
                       else Gtk.Orientation.VERTICAL)
        paned  = Gtk.Paned(orientation=orientation)
        old    = self._active_pane
        parent = old.get_parent()
        if parent is None: return
        if isinstance(parent, Gtk.Paned):
            if parent.get_child1() == old:
                parent.remove(old); parent.pack1(paned, True, True)
            else:
                parent.remove(old); parent.pack2(paned, True, True)
        else:
            parent.remove(old)
            parent.pack_start(paned, True, True, 0)
            self.widget = paned
        paned.pack1(old, True, True)
        paned.pack2(new_pane, True, True)
        paned.show_all()
        self._active_pane = new_pane
        GLib.idle_add(new_pane.grab)

    def active_vte(self):              return self._active_pane.vte
    def zoom(self, d):                 self._active_pane.font_zoom(d)
    def zoom_reset(self):              self._active_pane.font_reset()
    def search(self, q, forward=True): self._active_pane.search(q, forward)
    def grab(self):                    self._active_pane.grab()
    def current_cwd(self):             return self._active_pane.current_cwd()


# ── Wend window ───────────────────────────────────────────────────────────────

_focus_halo = FocusHalo()

class WendWindow(Gtk.Window):
    def __init__(self, wend_id, config):
        super().__init__()
        self.wend_id         = wend_id
        self.config          = config
        self._visible_state  = False
        self._focused        = False
        self._opaque         = False
        self._fullscreen     = False
        self._drag_offset    = None
        self._tabs           : list[WendTab] = []
        self._active_idx     = 0
        self._search_visible = False
        self._glyph_btns     = []
        self._id_box         = None
        self._save_timer     = None
        self._birth_time     = time.time()

        self._apply_css()
        self._setup_window()
        self._build_layout()
        self._add_tab()
        self._connect_signals()

    def _apply_css(self):
        p = Gtk.CssProvider()
        p.load_from_data(CSS.encode("utf-8"))
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), p,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def _setup_window(self):
        cfg    = self.config
        saved  = wend_state.get_window_state(self.wend_id)
        x      = saved["x"]      if saved else cfg.get("x",      80)
        y      = saved["y"]      if saved else cfg.get("y",      80)
        width  = saved["width"]  if saved else cfg.get("width",  900)
        height = saved["height"] if saved else cfg.get("height", 550)
        self.set_title(f"wend-{self.wend_id:02d}")
        self.set_decorated(False)
        self.set_resizable(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_default_size(width, height)
        screen = self.get_screen()
        vis    = screen.get_rgba_visual()
        if vis: self.set_visual(vis)
        self.set_app_paintable(True)
        self.stick()
        self.move(x, y)
        # Reapply rounded clip shape on every resize
        self.connect("size-allocate", self._update_shape)

    def _update_shape(self, widget, alloc):
        """
        Cut the window to a rounded rect so child widgets can't paint
        over the corners. Uses an A8 cairo surface as a pixel mask,
        then applies it as both the input shape and visual clip region.
        """
        w, h, r = alloc.width, alloc.height, CORNER_RADIUS
        surf = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
        cr   = cairo.Context(surf)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_source_rgba(1, 1, 1, 1)
        rounded_rect(cr, 0, 0, w, h, r)
        cr.fill()
        try:
            region = Gdk.cairo_region_create_from_surface(surf)
            gdkwin = self.get_window()
            if gdkwin:
                gdkwin.shape_combine_region(region, 0, 0)
                gdkwin.input_shape_combine_region(region, 0, 0)
        except Exception:
            pass

    def _build_layout(self):
        self.connect("draw", self._draw_bg)
        self.set_events(Gdk.EventMask.BUTTON_PRESS_MASK   |
                        Gdk.EventMask.BUTTON_RELEASE_MASK |
                        Gdk.EventMask.POINTER_MOTION_MASK)
        self.connect("button-press-event",   self._drag_start)
        self.connect("button-release-event", self._drag_end)
        self.connect("motion-notify-event",  self._drag_move)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(root)

        # Header
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        hdr.get_style_context().add_class("wend-header")
        hdr.get_style_context().add_class("dim")
        root.pack_start(hdr, False, False, 0)
        self._hdr     = hdr
        self._hdr_ctx = hdr.get_style_context()

        id_box = Gtk.DrawingArea()
        id_box.set_size_request(120, 30)
        id_box.connect("draw", self._draw_id_label)
        hdr.pack_start(id_box, False, False, 6)
        self._id_box = id_box

        sep = Gtk.Label(label="·")
        sep.get_style_context().add_class("wend-id")
        sep.get_style_context().add_class("dim")
        self._sep_ctx = sep.get_style_context()
        hdr.pack_start(sep, False, False, 0)

        self._tab_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        hdr.pack_start(self._tab_bar, True, True, 0)

        for glyph, tooltip, cb in [
            ("+", "New tab",     self._add_tab),
            ("x", "Close tab",   self._close_tab),
            ("o", "Fullscreen",  self._toggle_fullscreen),
            ("-", "Dissolve",    self.dissolve),
        ]:
            btn = Gtk.Button(label=glyph)
            btn.set_tooltip_text(tooltip)
            ctx = btn.get_style_context()
            ctx.add_class("wend-glyph")
            btn.connect("clicked", lambda _, c=cb: c())
            hdr.pack_end(btn, False, False, 0)
            self._glyph_btns.append(ctx)

        self._dot_ctx = sep.get_style_context()

        # Search
        sbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        sbar.get_style_context().add_class("wend-search")
        slbl = Gtk.Label(label="search")
        slbl.get_style_context().add_class("wend-search-label")
        self._search_entry = Gtk.Entry()
        self._search_entry.set_hexpand(True)
        self._search_entry.connect("activate",        self._search_next)
        self._search_entry.connect("changed",         self._search_changed)
        self._search_entry.connect("key-press-event", self._search_key)
        sbar.pack_start(slbl, False, False, 0)
        sbar.pack_start(self._search_entry, True, True, 0)
        root.pack_start(sbar, False, False, 0)
        sbar.hide()
        self._sbar = sbar

        # Terminal notebook inside an Overlay for the beam edge widget
        self._nb = Gtk.Notebook()
        self._nb.set_show_tabs(False)
        self._nb.set_show_border(False)
        self._nb.set_hexpand(True)
        self._nb.set_vexpand(True)

        # Scanline animator owns the beam DrawingArea
        self._scanline = ScanlineAnimator(self)

        beam = self._scanline.get_beam_widget()
        beam.set_hexpand(True)
        beam.set_vexpand(True)
        beam.set_no_show_all(True)

        ov = Gtk.Overlay()
        ov.set_hexpand(True)
        ov.set_vexpand(True)
        ov.add(self._nb)
        ov.add_overlay(beam)
        root.pack_start(ov, True, True, 0)

    # ── Recessed title ────────────────────────────────────────────────────────

    def _draw_id_label(self, widget, cr):
        w, h  = widget.get_allocated_width(), widget.get_allocated_height()
        label = f"WEND {self.wend_id:02d}"
        cr.select_font_face("JetBrains Mono", cairo.FONT_SLANT_NORMAL,
                            cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(13)
        spacing = 3.5
        chars   = list(label)
        total_w = sum(cr.text_extents(ch).x_advance for ch in chars)
        total_w += spacing * (len(chars) - 1)
        ext     = cr.text_extents(label)
        x0      = max(4, (w - total_w) / 2)
        y0      = h / 2 + ext.height / 2 - 1

        def draw_chars(dx, dy, r, g, b, a):
            x = x0 + dx
            for ch in chars:
                cr.set_source_rgba(r, g, b, a)
                cr.move_to(x, y0 + dy)
                cr.show_text(ch)
                x += cr.text_extents(ch).x_advance + spacing

        if not self._focused:
            draw_chars(0, 0, 0.20, 0.16, 0.12, 0.18)
        else:
            draw_chars(0, -0.7, 0.99, 0.97, 0.92, 0.55)  # highlight
            draw_chars(0,  1.0, 0.05, 0.03, 0.01, 0.25)  # shadow
            draw_chars(0,  0.0, 0.15, 0.11, 0.07, 0.80)  # ink

    # ── Fullscreen ────────────────────────────────────────────────────────────

    def _toggle_fullscreen(self):
        if self._fullscreen:
            self.unfullscreen()
            self._fullscreen = False
        else:
            self.fullscreen()
            self._fullscreen = True

    # ── Tabs ──────────────────────────────────────────────────────────────────

    def _add_tab(self, cwd=None):
        if cwd is None and self._tabs:
            cwd = self._cur_tab().current_cwd()
        tab = WendTab(self.config, self._rebuild_tabs, cwd=cwd)
        tab._root_pane._request_new_tab   = self._add_tab
        tab._root_pane._request_close_tab = self._close_tab
        self._tabs.append(tab)
        self._nb.append_page(tab.widget, None)
        tab.widget.show_all()
        self._switch(len(self._tabs) - 1)
        self._rebuild_tabs()
        GLib.idle_add(tab.grab)

    def _close_tab(self, idx=None):
        if len(self._tabs) <= 1: return
        idx = idx if idx is not None else self._active_idx
        self._nb.remove_page(idx)
        self._tabs.pop(idx)
        self._switch(min(idx, len(self._tabs) - 1))
        self._rebuild_tabs()

    def _switch(self, idx):
        if 0 <= idx < len(self._tabs):
            self._active_idx = idx
            self._nb.set_current_page(idx)
            self._rebuild_tabs()
            GLib.idle_add(self._tabs[idx].grab)

    def _rebuild_tabs(self):
        for c in self._tab_bar.get_children():
            self._tab_bar.remove(c)
        for i, tab in enumerate(self._tabs):
            btn = Gtk.Button(label=tab.title or str(i + 1))
            ctx = btn.get_style_context()
            ctx.add_class("wend-tab")
            if not self._focused:     ctx.add_class("dim")
            if i == self._active_idx: ctx.add_class("active")
            btn.connect("clicked", lambda _, n=i: self._switch(n))
            btn.connect("button-press-event",
                        lambda w, e, n=i: self._tab_mid_click(w, e, n))
            self._tab_bar.pack_start(btn, False, False, 0)
        self._tab_bar.show_all()

    def _tab_mid_click(self, w, e, idx):
        if e.button == 2:
            self._close_tab(idx); return True

    # ── Search ────────────────────────────────────────────────────────────────

    def _toggle_search(self):
        self._search_visible = not self._search_visible
        if self._search_visible:
            self._sbar.show()
            self._search_entry.grab_focus()
        else:
            self._sbar.hide()
            self._cur_tab().grab()

    def _search_changed(self, e):
        q = e.get_text()
        if q: self._cur_tab().search(q)

    def _search_next(self, e):
        self._cur_tab().search(e.get_text(), forward=True)

    def _search_key(self, w, e):
        if e.keyval == Gdk.KEY_Escape:
            self._toggle_search()
        elif (e.keyval == Gdk.KEY_Return and
              e.state & Gdk.ModifierType.SHIFT_MASK):
            self._cur_tab().search(w.get_text(), forward=False)

    # ── Keybinds ──────────────────────────────────────────────────────────────

    def _connect_signals(self):
        self.connect("key-press-event",  self._on_key)
        self.connect("focus-in-event",   self._on_focus_in)
        self.connect("focus-out-event",  self._on_focus_out)
        self.connect("focus-in-event",   lambda *_: self.queue_draw())
        self.connect("focus-out-event",  lambda *_: self.queue_draw())
        self.connect("configure-event",  self._on_configure)

    def _on_key(self, w, e):
        ctrl  = bool(e.state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(e.state & Gdk.ModifierType.SHIFT_MASK)
        k     = e.keyval

        if k == Gdk.KEY_F11:
            self._toggle_fullscreen(); return True

        if ctrl and shift:
            if k == Gdk.KEY_C:
                self._cur_tab().active_vte().copy_clipboard_format(
                    Vte.Format.TEXT); return True
            if k == Gdk.KEY_V:
                self._cur_tab().active_vte().paste_clipboard(); return True
            if k == Gdk.KEY_T: self._add_tab();   return True
            if k == Gdk.KEY_W: self._close_tab(); return True
            if k == Gdk.KEY_H:
                self._cur_tab().split(horizontal=True)
                self._nb.show_all(); return True
            if k == Gdk.KEY_E:
                self._cur_tab().split(horizontal=False)
                self._nb.show_all(); return True
            if k == Gdk.KEY_F: self._toggle_search(); return True
            if k == Gdk.KEY_O:
                self._opaque = not self._opaque
                self.queue_draw(); return True
            if k == Gdk.KEY_Left:
                self._switch(self._active_idx - 1); return True
            if k == Gdk.KEY_Right:
                self._switch(self._active_idx + 1); return True
        if ctrl:
            if k in (Gdk.KEY_equal, Gdk.KEY_plus):
                self._cur_tab().zoom(+1); return True
            if k == Gdk.KEY_minus:
                self._cur_tab().zoom(-1); return True
            if k == Gdk.KEY_0:
                self._cur_tab().zoom_reset(); return True
            if k == Gdk.KEY_Page_Up:
                self._switch(self._active_idx - 1); return True
            if k == Gdk.KEY_Page_Down:
                self._switch(self._active_idx + 1); return True
        return False

    # ── Focus ─────────────────────────────────────────────────────────────────

    def _on_focus_in(self, *_):
        self._focused = True
        self._set_dim(False)
        if self._id_box: self._id_box.queue_draw()

    def _on_focus_out(self, *_):
        self._focused = False
        self._set_dim(True)
        if self._id_box: self._id_box.queue_draw()

    def _set_dim(self, dimmed):
        for ctx in [self._hdr_ctx, self._sep_ctx]:
            if dimmed: ctx.add_class("dim")
            else:      ctx.remove_class("dim")
        for ctx in self._glyph_btns:
            if dimmed: ctx.add_class("dim")
            else:      ctx.remove_class("dim")
        self._rebuild_tabs()
        idle_opacity = self.config.get("idle_opacity", 0.15)
        self.set_opacity(idle_opacity if dimmed else 1.0)

    # ── Position persistence ──────────────────────────────────────────────────

    def _on_configure(self, widget, event):
        if self._save_timer:
            GLib.source_remove(self._save_timer)
        self._save_timer = GLib.timeout_add(500, self._save_position)

    def _save_position(self):
        x, y = self.get_position()
        w, h = self.get_size()
        wend_state.save_window_state(self.wend_id, x, y, w, h)
        self._save_timer = None
        return False

    # ── Background — rounded rect via Cairo ───────────────────────────────────

    def _draw_bg(self, widget, cr):
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        bg   = aged_paper_color(self._birth_time)
        r    = CORNER_RADIUS
        alpha = 1.0 if self._opaque else self.config.get("bg_alpha", 0.88)

        # 1. Clear to transparent
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        # 2. Soft drop shadow — layered rounded rects at increasing spread
        #    Skipped when fully opaque (user asked for solid)
        if not self._opaque:
            for i in range(7, 0, -1):
                spread = i * 2.2
                salpha = 0.022 * (1.0 - i / 8.0)
                rounded_rect(cr,
                             -spread, -spread + 5,
                             w + spread * 2, h + spread * 2,
                             r + spread)
                cr.set_source_rgba(0.04, 0.03, 0.02, salpha)
                cr.fill()

        # 3. Main parchment fill
        rounded_rect(cr, 0, 0, w, h, r)
        cr.set_source_rgba(bg[0], bg[1], bg[2], alpha)
        cr.fill()

        # 4. Clip everything below to the rounded rect
        rounded_rect(cr, 0, 0, w, h, r)
        cr.clip()

        # 5. Thin highlight along top edge — gives the window a subtle lift
        cr.set_source_rgba(1.0, 0.98, 0.94, 0.45)
        cr.set_line_width(1.0)
        cr.arc(r,     r,     r, math.pi,         3 * math.pi / 2)
        cr.arc(w - r, r,     r, 3 * math.pi / 2, 2 * math.pi)
        cr.stroke()

        # 6. Inner top shadow — depth under the header
        top_grad = cairo.LinearGradient(0, 0, 0, 20)
        top_grad.add_color_stop_rgba(0.0, 0.05, 0.03, 0.01, 0.09)
        top_grad.add_color_stop_rgba(1.0, 0.05, 0.03, 0.01, 0.00)
        cr.set_source(top_grad)
        cr.rectangle(0, 0, w, 20)
        cr.fill()

        # 7. Vignette
        vig = cairo.RadialGradient(w/2, h/2, min(w,h)*0.2, w/2, h/2, max(w,h)*0.9)
        vig.add_color_stop_rgba(0.0, 0, 0, 0, 0.0)
        vig.add_color_stop_rgba(1.0, 0.07, 0.05, 0.03, 0.07)
        cr.set_source(vig)
        cr.paint()
        cr.reset_clip()

    # ── Drag ──────────────────────────────────────────────────────────────────

    def _drag_start(self, w, e):
        if e.button == 1:
            wx, wy = self.get_position()
            self._drag_offset = (e.x_root - wx, e.y_root - wy)

    def _drag_end(self, w, e):
        self._drag_offset = None

    def _drag_move(self, w, e):
        if self._drag_offset:
            ox, oy = self._drag_offset
            self.move(int(e.x_root - ox), int(e.y_root - oy))

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def _cur_tab(self) -> WendTab:
        return self._tabs[self._active_idx]

    def _get_animator(self) -> ScanlineAnimator:
        return self._scanline  # already created in _build_layout

    def materialize(self):
        self._visible_state = True
        # Show at opacity 0 so the window realizes and gets its real size
        # from the WM before we start the animation. Without this, get_size()
        # in reveal() returns the unframed default size and the first resize(1,h)
        # flashes the full window for one frame.
        self.set_opacity(0.0)
        self.show_all()
        self._sbar.hide()
        play_sound(SOUND_MATERIALIZE)
        _focus_halo.fire()
        # Wait two GTK cycles: one for show_all to process, one for WM to frame
        GLib.idle_add(self._start_reveal)

    def _start_reveal(self):
        self.set_opacity(1.0)
        self._scanline.reveal(on_done=self._finish_materialize)
        return False  # don't repeat

    def _finish_materialize(self):
        self._set_dim(not self._focused)

    def dissolve(self):
        if not self._visible_state:
            return
        self._save_position()
        self.set_opacity(1.0)
        play_sound(SOUND_DISSOLVE)
        self._scanline.dissolve(on_done=self._finish_dissolve)

    def _finish_dissolve(self):
        self._visible_state = False
        self.hide()

    def toggle(self):
        if self._visible_state: self.dissolve()
        else:                   self.materialize()


# Backwards compat
GhostWindow = WendWindow
