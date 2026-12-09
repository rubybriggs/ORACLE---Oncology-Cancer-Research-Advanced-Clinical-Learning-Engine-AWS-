import json
import boto3

client = boto3.client("opensearchserverless")
user_arn = boto3.client("sts").get_caller_identity()["Arn"]

# Delete all existing data policies
policies = client.list_access_policies(type="data")["accessPolicySummaries"]
for p in policies:
    print(f"Deleting policy: {p['name']}")
    client.delete_access_policy(type="data", name=p["name"])

# Create single definitive policy
policy = [{
    "Description": "ORACLE seeder full access",
    "Rules": [
        {
            "ResourceType": "collection",
            "Resource": ["collection/*"],
            "Permission": ["aoss:*"]
        },
        {
            "ResourceType": "index",
            "Resource": ["index/*/*"],
            "Permission": ["aoss:*"]
        }
    ],
    "Principal": [user_arn]  # Exact user ARN, not root
}]

print(f"Creating policy for: {user_arn}")
client.create_access_policy(
    type="data",
    name="oracle-seeder",
    policy=json.dumps(policy)
)

print("Done. Wait 30 seconds, then re-run seed_ospy.py")