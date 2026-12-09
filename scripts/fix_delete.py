import boto3
import time

aoss = boto3.client("opensearchserverless")
collection_name = "oracle-protocols"

# Step 1: Get the collection ID correctly
print(f"Finding collection {collection_name}...")
collections = aoss.list_collections()
coll_id = None
for coll in collections["collectionSummaries"]:
    if coll["name"] == collection_name and coll["status"] in ["ACTIVE", "CREATING", "FAILED"]:
        coll_id = coll["id"]
        print(f"Found collection ID: {coll_id}, status: {coll['status']}")
        break

if not coll_id:
    print("Collection not found or already deleted")
    exit(0)

# Step 2: Delete it
print(f"Deleting collection {coll_id}...")
aoss.delete_collection(id=coll_id)

# Step 3: Wait for deletion
print("Waiting for deletion to complete...")
for i in range(60):  # 5 minutes max
    time.sleep(5)
    try:
        colls = aoss.list_collections()
        found = any(c["id"] == coll_id for c in colls["collectionSummaries"])
        if not found:
            print(f"✓ Collection deleted after {(i+1)*5} seconds")
            break
        print(f"  Still exists... ({(i+1)*5}s)")
    except Exception as e:
        print(f"Check failed: {e}")
        time.sleep(5)
else:
    print("✗ Timeout waiting for deletion")
    exit(1)

print("\nCollection successfully deleted!")
print("Now run: python scripts/rebuild_collection.py")