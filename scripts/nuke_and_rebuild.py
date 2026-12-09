import json
import boto3
import time

aoss = boto3.client("opensearchserverless")
collection_name = "oracle-protocols"
user_arn = "arn:aws:iam::592444418608:user/netflix"

print(f"=== DELETING collection {collection_name} ===")
try:
    coll = aoss.list_collections(collectionFilters=[{"name": collection_name, "status": "ACTIVE"}])
    if coll["collectionSummaries"]:
        coll_id = coll["collectionSummaries"][0]["id"]
        print(f"Deleting collection ID: {coll_id}")
        aoss.delete_collection(id=coll_id)
        print("Waiting 60s for deletion...")
        time.sleep(60)
except Exception as e:
    print(f"Collection delete note: {e}")

print(f"\n=== DELETING all policies ===")
for policy_type in ["data", "network", "encryption"]:
    try:
        policies = aoss.list_access_policies(type=policy_type) if policy_type == "data" else aoss.list_security_policies(type=policy_type)
        items = policies.get("accessPolicySummaries", policies.get("securityPolicySummaries", []))
        for p in items:
            print(f"Deleting {policy_type} policy: {p['name']}")
            if policy_type == "data":
                aoss.delete_access_policy(type="data", name=p["name"])
            else:
                aoss.delete_security_policy(type=policy_type, name=p["name"])
            time.sleep(2)
    except Exception as e:
        print(f"  {e}")

print(f"\n=== CREATING network policy ===")
aoss.create_security_policy(
    type="network",
    name="oracle-net",
    policy=json.dumps([{
        "Rules": [{"ResourceType": "collection", "Resource": ["collection/oracle-protocols"]}],
        "AllowFromPublic": True
    }])
)

print(f"\n=== CREATING encryption policy ===")
aoss.create_security_policy(
    type="encryption",
    name="oracle-enc",
    policy=json.dumps({
        "Rules": [{"ResourceType": "collection", "Resource": ["collection/oracle-protocols"]}],
        "AWSOwnedKey": True
    })
)

print(f"\n=== CREATING collection ===")
resp = aoss.create_collection(
    name=collection_name,
    type="VECTORSEARCH",
    description="ORACLE trial protocols"
)
coll_id = resp["createCollectionDetail"]["id"]
print(f"Collection ID: {coll_id}")

print("Waiting 120s for collection to become ACTIVE...")
time.sleep(120)

coll_status = aoss.list_collections(collectionFilters=[{"name": collection_name}])
if coll_status["collectionSummaries"]:
    endpoint = coll_status["collectionSummaries"][0]["collectionEndpoint"]
    print(f"Collection endpoint: {endpoint}")
else:
    print("ERROR: Collection not found after creation")
    exit(1)

print(f"\n=== CREATING data access policy ===")
aoss.create_access_policy(
    type="data",
    name="oracle-data",
    policy=json.dumps([{
        "Description": "ORACLE full access",
        "Rules": [
            {"ResourceType": "collection", "Resource": [f"collection/{collection_name}"], "Permission": ["aoss:*"]},
            {"ResourceType": "index", "Resource": [f"index/{collection_name}/*"], "Permission": ["aoss:*"]}
        ],
        "Principal": [user_arn]
    }])
)

print(f"\nWaiting 30s for policy propagation...")
time.sleep(30)

print(f"\n=== DONE ===")
print(f"New collection endpoint: {endpoint}")
print(f"Next: python scripts/test_aoss_auth.py")