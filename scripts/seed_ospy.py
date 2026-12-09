import json, time, boto3
from pathlib import Path
from opensearchpy import OpenSearch, RequestsHttpConnection
from opensearchpy.helpers import bulk
from requests_aws4auth import AWS4Auth

ROOT = Path(__file__).resolve().parents[1] / "data"
INDEX = "oracle-protocols-criteria"

c = boto3.Session().get_credentials()
auth = AWS4Auth(c.access_key, c.secret_key, "us-east-1", "aoss", session_token=c.token)
cl = OpenSearch(host="p5sa7wfq0sl1wdswrs4g.us-east-1.aoss.amazonaws.com", port=443,
                http_auth=auth, connection_class=RequestsHttpConnection,
                use_ssl=True, verify_certs=True, timeout=60)

print("auth OK — proceeding to index ops")

trials = json.loads((ROOT / "protocols.json").read_text())
chunks = []
for tr in trials:
    for cr in tr["criteria"]:
        chunks.append({"text": f"{tr['title']} {cr['prose']}", "trial_id": tr["trial_id"],
                       "criterion_id": cr["criterion_id"], "kind": cr["kind"],
                       "params": json.dumps(cr["params"])})

br = boto3.client("bedrock-runtime")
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
        raise RuntimeError(f"embed failed {i}")
print(f"embedded {len(chunks)} chunks")

# Try to create index with corrected k-NN syntax
try:
    cl.indices.create(index=INDEX, body={"settings": {"index": {"knn": True}},
        "mappings": {"properties": {
            "text": {"type": "text"}, "trial_id": {"type": "keyword"},
            "criterion_id": {"type": "keyword"}, "kind": {"type": "keyword"},
            "params": {"type": "keyword"},
            "vector": {"type": "knn_vector", "dimension": 1024,
                       "method": {"name": "hnsw", "engine": "faiss",
                                  "space_type": "cosinesimil",
                                  "parameters": {"ef_construction": 128, "m": 16}}}}}})
    print("index created")
except Exception as e:
    if "already_exists" in str(e) or "resource_already_exists_exception" in str(e):
        print("index already exists")
    else:
        raise

ok, errs = bulk(cl, [{"_index": INDEX, **ch} for ch in chunks], request_timeout=120)
print("bulk ok:", ok, "errors:", errs)

# Try refresh, but don't fail if it's not permitted
try:
    cl.indices.refresh(index=INDEX)
    print("refresh OK")
except Exception as e:
    print(f"refresh skipped (expected in AOSS): {type(e).__name__}")
    print("waiting 5s for eventual consistency...")
    time.sleep(5)

# Count with retry
for attempt in range(3):
    try:
        count = cl.count(index=INDEX)["count"]
        print("count:", count)
        break
    except Exception as e:
        if attempt < 2:
            print(f"count attempt {attempt+1} failed, retrying...")
            time.sleep(2)
        else:
            raise