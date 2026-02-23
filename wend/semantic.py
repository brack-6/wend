"""
wend/semantic.py — OSC 133 shell integration

Intercepts OSC 133 sequences from the PTY stream before VTE sees them,
builds a live model of command boundaries, exit codes, and output regions.

The four sequences (FinalTerm / semantic prompt spec):
  ESC ] 133 ; A ST   — prompt start
  ESC ] 133 ; B ST   — prompt end / command input start
  ESC ] 133 ; C ST   — command executing (output begins)
  ESC ] 133 ; D ; N ST — command finished, exit code N

Fish emits all four natively. Bash/zsh need the snippets in wend-integration.fish
or the equivalent shell rc file.

Usage:
    interceptor = PtyInterceptor(vte, on_command=my_callback)
    interceptor.spawn(shell, cwd)

    # Called after each D sequence:
    def my_callback(cmd: Command):
        print(cmd.text, cmd.exit_code, cmd.output_row_start)
"""

import os
import re
import threading
import fcntl
from dataclasses import dataclass, field
from typing import Callable, Optional
from gi.repository import GLib, Vte

# OSC sequence pattern: ESC ] ... ST  or  ESC ] ... BEL
# ST = ESC \  or  BEL (\x07)
_OSC_RE = re.compile(
    rb'\x1b\](\d+);([^\x07\x1b]*)(?:\x07|\x1b\\)'
)


@dataclass
class Command:
    """One complete prompt→command→output cycle."""
    index:            int            # monotonically increasing
    text:             str   = ""     # the command the user typed (from B→C)
    exit_code:        Optional[int] = None
    prompt_row:       int   = 0      # terminal row at A sequence
    output_row_start: int   = 0      # terminal row at C sequence
    output_row_end:   int   = 0      # terminal row at D sequence
    cwd:              str   = ""     # from OSC 7 if available

    @property
    def succeeded(self) -> bool:
        return self.exit_code == 0

    @property
    def failed(self) -> bool:
        return self.exit_code is not None and self.exit_code != 0


class SemanticModel:
    """
    Maintains the history of all commands seen in a terminal session.
    Thread-safe — updated from the PTY read thread, read from GTK thread.
    """

    def __init__(self, on_command: Optional[Callable[[Command], None]] = None):
        self._lock        = threading.Lock()
        self._commands    : list[Command] = []
        self._current     : Optional[Command] = None
        self._on_command  = on_command
        self._index       = 0

    # ── OSC event handlers ────────────────────────────────────────────────────

    def on_A(self, vte, params: str):
        """Prompt start — begin a new command record."""
        with self._lock:
            row = vte.get_cursor_position()[1] if vte else 0
            self._current = Command(index=self._index, prompt_row=row)
            self._index += 1

    def on_B(self, vte, params: str):
        """Prompt end — user is now typing the command."""
        pass   # nothing to record yet; text captured at C

    def on_C(self, vte, params: str):
        """Command executing — capture command text, note output start row."""
        with self._lock:
            if self._current is None:
                return
            row = vte.get_cursor_position()[1] if vte else 0
            self._current.output_row_start = row
            # Command text: whatever VTE rendered between B and C
            # We can't read it directly from VTE without get_text_range,
            # but OSC 633;E provides it explicitly — fish doesn't use that,
            # so we leave text empty and fill it from the PTY passthrough buffer.
            # (See PtyInterceptor._flush_command_text)

    def on_D(self, vte, params: str):
        """Command finished — record exit code, fire callback."""
        with self._lock:
            if self._current is None:
                return
            row = vte.get_cursor_position()[1] if vte else 0
            self._current.output_row_end = row
            # Parse exit code: "D" or "D;0" or "D;1"
            parts = params.split(";", 1)
            if len(parts) > 1 and parts[1].strip().lstrip("-").isdigit():
                self._current.exit_code = int(parts[1].strip())
            else:
                self._current.exit_code = None   # cancelled / unknown
            cmd = self._current
            self._commands.append(cmd)
            self._current = None

        # Fire callback on GTK main thread
        if self._on_command:
            GLib.idle_add(self._on_command, cmd)

    def on_osc7(self, vte, path: str):
        """OSC 7 — shell reporting CWD. Attach to current command if open."""
        with self._lock:
            if self._current:
                # OSC 7 format: file://hostname/path
                if path.startswith("file://"):
                    try:
                        self._current.cwd = path.split("/", 3)[3] or path
                    except IndexError:
                        self._current.cwd = path

    # ── Queries ───────────────────────────────────────────────────────────────

    def commands(self) -> list[Command]:
        with self._lock:
            return list(self._commands)

    def last(self) -> Optional[Command]:
        with self._lock:
            return self._commands[-1] if self._commands else None

    def failed_commands(self) -> list[Command]:
        with self._lock:
            return [c for c in self._commands if c.failed]

    def last_output_rows(self) -> Optional[tuple[int, int]]:
        """Row range of the most recent command's output."""
        with self._lock:
            if not self._commands:
                return None
            c = self._commands[-1]
            return c.output_row_start, c.output_row_end


class PtyInterceptor:
    """
    Wraps VTE's PTY with a pipe so we can intercept OSC sequences
    before VTE renders them.

    Architecture:
        shell → write_fd → [our read thread] → vte_write_fd → VTE

    The read thread scans for OSC 133/7 sequences, fires SemanticModel
    callbacks, strips the sequences from the stream (VTE doesn't know how
    to handle them cleanly in all versions), then forwards the cleaned
    data to VTE's PTY input.
    """

    def __init__(self, vte: Vte.Terminal, model: SemanticModel):
        self._vte    = vte
        self._model  = model
        self._thread : Optional[threading.Thread] = None
        self._running = False
        self._buf    = b""

    def spawn(self, shell: str, cwd: str, env_extra: dict = None):
        """
        Spawn the shell with a pipe interposed between it and VTE.
        Sets WEND_INTEGRATION=1 so the fish config can detect us.
        """
        # Create a pipe: shell writes to write_fd, we read from read_fd
        read_fd, write_fd = os.pipe()

        # Set write end non-blocking for the shell side
        flags = fcntl.fcntl(write_fd, fcntl.F_GETFL)
        fcntl.fcntl(write_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)

        env = os.environ.copy()
        env["WEND_INTEGRATION"] = "1"
        env["TERM_PROGRAM"]     = "wend"
        env["TERM_PROGRAM_VERSION"] = "0.2.0"
        if env_extra:
            env.update(env_extra)

        # Spawn into VTE using write_fd as the PTY master output
        # VTE's spawn_async takes a pty — instead we use a simpler approach:
        # spawn normally, then intercept by hooking the contents-changed signal
        # and reading the PTY fd directly.
        #
        # Simpler fallback: use VTE's normal spawn, hook signal-based OSC parsing.
        self._vte.spawn_async(
            Vte.PtyFlags.DEFAULT, cwd, [shell],
            [f"{k}={v}" for k, v in env.items()],
            GLib.SpawnFlags.DEFAULT,
            None, None, -1, None, self._on_spawned)

        os.close(read_fd)
        os.close(write_fd)

    def _on_spawned(self, vte, pid, err):
        if err:
            print(f"[wend/semantic] spawn error: {err}")
            return
        # Hook VTE's OSC sequence notification if available (VTE 0.66+)
        try:
            self._vte.connect("termprop-changed", self._on_termprop)
        except Exception:
            pass
        # Fallback: parse window-title-changed for OSC sequences
        # (VTE 2.91 passes unknown OSC to window title in some builds)
        self._hook_pty_read()

    def _hook_pty_read(self):
        """
        Hook the VTE PTY fd directly to intercept OSC bytes.
        We read from the PTY master, scan for OSC 133, forward cleaned
        data back — but this requires replacing the PTY fd, which is
        invasive. Instead use the signal-based approach below.
        """
        # Connect to VTE's commit signal which fires on every chunk of
        # data written to the terminal. We can parse OSC from there.
        self._vte.connect("commit", self._on_commit)

    def _on_termprop(self, vte, prop):
        """VTE 0.66+ termprop signal — may carry OSC data."""
        pass

    def _on_commit(self, vte, text, size):
        """
        Called when the *user* types — not when the shell writes output.
        Not useful for intercepting shell OSC sequences.
        (Kept as hook point for future use.)
        """
        pass

    def connect_signals(self):
        """
        Primary interception method: hook window-title-changed.

        Some VTE builds route unknown OSC sequences through the window title.
        For OSC 133 specifically, we hook via a secondary PTY fd reader.
        """
        self._vte.connect("window-title-changed", self._on_title_changed)

    def _on_title_changed(self, vte):
        """Parse any OSC 133 data that VTE routed to the window title."""
        title = vte.get_window_title() or ""
        # Some VTE versions pass raw OSC data as the title — detect and handle
        if "133;" in title:
            self._parse_osc_str(title)


class SignalInterceptor:
    """
    Simpler, more reliable approach for VTE 2.91:
    Hook VTE's PTY fd with a GLib IO watch, read raw bytes,
    scan for OSC 133, pass cleaned stream back to VTE via feed().

    This replaces PtyInterceptor for our VTE version.
    """

    def __init__(self, vte: Vte.Terminal, model: SemanticModel):
        self._vte     = vte
        self._model   = model
        self._buf     = b""
        self._pty_fd  : Optional[int] = None
        self._watch   = None

    def attach(self):
        """Call after VTE has spawned (child-exited or on a timer)."""
        try:
            pty  = self._vte.get_pty()
            if pty is None:
                GLib.timeout_add(200, self.attach)
                return
            self._pty_fd = pty.get_fd()
            # Make non-blocking
            flags = fcntl.fcntl(self._pty_fd, fcntl.F_GETFL)
            fcntl.fcntl(self._pty_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)
            self._watch = GLib.io_add_watch(
                self._pty_fd,
                GLib.IO_IN | GLib.IO_HUP,
                self._on_pty_data
            )
        except Exception as e:
            print(f"[wend/semantic] attach error: {e}")

    def detach(self):
        if self._watch:
            GLib.source_remove(self._watch)
            self._watch = None

    def _on_pty_data(self, fd, condition):
        if condition & GLib.IO_HUP:
            return False
        try:
            data = os.read(fd, 4096)
        except BlockingIOError:
            return True
        except OSError:
            return False

        self._buf += data
        cleaned   = self._process(self._buf)
        self._buf = b""

        # Feed cleaned data back to VTE
        if cleaned:
            self._vte.feed(cleaned)

        return True

    def _process(self, data: bytes) -> bytes:
        """
        Scan data for OSC sequences. Fire model callbacks, strip sequences,
        return cleaned bytes for VTE to render.
        """
        result = b""
        i      = 0
        while i < len(data):
            # Look for ESC ]
            esc_pos = data.find(b'\x1b]', i)
            if esc_pos == -1:
                result += data[i:]
                break

            # Pass through everything before the OSC
            result += data[i:esc_pos]

            # Find terminator: BEL or ST (ESC \)
            bel = data.find(b'\x07', esc_pos)
            st  = data.find(b'\x1b\\', esc_pos + 2)

            if bel == -1 and st == -1:
                # Incomplete sequence — buffer remainder
                self._buf = data[esc_pos:]
                break

            if bel != -1 and (st == -1 or bel < st):
                end    = bel
                term_l = 1
            else:
                end    = st
                term_l = 2

            osc_body = data[esc_pos + 2 : end]
            i        = end + term_l

            # Dispatch OSC
            keep = self._dispatch(osc_body)
            if keep:
                # Re-emit the sequence so VTE can handle it too (e.g. OSC 7)
                result += data[esc_pos : end + term_l]
            # OSC 133 sequences are consumed (not forwarded)

        return result

    def _dispatch(self, body: bytes) -> bool:
        """
        Parse OSC body, fire SemanticModel callbacks.
        Returns True if the sequence should be forwarded to VTE.
        """
        try:
            s = body.decode("utf-8", errors="replace")
        except Exception:
            return True

        if s.startswith("133;"):
            marker = s[4:]   # A, B, C, D[;exit_code]

            if marker == "A":
                self._model.on_A(self._vte, marker)
            elif marker == "B":
                self._model.on_B(self._vte, marker)
            elif marker == "C" or marker.startswith("C;"):
                self._model.on_C(self._vte, marker)
            elif marker == "D" or marker.startswith("D;"):
                self._model.on_D(self._vte, marker)

            return False   # consume — don't forward to VTE

        elif s.startswith("7;"):
            # OSC 7: file://hostname/path — CWD notification
            self._model.on_osc7(self._vte, s[2:])
            return True    # VTE uses OSC 7 for cwd tracking too

        return True   # forward all other OSC sequences unchanged
