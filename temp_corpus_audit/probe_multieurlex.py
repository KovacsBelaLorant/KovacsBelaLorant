#!/usr/bin/env python3
import io
import json
import tarfile
import urllib.request

URL = "https://zenodo.org/api/records/5363165/files/multi_eurlex.tar.gz/content"
req = urllib.request.Request(URL, headers={"User-Agent": "corpus-audit/1.0"})
with urllib.request.urlopen(req, timeout=300) as resp:
    print("status", resp.status)
    print("final", resp.geturl())
    print("content-length", resp.headers.get("Content-Length"))
    print("content-type", resp.headers.get("Content-Type"))
    tf = tarfile.open(fileobj=resp, mode="r|gz")
    shown = 0
    hu_shown = 0
    for member in tf:
        print(f"MEMBER\t{member.name}\t{member.size}\t{member.type!r}")
        shown += 1
        low = member.name.lower()
        if member.isfile() and ("/hu" in low or "hu." in low or "hungarian" in low):
            f = tf.extractfile(member)
            if f is not None:
                raw = f.read(min(member.size, 8192))
                print("HU_PREFIX_BEGIN", member.name)
                try:
                    print(raw.decode("utf-8", errors="strict"))
                except UnicodeDecodeError as e:
                    print("UTF8_FAIL", repr(e))
                    print(raw.decode("utf-8", errors="replace"))
                print("HU_PREFIX_END", member.name)
                hu_shown += 1
        if shown >= 400 or hu_shown >= 6:
            break
    print("shown", shown, "hu_shown", hu_shown)
