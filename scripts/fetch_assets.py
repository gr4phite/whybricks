#!/usr/bin/env python3
"""Downloads the third-party files that Whybricks ships with but does not commit.

Everything is pinned to an exact version or commit and verified by hash, then
unpacked to whybricks/resources/vendor.
"""

import base64
import hashlib
import io
import json
import re
import shutil
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "whybricks" / "resources" / "vendor"
LOCK = Path(__file__).with_name("assets.lock.json")

NPM = "https://registry.npmjs.org"
CODE = "https://raw.githubusercontent.com/pybricks/pybricks-code/ea9af98d1fd0a842ed76d3a7f83767f363bc1b17"
FIRMWARE = (
    "https://raw.githubusercontent.com/pybricks/pybricks-micropython/c860b6a00301fb7c6ecd429da11dcb5a6c557c7a"
)

HUBS = ("cityhub", "essentialhub", "ev3brick", "inventorhub", "movehub", "primehub", "technichub")
BOOTLOADER = f"{CODE}/src/firmware/bootloaderInstructions/assets"
OFFICIAL = f"{CODE}/src/firmware/assets"

FILES = {
    "firmware/mboot.bin": f"{FIRMWARE}/bricks/primehub_f4/mboot.bin",
    "official/prime.bin": f"{OFFICIAL}/prime-v1.3.00.0000-e8c274a.bin",
    "official/essential.bin": f"{OFFICIAL}/essential-v1.0.00.0071-191f3ad.bin",
    "official/ev3-home.bin": f"{OFFICIAL}/EV3_Firmware_V1.09H.bin",
    "official/ev3-education.bin": f"{OFFICIAL}/ev3_firmware_v1.09e.bin",
    "official/ev3-makecode.bin": f"{OFFICIAL}/ev3-image-1.10e.bin",
    "official/COPYING.md": f"{OFFICIAL}/COPYING.md",
    "licenses/pybricks-code.txt": f"{CODE}/LICENSE",
}
for name in [f"bootloader-{h}" for h in HUBS] + [
    f"recover-{h}" for h in ("cityhub", "movehub", "technichub")
]:
    FILES[f"video/{name}.mp4"] = f"{BOOTLOADER}/{name}-540.mp4"
    FILES[f"video/{name}.vtt"] = f"{BOOTLOADER}/{name}-metadata.vtt"

# package tarball -> {file in package: destination}; a trailing slash copies a tree
PACKAGES = {
    f"{NPM}/@pybricks/firmware/-/firmware-4.1.3.tgz": {
        "build/": "firmware/",
        "LICENSE": "licenses/pybricks-firmware.txt",
    },
    f"{NPM}/@pybricks/ide-docs/-/ide-docs-4.1.1.tgz": {
        "html/": "docs/",
        "LICENSE": "licenses/pybricks-ide-docs.txt",
    },
    f"{NPM}/@pybricks/images/-/images-1.4.0.tgz": {
        "./": "images/",
        "LICENSE": "licenses/pybricks-images.txt",
    },
    f"{NPM}/@pybricks/jedi/-/jedi-4.1.1.tgz": {
        "./": "jedi/",
        "LICENSE": "licenses/pybricks-jedi.txt",
    },
    f"{NPM}/@blueprintjs/icons/-/icons-5.10.0.tgz": {
        "lib/esm/generated/16px/paths/": "icons/",
        "LICENSE": "licenses/blueprintjs-icons.txt",
    },
}

KEEP = {
    "firmware/": re.compile(r"\.zip$"),
    "images/": re.compile(r"^hub-.*\.png$"),
    "jedi/": re.compile(r"^pybricks(_jedi)?-.*\.whl$"),
    "icons/": re.compile(r"\.js$"),
}


def download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


def main() -> None:
    update = "--update-lock" in sys.argv
    lock = {} if update else json.loads(LOCK.read_text())
    staging = VENDOR.with_name("vendor.tmp")
    shutil.rmtree(staging, ignore_errors=True)
    icons = {}

    def fetch(url: str) -> bytes:
        print("fetching", url.rsplit("/", 1)[-1], flush=True)
        data = download(url)
        digest = base64.b64encode(hashlib.sha256(data).digest()).decode()
        if update:
            lock[url] = digest
        elif lock.get(url) != digest:
            sys.exit(f"hash mismatch for {url}: got {digest}, expected {lock.get(url)}")
        return data

    def store(dest: str, data: bytes) -> None:
        path = (staging / dest).resolve()
        if not path.is_relative_to(staging.resolve()):
            sys.exit(f"refusing to write outside of {staging}: {dest}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def unpack(dest: str, name: str, data: bytes) -> None:
        if dest in KEEP and not KEEP[dest].search(name):
            return
        if dest == "icons/":
            icons[name.removesuffix(".js")] = re.findall(r'"([^"]+)"', data.decode().split("//")[0])
        elif dest == "jedi/":
            with zipfile.ZipFile(io.BytesIO(data)) as wheel:
                for member in wheel.namelist():
                    if not member.endswith("/"):
                        store(dest + member, wheel.read(member))
        else:
            store(dest + name, data)

    for dest, url in FILES.items():
        store(dest, fetch(url))

    for url, mapping in PACKAGES.items():
        with tarfile.open(fileobj=io.BytesIO(fetch(url))) as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                name = member.name.split("/", 1)[1]
                data = tar.extractfile(member).read()
                for source, dest in mapping.items():
                    if source == name:
                        store(dest, data)
                    elif source == "./" and "/" not in name:
                        unpack(dest, name, data)
                    elif source.endswith("/") and name.startswith(source):
                        unpack(dest, name.removeprefix(source), data)

    store("icons.json", json.dumps(icons).encode())

    if update:
        LOCK.write_text(json.dumps(lock, indent=4) + "\n")

    shutil.rmtree(VENDOR, ignore_errors=True)
    staging.rename(VENDOR)
    print("done:", VENDOR)


if __name__ == "__main__":
    main()
