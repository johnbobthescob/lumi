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
    subprocess.run([sys.executable, "-m", "pytest", "-q"], check=True)
    comtypes.client.GetModule("UIAutomationCore.dll")
    native = []
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo.exe")
    if Path(cargo).exists():
        # The Rust input hooks; without them Windfall falls back to Python hooks.
        subprocess.run([cargo, "build", "--release", "--quiet"], cwd="native/hooks", check=True)
        Path("windfall/bin").mkdir(exist_ok=True)
        shutil.copyfile("native/hooks/target/release/windfall_hooks.dll", "windfall/bin/windfall_hooks.dll")
        native = ["--add-data", "windfall/bin/windfall_hooks.dll;windfall/bin"]
    else:
        print("cargo not found: building without the Rust input hooks")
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
