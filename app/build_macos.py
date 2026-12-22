"""Builds CineHomeFX.app for the Mac.   python3 app/build_macos.py [folder]

Left in the project folder, the app uses the project's own code, rooms and films. Moved elsewhere, for example to
Applications, it uses the copy inside it and keeps your data in ~/Library/Application Support/CineHomeFX.
Needs Xcode or its command line tools (swiftc). The first build can take a few minutes."""
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
VERSION = "0.5"
EXAMPLES = ["rooms/starter.json", "rooms/full-setup.json", "library/sintel.fx.json", "demo/demo.mp4", "demo/demo.fx.json",
            "demo/demo.scenes/request.json", "demo/demo.scenes/scene-0004.jpg", "setup.example.json"]


def run(*command):
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)


def icon(target):
    with tempfile.TemporaryDirectory() as tmp:
        folder = os.path.join(tmp, "icon.iconset")
        os.mkdir(folder)
        for size in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                run("sips", "-z", str(size * scale), str(size * scale), os.path.join(HERE, "icon.png"), "--out", os.path.join(folder, f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"))
        run("iconutil", "-c", "icns", folder, "-o", target)


def around_duplicate():
    """Some versions of Apple's command line tools leave the same module behind in two files, and nothing compiles. Hide the older one from the compiler."""
    folder = "/Library/Developer/CommandLineTools/usr/include/swift"
    tools = subprocess.run(["xcode-select", "-p"], capture_output=True, text=True).stdout
    if "CommandLineTools" not in tools or not all(os.path.exists(os.path.join(folder, n)) for n in ("module.modulemap", "bridging.modulemap")):
        return []
    os.makedirs(os.path.join(HERE, ".build"), exist_ok=True)
    empty, overlay = os.path.join(HERE, ".build", "empty.modulemap"), os.path.join(HERE, ".build", "overlay.json")
    open(empty, "w").close()
    with open(overlay, "w") as f:
        json.dump({"version": 0, "case-sensitive": "false", "roots": [{"name": folder, "type": "directory", "contents": [{"name": "module.modulemap", "type": "file", "external-contents": empty}]}]}, f)
    return ["-vfsoverlay", overlay, "-Xcc", "-ivfsoverlay", "-Xcc", overlay, "-module-cache-path", os.path.join(HERE, ".build")]      # the first build takes some minutes, the next ones are quick


def build(folder):
    app = os.path.join(folder, "CineHomeFX.app")
    with tempfile.TemporaryDirectory() as tmp:
        new = os.path.join(tmp, "CineHomeFX.app")
        inside = os.path.join(new, "Contents")
        code = os.path.join(inside, "Resources", "program")
        os.makedirs(os.path.join(inside, "MacOS"))
        shutil.copytree(os.path.join(PROJECT, "cinehomefx"), os.path.join(code, "cinehomefx"), ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        for name in EXAMPLES:                                  # only the examples: never your own rooms, films or settings
            os.makedirs(os.path.dirname(os.path.join(code, name)), exist_ok=True)
            shutil.copy(os.path.join(PROJECT, name), os.path.join(code, name))
        icon(os.path.join(inside, "Resources", "icon.icns"))
        parts, extra = [], around_duplicate()
        for chip in ("arm64", "x86_64"):
            parts.append(os.path.join(tmp, chip))
            run("swiftc", "-O", "-target", f"{chip}-apple-macos12.0", *extra, os.path.join(HERE, "macos", "main.swift"), "-o", parts[-1])
        run("lipo", "-create", *parts, "-output", os.path.join(inside, "MacOS", "CineHomeFX"))
        with open(os.path.join(inside, "Info.plist"), "wb") as f:
            plistlib.dump({
                "CFBundleName": "CineHomeFX", "CFBundleDisplayName": "CineHomeFX", "CFBundleIdentifier": "io.github.crypto90.cinehomefx", "CFBundleExecutable": "CineHomeFX",
                "CFBundleIconFile": "icon", "CFBundlePackageType": "APPL", "CFBundleShortVersionString": VERSION, "CFBundleVersion": VERSION,
                "LSMinimumSystemVersion": "12.0", "LSApplicationCategoryType": "public.app-category.entertainment", "NSHighResolutionCapable": True,
                "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
                "NSLocalNetworkUsageDescription": "CineHomeFX asks your player what is running and switches the effect devices in your home network.",
                "CineHomeFXPython": sys.executable}, f)
        run("codesign", "--force", "-s", "-", new)
        if os.path.exists(app):
            shutil.rmtree(app)
        shutil.move(new, app)
    return app


if __name__ == "__main__":
    if sys.platform != "darwin":
        sys.exit("This builds the Mac app. On Windows and Linux, open CineHomeFX.pyw.")
    print(build(os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else PROJECT))
