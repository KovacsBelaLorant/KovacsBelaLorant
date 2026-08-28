#!/usr/bin/env python3
import csv
import hashlib
import io
import json
import shutil
import statistics
import sys
import time
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

from audit_common import JsonlGzipWriter, Metrics, sha256_file, write_json

ARCHIVE_URL = "https://dataverse.nl/api/access/dataset/:persistentId/versions/1.0?persistentId=doi:10.34894/HE6NAQ"
API_URL = "https://dataverse.nl/api/datasets/:persistentId/versions/1.0?persistentId=doi:10.34894/HE6NAQ"
UA = {"User-Agent": "corpus-audit/1.0"}


def download(url, path):
    h = hashlib.sha256(); size = 0
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=600) as r, open(path, "wb") as out:
        headers = dict(r.headers.items())
        while True:
            b = r.read(8 * 1024 * 1024)
            if not b:
                break
            out.write(b); h.update(b); size += len(b)
    return size, h.hexdigest(), headers


def fetch_json(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=300) as r:
        raw = r.read()
    return json.loads(raw.decode("utf-8", errors="strict")), len(raw), hashlib.sha256(raw).hexdigest()


def reconstruct(inv, anomaly):
    if not inv:
        return ""
    positions = {}; maxpos = -1
    for word, poslist in inv.items():
        for p in poslist:
            p = int(p)
            if p in positions:
                anomaly["dupla_absztrakt_pozicio"] += 1
            positions[p] = word; maxpos = max(maxpos, p)
    if maxpos < 0:
        return ""
    anomaly["hianyzo_absztrakt_pozicio"] += sum(1 for i in range(maxpos + 1) if i not in positions)
    return " ".join(positions.get(i, "") for i in range(maxpos + 1))


def find_review_dirs(root):
    dirs = []
    for p in root.rglob("metadata.json"):
        d = p.parent
        if (d / "labels.csv").exists() and list(d.glob("works_*.zip")):
            dirs.append(d)
    return sorted(set(dirs), key=lambda p: p.name.lower())


def load_labels(path, encoding_report):
    raw = path.read_bytes(); bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8", errors="strict"); encoding_report["fajlok_utf8_strict"] += 1
    if bom:
        encoding_report["utf8_bom_fajlok"] += 1; text = text[1:]
    reader = csv.DictReader(io.StringIO(text, newline=""))
    labels = {}; order = []; duplicates = 0
    for row in reader:
        oid = (row.get("openalex_id") or "").lower()
        if oid in labels:
            duplicates += 1
        labels[oid] = int(row["label_included"]); order.append(oid)
    return labels, order, duplicates


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "out/synergy"); out.mkdir(parents=True, exist_ok=True)
    work = Path("work_synergy")
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()

    api, api_size, api_sha = fetch_json(API_URL)
    source_manifest = []
    for f in api["data"]["files"]:
        df = f.get("dataFile", {})
        source_manifest.append({"id": df.get("id"), "filename": df.get("filename"),
                                "directoryLabel": f.get("directoryLabel"), "filesize": df.get("filesize"),
                                "checksum": df.get("checksum")})
    source_manifest.sort(key=lambda x: ((x.get("directoryLabel") or ""), (x.get("filename") or "")))
    manifest_bytes = (json.dumps(source_manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    (out / "synergy_source_manifest.json").write_bytes(manifest_bytes)

    archive = work / "synergy_v1_dataverse.zip"
    archive_size, archive_sha, archive_headers = download(ARCHIVE_URL, archive)
    extract_root = work / "extract"; extract_root.mkdir()
    with zipfile.ZipFile(archive) as z:
        bad = z.testzip()
        if bad is not None:
            raise RuntimeError(f"ZIP CRC hiba: {bad}")
        z.extractall(extract_root)
        zip_members = [{"nev": i.filename, "meret": i.file_size, "crc32": f"{i.CRC:08x}"}
                       for i in z.infolist() if not i.is_dir()]

    review_dirs = find_review_dirs(extract_root)
    encoding = {"deklaracio": "ZIP-be ágyazott JSON és CSV; nincs fájlszintű kódolás-deklaráció",
                "fajlok_utf8_strict": 0, "utf8_bom_fajlok": 0}
    anomaly = Counter(); overall = Metrics(); review_reports = []; seen_global = set()
    started = time.monotonic()
    safe_writer = JsonlGzipWriter(out / "synergy_cim_es_cimke_szoveg_nelkul.jsonl.gz")

    for d in review_dirs:
        labels, label_order, dup_labels = load_labels(d / "labels.csv", encoding)
        anomaly["duplikalt_label_id"] += dup_labels
        metrics = Metrics(); found_ids = set(); duplicate_works = 0; unknown_work_ids = 0
        for wz in sorted(d.glob("works_*.zip"), key=lambda p: p.name):
            with zipfile.ZipFile(wz) as z:
                bad = z.testzip()
                if bad is not None:
                    raise RuntimeError(f"Belső ZIP CRC hiba {wz}: {bad}")
                for member in sorted(z.namelist()):
                    raw = z.read(member); text = raw.decode("utf-8", errors="strict")
                    encoding["fajlok_utf8_strict"] += 1
                    for w in json.loads(text):
                        oid = str(w.get("id") or "").lower()
                        if oid in found_ids:
                            duplicate_works += 1
                        found_ids.add(oid)
                        if oid not in labels:
                            unknown_work_ids += 1; continue
                        abstract = reconstruct(w.get("abstract_inverted_index"), anomaly)
                        rec = {"id": str(w.get("id") or ""),
                               "cim": w.get("title") if isinstance(w.get("title"), str) else "",
                               "szoveg": abstract,
                               "cimkek": ["include" if labels[oid] == 1 else "exclude"],
                               "cimke_eredet": "ember", "forras": f"SYNERGY v1.0/{d.name}"}
                        metrics.add(rec); overall.add(rec)
                        safe_writer.write({**rec, "szoveg": ""})
                        if oid in seen_global:
                            anomaly["reviewk_kozott_ismetelt_openalex_id"] += 1
                        seen_global.add(oid)
        missing = [x for x in label_order if x not in found_ids]
        m = metrics.finish(); included = sum(labels.values()); total = len(labels)
        m.update({"attekintes": d.name, "label_csv_rekord": total, "include_rekord": included,
                  "exclude_rekord": total - included,
                  "include_rekord_szazalek": (included / total * 100) if total else None,
                  "works_adatban_talalt_egyedi_id": len(found_ids), "labelshez_hianyzo_work": len(missing),
                  "worksben_ismeretlen_id": unknown_work_ids, "works_duplikalt_id": duplicate_works})
        review_reports.append(m)
    safe_writer.close(); reconstruction_seconds = time.monotonic() - started

    rates = [r["include_rekord_szazalek"] for r in review_reports if r["include_rekord_szazalek"] is not None]
    output_files = []
    for p in sorted(out.glob("*.jsonl.gz")):
        sz, sh = sha256_file(p); output_files.append({"fajl": p.name, "meret": sz, "sha256": sh})
    report = {
        "korpusz": "SYNERGY v1.0", "szelet": "A 26 áttekintés teljes rekordhalmaza; nincs mintavétel.",
        "forras": {"url": ARCHIVE_URL, "api_url": API_URL, "archive_meret_bajt": archive_size,
                    "archive_sha256": archive_sha, "http_headers": archive_headers,
                    "dataverse_fajl_db": len(source_manifest),
                    "dataverse_fajlok_osszmeret_bajt": sum((x.get("filesize") or 0) for x in source_manifest),
                    "forrasmanifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                    "api_valasz_meret_bajt": api_size, "api_valasz_sha256": api_sha,
                    "zip_tagok_db": len(zip_members)},
        "kivonatok": {"beepitve": True, "forma": "OpenAlex abstract_inverted_index a works_*.zip fájlokban",
                       "openalex_ujraepites_szukseges": False,
                       "helyi_rekonstrukcio_masodperc": reconstruction_seconds,
                       "kiadasi_korlatozas": "A synergy-dataset CLI jogi figyelmeztetése szerint a rekonstruált absztrakt nem publikálható újra plaintextként. Emiatt csak cím+címke biztonsági fájl készült üres szoveg mezővel; ez NEM teljesíti a kért SYNERGY JSONL-t."},
        "cimke_eredet": "A review-k szerzőinek emberi include/exclude döntései.",
        "kodolas": encoding, "attekintesek_db": len(review_reports), "ossz": overall.finish(),
        "attekintesek": review_reports,
        "include_arany_attekintesenkent_szoras_szazalekpont": {
            "populacios": statistics.pstdev(rates) if rates else None,
            "mintas": statistics.stdev(rates) if len(rates) > 1 else None},
        "gyanus": dict(anomaly), "output_fajlok": output_files}
    write_json(out / "synergy_audit.json", report)
    print(json.dumps({"status": "ok", "reviews": len(review_reports), "records": overall.n,
                      "archive_sha256": archive_sha}, ensure_ascii=False))


if __name__ == "__main__":
    main()
