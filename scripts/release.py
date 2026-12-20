"""Buduje aplikację (Linux + Windows) do dist/release/ z wersją w nazwie i sumami SHA256.

python -m scripts.release            # następna wersja po ostatnim tagu app-vX.Y.Z (pierwsza: 1.0.5)
python -m scripts.release 1.0.7      # wersja wskazana ręcznie

Windows buduje się tylko w Pythonie dla Windowsa: natywnie albo przez Wine (WINE_PYTHON=ścieżka/do/python.exe;
bez tego szukamy go w ~/.wine). Gdy go brak, ten system jest pomijany - gotowy plik da workflow "Build" na GitHubie.
"""
import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dist" / "release"
FIRST = (1, 0, 5)


def next_version():
    tags = subprocess.run(["git", "tag", "--list", "app-v*"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    found = [tuple(map(int, m.groups())) for t in tags if (m := re.fullmatch(r"app-v(\d+)\.(\d+)\.(\d+)", t))]
    major, minor, patch = max(found) if found else (1, 0, 4)
    return ".".join(map(str, max(FIRST, (major, minor, patch + 1))))


def wine_python():
    import os
    if os.environ.get("WINE_PYTHON"):
        return Path(os.environ["WINE_PYTHON"])
    return next((Path.home() / ".wine" / "drive_c").rglob("python.exe"), None) if (Path.home() / ".wine").exists() else None


def build(command, built, name):
    subprocess.run([*command, "-m", "scripts.build_app"], cwd=ROOT, check=True)
    shutil.copy2(built, OUT / name)
    return OUT / name


def main():
    version = sys.argv[1].lstrip("v") if len(sys.argv) > 1 else next_version()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), "wersja musi mieć postać X.Y.Z"
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    files, skipped = [], []
    if sys.platform == "win32":
        files.append(build([sys.executable], ROOT / "dist" / "windows" / "Spolszczenie.exe", f"Spolszczenie-{version}-windows.exe"))
        skipped.append("linux")
    else:
        files.append(build([sys.executable], ROOT / "dist" / "linux" / "Spolszczenie", f"Spolszczenie-{version}-linux"))
        py = wine_python() if shutil.which("wine") else None
        if py:
            files.append(build(["wine", str(py)], ROOT / "dist" / "windows" / "Spolszczenie.exe", f"Spolszczenie-{version}-windows.exe"))
        else:
            skipped.append("windows")
    sums = OUT / f"SHA256SUMS-{version}.txt"
    sums.write_text("".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in files), encoding="utf-8")
    print(f"\nWersja {version}, pliki w {OUT}:")
    for f in [*files, sums]:
        print(" ", f.name)
    if skipped:
        print(f"UWAGA: pominięto {', '.join(skipped)} (brak Pythona dla tego systemu); weź go z workflow 'Build' na GitHubie.")
    print(f"\nWydanie (z katalogu repo):\ngh release create app-v{version} dist/release/* --title 'Aplikacja app-v{version}'")


if __name__ == "__main__":
    from common.console import utf8_output
    utf8_output()
    main()
