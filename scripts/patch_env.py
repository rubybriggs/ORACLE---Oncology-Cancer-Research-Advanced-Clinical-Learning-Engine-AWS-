import boto3
lam = boto3.client("lambda")
aoss = boto3.client("opensearchserverless")
cid = next(c for c in aoss.list_collections()["collectionSummaries"]
           if c["name"] == "oracle-protocols")["id"]
ep = f"https://{cid}.us-east-1.aoss.amazonaws.com"
for page in lam.get_paginator("list_functions").paginate():
    for f in page["Functions"]:
        if "ORACLE-ComputeStack" in f["FunctionName"] and \
           ("RetrieverFn" in f["FunctionName"] or "SeederFn" in f["FunctionName"]):
            cfg = lam.get_function_configuration(FunctionName=f["FunctionName"])
            env = cfg.get("Environment", {}).get("Variables", {})
            env["COLLECTION_ENDPOINT"] = ep
            lam.update_function_configuration(FunctionName=f["FunctionName"],
                                              Environment={"Variables": env})
            print("patched", f["FunctionName"], "->", ep)