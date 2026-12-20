import hashlib
import io
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

VERSION = "v0.2.3"
ASSETS = {
    "linux": ("repak_cli-x86_64-unknown-linux-gnu.tar.xz", "933bdb8e26f34e8fd70ea50201efca39df041de58aa83b1cd6eb83da124a2046"),
    "win32": ("repak_cli-x86_64-pc-windows-msvc.zip", "6720d602144d75df477a99d5bedb6ea780997546afc335901d4937cafeaa73fa"),
}


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else sys.platform
    name, expected = ASSETS[target]
    url = f"https://github.com/trumank/repak/releases/download/{VERSION}/{name}"
    data = urllib.request.urlopen(url, timeout=120).read()
    if hashlib.sha256(data).hexdigest() != expected:
        sys.exit("Suma SHA256 repak się nie zgadza")
    out = Path("tools")
    out.mkdir(exist_ok=True)
    if name.endswith(".zip"):
        (out / "repak.exe").write_bytes(zipfile.ZipFile(io.BytesIO(data)).read("repak.exe"))
    else:
        member = tarfile.open(fileobj=io.BytesIO(data), mode="r:xz").extractfile(f"{name.removesuffix('.tar.xz')}/repak")
        (out / "repak").write_bytes(member.read())
        (out / "repak").chmod(0o755)
    print(f"repak {VERSION} -> {out.resolve()}")


if __name__ == "__main__":
    from common.console import utf8_output
    utf8_output()
    main()
