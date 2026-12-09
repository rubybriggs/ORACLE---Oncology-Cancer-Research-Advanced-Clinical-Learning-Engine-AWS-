import json
import boto3
import time

client = boto3.client("opensearchserverless")
user_arn = "arn:aws:iam::592444418608:user/netflix"
collection_name = "oracle-protocols"

# Delete current policy
try:
    client.delete_access_policy(type="data", name="oracle-seeder")
    print("Deleted oracle-seeder")
except Exception as e:
    print(f"Delete failed (may not exist): {e}")

# Create policy with exact collection name
policy = [{
    "Description": "ORACLE full access",
    "Rules": [
        {
            "ResourceType": "collection",
            "Resource": [f"collection/{collection_name}"],
            "Permission": ["aoss:*"]
        },
        {
            "ResourceType": "index",
            "Resource": [f"index/{collection_name}/*"],
            "Permission": ["aoss:*"]
        }
    ],
    "Principal": [user_arn]
}]

print(f"Creating policy for {user_arn} on {collection_name}")
client.create_access_policy(
    type="data",
    name="oracle-full",
    policy=json.dumps(policy)
)

print("Waiting 30 seconds for propagation...")
time.sleep(30)
print("Now run: python scripts/test_aoss_auth.py")