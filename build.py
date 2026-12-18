"""Build the portable Windows folder from a prepared virtual environment."""

import argparse
import getpass
import hashlib
import io
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import comtypes.client
from PySide6.QtWidgets import QApplication

from lumi import __version__
from lumi.art import logo


def cargo_env(repo_root, env=None):
    """Return an env dict with --remap-path-prefix flags in CARGO_ENCODED_RUSTFLAGS."""
    merged = dict(os.environ if env is None else env)
    home = Path(merged.get("USERPROFILE") or Path.home()).resolve()
    cargo_home = Path(merged.get("CARGO_HOME") or (home / ".cargo")).resolve()
    registry = cargo_home / "registry" / "src"
    root = Path(repo_root).resolve()
    # rustc applies the last matching --remap-path-prefix, so broader prefixes go first.
    prefixes = [
        (home, "/home"),
        (cargo_home, "/cargo"),
        (registry, "/cargo/registry/src"),
        (root, "/src"),
    ]
    flags = [f"--remap-path-prefix={src}={dst}" for src, dst in prefixes]
    encoded = merged.get("CARGO_ENCODED_RUSTFLAGS", "")
    legacy = merged.pop("RUSTFLAGS", "")
    existing = [f for f in encoded.split("\x1f") if f] if encoded else legacy.split()
    merged["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join([*existing, *flags])
    return merged


def _byte_pattern(text, encoding):
    parts = []
    for ch in text:
        variants = {ch.encode(encoding), ch.lower().encode(encoding), ch.upper().encode(encoding)}
        if len(variants) == 1:
            parts.append(re.escape(next(iter(variants))))
        else:
            parts.append(b"(?:" + b"|".join(re.escape(v) for v in sorted(variants)) + b")")
    return re.compile(b"".join(parts))


def _scan_bytes(label, data, checks, offenders):
    hits = [name for name, pat in checks if pat.search(data)]
    if hits:
        offenders.append((label, hits))


def _scan_zip_stream(label, stream, checks, offenders):
    try:
        zf = zipfile.ZipFile(stream)
    except zipfile.BadZipFile:
        return
    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            member_label = f"{label}!{info.filename}"
            data = zf.read(info)
            _scan_bytes(member_label, data, checks, offenders)
            if info.filename.lower().endswith(".zip") or data[:4] == b"PK\x03\x04":
                _scan_zip_stream(member_label, io.BytesIO(data), checks, offenders)


def _scan_pyinstaller(label, path, checks, offenders):
    from PyInstaller.archive import readers

    try:
        archive = readers.CArchiveReader(str(path))
    except (readers.ArchiveReadError, readers.NotAnArchiveError, OSError, struct.error, ValueError):
        return
    for name, (_, _, _, _, typecode) in sorted(archive.toc.items()):
        entry_label = f"{label}!{name}"
        if typecode == readers.PKG_ITEM_PYZ:
            pyz = archive.open_embedded_archive(name)
            for mod in sorted(pyz.toc):
                blob = pyz.extract(mod, raw=True)
                if blob:
                    _scan_bytes(f"{entry_label}/{mod}", blob, checks, offenders)
        else:
            blob = archive.extract(name)
            _scan_bytes(entry_label, blob, checks, offenders)
            if name.lower().endswith(".zip") or blob[:4] == b"PK\x03\x04":
                _scan_zip_stream(entry_label, io.BytesIO(blob), checks, offenders)


def scan_leaks(root, username=None, home=None, computer=None):
    """Return [(rel_path, [matches])] for files containing builder identity or path bytes."""
    root = Path(root)
    if username is None:
        username = os.environ.get("USERNAME") or getpass.getuser()
    if home is None:
        home = os.environ.get("USERPROFILE") or str(Path.home())
    if computer is None:
        computer = os.environ.get("COMPUTERNAME") or socket.gethostname()
    raw_needles = []
    for candidate in (username, home, home.replace("\\", "/") if home else "", computer):
        if candidate and candidate not in raw_needles:
            raw_needles.append(candidate)
    checks = [
        (f"{needle} ({enc})", _byte_pattern(needle, enc))
        for needle in raw_needles
        for enc in ("utf-8", "utf-16-le")
    ]
    paths = [root] if root.is_file() else [p for p in sorted(root.rglob("*")) if p.is_file()]
    offenders = []
    for path in paths:
        label = path.name if root.is_file() else path.relative_to(root).as_posix()
        data = path.read_bytes()
        _scan_bytes(label, data, checks, offenders)
        if path.suffix.lower() == ".zip" or data[:4] == b"PK\x03\x04":
            _scan_zip_stream(label, io.BytesIO(data), checks, offenders)
        if b"MEI\014\013\012\013\016" in data:
            _scan_pyinstaller(label, path, checks, offenders)
    return offenders


def verify_clean_dist(root):
    offenders = scan_leaks(root)
    if offenders:
        details = "\n".join(f"  - {rel}: {', '.join(hits)}" for rel, hits in offenders)
        raise SystemExit(f"Build scan failed: builder identity or path found in {root}:\n{details}")
    print(f"Build leak scan passed: {root}")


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
    setup = dist / "LumiSetup.exe"
    for artifact in (archive, setup):
        verify_clean_dist(artifact)
    sums = []
    for artifact in (archive, setup):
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
        rust_env = cargo_env(Path.cwd())
        for kind in ("hooks", "fast"):
            crate = Path("native") / kind
            subprocess.run([cargo, "build", "--release", "--quiet"], cwd=crate, env=rust_env, check=True)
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
    verify_clean_dist(Path(dist) / "Lumi")
    print(Path(f"{dist}/Lumi/Lumi.exe").resolve())
    if args.installer:
        release(Path(dist).resolve())
