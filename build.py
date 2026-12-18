"""Build the portable Windows folder from a prepared virtual environment."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import comtypes.client
from PySide6.QtWidgets import QApplication

from windfall.art import logo

if __name__ == "__main__":
    os.chdir(Path(__file__).parent)
    dist = os.environ.get("WINDFALL_DIST", "dist")  # build beside a running copy if needed
    comtypes.client.GetModule("UIAutomationCore.dll")
    native = []
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo.exe")
    if Path(cargo).exists():
        Path("windfall/bin").mkdir(exist_ok=True)
        for kind in ("hooks", "fast"):
            crate = Path("native") / kind
            subprocess.run([cargo, "build", "--release", "--quiet"], cwd=crate, check=True)
            dll = Path("windfall/bin") / f"windfall_{kind}.dll"
            shutil.copyfile(crate / "target" / "release" / dll.name, dll)
            native.extend(["--add-data", f"{dll};windfall/bin"])
    else:
        print("cargo not found: building with Python input hooks and image processing")
    subprocess.run([sys.executable, "-m", "pytest", "-q"], check=True)
    # A read-only copy of the source, so Windfall can answer questions about itself.
    source = Path("build/source")
    shutil.rmtree(source, ignore_errors=True)
    for path in [*Path("windfall").rglob("*"), Path("README.md")]:
        if path.is_file() and path.suffix in {".py", ".md", ".rs", ".toml", ".txt"} and "__pycache__" not in path.parts:
            (source / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, source / path)
    app = QApplication([])
    if not logo().pixmap(128, 128).save("Windfall.ico"):
        raise RuntimeError("Could not save icon.")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--distpath",
            dist,
            "--windowed",
            "--onedir",
            "--name",
            "Windfall",
            "--icon",
            "Windfall.ico",
            "--collect-submodules",
            "comtypes.gen",
            "--collect-binaries",
            "uiautomation",
            "--collect-binaries",
            "sherpa_onnx",
            "--add-data",
            "windfall/freefall/LICENSE;windfall/freefall",
            "--add-data",
            f"{source};source",
            *native,
            "--exclude-module",
            "PySide6.QtQml",
            "--exclude-module",
            "PySide6.QtQuick",
            "--log-level",
            "WARN",
            "start.py",
        ],
        check=True,
    )
    shutil.copyfile("README.md", f"{dist}/Windfall/README.md")
    print(Path(f"{dist}/Windfall/Windfall.exe").resolve())
