"""Build the portable Windows folder from a prepared virtual environment."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import comtypes.client
from PySide6.QtWidgets import QApplication

from lumi import __version__
from lumi.art import logo


def release(dist):
    compiler = shutil.which("ISCC.exe")
    if not compiler:
        for root in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles"):
            folder = Path(os.environ[root])
            if root == "LOCALAPPDATA":
                folder /= "Programs"
            candidate = folder / "Inno Setup 6/ISCC.exe"
            if candidate.is_file():
                compiler = str(candidate)
                break
    if not compiler:
        raise SystemExit("Install Inno Setup 6 to build LumiSetup.exe.")
    archive = Path(shutil.make_archive(str(dist / "Lumi-windows-x64"), "zip", dist, "Lumi"))
    subprocess.run([compiler, "/Qp", f"/DAppVersion={__version__}", f"/DDistDir={dist}",
                    "installer/lumi.iss"], check=True)
    sums = []
    for artifact in (archive, dist / "LumiSetup.exe"):
        with artifact.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        sums.append(f"{digest}  {artifact.name}\n")
    (dist / "SHA256SUMS.txt").write_text("".join(sums), encoding="ascii", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--installer", action="store_true", help="also build the ZIP, setup and checksums")
    args = parser.parse_args()
    os.chdir(Path(__file__).parent)
    dist = os.environ.get("LUMI_DIST", "dist")  # build beside a running copy if needed
    comtypes.client.GetModule("UIAutomationCore.dll")
    native = []
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo.exe")
    if Path(cargo).exists():
        Path("lumi/bin").mkdir(exist_ok=True)
        for kind in ("hooks", "fast"):
            crate = Path("native") / kind
            subprocess.run([cargo, "build", "--release", "--quiet"], cwd=crate, check=True)
            dll = Path("lumi/bin") / f"lumi_{kind}.dll"
            shutil.copyfile(crate / "target" / "release" / dll.name, dll)
            native.extend(["--add-data", f"{dll};lumi/bin"])
    else:
        print("cargo not found: building with Python input hooks and image processing")
    subprocess.run([sys.executable, "-m", "pytest", "-q"], check=True)
    # A read-only copy of the source, so Lumi can answer questions about itself.
    source = Path("build/source")
    shutil.rmtree(source, ignore_errors=True)
    for path in [*Path("lumi").rglob("*"), Path("README.md")]:
        if path.is_file() and path.suffix in {".py", ".md", ".rs", ".toml", ".txt"} and "__pycache__" not in path.parts:
            (source / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, source / path)
    app = QApplication([])
    if not logo().pixmap(128, 128).save("Lumi.ico"):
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
            "Lumi",
            "--icon",
            "Lumi.ico",
            "--collect-submodules",
            "comtypes.gen",
            "--collect-binaries",
            "uiautomation",
            "--collect-binaries",
            "sherpa_onnx",
            "--add-data",
            "lumi/freefall/LICENSE;lumi/freefall",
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
    shutil.copyfile("README.md", f"{dist}/Lumi/README.md")
    shutil.copyfile("LICENSE", f"{dist}/Lumi/LICENSE")
    Path(dist, "Lumi", "VERSION").write_text(__version__, encoding="ascii")
    print(Path(f"{dist}/Lumi/Lumi.exe").resolve())
    if args.installer:
        release(Path(dist).resolve())
