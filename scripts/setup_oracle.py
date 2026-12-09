import json, os, time, boto3
from decimal import Decimal
from pathlib import Path
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from urllib import request as urlreq
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1] / "data"
PROTOCOLS_BUCKET = os.environ["PROTOCOLS_BUCKET"]
PATIENTS_TABLE = os.environ["PATIENTS_TABLE"]
ENDPOINT = os.environ.get("COLLECTION_ENDPOINT",
                          "https://p5sa7wfq0sl1wdswrs4g.us-east-1.aoss.amazonaws.com")
REGION = os.environ.get("AWS_REGION", "us-east-1")
INDEX = "oracle-protocols-criteria"

s3 = boto3.client("s3")
ddb = boto3.resource("dynamodb")
br = boto3.client("bedrock-runtime")


def float_to_decimal(o):
    if isinstance(o, float): return Decimal(str(o))
    if isinstance(o, dict): return {k: float_to_decimal(v) for k, v in o.items()}
    if isinstance(o, list): return [float_to_decimal(v) for v in o]
    return o


def aoss(method, path, body=None, ct="application/json"):
    creds = boto3.Session().get_credentials()
    data = body.encode() if isinstance(body, str) else (json.dumps(body).encode() if body is not None else None)
    req = AWSRequest(method=method, url=ENDPOINT + path, data=data, headers={"Content-Type": ct})
    SigV4Auth(creds, "aoss", REGION).add_auth(req)
    r = urlreq.Request(ENDPOINT + path, data=data, headers=dict(req.headers), method=method)
    try:
        with urlreq.urlopen(r, timeout=60) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else {})
    except HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


s3.put_object(Bucket=PROTOCOLS_BUCKET, Key="protocols/protocols.json",
              Body=(ROOT / "protocols.json").read_bytes())
table = ddb.Table(PATIENTS_TABLE)
with table.batch_writer() as bw:
    for p in json.loads((ROOT / "patients.json").read_text()):
        bw.put_item(Item=float_to_decimal(p))
print("uploaded protocols + patients")

trials = json.loads((ROOT / "protocols.json").read_text())
chunks = []
for tr in trials:
    for c in tr["criteria"]:
        chunks.append({"text": f"{tr['title']} {c['prose']}", "trial_id": tr["trial_id"],
                       "criterion_id": c["criterion_id"], "kind": c["kind"],
                       "params": json.dumps(c["params"])})
for i, ch in enumerate(chunks):
    delay = 1
    for _ in range(5):
        try:
            r = br.invoke_model(modelId="amazon.titan-embed-text-v2:0",
                                body=json.dumps({"inputText": ch["text"]}))
            ch["vector"] = json.loads(r["body"].read())["embedding"]
            break
        except Exception:
            time.sleep(delay); delay *= 2
    else:
        raise RuntimeError(f"embed failed chunk {i}")
print(f"embedded {len(chunks)} chunks")

code, resp = aoss("PUT", f"/{INDEX}", {"settings": {"index": {"knn": True}},
    "mappings": {"properties": {
        "text": {"type": "text"}, "trial_id": {"type": "keyword"},
        "criterion_id": {"type": "keyword"}, "kind": {"type": "keyword"},
        "params": {"type": "keyword"},
        "vector": {"type": "knn_vector", "dimension": 1024,
                   "method": {"name": "hnsw", "engine": "faiss", "space": "cosine",
                              "parameters": {"ef_construction": 128, "m": 16}}}}}})
print("index create:", code)
if code >= 400 and "already_exists" not in json.dumps(resp):
    raise RuntimeError(f"index create failed {code}: {resp}")

lines = []
for ch in chunks:
    lines.append(json.dumps({"index": {"_index": INDEX}}))
    lines.append(json.dumps({k: ch[k] for k in
                ["text", "trial_id", "criterion_id", "kind", "params", "vector"]}))
for i in range(0, len(lines), 40):
    code, resp = aoss("POST", "/_bulk", "\n".join(lines[i:i + 40]) + "\n",
                      ct="application/x-ndjson")
    if code >= 400 or (resp or {}).get("errors"):
        raise RuntimeError(f"bulk {code}: {json.dumps(resp)[:400]}")
aoss("POST", f"/{INDEX}/_refresh")
code, count = aoss("GET", f"/{INDEX}/_count")
print("indexed docs:", count.get("count"))