#!/usr/bin/env bash
set -euo pipefail

repo=Nahida4479/Silver-Palace-Polish-Translation
bin="$HOME/.local/bin"
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
service=silver-palace-pl.service
mkdir -p "$bin" "$units"
tmp=$(mktemp -d "$bin/.silver-palace.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"

# Wydania tłumaczeń i aplikacji są publikowane osobno.
tag=$(curl -fsSL "https://api.github.com/repos/$repo/releases?per_page=100" |
    python3 -c '
import json, sys
for release in json.load(sys.stdin):
    names = {asset["name"] for asset in release["assets"]}
    if not release["prerelease"] and not release["draft"] and {"Spolszczenie-linux", "SHA256SUMS"} <= names:
        print(release["tag_name"])
        break
else:
    sys.exit("Nie znaleziono wydania aplikacji dla Linuksa.")
')
for file in Spolszczenie-linux SHA256SUMS; do
    curl -fsSL "https://github.com/$repo/releases/download/$tag/$file" -o "$file"
done
grep '  Spolszczenie-linux$' SHA256SUMS | sha256sum -c -
chmod 755 Spolszczenie-linux
mv -f Spolszczenie-linux "$bin/Spolszczenie-linux"

cat > "$units/$service" <<'UNIT'
[Unit]
Description=Silver Palace – polskie napisy
PartOf=graphical-session.target

[Service]
ExecStart=%h/.local/bin/Spolszczenie-linux --auto-subtitles
Restart=on-failure
RestartSec=10

[Install]
WantedBy=graphical-session.target
UNIT
systemctl --user daemon-reload
systemctl --user enable "$service"
systemctl --user restart "$service"
