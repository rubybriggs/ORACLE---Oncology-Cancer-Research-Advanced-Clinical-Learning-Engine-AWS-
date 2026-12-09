import json, datetime, boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from urllib import request as urlreq
from urllib.error import HTTPError

E = "https://p5sa7wfq0sl1wdswrs4g.us-east-1.aoss.amazonaws.com"

def call(m, p, b=None):
    c = boto3.Session().get_credentials()
    d = json.dumps(b).encode() if b is not None else None
    r = AWSRequest(method=m, url=E + p, data=d, headers={"Content-Type": "application/json"})
    SigV4Auth(c, "aoss", "us-east-1").add_auth(r)
    q = urlreq.Request(E + p, data=d, headers=dict(r.headers), method=m)
    try:
        with urlreq.urlopen(q, timeout=30) as s:
            return f"{s.status} {s.read().decode()[:150]}"
    except HTTPError as e:
        return f"{e.code} server_date={e.headers.get('Date')} {e.read().decode()[:150]}"

print("local_utc  :", datetime.datetime.utcnow().isoformat())
print("GET /      ->", call("GET", "/"))
print("HEAD index ->", call("HEAD", "/oracle-protocols-criteria"))
print("PUT index  ->", call("PUT", "/oracle-protocols-criteria",
                          {"settings": {"index": {"knn": True}},
                           "mappings": {"properties": {"text": {"type": "text"}}}}))