import boto3
import requests
from requests_aws4auth import AWS4Auth
import json

# Get credentials
session = boto3.Session()
creds = session.get_credentials()
region = session.region_name or "us-east-1"

# Print what we're using
print(f"Access Key: {creds.access_key[:8]}...")
print(f"Region: {region}")
print(f"Has session token: {creds.token is not None}")

# Get caller identity
sts = session.client("sts")
identity = sts.get_caller_identity()
print(f"Identity ARN: {identity['Arn']}")

# Test collection endpoint
endpoint = "https://p5sa7wfq0sl1wdswrs4g.us-east-1.aoss.amazonaws.com"
auth = AWS4Auth(creds.access_key, creds.secret_key, region, "aoss", 
                session_token=creds.token)

print(f"\n--- Testing GET {endpoint}/ ---")
resp = requests.get(f"{endpoint}/", auth=auth, timeout=30)
print(f"Status: {resp.status_code}")
print(f"Headers: {dict(resp.headers)}")
print(f"Body: {resp.text[:500] if resp.text else '(empty)'}")

print(f"\n--- Testing GET {endpoint}/_cat/indices ---")
resp2 = requests.get(f"{endpoint}/_cat/indices", auth=auth, timeout=30)
print(f"Status: {resp2.status_code}")
print(f"Body: {resp2.text[:500] if resp2.text else '(empty)'}")

print(f"\n--- Testing PUT {endpoint}/test-index ---")
resp3 = requests.put(f"{endpoint}/test-index", auth=auth, 
                     json={"settings": {"index": {"number_of_shards": 1}}},
                     timeout=30)
print(f"Status: {resp3.status_code}")
print(f"Body: {resp3.text[:500] if resp3.text else '(empty)'}")