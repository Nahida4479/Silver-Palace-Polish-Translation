import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    windows = sys.platform == "win32"
    target = "windows" if windows else "linux"
    repak = ROOT / "tools" / ("repak.exe" if windows else "repak")
    if not repak.exists():
        subprocess.run([sys.executable, "-m", "scripts.get_repak"], cwd=ROOT, check=True)
    assets = ROOT / "app" / "assets"
    extra = ["--add-data", f"{assets}{os.pathsep}assets"] if any(assets.glob("*")) else []
    tag = os.environ.get("GITHUB_REF_NAME", "")
    if not tag.startswith("app-v"):
        try:
            tag = subprocess.check_output(
                ["git", "describe", "--tags", "--match", "app-v*", "--abbrev=0"],
                cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
        except (OSError, subprocess.CalledProcessError):
            tag = ""
    metadata = ROOT / "build" / target / "app-version.txt"
    metadata.parent.mkdir(parents=True, exist_ok=True)
    metadata.write_text(tag, encoding="ascii")
    extra.extend(["--add-data", f"{metadata}{os.pathsep}."])
    subprocess.run(
        [
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
            "--name", "Spolszczenie",
            "--paths", str(ROOT),
            "--hidden-import", "PIL._tkinter_finder",
            "--collect-data", "rapidocr_onnxruntime",
            "--collect-binaries", "onnxruntime",
            "--hidden-import", "mss",
            *extra,
            "--add-binary", f"{repak}{os.pathsep}.",
            "--distpath", str(ROOT / "dist" / target),
            "--workpath", str(ROOT / "build" / target),
            "--specpath", str(ROOT / "build" / target),
            str(ROOT / "app" / "main.py"),
        ],
        cwd=ROOT,
        check=True,
    )


if __name__ == "__main__":
    from common.console import utf8_output
    utf8_output()
    main()
