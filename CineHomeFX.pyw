"""Double-click this file to open CineHomeFX (Windows and Linux; on a Mac use CineHomeFX.app)."""
import os
import sys
import traceback

os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())
if sys.stdout is None:                                      # started without a console, Windows gives no place to print to
    sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
try:
    from cinehomefx import desktop
    desktop.start()
except Exception as e:                                      # without a console nobody would see the reason
    traceback.print_exc()
    try:
        from tkinter import Tk, messagebox
        Tk().withdraw()
        messagebox.showerror("CineHomeFX", f"CineHomeFX could not start.\n\n{type(e).__name__}: {e}")
    except Exception:
        pass
    sys.exit(1)
