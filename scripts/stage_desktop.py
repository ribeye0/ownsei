"""Stage a local Tauri build with its own relocatable Python and Vulkan engines."""

import argparse
import json
import platform
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from package_release import trim_engine
from release_assets import engine_assets
from setup_engines import receipt

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / "src-tauri" / "target" / "desktop-assets"
WINDOWS = sys.platform == "win32"


def stage(destination, uv):
    if sys.platform not in ("linux", "win32") or platform.machine().lower() not in ("amd64", "x86_64"):
        raise ValueError("Desktop packaging requires a native Linux or Windows x64 host")
    target_os = "windows" if WINDOWS else "linux"
    managed = subprocess.check_output(
        [uv, "python", "find", "--managed-python", "--system", "3.12"], text=True, cwd=ROOT
    ).strip()
    prefix = Path(subprocess.check_output(
        [managed, "-c", "import sys; print(sys.base_prefix)"], text=True
    ).strip()).resolve()
    if not (prefix / "BUILD").exists() and not (prefix / "PYTHON.json").exists():
        # Windows install-only distributions need not ship BUILD.
        managed_dir = Path(subprocess.check_output([uv, "python", "dir"], text=True).strip()).resolve()
        if not prefix.is_relative_to(managed_dir):
            raise ValueError("A relocatable uv-managed CPython 3.12 is required")
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "site-packages", "idlelib", "test", "tests")
    shutil.copytree(prefix, destination / "python", ignore=ignore)
    python = destination / "python" / ("python.exe" if WINDOWS else "bin/python3.12")
    with TemporaryDirectory() as temp:
        requirements = Path(temp) / "requirements.txt"
        subprocess.run([uv, "export", "--locked", "--no-dev", "--extra", "s2tt-vulkan",
                        "--no-emit-project", "--format", "requirements-txt", "-o", requirements],
                       cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        subprocess.run([uv, "pip", "install", "--python", python, "--break-system-packages",
                        "--require-hashes", "-r", requirements], check=True)
        subprocess.run([uv, "build", "--wheel", "--out-dir", temp], cwd=ROOT, check=True)
        subprocess.run([uv, "pip", "install", "--python", python, "--break-system-packages",
                        "--no-deps", next(Path(temp).glob("ownsei-*.whl"))], check=True)
    if not WINDOWS:
        # Workers launch sys.executable. The other command-line entry points include
        # redundant interpreter copies and absolute shebangs from the staging directory.
        for entry in python.parent.iterdir():
            if entry.is_file() and entry != python:
                entry.unlink()
    for direct_url in (destination / "python").rglob("ownsei-*.dist-info/direct_url.json"):
        direct_url.unlink()
    shutil.copytree(ROOT / "frontend/dist", destination / "frontend/dist")
    shutil.copytree(ROOT / "third_party", destination / "third_party")
    for filename in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / filename, destination)
    for engine, assets in engine_assets(target_os, "vulkan").items():
        source = ROOT / "bin" / engine
        marker = source / "ownsei-engine.json"
        if not marker.is_file() or json.loads(marker.read_text()) != receipt(assets):
            raise ValueError(f"Prepare the pinned {engine} Vulkan engine with scripts/setup_engines.py first")
        shutil.copytree(source, destination / "bin" / engine, ignore=ignore)
        trim_engine(destination / "bin" / engine, engine, target_os)
    # trim_engine removes Windows non-DLL extensions. Keep the selected S2TT adapter.
    extension = list((ROOT / "bin/llama").rglob("_ownsei_vulkan*.pyd" if WINDOWS else "_ownsei_vulkan*.so"))
    if len(extension) != 1:
        raise ValueError("Build the native S2TT extension for this host before packaging")
    shutil.copy2(extension[0], destination / extension[0].relative_to(ROOT))
    if WINDOWS:
        from setup_ffmpeg import URL, SHA256, extract_tools

        archive = STAGE / "ffmpeg-windows-lgpl.zip"
        subprocess.run([sys.executable, ROOT / "scripts/download_release.py", URL, archive, SHA256], check=True)
        extract_tools(archive, destination / "bin/ffmpeg")
    subprocess.run([python, "-s", "-c", "import onsei.desktop, tokenizers, safetensors"], cwd=destination,
                   env={**os.environ, "PYTHONPATH": "", "PYTHONDONTWRITEBYTECODE": "1"}, check=True)


def build_bundle():
    npx = shutil.which("npx")
    if npx is None:
        raise ValueError("Install Node.js with npm before building the desktop bundle")
    env = os.environ.copy()
    with TemporaryDirectory(dir=STAGE) as temp:
        if not WINDOWS:
            if shutil.which("patchelf") is None:
                raise ValueError("Install patchelf to package the GStreamer playback plugins")

            def gst_dir(name):
                return Path(subprocess.check_output(
                    ["pkg-config", "--variable=" + name, "gstreamer-1.0"], text=True
                ).strip())

            # The bundler's GStreamer plugin otherwise picks up every codec and
            # device driver installed on the build machine, including video capture.
            plugins = Path(temp) / "plugins"
            helpers = Path(temp) / "helpers"
            plugins.mkdir()
            helpers.mkdir()
            source = gst_dir("pluginsdir")
            required = ("app", "audioconvert", "audiofx", "audiomixer", "audioparsers", "audioresample", "autodetect",
                        "coreelements", "debugutilsbad", "gio", "id3demux", "interleave", "isomp4", "libav", "mpg123", "ogg", "opus",
                        "playback", "pulseaudio", "soup", "typefindfunctions", "volume", "vorbis", "wavparse")
            for name in required:
                shutil.copy2(source / f"libgst{name}.so", plugins)
            shutil.copy2(gst_dir("pluginscannerdir") / "gst-plugin-scanner", helpers)
            env.update(GSTREAMER_PLUGINS_DIR=str(plugins), GSTREAMER_HELPERS_DIR=str(helpers))
        target = "nsis" if WINDOWS else "appimage"
        subprocess.run([npx, "--yes", "--package", "@tauri-apps/cli@2.13.0", "tauri", "build",
                        "--config", "src-tauri/desktop.bundle.json", "--bundles", target],
                       cwd=ROOT, env=env, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uv", default=shutil.which("uv") or str(ROOT / ".tools" / ("uv.exe" if WINDOWS else "uv")))
    parser.add_argument("--bundle", action="store_true", help="Build the native desktop package after staging")
    args = parser.parse_args()
    STAGE.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=STAGE) as temp:
        staged = Path(temp) / "runtime"
        staged.mkdir()
        stage(staged, args.uv)
        current = STAGE / "runtime"
        if current.exists():
            shutil.rmtree(current)
        staged.rename(current)
    print(STAGE / "runtime")
    if args.bundle:
        build_bundle()


if __name__ == "__main__":
    main()
