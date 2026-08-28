#!/usr/bin/env python3
import hashlib
import json
import re
import shutil
import sys
import tarfile
import urllib.request
from collections import Counter
from pathlib import Path

from audit_common import JsonlGzipWriter, Metrics, sha256_file, write_json

URL = "https://zenodo.org/api/records/5363165/files/multi_eurlex.tar.gz/content"
API_URL = "https://zenodo.org/api/records/5363165"
UA = {"User-Agent": "corpus-audit/1.0"}
YEAR_RE = re.compile(r"^[0-9]([12][0-9]{3})")


def fetch_json(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=300) as r:
        raw = r.read()
    return json.loads(raw.decode("utf-8", errors="strict")), len(raw), hashlib.sha256(raw).hexdigest()


def download(url, path):
    sha = hashlib.sha256(); md5 = hashlib.md5(); n = 0
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=600) as r, open(path, "wb") as out:
        headers = dict(r.headers.items())
        while True:
            b = r.read(8 * 1024 * 1024)
            if not b:
                break
            out.write(b); sha.update(b); md5.update(b); n += len(b)
    return n, sha.hexdigest(), md5.hexdigest(), headers


class PartWriter:
    def __init__(self, out, prefix, max_records=10000):
        self.out = Path(out); self.prefix = prefix; self.max = max_records
        self.part = 0; self.inpart = 0; self.writer = None; self.paths = []
    def _new(self):
        if self.writer:
            self.writer.close()
        self.part += 1; self.inpart = 0
        p = self.out / f"{self.prefix}_part{self.part:02d}.jsonl.gz"
        self.paths.append(p); self.writer = JsonlGzipWriter(p)
    def write(self, rec):
        if self.writer is None or self.inpart >= self.max:
            self._new()
        self.writer.write(rec); self.inpart += 1
    def close(self):
        if self.writer:
            self.writer.close(); self.writer = None


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "out/multieurlex")
    out.mkdir(parents=True, exist_ok=True)
    work = Path("work_multieurlex")
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(); archive = work / "multi_eurlex.tar.gz"

    api, api_size, api_sha = fetch_json(API_URL)
    api_file = next((f for f in api.get("files", []) if f.get("key") == "multi_eurlex.tar.gz"), {})
    size, sha, md5, headers = download(URL, archive)

    metrics = Metrics(); split_counts = Counter(); year_counts = Counter()
    anomalies = Counter(); keys_seen = Counter(); member_info = []; ids_seen = set()
    writer = PartWriter(out, "multieurlex_hu", 10000)
    targets = {"train.jsonl": "train", "dev.jsonl": "dev", "test.jsonl": "test"}
    processed = set(); strict_lines = 0

    with tarfile.open(archive, mode="r|gz") as tf:
        for member in tf:
            member_info.append({"nev": member.name, "meret": member.size, "tipus": repr(member.type)})
            base = Path(member.name).name
            if not member.isfile() or base not in targets:
                continue
            split = targets[base]; processed.add(base)
            f = tf.extractfile(member)
            if f is None:
                raise RuntimeError(f"Nem olvasható tar-tag: {member.name}")
            for lineno, raw in enumerate(f, 1):
                line = raw.decode("utf-8", errors="strict"); strict_lines += 1
                data = json.loads(line); keys_seen.update(data.keys())
                text_map = data.get("text") or {}
                if "hu" not in text_map or text_map.get("hu") is None:
                    continue
                celex = str(data.get("celex_id") or "")
                text = text_map.get("hu")
                if not isinstance(text, str):
                    anomalies["nem_sztring_hu_szoveg"] += 1; continue
                ev = data.get("eurovoc_concepts") or {}
                if "all_levels" not in ev:
                    raise RuntimeError(f"Nincs all_levels címke: {member.name}:{lineno}; kulcsok={list(ev)}")
                labels = [str(x) for x in ev["all_levels"]]
                rec = {"id": celex, "cim": "", "szoveg": text, "cimkek": labels,
                       "cimke_eredet": "ismeretlen", "forras": f"MultiEURLEX/hu/{split}"}
                writer.write(rec); metrics.add(rec); split_counts[split] += 1
                if celex in ids_seen:
                    anomalies["duplikalt_celex_id"] += 1
                ids_seen.add(celex)
                m = YEAR_RE.match(celex)
                if m:
                    year_counts[int(m.group(1))] += 1
                else:
                    anomalies["ev_nem_nyerheto_ki_celexbol"] += 1
    writer.close()

    output = []
    for p in writer.paths:
        s, h = sha256_file(p)
        output.append({"fajl": p.name, "meret": s, "sha256": h, "100MB_alatt": s < 100_000_000})
    report = {
        "korpusz": "MultiEURLEX magyar teljes szöveg",
        "szelet": "A train.jsonl, dev.jsonl és test.jsonl minden olyan rekordja, amelyben a text.hu mező nem null; az eredeti EuroVoc címkék az eurovoc_concepts.all_levels mezőből.",
        "forras": {"url": URL, "api_url": API_URL, "meret_bajt": size, "sha256": sha,
                    "md5_szamitott": md5, "zenodo_checksum": api_file.get("checksum"),
                    "zenodo_meret_bajt": api_file.get("size"), "http_headers": headers,
                    "api_valasz_meret": api_size, "api_valasz_sha256": api_sha, "tar_tagok": member_info},
        "kodolas": {"deklaracio": "A tar.gz és a JSONL nem tartalmaz külön karakterkódolási deklarációt; JSON-nál UTF-8 az elvárt kódolás.",
                     "tenyleges": "Minden feldolgozott JSONL-sor szigorú UTF-8 dekódoláson ment át.",
                     "szigoruan_dekodolt_sor": strict_lines},
        "cimke_eredet": {"ertek": "ismeretlen",
            "indok": "A korpusz Publications Office EuroVoc-címkéket közöl, de nincs rekordonkénti proveniencia a kézi és a JEX-szel támogatott félautomatikus indexelés elkülönítésére."},
        "split_rekord": dict(split_counts),
        "evszam_rekord": {str(k): v for k, v in sorted(year_counts.items())},
        "adatlelet": metrics.finish(), "forras_rekordkulcsok_elofordulasa": dict(keys_seen),
        "feldolgozott_tagok": sorted(processed), "gyanus": dict(anomalies), "output_fajlok": output,
    }
    years = sorted(year_counts)
    report["idobeli_lelet"] = {
        "minimum_ev": years[0] if years else None, "maximum_ev": years[-1] if years else None,
        "2004_elotti_rekord": sum(v for y, v in year_counts.items() if y < 2004),
        "2004_vagy_kesobbi_rekord": sum(v for y, v in year_counts.items() if y >= 2004),
        "megjegyzes": "Az évszám a CELEX-azonosító hivatalos évmezőjéből származik; a nem illeszkedő azonosítók külön számlálóban vannak."
    }
    write_json(out / "multieurlex_audit.json", report)
    print(json.dumps({"status": "ok", "records": metrics.n, "split": split_counts, "sha": sha, "md5": md5}, ensure_ascii=False))


if __name__ == "__main__":
    main()
