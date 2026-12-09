import json, os, boto3, requests
from requests_aws4auth import AWS4Auth
c = boto3.Session().get_credentials()
auth = AWS4Auth(c.access_key, c.secret_key, "us-east-1", "aoss", session_token=c.token)
E = "https://p5sa7wfq0sl1wdswrs4g.us-east-1.aoss.amazonaws.com"
r = requests.post(f"{E}/oracle-protocols-criteria/_search", auth=auth,
                  json={"size": 200, "query": {"match_all": {}}}, timeout=60)
print("search status:", r.status_code)
r.raise_for_status()
hits = r.json()["hits"]["hits"]
docs = [{k: h["_source"][k] for k in ["text", "trial_id", "criterion_id", "kind", "params", "vector"]} for h in hits]
boto3.client("s3").put_object(Bucket=os.environ["PROTOCOLS_BUCKET"],
                              Key="protocols/vectors.json", Body=json.dumps(docs).encode())
print("cached", len(docs), "vectors to S3")