"""Install GitHub release assets outside the running desktop process."""

import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from onsei.update_install import read, version_key
from onsei.updater import Updater
from onsei.util import STATE


def desktop_executable(root):
    if (
        sys.platform == "win32"
        and (root / "python").is_dir()
        and (root / "python").samefile(Path(sys.executable).parent)
    ):
        path = root.parent / "ownsei-desktop.exe"
    elif sys.platform == "linux" and os.environ.get("APPIMAGE") and (root / "python").is_dir():
        path = Path(os.environ["APPIMAGE"])
    else:
        return None
    return path.resolve() if path.is_absolute() and path.is_file() else None


# The desktop host releases its single-instance lock after the backend exits.
# Keep the helper outside the installation so that neither platform locks old files.
_LINUX = """
while kill -0 "$1" 2>/dev/null; do sleep 0.15; done
if ! mv -f -- "$2" "$3"; then
    printf '%s' 'Failed to replace AppImage' > "$4"
    rm -f -- "$2"
fi
exec "$3"
"""

_WINDOWS = """
$ErrorActionPreference = 'Stop'
try {
    $hostProcess = Get-Process -Id $env:OWNSEI_WAIT_PID -ErrorAction SilentlyContinue
    if ($hostProcess) { $hostProcess.WaitForExit() }
    $dir = [IO.Path]::GetDirectoryName($env:OWNSEI_INSTALLED_EXE)
    $p = Start-Process -FilePath $env:OWNSEI_STAGED_EXE -ArgumentList ('/P /UPDATE /D=' + $dir) -PassThru
    $p.WaitForExit()
    if ($p.ExitCode -ne 0) { throw "Installer exit code $($p.ExitCode)" }
    Start-Process -FilePath $env:OWNSEI_INSTALLED_EXE
} catch {
    [IO.File]::WriteAllText($env:OWNSEI_INSTALL_ERROR, $_.Exception.Message)
    if (Test-Path -LiteralPath $env:OWNSEI_INSTALLED_EXE) { Start-Process -FilePath $env:OWNSEI_INSTALLED_EXE }
} finally {
    Remove-Item -LiteralPath $env:OWNSEI_STAGED_EXE -Force -ErrorAction SilentlyContinue
}
"""


def schedule_install(package, offer, executable, host_pid, *, inherit_workspace=True):
    windows = sys.platform == "win32"
    # Linux rename must stay on the AppImage filesystem. Windows NSIS must run
    # from outside the install directory so it can replace the embedded runtime.
    directory = package.parent if windows else executable.parent
    stage = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=directory, prefix=".ownsei-update-", suffix=".exe" if windows else "", delete=False
        ) as out:
            stage = Path(out.name)
            with package.open("rb") as source:
                shutil.copyfileobj(source, out, 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        with stage.open("rb") as stream:
            if (
                stage.stat().st_size != offer["total"]
                or hashlib.file_digest(stream, "sha256").hexdigest() != offer["sha256"]
            ):
                raise ValueError("更新包不完整或 SHA-256 不符，請重新下載")
        error_file = package.parent / "error.txt"
        env = os.environ.copy()
        if not inherit_workspace:
            env.pop("OWNSEI_WORKSPACE", None)
        kwargs = {}
        if windows:
            powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            command = [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _WINDOWS]
            env.update(
                OWNSEI_WAIT_PID=str(host_pid),
                OWNSEI_INSTALLED_EXE=str(executable),
                OWNSEI_STAGED_EXE=str(stage),
                OWNSEI_INSTALL_ERROR=str(error_file),
            )
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            stage.chmod(stat.S_IMODE(executable.stat().st_mode) & 0o777)
            command = [
                "/bin/sh",
                "-c",
                _LINUX,
                "ownsei-update",
                str(host_pid),
                str(stage),
                str(executable),
                str(error_file),
            ]
            # AppRun prepends paths in its temporary mount to library/plugin
            # search paths. Let the new AppImage supply its own paths.
            mount = env.pop("APPDIR", "")
            env.pop("APPIMAGE", None)
            if mount:
                for key, value in list(env.items()):
                    if mount in value:
                        remaining = [p for p in value.split(os.pathsep) if mount not in p]
                        if remaining:
                            env[key] = os.pathsep.join(remaining)
                        else:
                            env.pop(key)
            kwargs["start_new_session"] = True
        subprocess.Popen(
            command,
            cwd=directory,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **kwargs,
        )
        stage = None  # owned by the independent installer
    finally:
        if stage:
            stage.unlink(missing_ok=True)


class DesktopUpdater(Updater):
    def __init__(self, root, executable, *, inherit_workspace=True):
        self.inherit_workspace = inherit_workspace
        self.executable = executable
        target = "desktop-windows" if sys.platform == "win32" else "desktop-linux"
        super().__init__(root, desktop_target=target if executable else None, cache=STATE / "desktop-update")
        receipt = self.cache / "ready.json"
        if receipt.exists() and self.managed:
            try:
                installed = version_key(read(receipt)["version"]) <= version_key(self.current)
            except (ValueError, TypeError, KeyError, OSError):
                installed = False
            if installed:
                for name in ("ready.json", "package", "error.txt"):
                    (self.cache / name).unlink(missing_ok=True)
                self.state["error"] = ""

    def install(self):
        with self.lock:
            if not self.managed or self.state["phase"] != "ready":
                raise ValueError("尚無可安裝的更新")
            try:
                schedule_install(
                    self.cache / "package",
                    self.offer,
                    self.executable,
                    os.getppid(),
                    inherit_workspace=self.inherit_workspace,
                )
            except ValueError:
                (self.cache / "ready.json").unlink(missing_ok=True)
                self.state.update(phase="available", bytes=0)
                raise
            except OSError as exc:
                raise ValueError(str(exc)) from exc
            self.state.update(phase="installing", error="")
            return self.status()
