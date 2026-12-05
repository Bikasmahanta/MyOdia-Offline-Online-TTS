#!/usr/bin/env python3
"""Download the Indic Tiny TTS Odia model + code (no safetensors), resumable."""
import json
import os
import subprocess
import sys
import urllib.request

REPO = "sulabhkatiyar/indic-tiny-tts-odia"
API = f"https://huggingface.co/api/models/{REPO}/tree/main?recursive=true"
RESOLVE = f"https://huggingface.co/{REPO}/resolve/main/"
DEST = os.path.dirname(os.path.abspath(__file__))


def keep(path: str) -> bool:
    if path.endswith(".safetensors") or path.startswith("assets/") or "__pycache__" in path:
        return False
    if path == "MANIFEST.json":
        return False
    if path.endswith(".onnx"):
        return True
    if path.endswith(".json") and path.startswith("onnx/"):
        return True
    if path == "config.json":
        return True
    if path.endswith(".py") and path.startswith("indic_tiny_tts/"):
        return True
    if path.startswith("indic_tiny_tts/textnorm/_data/"):
        return True
    if path.startswith("indic_tiny_tts/textnorm/_translit/"):
        return True
    if path == "README.md":
        return False  # never overwrite the project README
    if path == "LICENSE.md":
        return True
    return False


def fetch_tree() -> list[dict]:
    for attempt in range(6):
        try:
            with urllib.request.urlopen(API, timeout=60) as r:
                return json.load(r)
        except Exception as exc:  # noqa: BLE001
            print(f"tree attempt {attempt + 1} failed: {exc}", flush=True)
    raise SystemExit("could not fetch file list")


def download(path: str, size: int) -> bool:
    out = os.path.join(DEST, path)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if os.path.exists(out) and os.path.getsize(out) == size:
        print(f"skip {path}", flush=True)
        return True
    tmp = out + ".part"
    url = RESOLVE + path
    for attempt in range(10):
        cmd = [
            "curl", "-L", "--fail", "--retry", "10", "--retry-all-errors",
            "--retry-delay", "2", "--connect-timeout", "30",
            "--speed-time", "120", "--speed-limit", "1024",
            "-C", "-", "-o", tmp, url,
        ]
        rc = subprocess.call(cmd)
        if rc == 0 and os.path.exists(tmp) and os.path.getsize(tmp) == size:
            os.replace(tmp, out)
            return True
        print(f"  retry {attempt + 1} for {path} (rc={rc})", flush=True)
    return False


def main() -> int:
    tree = fetch_tree()
    files = [x for x in tree if x.get("type") == "file" and keep(x["path"])]
    total = sum(x.get("size", 0) for x in files)
    print(f"{len(files)} files, {total / 1048576:.1f} MB", flush=True)
    failed = []
    for i, item in enumerate(files, 1):
        path, size = item["path"], item.get("size", 0)
        print(f"[{i}/{len(files)}] {path} ({size / 1048576:.2f} MB)", flush=True)
        if not download(path, size):
            failed.append(path)
    if failed:
        print("FAILED: " + ", ".join(failed), flush=True)
        return 1
    print("DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
