#!/usr/bin/env python3
import gzip
import hashlib
import io
import json
import re
import sys
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

import ijson
from audit_common import JsonlGzipWriter, Metrics, sha256_file, write_json

MAIN_URL = "https://data.dnb.de/opendata/dnb-all_lds.jsonld.gz"
PROV_URL = "https://data.dnb.de/opendata/dnb-all_ldsprov.jsonld.gz"
UA = {"User-Agent": "corpus-audit/1.0"}
DC_TITLE = "http://purl.org/dc/elements/1.1/title"
DCT_TITLE = "http://purl.org/dc/terms/title"
DC_SUBJECT = "http://purl.org/dc/elements/1.1/subject"
DCT_SUBJECT = "http://purl.org/dc/terms/subject"
HAS_QSUBJ = "https://d-nb.info/standards/elementset/dnb#hasQualifiedSubject"
QUALIFIES_SUBJ = "https://d-nb.info/standards/elementset/dnb#qualifiesSubject"
WAS_GEN = "http://www.w3.org/ns/prov#wasGeneratedBy"
QUAL_ASSOC = "http://www.w3.org/ns/prov#qualifiedAssociation"
HAD_PLAN = "http://www.w3.org/ns/prov#hadPlan"
DDC_RE = re.compile(r"^\d{3}(?:\.\d+)?$")
HUMAN_PLANS = {"https://d-nb.info/provenance/plan:dnb", "https://d-nb.info/provenance/plan#dnb"}
MACHINE_PLANS = {
    "https://d-nb.info/provenance/plan:aep-ng", "https://d-nb.info/provenance/plan:aep-gnd",
    "https://d-nb.info/provenance/plan:aep-fts", "https://d-nb.info/provenance/plan:be",
    "https://d-nb.info/provenance/plan#aepgnd", "https://d-nb.info/provenance/plan#aepkn",
    "https://d-nb.info/provenance/plan#aepsg", "https://d-nb.info/provenance/plan#emagnd",
    "https://d-nb.info/provenance/plan#kasw", "https://d-nb.info/provenance/plan#stwgnd",
    "https://d-nb.info/provenance/plan#thesozgnd", "https://d-nb.info/provenance/plan#cgmnf",
    "https://d-nb.info/provenance/plan#cgwrk", "https://d-nb.info/provenance/plan#ie01",
    "https://d-nb.info/provenance/plan#zdb001",
}


class HashingReader(io.RawIOBase):
    def __init__(self, raw):
        self.raw = raw; self.h = hashlib.sha256(); self.n = 0
    def readable(self):
        return True
    def read(self, size=-1):
        b = self.raw.read(size)
        if b:
            self.h.update(b); self.n += len(b)
        return b
    def readinto(self, buf):
        b = self.read(len(buf)); n = len(b); buf[:n] = b; return n
    @property
    def hexdigest(self):
        return self.h.hexdigest()


def as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def atom(v):
    if isinstance(v, dict):
        if "@value" in v:
            return v["@value"]
        if "@id" in v:
            return v["@id"]
    return v


def first_text(v):
    for x in as_list(v):
        a = atom(x)
        if isinstance(a, str):
            return a
    return ""


def ids(v):
    out = []
    for x in as_list(v):
        a = atom(x)
        if isinstance(a, str):
            out.append(a)
    return out


def extract_labels(node):
    out = []
    for k, v in node.items():
        if k == DCT_SUBJECT:
            for a in ids(v):
                if (a.startswith("https://d-nb.info/gnd/") or a.startswith("http://d-nb.info/gnd/")
                        or a.startswith("http://dewey.info/class/") or a.startswith("https://dewey.info/class/")):
                    out.append(a)
        elif k == DC_SUBJECT:
            for a in ids(v):
                if DDC_RE.fullmatch(a):
                    out.append(a)
    return out


def open_hashed(url):
    req = urllib.request.Request(url, headers=UA)
    resp = urllib.request.urlopen(req, timeout=600)
    return resp, HashingReader(resp), dict(resp.headers.items())


def drain(hr):
    while hr.read(8 * 1024 * 1024):
        pass


def collect_main(limit=50000):
    resp, hr, headers = open_hashed(MAIN_URL)
    gz = gzip.GzipFile(fileobj=hr, mode="rb")
    selected = []; selected_ids = set(); graph_count = 0; record_nodes = 0; duplicate_ids = 0
    try:
        for graph in ijson.items(gz, "item"):
            graph_count += 1
            for node in graph:
                if not isinstance(node, dict):
                    continue
                rid = node.get("@id")
                if not isinstance(rid, str) or rid.startswith("_:"):
                    continue
                title = first_text(node.get(DC_TITLE)) or first_text(node.get(DCT_TITLE))
                if not title:
                    continue
                record_nodes += 1
                labs = extract_labels(node)
                if not labs:
                    continue
                if rid in selected_ids:
                    duplicate_ids += 1; continue
                selected.append({"id": rid, "cim": title, "szoveg": title, "cimkek": labs,
                                 "cimke_eredet": "ismeretlen", "forras": "DNB dnb-all_lds 2026-03-03"})
                selected_ids.add(rid)
                if len(selected) >= limit:
                    break
            if len(selected) >= limit:
                break
    finally:
        gz.close()
    drain(hr); resp.close()
    return selected, {
        "url": MAIN_URL, "meret_bajt": hr.n, "sha256": hr.hexdigest, "http_headers": headers,
        "kivalasztasig_kulso_grafok": graph_count,
        "kivalasztasig_cimmel_vizsgalt_rekordcsomopont": record_nodes,
        "duplikalt_id_kihagyva": duplicate_ids,
        "gzip_teljes_crc_ellenorzes": False,
        "utf8_strict_ellenorzes": "A kiválasztásig dekompresszált JSON-LD részen ijson szigorú UTF-8 dekódolása; a fennmaradó tömörített bájtok csak SHA-256-hoz lettek beolvasva."
    }


def activity_plans(nodes, aid):
    node = nodes.get(aid) or {}; plans = set(ids(node.get(HAD_PLAN)))
    for qid in ids(node.get(QUAL_ASSOC)):
        plans.update(ids((nodes.get(qid) or {}).get(HAD_PLAN)))
    return plans


def collect_provenance(selected_ids):
    resp, hr, headers = open_hashed(PROV_URL)
    gz = gzip.GzipFile(fileobj=hr, mode="rb")
    global_activity_plans = defaultdict(set); record_activities = defaultdict(set)
    record_qcount = Counter(); record_subject_targets = defaultdict(list)
    graph_count = 0; all_plans = Counter(); all_activities = Counter()
    try:
        for graph in ijson.items(gz, "item"):
            graph_count += 1
            nodes = {n.get("@id"): n for n in graph if isinstance(n, dict) and isinstance(n.get("@id"), str)}
            for nid in nodes:
                ps = activity_plans(nodes, nid)
                if ps:
                    global_activity_plans[nid].update(ps)
                    for p in ps:
                        all_plans[p] += 1
            for rid in selected_ids.intersection(nodes.keys()):
                for qid in ids(nodes[rid].get(HAS_QSUBJ)):
                    qnode = nodes.get(qid) or {}; acts = ids(qnode.get(WAS_GEN))
                    record_qcount[rid] += 1
                    record_subject_targets[rid].extend(ids(qnode.get(QUALIFIES_SUBJ)))
                    for aid in acts:
                        record_activities[rid].add(aid); all_activities[aid] += 1
                        ps = activity_plans(nodes, aid)
                        if ps:
                            global_activity_plans[aid].update(ps)
            if graph_count % 10000 == 0:
                print(json.dumps({"prov_graph": graph_count, "selected_with_prov": len(record_activities),
                                  "compressed_bytes": hr.n}), flush=True)
    finally:
        gz.close(); resp.close()

    origin = {}; plan_by_record = {}; examples = {"ember": None, "gep": None}
    for rid in selected_ids:
        acts = record_activities.get(rid, set()); plans = set()
        for a in acts:
            plans.update(global_activity_plans.get(a, set()))
        plan_by_record[rid] = sorted(plans)
        cats = set()
        for p in plans:
            if p in HUMAN_PLANS:
                cats.add("ember")
            elif p in MACHINE_PLANS:
                cats.add("gep")
            else:
                cats.add("ismeretlen")
        if cats == {"ember"}:
            val = "ember"
        elif cats == {"gep"}:
            val = "gep"
        else:
            val = "ismeretlen"
        origin[rid] = val
        if val in examples and examples[val] is None:
            examples[val] = {"rekord_uri": rid, "qualified_subject_db": record_qcount.get(rid, 0),
                             "subject_cel_pelda": record_subject_targets.get(rid, [])[:3],
                             "prov_wasGeneratedBy": sorted(acts), "prov_hadPlan": sorted(plans)}
    meta = {
        "url": PROV_URL, "meret_bajt": hr.n, "sha256": hr.hexdigest, "http_headers": headers,
        "kulso_grafok": graph_count, "gzip_teljes_crc_ellenorzes": True,
        "utf8_strict_ellenorzes": "A teljes dekompresszált JSON-LD állomány ijson szigorú UTF-8 dekódolásán átment.",
        "kivalasztott_rekord_provenienciaval": len(record_activities),
        "tervek_gyakorisaga": dict(all_plans.most_common()),
        "kivalasztott_rekordok_activity_gyakorisaga": dict(all_activities.most_common())
    }
    return origin, plan_by_record, examples, meta


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "out/dnb"); out.mkdir(parents=True, exist_ok=True)
    selected, main_meta = collect_main(50000)
    origin, plans, examples, prov_meta = collect_provenance({r["id"] for r in selected})
    metrics = Metrics(); origin_counts = Counter(); missing_plan = 0
    with JsonlGzipWriter(out / "dnb_50000.jsonl.gz") as w:
        for rec in selected:
            rec["cimke_eredet"] = origin.get(rec["id"], "ismeretlen")
            origin_counts[rec["cimke_eredet"]] += 1
            if not plans.get(rec["id"]):
                missing_plan += 1
            w.write(rec); metrics.add(rec)
    output = []
    for p in sorted(out.glob("*.jsonl.gz")):
        s, h = sha256_file(p); output.append({"fajl": p.name, "meret": s, "sha256": h})
    report = {
        "korpusz": "Deutsche Nationalbibliothek teljes címadat",
        "szelet": "Az adatfolyam első 50 000 olyan bibliográfiai rekordja, amelynek van címe és legalább egy közvetlen GND URI-ja, Dewey URI-ja vagy numerikus DDC-szakcsoportja.",
        "forrasok": {"cimadat": main_meta, "proveniencia": prov_meta},
        "kodolas": {"deklaracio": "A gzip és a HTTP Content-Type nem ad karakterkódolási deklarációt; a tartalom JSON-LD.",
                     "tenyleges_vizsgalat": main_meta["utf8_strict_ellenorzes"] + " " + prov_meta["utf8_strict_ellenorzes"]},
        "kozos_kulcs": "A bibliográfiai rekord URI-ja. A proveniencia-gráf rekordcsomópontja ugyanezt az @id értéket használja, és hasQualifiedSubject éleken kapcsolódik a tárgyszó-állításokhoz.",
        "eredet_szabaly": {"ember": "Minden felismert tárgyszó-proveniencia terve kizárólag pontosan plan:dnb/#dnb.",
                            "gep": "Minden felismert tárgyszó-proveniencia terve kizárólag a kódba tételesen felvett gépi plan URI-k egyike.",
                            "ismeretlen": "Nincs plan, fel nem ismert plan, vagy emberi és gépi terv keveredik. Nincs névből/prefixből következtetés."},
        "proveniencia_peldak": examples, "cimke_eredet_rekord": dict(origin_counts),
        "plan_nelkuli_vagy_nem_feloldott_rekord": missing_plan,
        "adatlelet": metrics.finish(),
        "gyanus": ["A dcterms:subject GND/DDC URI-k és a dc:subject numerikus DDC-szakcsoportok egy címkelistába kerülnek, eredeti értékük változatlan.",
                   "A cim és szoveg ugyanaz a nyers cím, mert a címadatállomány nem tartalmaz dokumentumteljes szöveget.",
                   "Unicode-normalizálás nem történt; kombináló ékezetek változatlanul maradnak.",
                   "A fő címadat teljes tömörített bájtsora hash-elve lett, de a szelet után nem lett tovább dekompresszálva, ezért a teljes gzip CRC nincs ellenőrizve."],
        "output_fajlok": output
    }
    write_json(out / "dnb_audit.json", report)
    print(json.dumps({"status": "ok", "records": len(selected), "origin": origin_counts,
                      "main_sha": main_meta["sha256"], "prov_sha": prov_meta["sha256"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
