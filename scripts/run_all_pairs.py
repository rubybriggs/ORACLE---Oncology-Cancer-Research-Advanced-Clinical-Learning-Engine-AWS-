import json, time, boto3
import concurrent.futures as cf
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "data"
lam = boto3.client("lambda")
CACHE = {}

def fn(suffix):
    if suffix not in CACHE:
        for page in lam.get_paginator("list_functions").paginate():
            for f in page["Functions"]:
                if suffix in f["FunctionName"] and "ORACLE" in f["FunctionName"]:
                    CACHE[suffix] = f["FunctionName"]
    return CACHE[suffix]

def invoke(suffix, payload):
    r = lam.invoke(FunctionName=fn(suffix), Payload=json.dumps(payload).encode())
    body = json.loads(r["Payload"].read())
    if r.get("FunctionError"):
        raise RuntimeError(body)
    return body

patients = json.loads((ROOT / "patients.json").read_text())
trials = json.loads((ROOT / "protocols.json").read_text())
expected = json.loads((ROOT / "expected" / "expected.json").read_text())
OUT = ROOT / "results"; OUT.mkdir(exist_ok=True)

def run(pair):
    pid, tid = pair
    a = invoke("IngestionFn", {"patient_id": pid, "trial_id": tid})
    b = invoke("RetrieverFn", {"summary": a["summary"], "trial_id": tid})
    rec = invoke("AgentFn", {"patient": a["patient"], "chunks": b["chunks"],
                             "criteria": b["criteria"], "trial_id": tid})
    rec["retrieved_criteria"] = [c["criterion_id"] for c in b["chunks"]]
    (OUT / f"{pid}_{tid}.json").write_text(json.dumps(rec, indent=2))
    return rec

pairs = [(p["patient_id"], t["trial_id"]) for t in trials for p in patients]
t0 = time.time(); elig = rev = 0; recalls = []
with cf.ThreadPoolExecutor(max_workers=5) as ex:
    for i, rec in enumerate(ex.map(run, pairs), 1):
        elig += rec["eligible"]; rev += rec["requires_clinician_review"]
        key = expected[f"{rec['patient_id']}|{rec['trial_id']}"]["key_criteria"]
        got = set(rec["retrieval_criteria"] if "retrieval_criteria" in rec else rec["retrieved_criteria"]) & set(key)
        recalls.append(len(got) / len(key) if key else 1.0)
        if i % 60 == 0:
            print(f"{i}/720 elapsed={time.time()-t0:.0f}s")
print(f"DONE pairs={len(pairs)} eligible={elig} review_flagged={rev} "
      f"mean_key_recall@6={sum(recalls)/len(recalls):.3f} wall={time.time()-t0:.0f}s")