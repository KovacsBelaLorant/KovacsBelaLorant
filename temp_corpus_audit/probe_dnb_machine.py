#!/usr/bin/env python3
import gzip
import json
import urllib.request
from collections import Counter

import ijson

PROV = "https://data.dnb.de/opendata/dnb-all_ldsprov.jsonld.gz"
UA = {"User-Agent": "corpus-audit/1.0"}
PROV_WGB = "http://www.w3.org/ns/prov#wasGeneratedBy"
PROV_PLAN = "http://www.w3.org/ns/prov#hadPlan"
PROV_USED = "http://www.w3.org/ns/prov#used"
PROV_QA = "http://www.w3.org/ns/prov#qualifiedAssociation"


def as_list(v):
    return v if isinstance(v, list) else [v]


def ident(v):
    if isinstance(v, dict):
        return v.get("@id") or v.get("@value")
    return v


def iter_graphs():
    req = urllib.request.Request(PROV, headers=UA)
    resp = urllib.request.urlopen(req, timeout=300)
    gz = gzip.GzipFile(fileobj=resp, mode="rb")
    try:
        yield from ijson.items(gz, "item")
    finally:
        gz.close()
        resp.close()


def decode_graph(graph):
    nodes = {n.get("@id"): n for n in graph if isinstance(n, dict) and n.get("@id")}
    subject_rows = []
    for node in nodes.values():
        for a in as_list(node.get(PROV_WGB, [])):
            aid = ident(a)
            if aid:
                subject_rows.append((node.get("@id"), aid))
    activities = {}
    for aid in {a for _, a in subject_rows}:
        activity = nodes.get(aid, {})
        used = [ident(x) for x in as_list(activity.get(PROV_USED, [])) if ident(x)]
        plans = []
        associations = [ident(x) for x in as_list(activity.get(PROV_QA, [])) if ident(x)]
        for qid in associations:
            assoc = nodes.get(qid, {})
            plans.extend(ident(x) for x in as_list(assoc.get(PROV_PLAN, [])) if ident(x))
        plans.extend(ident(x) for x in as_list(activity.get(PROV_PLAN, [])) if ident(x))
        activities[aid] = {"used": used, "plans": sorted(set(plans)), "node": activity, "associations": associations}
    return nodes, subject_rows, activities


def main():
    activity_counts = Counter()
    plan_counts = Counter()
    first_nonmanual = {}
    scanned = 0
    for scanned, graph in enumerate(iter_graphs(), 1):
        nodes, subject_rows, activities = decode_graph(graph)
        for _, aid in subject_rows:
            activity_counts[aid] += 1
        for aid, info in activities.items():
            for plan in info["plans"]:
                plan_counts[plan] += 1
            nonmanual = aid != "https://d-nb.info/provenance/activity/i" or any(
                p != "https://d-nb.info/provenance/plan:dnb" for p in info["plans"]
            )
            if nonmanual:
                key = (aid, tuple(info["plans"]))
                if key not in first_nonmanual:
                    record_ids = info["used"]
                    linked_subject_nodes = [sid for sid, a in subject_rows if a == aid]
                    first_nonmanual[key] = {
                        "graph_index": scanned,
                        "activity": aid,
                        "plans": info["plans"],
                        "record_ids": record_ids,
                        "subject_nodes": linked_subject_nodes,
                        "activity_node": info["node"],
                        "association_nodes": [nodes.get(qid) for qid in info["associations"]],
                        "full_graph": graph,
                    }
                    print("FOUND_NONMANUAL")
                    print(json.dumps(first_nonmanual[key], ensure_ascii=False, indent=2))
        if scanned % 10000 == 0:
            print(f"PROGRESS graphs={scanned} activities={dict(activity_counts)} plans={dict(plan_counts)}", flush=True)
        if len(first_nonmanual) >= 8 or scanned >= 300000:
            break
    print("FINAL")
    print(json.dumps({
        "scanned_graphs": scanned,
        "activity_counts": activity_counts,
        "plan_counts": plan_counts,
        "nonmanual_keys": [
            {"activity": k[0], "plans": list(k[1]), "first_graph": v["graph_index"], "record_ids": v["record_ids"]}
            for k, v in first_nonmanual.items()
        ],
    }, ensure_ascii=False, indent=2, default=dict))


if __name__ == "__main__":
    main()
