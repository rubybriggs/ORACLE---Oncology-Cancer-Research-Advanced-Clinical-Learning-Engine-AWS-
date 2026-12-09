import json, os, datetime, boto3

br = boto3.client("bedrock-runtime")
s3 = boto3.client("s3")
SYSTEM = ("You extract structured facts from an oncology note for trial eligibility. "
          "Reply ONLY with JSON: {\"extracted_facts\": {\"active_infection\": bool, "
          "\"cns_metastases\": bool, \"prior_lines\": int}, \"cited_chunks\": [chunk_id...], "
          "\"confidence\": float, \"rationale\": str}")

def converse(prompt):
    return br.converse(modelId=os.environ["CHAT_MODEL_ID"],
                       system=[{"text": SYSTEM}],
                       messages=[{"role": "user", "content": [{"text": prompt}]}],
                       inferenceConfig={"temperature": 0.0, "maxTokens": 1200},
                       guardrailConfig={"guardrailIdentifier": os.environ["GUARDRAIL_ID"],
                                        "guardrailVersion": "DRAFT"})

def compute(patient, criteria, facts):
    results, borderline, contra_hit = [], False, False
    eval_date = datetime.date.fromisoformat(patient["eval_date"])
    for c in criteria:
        t, pr = c["type"], c["params"]
        if t == "diagnosis":
            passed = patient["icd_group"] == pr["icd_group"]; reason = f"dx {patient['icd_group']}"
        elif t == "age":
            passed = pr["min_age"] <= patient["age"] <= pr["max_age"]; reason = f"age {patient['age']}"
        elif t == "ecog":
            passed = patient["ecog"] <= pr["max_ecog"]; reason = f"ECOG {patient['ecog']}"
        elif t == "lab":
            v = patient["labs"].get(pr["lab"]); thr = pr["threshold"]
            passed = (v >= thr) if pr["op"] == ">=" else (v <= thr)
            if thr and abs(v - thr) / thr <= 0.10: borderline = True
            reason = f"{pr['lab']}={v} vs {pr['op']}{thr}"
        elif t == "prior_line":
            passed = len(patient["prior_therapies"]) >= pr["min_lines"]; reason = "prior lines"
        elif t == "washout":
            cut = eval_date - datetime.timedelta(days=pr["days"])
            passed = not [x for x in patient["prior_therapies"]
                          if datetime.date.fromisoformat(x["end_date"]) > cut]; reason = "washout"
        elif t == "contraindication":
            hit = sorted(set(patient["medications"]) & set(pr["drugs"]))
            passed = not hit
            if hit: contra_hit = True
            reason = f"contra {hit or 'none'}"
        else:
            val = facts.get(pr["fact"]); passed = (val == pr["expect"]); reason = f"note {pr['fact']}={val}"
        results.append({"criterion_id": c["criterion_id"], "kind": c["kind"], "type": t,
                        "passed": passed, "reason": reason, "computed_by": "code"})
    eligible = all(r["passed"] for r in results)
    return results, eligible, borderline, contra_hit

def handler(event, context):
    patient, chunks, criteria = event["patient"], event["chunks"], event["criteria"]
    chunk_ids = [c["chunk_id"] for c in chunks]
    prompt = ("Patient: " + json.dumps({k: patient[k] for k in
              ["age", "sex", "icd_group", "ecog", "labs", "medications", "prior_therapies"]}) +
              "\nNote: " + patient["clinical_note"] +
              "\nEvidence: " + json.dumps([{"chunk_id": c["chunk_id"], "text": c["text"]} for c in chunks]))
    extracted, conf, cited, ok = {}, 0.0, [], False
    for attempt in range(2):
        try:
            txt = converse(prompt if attempt == 0 else prompt + "\nSTRICT JSON only.")["output"]["message"]["content"][0]["text"]
            p = json.loads(txt[txt.find("{"):txt.rfind("}") + 1])
            extracted, conf, cited = p["extracted_facts"], float(p["confidence"]), list(p["cited_chunks"])
            ok = True
            break
        except Exception:
            continue
    bad_cites = [c for c in cited if c not in chunk_ids]
    results, eligible, borderline, contra_hit = compute(patient, criteria, extracted)
    reasons = []
    if conf < 0.85: reasons.append("LOW_CONFIDENCE")
    if bad_cites: reasons.append("HALLUCINATED_CITATION")
    if borderline: reasons.append("BORDERLINE_LAB")
    if contra_hit: reasons.append("CONTRAINDICATION_PRESENT")
    if not ok: reasons.append("EXTRACTION_FAILED")
    rec = {"patient_id": patient["patient_id"], "trial_id": event["trial_id"],
           "eligible": eligible, "confidence": conf, "criteria_results": results,
           "extracted_facts": extracted, "cited_chunks": [c for c in cited if c in chunk_ids],
           "requires_clinician_review": bool(reasons), "review_reasons": reasons,
           "rationale": "code-computed eligibility over structured criteria; LLM extracted note facts only"}
    key = (f"audit/{patient['patient_id']}/{event['trial_id']}/"
           f"recommendation-{datetime.datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')}.json")
    s3.put_object(Bucket=os.environ["AUDIT_BUCKET"], Key=key,
                  Body=json.dumps(rec, default=str).encode())
    rec["audit_key"] = key
    return rec