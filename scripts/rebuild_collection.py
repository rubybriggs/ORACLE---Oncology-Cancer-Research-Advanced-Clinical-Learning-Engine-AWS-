import json
import boto3
import time

aoss = boto3.client("opensearchserverless")
collection_name = "oracle-protocols"
user_arn = "arn:aws:iam::592444418608:user/netflix"

# Delete all existing policies
print("=== CLEANING OLD POLICIES ===")
for policy_type in ["data", "network", "encryption"]:
    try:
        if policy_type == "data":
            policies = aoss.list_access_policies(type=policy_type)
            for p in policies["accessPolicySummaries"]:
                print(f"Deleting {policy_type} policy: {p['name']}")
                aoss.delete_access_policy(type="data", name=p["name"])
                time.sleep(2)
        else:
            policies = aoss.list_security_policies(type=policy_type)
            for p in policies["securityPolicySummaries"]:
                print(f"Deleting {policy_type} policy: {p['name']}")
                aoss.delete_security_policy(type=policy_type, name=p["name"])
                time.sleep(2)
    except Exception as e:
        print(f"  Cleanup note: {e}")

# Create network policy (public access)
print("\n=== CREATING NETWORK POLICY ===")
aoss.create_security_policy(
    type="network",
    name="oracle-net",
    policy=json.dumps([{
        "Rules": [{"ResourceType": "collection", "Resource": ["collection/oracle-protocols"]}],
        "AllowFromPublic": True
    }])
)
time.sleep(5)

# Create encryption policy
print("\n=== CREATING ENCRYPTION POLICY ===")
aoss.create_security_policy(
    type="encryption",
    name="oracle-enc",
    policy=json.dumps({
        "Rules": [{"ResourceType": "collection", "Resource": ["collection/oracle-protocols"]}],
        "AWSOwnedKey": True
    })
)
time.sleep(5)

# Create collection
print("\n=== CREATING COLLECTION ===")
resp = aoss.create_collection(
    name=collection_name,
    type="VECTORSEARCH",
    description="ORACLE trial protocols"
)
coll_id = resp["createCollectionDetail"]["id"]
print(f"Collection ID: {coll_id}")

# Wait for ACTIVE
print("Waiting for collection to become ACTIVE...")
for i in range(60):  # 5 minutes
    time.sleep(5)
    colls = aoss.list_collections()
    for c in colls["collectionSummaries"]:
        if c["id"] == coll_id:
            if c["status"] == "ACTIVE":
                endpoint = c["collectionEndpoint"]
                print(f"✓ Collection ACTIVE after {(i+1)*5} seconds")
                print(f"Endpoint: {endpoint}")
                break
    else:
        print(f"  Status: {c['status']} ({(i+1)*5}s)")
        continue
    break
else:
    print("✗ Timeout waiting for ACTIVE")
    exit(1)

# Create data access policy
print("\n=== CREATING DATA ACCESS POLICY ===")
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

print("\nWaiting 30 seconds for policy propagation...")
time.sleep(30)

print("\n=== DONE ===")
print(f"Collection ID: {coll_id}")
print(f"Endpoint: {endpoint}")
print("\nNext steps:")
print("1. python scripts/test_aoss_auth.py")
print("2. Update seed_ospy.py with new endpoint")
print("3. python scripts/seed_ospy.py")