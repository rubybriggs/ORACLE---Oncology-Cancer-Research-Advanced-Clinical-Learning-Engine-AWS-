import json, re, time, boto3
from pathlib import Path

aoss = boto3.client("opensearchserverless")
iam = boto3.client("iam")
lam = boto3.client("lambda")
region = boto3.session.Session().region_name or "us-east-1"
user_arn = boto3.client("sts").get_caller_identity()["Arn"]

coll = next(c for c in aoss.list_collections()["collectionSummaries"]
            if c["name"] == "oracle-protocols")
cid = coll["id"]
ep = f"https://{cid}.{region}.aoss.amazonaws.com"
print("collection:", cid, coll["status"], "->", ep)

roles = [r["Arn"] for r in iam.list_roles()["Roles"]
         if "ORACLE-ComputeStack" in r["RoleName"]
         and ("SeederFnRole" in r["RoleName"] or "RetrieverFnRole" in r["RoleName"])]
principals = [user_arn] + roles

policy = [{"Description": "ORACLE data access",
           "Rules": [
               {"ResourceType": "collection", "Resource": ["collection/oracle-protocols"],
                "Permission": ["aoss:CreateCollectionItems", "aoss:UpdateCollectionItems",
                               "aoss:DescribeCollectionItems"]},
               {"ResourceType": "index", "Resource": ["index/oracle-protocols/*"],
                "Permission": ["aoss:CreateIndex", "aoss:UpdateIndex", "aoss:DeleteIndex",
                               "aoss:DescribeIndex", "aoss:ReadDocument", "aoss:WriteDocument"]}],
           "Principal": principals}]

try:
    aoss.delete_access_policy(type="data", name="oracle-data")
except Exception:
    pass
aoss.create_access_policy(type="data", name="oracle-data", policy=json.dumps(policy))
print("data policy created for:", *principals, sep="\n  ")

print("waiting 30s for propagation...")
time.sleep(30)

# Repoint every script at the live endpoint
pat = re.compile(r"https://[a-z0-9-]+\.us-east-1\.aoss\.amazonaws\.com")
for p in Path("scripts").glob("*.py"):
    t = p.read_text()
    t2 = pat.sub(ep, t)
    if t2 != t:
        p.write_text(t2)
        print("patched script:", p.name)

# Repoint the Lambdas
for page in lam.get_paginator("list_functions").paginate():
    for f in page["Functions"]:
        if "ORACLE-ComputeStack" in f["FunctionName"] and \
           ("RetrieverFn" in f["FunctionName"] or "SeederFn" in f["FunctionName"]):
            cfg = lam.get_function_configuration(FunctionName=f["FunctionName"])
            env = cfg.get("Environment", {}).get("Variables", {})
            env["COLLECTION_ENDPOINT"] = ep
            lam.update_function_configuration(FunctionName=f["FunctionName"],
                                              Environment={"Variables": env})
            print("patched lambda:", f["FunctionName"])

print("\nREADY. Run: python scripts/test_aoss_auth.py")