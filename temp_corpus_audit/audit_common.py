#!/usr/bin/env python3
import gzip
import hashlib
import io
import json
import math
import re
from collections import Counter
from pathlib import Path

TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def tokens(text):
    return TOKEN_RE.findall(text or "")


def nearest_rank(sorted_values, p):
    if not sorted_values:
        return None
    idx = max(0, min(len(sorted_values)-1, math.ceil(p * len(sorted_values)) - 1))
    return sorted_values[idx]


class Metrics:
    def __init__(self):
        self.n = 0
        self.empty_text = 0
        self.lengths = []
        self.token_freq = Counter()
        self.label_record_freq = Counter()
        self.label_occurrence_freq = Counter()
        self.samples = []

    def add(self, rec):
        self.n += 1
        text = rec.get("szoveg") or ""
        ts = tokens(text)
        if not text:
            self.empty_text += 1
        self.lengths.append(len(ts))
        self.token_freq.update(ts)
        labels = [str(x) for x in (rec.get("cimkek") or [])]
        self.label_occurrence_freq.update(labels)
        self.label_record_freq.update(set(labels))
        if len(self.samples) < 3:
            self.samples.append({
                "id": rec.get("id", ""),
                "cim": (rec.get("cim") or "")[:180],
                "szoveg_elso_10_token": ts[:10],
                "cimkek_elso_10": labels[:10],
            })

    def finish(self):
        ls = sorted(self.lengths)
        ntypes = len(self.token_freq)
        nhapax = sum(1 for v in self.token_freq.values() if v == 1)
        band = []
        if self.n:
            for label, count in sorted(self.label_record_freq.items()):
                pct = count / self.n * 100
                if 4 <= pct <= 12:
                    band.append({"cimke": label, "rekord": count, "rekord_szazalek": pct})
        return {
            "rekordszam": self.n,
            "ures_szoveg_rekord": self.empty_text,
            "szoveghossz_token": {
                "tokenizalas": "Python Unicode regex \\w+, kis-nagybetu erzekeny, normalizalas nelkul",
                "atlag": (sum(ls) / len(ls)) if ls else None,
                "median": nearest_rank(ls, 0.5),
                "decilisek_nearest_rank": {f"d{i}": nearest_rank(ls, i/10) for i in range(1,10)},
                "minimum": ls[0] if ls else None,
                "maximum": ls[-1] if ls else None,
            },
            "hapax": {
                "szotipus": ntypes,
                "egyszer_elofordulo_szotipus": nhapax,
                "hapax_szazalek": (nhapax / ntypes * 100) if ntypes else None,
            },
            "cimkek": {
                "egyedi_cimke": len(self.label_record_freq),
                "rekordgyakorisag": dict(self.label_record_freq.most_common()),
                "elofordulasgyakorisag": dict(self.label_occurrence_freq.most_common()),
                "4_12_szazalekos_rekordsav": band,
            },
            "dekodolt_mintak": self.samples,
        }


class JsonlGzipWriter:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.raw = open(self.path, "wb")
        self.gz = gzip.GzipFile(filename="", mode="wb", fileobj=self.raw, compresslevel=9, mtime=0)
        self.txt = io.TextIOWrapper(self.gz, encoding="utf-8", newline="\n")
        self.count = 0

    def write(self, rec):
        self.txt.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.count += 1

    def close(self):
        self.txt.flush()
        self.txt.detach()
        self.gz.close()
        self.raw.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()


def sha256_file(path, chunk=8*1024*1024):
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            size += len(b)
            h.update(b)
    return size, h.hexdigest()


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
