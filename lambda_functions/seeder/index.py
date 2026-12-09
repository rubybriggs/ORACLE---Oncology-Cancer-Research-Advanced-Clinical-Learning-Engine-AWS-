import json, os, time, boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from urllib import request as urlreq
from urllib.error import HTTPError

br = boto3.client("bedrock-runtime")
s3 = boto3.client("s3")
REGION = os.environ["AWS_REGION"]
INDEX = "oracle-protocols-criteria"


def aoss(method, path, body=None):
    creds = boto3.Session().get_credentials()
    url = os.environ["COLLECTION_ENDPOINT"] + path
    data = json.dumps(body).encode() if body is not None else None
    req = AWSRequest(method=method, url=url, data=data,
                     headers={"Content-Type": "application/json"})
    SigV4Auth(creds, "aoss", REGION).add_auth(req)
    r = urlreq.Request(url, data=data, headers=dict(req.headers), method=method)
    try:
        with urlreq.urlopen(r, timeout=60) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw else {}
    except HTTPError as e:
        raise RuntimeError(f"AOSS {method} {path} -> {e.code}: {e.read().decode()[:500]}")


def embed(text):
    delay = 1
    for _ in range(5):
        try:
            r = br.invoke_model(modelId=os.environ["EMBED_MODEL_ID"],
                                body=json.dumps({"inputText": text}))
            return json.loads(r["body"].read())["embedding"]
        except Exception:
            time.sleep(delay); delay *= 2
    raise RuntimeError("EMBED_FAILED")


def handler(event, context):
    proto = json.loads(s3.get_object(Bucket=os.environ["PROTOCOLS_BUCKET"],
                                     Key="protocols/protocols.json")["Body"].read())
    chunks = []
    for tr in proto:
        for c in tr["criteria"]:
            chunks.append({"text": f"{tr['title']} {c['prose']}", "trial_id": tr["trial_id"],
                           "criterion_id": c["criterion_id"], "kind": c["kind"],
                           "params": json.dumps(c["params"])})
    for ch in chunks:
        ch["vector"] = embed(ch["text"])
    aoss("PUT", f"/{INDEX}", {"settings": {"index": {"knn": True}},
        "mappings": {"properties": {
            "text": {"type": "text"}, "trial_id": {"type": "keyword"},
            "criterion_id": {"type": "keyword"}, "kind": {"type": "keyword"},
            "params": {"type": "keyword"},
            "vector": {"type": "knn_vector", "dimension": 1024,
                       "method": {"name": "hnsw", "engine": "faiss", "space": "cosine",
                                  "parameters": {"ef_construction": 128, "m": 16}}}}}})
    lines = []
    for ch in chunks:
        lines.append(json.dumps({"index": {"_index": INDEX}}))
        lines.append(json.dumps({k: ch[k] for k in
                    ["text", "trial_id", "criterion_id", "kind", "params", "vector"]}))
    for i in range(0, len(lines), 80):
        resp = aoss("POST", "/_bulk", "\n".join(lines[i:i + 80]) + "\n")
        if resp.get("errors"):
            raise RuntimeError(f"bulk errors: {json.dumps(resp)[:500]}")
    aoss("POST", f"/{INDEX}/_refresh")
    count = aoss("GET", f"/{INDEX}/_count")
    return {"indexed": count.get("count"), "chunks": len(chunks)}