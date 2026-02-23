"""
wend CLI — talks to wendd over a Unix socket

Usage:
  wend toggle 1             toggle window 1
  wend summon 2             summon window 2
  wend dissolve 3           dissolve window 3
  wend dissolve-all         dissolve all windows
  wend new                  spawn a new window
  wend new --x 200 --y 150 --width 800 --height 500
  wend list                 show all window states
  wend ping                 check if wendd is alive
  wend --version            print version
"""

import json, os, socket, sys
from pathlib import Path

SOCKET_PATH = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "wend.sock"
TEAL  = "\033[38;2;0;160;140m"
DIM   = "\033[38;2;100;90;80m"
RED   = "\033[38;2;180;60;60m"
BOLD  = "\033[1m"
RESET = "\033[0m"


def send(payload: dict) -> str:
    if not SOCKET_PATH.exists():
        print(f"{RED}error: wendd is not running{RESET}", file=sys.stderr)
        sys.exit(1)
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(str(SOCKET_PATH))
        sock.send(json.dumps(payload).encode())
        r = sock.recv(4096).decode().strip()
        sock.close()
        return r
    except ConnectionRefusedError:
        print(f"{RED}error: wendd refused connection{RESET}", file=sys.stderr)
        sys.exit(1)


def cmd_list():
    raw = send({"action": "list"})
    try:
        data = json.loads(raw)
        print(f"\n  {BOLD}wend registry{RESET}\n  {DIM}{'-'*40}{RESET}")
        for wid, info in sorted(data.items(), key=lambda x: int(x[0])):
            vis   = f"{TEAL}*{RESET}" if info["visible"] else f"{DIM}o{RESET}"
            state = f"{TEAL}active{RESET}" if info["visible"] else f"{DIM}idle{RESET}"
            foc   = f"  {TEAL}focused{RESET}" if info["focused"] else ""
            x, y  = info.get("position", [0, 0])
            w, h  = info.get("size",     [0, 0])
            print(f"  {vis}  {BOLD}{wid:>3}{RESET}  {state:<20}{foc}")
            print(f"       {DIM}pos {x},{y}  size {w}x{h}{RESET}")
        print()
    except json.JSONDecodeError:
        print(raw)


def cmd_new(args):
    payload = {"action": "new"}
    i = 0
    while i < len(args):
        if args[i] == "--x"        and i+1 < len(args): payload["x"]      = int(args[i+1]); i += 2
        elif args[i] == "--y"      and i+1 < len(args): payload["y"]      = int(args[i+1]); i += 2
        elif args[i] == "--width"  and i+1 < len(args): payload["width"]  = int(args[i+1]); i += 2
        elif args[i] == "--height" and i+1 < len(args): payload["height"] = int(args[i+1]); i += 2
        else: i += 1
    wid = send(payload)
    print(f"spawned wend {wid}")


def main():
    args = sys.argv[1:]

    if not args or args[0] in ("-h", "--help"):
        print(__doc__); return

    if args[0] in ("-v", "--version"):
        r = send({"action": "version"})
        print(f"wend v{r}"); return

    cmd = args[0]

    if cmd == "ping":
        r = send({"action": "ping"})
        print(f"{TEAL}wendd: {r}{RESET}")

    elif cmd == "list":
        cmd_list()

    elif cmd == "new":
        cmd_new(args[1:])

    elif cmd == "dissolve-all":
        send({"action": "dissolve_all"})
        print("dissolved all")

    elif cmd in ("toggle", "summon", "dissolve"):
        if len(args) < 2:
            print(f"usage: wend {cmd} <id>"); sys.exit(1)
        r = send({"action": cmd, "id": int(args[1])})
        print(r)

    elif cmd == "tethers":
        raw = send({"action": "tether_list"})
        try:
            import json as _j
            data = _j.loads(raw)
            if not data: print("  no active tethers")
            else:
                for wid, info in data.items():
                    print(f"  wend {wid}  ->  {info['target_id']:#x}  snap={info['snap']}")
        except: print(raw)

    elif cmd == "untether":
        if len(args) < 2: print("usage: wend untether <id>"); import sys; sys.exit(1)
        print(send({"action": "untether", "id": int(args[1])}))

    elif cmd == "tether":
        if len(args) < 2: print("usage: wend tether <id> [window-name]"); import sys; sys.exit(1)
        wid    = int(args[1])
        target = args[2] if len(args) > 2 and not args[2].startswith("--") else ""
        snap, gap, match = "right", 4, True
        i = 3 if target else 2
        while i < len(args):
            if   args[i] == "--snap"      and i+1 < len(args): snap = args[i+1]; i += 2
            elif args[i] == "--gap"       and i+1 < len(args): gap  = int(args[i+1]); i += 2
            elif args[i] == "--no-resize":                      match = False; i += 1
            else: i += 1
        print(send({"action": "tether", "id": wid, "target": target,
                    "snap": snap, "gap": gap, "match_size": match}))

    else:
        print(f"unknown command: {cmd}\n")
        print(__doc__)
        import sys; sys.exit(1)


if __name__ == "__main__":
    main()
