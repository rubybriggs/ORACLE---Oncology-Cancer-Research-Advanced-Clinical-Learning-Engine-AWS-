import json, os, time, boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from urllib import request as urlreq

br = boto3.client("bedrock-runtime")
s3 = boto3.client("s3")
REGION = os.environ["AWS_REGION"]
INDEX = "oracle-protocols-criteria"
CACHE = None


def aoss(method, path, body=None):
    creds = boto3.Session().get_credentials()
    url = os.environ["COLLECTION_ENDPOINT"] + path
    data = json.dumps(body).encode() if body is not None else None
    req = AWSRequest(method=method, url=url, data=data,
                     headers={"Content-Type": "application/json"})
    SigV4Auth(creds, "aoss", REGION).add_auth(req)
    hdrs = {k: v for k, v in req.headers.items() if k.lower() != "host"}  # urllib re-adds Host itself
    r = urlreq.Request(url, data=data, headers=hdrs, method=method)
    with urlreq.urlopen(r, timeout=30) as resp:
        raw = resp.read().decode()
        return json.loads(raw) if raw else {}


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


def load_cache():
    global CACHE
    if CACHE is None:
        CACHE = json.loads(s3.get_object(Bucket=os.environ["PROTOCOLS_BUCKET"],
                                         Key="protocols/vectors.json")["Body"].read())
    return CACHE


def cos(a, b):
    return sum(x * y for x, y in zip(a, b))


def search_cache(vec, tid, summary):
    docs = [d for d in load_cache() if d["trial_id"] == tid]
    words = set(summary.lower().split())
    scored = sorted(((cos(vec, d["vector"]) + 0.05 * len(words & set(d["text"].lower().split())), d)
                     for d in docs), key=lambda kv: -kv[0])
    return [{"chunk_id": i, "score": round(s, 6), **{k: v for k, v in d.items() if k != "vector"}}
            for i, (s, d) in enumerate(scored[:6])]


def handler(event, context):
    summary, tid = event["summary"], event["trial_id"]
    vec = embed(summary)
    try:
        knn = aoss("POST", f"/{INDEX}/_search", {"size": 8, "query": {"knn": {
            "vector": {"vector": vec, "k": 8, "filter": {"term": {"trial_id": tid}}}}}})
        bm25 = aoss("POST", f"/{INDEX}/_search", {"size": 8, "query": {"bool": {
            "must": [{"match": {"text": summary}}], "filter": [{"term": {"trial_id": tid}}]}}})
        scores, docsmap = {}, {}
        for rank, h in enumerate(knn["hits"]["hits"]):
            scores[h["_id"]] = scores.get(h["_id"], 0.0) + 1.0 / (60 + rank + 1)
            docsmap[h["_id"]] = h["_source"]
        for rank, h in enumerate(bm25["hits"]["hits"]):
            scores[h["_id"]] = scores.get(h["_id"], 0.0) + 1.0 / (60 + rank + 1)
            docsmap[h["_id"]] = h["_source"]
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        degraded = False
    except Exception as e:
        print("AOSS search failed, using S3 vector cache:", e)
        ranked = None
        degraded = True
    chunks, seen = [], set()
    if not degraded:
        for i, s in ranked:
            src = docsmap[i]
            if src["criterion_id"] in seen:
                continue
            seen.add(src["criterion_id"])
            chunks.append({"chunk_id": i, "score": round(s, 6),
                           **{k: v for k, v in src.items() if k != "vector"}})
            if len(chunks) == 6:
                break
    else:
        chunks = search_cache(vec, tid, summary)
    proto = json.loads(s3.get_object(Bucket=os.environ["PROTOCOLS_BUCKET"],
                                     Key="protocols/protocols.json")["Body"].read())
    trial = next(t for t in proto if t["trial_id"] == tid)
    return {"chunks": chunks, "criteria": trial["criteria"], "trial_id": tid, "degraded": degraded}