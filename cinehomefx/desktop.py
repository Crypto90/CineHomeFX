"""Start the program: find its folder, start the server, open a window."""
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import urllib.request
import webbrowser

from . import server
from .program import ROOT, Program

PORT = 8765


def own_folder():
    """Where rooms, films and settings live. In a copy of the project that is the project itself, otherwise the place the system has for it."""
    if os.environ.get("CINEHOMEFX_HOME"):
        return os.path.expanduser(os.environ["CINEHOMEFX_HOME"])
    if ".app/" not in ROOT and os.path.isfile(os.path.join(ROOT, "setup.example.json")) and os.access(ROOT, os.W_OK):
        return ROOT
    base = {"darwin": "~/Library/Application Support", "win32": os.environ.get("APPDATA", "~")}.get(sys.platform, os.environ.get("XDG_DATA_HOME", "~/.local/share"))
    return os.path.join(os.path.expanduser(base), "CineHomeFX")


def helpers():
    """A program started with a double-click does not know where Homebrew puts ffmpeg and adb."""
    more = [os.path.join(ROOT, "bin"), "/opt/homebrew/bin", "/usr/local/bin", os.path.expanduser("~/Library/Android/sdk/platform-tools"), os.path.expanduser("~/Android/Sdk/platform-tools")]
    there = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join(there + [p for p in more if os.path.isdir(p) and p not in there])


def browser():
    """Chrome, Edge and Chromium can show a page like a program, without tabs and address bar."""
    if sys.platform == "darwin":
        options = [f"/Applications/{n}.app/Contents/MacOS/{n}" for n in ("Google Chrome", "Microsoft Edge", "Chromium", "Brave Browser")]
    elif sys.platform == "win32":
        roots = [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")]
        options = [os.path.join(r, p) for r in roots if r for p in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe")]
    else:
        options = [shutil.which(n) or "" for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")]
    return next((o for o in options if o and os.path.exists(o)), None)


def show(url, window):
    program = browser() if window == "auto" else None
    if program:
        subprocess.Popen([program, f"--app={url}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif window != "none":
        webbrowser.open(url)


def already_running(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hello", timeout=1) as r:
            return json.load(r) == server.MINE
    except (OSError, ValueError):
        return False


def start(home=None, port=None, window="auto", film=None):
    """window: auto, browser, none (just serve) or host (a window program started us and waits for our address)."""
    helpers()
    film = film and os.path.abspath(film)
    if window in ("auto", "browser") and not film and already_running(port or PORT):
        return show(f"http://127.0.0.1:{port or PORT}/", window)
    log = (lambda text: print(text, file=sys.stderr, flush=True)) if window == "host" else (lambda text: print(text, flush=True))
    program = Program(home or own_folder(), log)
    if film:
        fx = os.path.splitext(film)[0] + ".fx.json"
        known = next((n for n, f in program.films().items() if f["path"] and os.path.abspath(f["path"]) == film), None)
        if not known and not os.path.exists(fx):
            raise ValueError(f"{fx} is missing. First run: python3 -m cinehomefx analyze {film}")
        if not known:
            program.extra["opened"] = {"fx": fx, "path": film, "example": False}
        program.opened = known or "opened"
    ending = threading.Event()
    try:
        httpd = server.make(program, 0 if window == "host" else port or PORT, ending.set)
    except OSError:
        if port:
            raise ValueError(f"Port {port} is taken by another program") from None
        httpd = server.make(program, 0, ending.set)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}/"
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: ending.set())
    if window == "host":
        print("READY " + url, flush=True)
        # when the window is gone, for whatever reason, the pipe closes: switch everything off and leave
        threading.Thread(target=lambda: (sys.stdin.read(), ending.set()), daemon=True).start()
    else:
        print(f"CineHomeFX: {url}  (stop with Ctrl+C)", flush=True)
        show(url, window)
    while not ending.wait(0.5):
        pass
    program.close()
    httpd.shutdown()
