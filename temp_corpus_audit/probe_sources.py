#!/usr/bin/env python3
import gzip
import hashlib
import io
import json
import os
import sys
import urllib.request

URLS = {
    "dnb_main": "https://data.dnb.de/opendata/dnb-all_lds.jsonld.gz",
    "dnb_prov": "https://data.dnb.de/opendata/dnb-all_ldsprov.jsonld.gz",
    "multieurlex_record": "https://zenodo.org/api/records/5363165",
    "synergy_v1": "https://dataverse.nl/api/datasets/:persistentId/versions/1.0?persistentId=doi:10.34894/HE6NAQ",
}


def request(url, method="GET", headers=None, timeout=120):
    req = urllib.request.Request(url, method=method, headers=headers or {"User-Agent": "corpus-audit/1.0"})
    return urllib.request.urlopen(req, timeout=timeout)


def show_head(name, url):
    try:
        with request(url, method="HEAD") as r:
            print(f"HEAD {name} status={r.status} final={r.geturl()}")
            for k, v in r.headers.items():
                if k.lower() in {"content-length", "content-type", "content-encoding", "etag", "last-modified", "accept-ranges", "content-disposition"}:
                    print(f"  {k}: {v}")
    except Exception as e:
        print(f"HEAD_ERROR {name}: {type(e).__name__}: {e}")


def gzip_prefix(name, url, compressed_bytes=16 * 1024 * 1024, decompressed_bytes=2 * 1024 * 1024):
    print(f"\nPREFIX {name}")
    headers = {"User-Agent": "corpus-audit/1.0", "Range": f"bytes=0-{compressed_bytes-1}"}
    try:
        with request(url, headers=headers, timeout=180) as r:
            print(f"status={r.status} final={r.geturl()} content-range={r.headers.get('Content-Range')} content-length={r.headers.get('Content-Length')}")
            raw = r.read(compressed_bytes)
        print(f"compressed_read={len(raw)} sha256_prefix={hashlib.sha256(raw).hexdigest()} magic={raw[:16].hex()}")
        with gzip.GzipFile(fileobj=io.BytesIO(raw), mode="rb") as gz:
            dec = gz.read(decompressed_bytes)
        print(f"decompressed_read={len(dec)}")
        try:
            text = dec.decode("utf-8", errors="strict")
            print("utf8_strict=OK replacement_chars=0")
        except UnicodeDecodeError as e:
            print(f"utf8_strict=FAIL {e}")
            text = dec.decode("utf-8", errors="replace")
            print(f"replacement_chars={text.count(chr(0xfffd))}")
        print("TEXT_BEGIN")
        print(text[:12000])
        print("TEXT_END")
    except Exception as e:
        print(f"PREFIX_ERROR {name}: {type(e).__name__}: {e}")


def json_api(name, url):
    print(f"\nJSON_API {name}")
    try:
        with request(url, timeout=180) as r:
            raw = r.read()
            print(f"status={r.status} bytes={len(raw)} content-type={r.headers.get('Content-Type')} final={r.geturl()} sha256={hashlib.sha256(raw).hexdigest()}")
        data = json.loads(raw.decode("utf-8", errors="strict"))
        if name == "multieurlex_record":
            files = data.get("files", [])
            print(f"files={len(files)}")
            for f in files:
                print(json.dumps({"key": f.get("key"), "size": f.get("size"), "checksum": f.get("checksum"), "links": f.get("links")}, ensure_ascii=False))
        elif name == "synergy_v1":
            files = data.get("data", {}).get("files", [])
            total = sum((f.get("dataFile") or {}).get("filesize") or 0 for f in files)
            print(f"files={len(files)} total_size={total}")
            for f in files[:20]:
                df = f.get("dataFile") or {}
                print(json.dumps({"id": df.get("id"), "name": df.get("filename"), "size": df.get("filesize"), "checksum": df.get("checksum"), "directory": f.get("directoryLabel")}, ensure_ascii=False))
        else:
            print(json.dumps(data, ensure_ascii=False)[:20000])
    except Exception as e:
        print(f"JSON_ERROR {name}: {type(e).__name__}: {e}")


def main():
    print(sys.version)
    print(f"cwd={os.getcwd()}")
    for name, url in URLS.items():
        show_head(name, url)
    gzip_prefix("dnb_main", URLS["dnb_main"])
    gzip_prefix("dnb_prov", URLS["dnb_prov"])
    json_api("multieurlex_record", URLS["multieurlex_record"])
    json_api("synergy_v1", URLS["synergy_v1"])


if __name__ == "__main__":
    main()
