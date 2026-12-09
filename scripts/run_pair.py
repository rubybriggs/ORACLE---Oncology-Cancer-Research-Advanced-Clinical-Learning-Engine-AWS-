import json, sys, boto3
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

a = invoke("IngestionFn", {"patient_id": sys.argv[1], "trial_id": sys.argv[2]})
b = invoke("RetrieverFn", {"summary": a["summary"], "trial_id": a["trial_id"]})
rec = invoke("AgentFn", {"patient": a["patient"], "chunks": b["chunks"],
                         "criteria": b["criteria"], "trial_id": a["trial_id"]})
print(json.dumps(rec, indent=2))