# Installing VMware OVF Tool

`convert-qcow2-to-ova.yml` requires `ovftool` on the control host's `PATH`.
This repository has been tested with OVF Tool 5.1.0 on Linux x86_64.

Download the **OVF Tool for Linux Zip** for version 5.1.0 from
[Broadcom's OVF Tool download page](https://developer.broadcom.com/tools/open-virtualization-format-ovf-tool/5.1.0).
Broadcom requires acceptance of its software license terms to download,
install, or use the tool. Review and accept the terms on that page before
proceeding. The commands below use Broadcom's download-page endpoint to fetch
the ZIP with `curl` and save it in `~/Downloads`:

```bash
set -euo pipefail
sudo apt install -y curl unzip

page='https://developer.broadcom.com/tools/open-virtualization-format-ovf-tool/5.1.0'
filename='VMware-ovftool-5.1.0-25410048-lin.x86_64.zip'
archive="$HOME/Downloads/$filename"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$HOME/Downloads"

curl --fail --silent --show-error --location \
    --proto '=https' --proto-redir '=https' \
    --cookie-jar "$work/cookies" \
    "$page" --output "$work/page.html"
token=$(
    python3 - "$work/page.html" << 'PY'
import re
import sys

page = open(sys.argv[1], encoding="utf-8", errors="replace").read()
match = re.search(
    r'''(?:Liferay\.authToken\s*=\s*|authToken\s*[:=]\s*)["']([^"']+)''',
    page,
)
if not match:
    raise SystemExit("Could not read Broadcom's download-page token.")
print(match.group(1))
PY
)
endpoint="${page}?p_p_id=SDK_AND_TOOL_DETAILS_INSTANCE_iwlk&p_p_lifecycle=2\
&p_p_state=normal&p_p_mode=view&p_p_resource_id=documentDownloadArtifact\
&p_p_cacheability=cacheLevelPage"
payload=$(
    python3 - "$filename" << 'PY'
import json
import sys

print(json.dumps({
    "fileName": sys.argv[1],
    "artifactId": 29848,
    "fileType": "Download",
    "source": "",
}))
PY
)
download_url=$(curl --fail --silent --show-error \
    --proto '=https' --proto-redir '=https' \
    --cookie "$work/cookies" --cookie-jar "$work/cookies" \
    --header "X-CSRF-Token: $token" \
    --header "Referer: $page" \
    --header 'Content-Type: application/json' \
    --data-binary "$payload" "$endpoint" |
    python3 -c 'import json,sys ; print((json.load(sys.stdin).get("data") or {}).get("downloadUrl", ""))')
test -n "$download_url"
python3 - "$download_url" << 'PY'
import sys
from urllib.parse import urlparse

url = urlparse(sys.argv[1])
if url.scheme != "https" or not (
    url.hostname == "broadcom.com" or (url.hostname or "").endswith(".broadcom.com")
):
    raise SystemExit("Broadcom returned an unexpected download URL.")
PY
curl --fail --silent --show-error --location \
    --proto '=https' --proto-redir '=https' \
    --output "$archive" "$download_url"
```

If Broadcom requires sign-in or changes its download endpoint, download the
ZIP through the portal in a browser and save it to `~/Downloads`. Then verify
and install the archive:

```bash
set -euo pipefail
archive="$HOME/Downloads/VMware-ovftool-5.1.0-25410048-lin.x86_64.zip"
printf '%s  %s\n' \
    '2c83970a212cc01262adb76ce3b9c52af396fad8340ff71acb749e33e86c8e33' \
    "$archive" | sha256sum --check
printf '%s  %s\n' 'ea1eb22fede461274eaff55a46318b63' "$archive" |
    md5sum --check

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
unzip -q "$archive" -d "$work/unpacked"
ovftool_bin=$(find "$work/unpacked" -type f -name ovftool -print -quit)
test -n "$ovftool_bin"

sudo install -d -m 0755 /opt/ovftool-5.1.0
sudo cp -a "$(dirname "$ovftool_bin")/." /opt/ovftool-5.1.0/
sudo chown -R root:root /opt/ovftool-5.1.0
sudo chmod 0755 /opt/ovftool-5.1.0/ovftool
sudo ln -sfn /opt/ovftool-5.1.0/ovftool /usr/local/bin/ovftool

ovftool --version
```

Broadcom publishes the MD5 shown above. The SHA-256 is pinned for the same
archive in the project's validated toolchain. Both checks must pass before
installing the ZIP. The extracted package is stored in `/opt/ovftool-5.1.0`,
and `/usr/local/bin/ovftool` makes it available to the conversion playbook.

The Broadcom page may offer newer versions. This project has not validated
those versions; update the installed tool only after checking the resulting
QCOW2-to-OVA conversion.
