#!/usr/bin/env python3
import gzip
import json
import urllib.request
from collections import Counter

import ijson

MAIN = "https://data.dnb.de/opendata/dnb-all_lds.jsonld.gz"
PROV = "https://data.dnb.de/opendata/dnb-all_ldsprov.jsonld.gz"
UA = {"User-Agent": "corpus-audit/1.0"}


def graphs(url):
    req = urllib.request.Request(url, headers=UA)
    response = urllib.request.urlopen(req, timeout=300)
    gz = gzip.GzipFile(fileobj=response, mode="rb")
    try:
        for item in ijson.items(gz, "item"):
            yield item
    finally:
        try:
            gz.close()
        finally:
            response.close()


def vals(obj):
    if isinstance(obj, list):
        return obj
    return [obj]


def scalar(v):
    if isinstance(v, dict):
        if "@value" in v:
            return v["@value"]
        if "@id" in v:
            return v["@id"]
    return v


def summarize_graph(idx, graph, mode):
    key_counts = Counter()
    nonblank = []
    activity_nodes = []
    title_nodes = []
    subject_nodes = []
    qualified_nodes = []
    for node in graph:
        if not isinstance(node, dict):
            continue
        key_counts.update(node.keys())
        ident = node.get("@id", "")
        if ident and not ident.startswith("_:"):
            nonblank.append((ident, sorted(k for k in node if k != "@id")))
        if "provenance/activity" in ident:
            activity_nodes.append(node)
        for k in node:
            kl = k.lower()
            if "title" in kl:
                title_nodes.append((ident, k, [scalar(x) for x in vals(node[k])]))
            if kl.endswith("subject") or "subject" in kl:
                subject_nodes.append((ident, k, [scalar(x) for x in vals(node[k])]))
            if "qualif" in kl or "wasgeneratedby" in kl or "hadplan" in kl:
                qualified_nodes.append((ident, k, [scalar(x) for x in vals(node[k])]))
    print(f"\n=== {mode} GRAPH {idx} nodes={len(graph)} ===")
    print("TOP_KEYS", json.dumps(key_counts.most_common(30), ensure_ascii=False))
    print("NONBLANK", json.dumps(nonblank[:80], ensure_ascii=False, indent=2))
    print("TITLES", json.dumps(title_nodes[:30], ensure_ascii=False, indent=2))
    print("SUBJECTS", json.dumps(subject_nodes[:80], ensure_ascii=False, indent=2))
    print("QUALIFIED", json.dumps(qualified_nodes[:120], ensure_ascii=False, indent=2))
    print("ACTIVITY_NODES", json.dumps(activity_nodes[:30], ensure_ascii=False, indent=2))


def find_main_examples():
    found = 0
    for idx, graph in enumerate(graphs(MAIN), 1):
        has_title = any(isinstance(n, dict) and any("title" in k.lower() for k in n) for n in graph)
        has_subject = any(isinstance(n, dict) and any("subject" in k.lower() for k in n) for n in graph)
        if idx <= 2 or (has_title and has_subject):
            summarize_graph(idx, graph, "MAIN")
        if has_title and has_subject:
            found += 1
        if idx >= 200 or found >= 3:
            break
    print(f"MAIN_SCANNED={idx} MATCHES={found}")


def find_prov_examples():
    activity_counter = Counter()
    plan_counter = Counter()
    shown = 0
    for idx, graph in enumerate(graphs(PROV), 1):
        for node in graph:
            if not isinstance(node, dict):
                continue
            for k, vv in node.items():
                if "wasGeneratedBy" in k:
                    activity_counter.update(str(scalar(x)) for x in vals(vv))
                if "hadPlan" in k or k.lower().endswith("plan"):
                    plan_counter.update(str(scalar(x)) for x in vals(vv))
        if idx <= 5:
            summarize_graph(idx, graph, "PROV")
            shown += 1
        if idx >= 500:
            break
    print(f"PROV_SCANNED={idx} SHOWN={shown}")
    print("ACTIVITY_COUNTER", json.dumps(activity_counter.most_common(), ensure_ascii=False, indent=2))
    print("PLAN_COUNTER", json.dumps(plan_counter.most_common(), ensure_ascii=False, indent=2))


def main():
    find_main_examples()
    find_prov_examples()


if __name__ == "__main__":
    main()
