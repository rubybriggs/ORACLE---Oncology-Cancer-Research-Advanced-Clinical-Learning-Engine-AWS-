import json, os, boto3
from decimal import Decimal

TABLE = boto3.resource("dynamodb").Table(os.environ["PATIENTS_TABLE"])

def dec(o):
    if isinstance(o, Decimal): return float(o)
    if isinstance(o, dict): return {k: dec(v) for k, v in o.items()}
    if isinstance(o, list): return [dec(v) for v in o]
    return o

def handler(event, context):
    pid, tid = event["patient_id"], event["trial_id"]
    item = dec(TABLE.get_item(Key={"patient_id": pid}).get("Item"))
    if not item:
        raise ValueError(f"PATIENT_NOT_FOUND:{pid}")
    for f in ["age", "ecog", "icd_group", "labs", "clinical_note", "eval_date"]:
        if f not in item:
            raise ValueError(f"PATIENT_SCHEMA_INVALID:{f}")
    summary = (f"{item['age']}yo {item.get('sex','?')} with {item['icd_group']} malignancy, "
               f"ECOG {item['ecog']}. Note: {item['clinical_note']}")
    return {"patient": item, "trial_id": tid, "summary": summary}