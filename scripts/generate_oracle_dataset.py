import json, random, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "data"
(ROOT / "expected").mkdir(parents=True, exist_ok=True)
(ROOT / "results").mkdir(exist_ok=True)
rng = random.Random(20261207)

EVAL_DATE = "2026-11-01"
ICD_GROUPS = ["C50", "C34", "C61", "C18", "C81", "C73"]
DRUGS_POOL = ["warfarin", "amiodarone", "metformin", "lisinopril", "atorvastatin"]
LAB_DEFS = {"anc": {"op": ">=", "base": 1.5}, "platelets": {"op": ">=", "base": 100.0},
            "bilirubin": {"op": "<=", "base": 1.5}}

trials = []
for t in range(1, 13):
    tid = f"TRIAL-{t:03d}"
    icd = ICD_GROUPS[(t - 1) % len(ICD_GROUPS)]
    max_ecog = [0, 1, 1, 2][t % 4]
    min_lines = 1 if t % 3 == 0 else 0
    wash_days = 28 if t % 2 == 0 else 21
    contra = ["warfarin"] if t % 4 == 1 else (["amiodarone"] if t % 4 == 2 else [])
    max_age = 75 if t % 2 else 85
    criteria, n = [], 0
    def add(kind, ctype, params, prose):
        global n
        n += 1
        criteria.append({"criterion_id": f"{tid}-C{n:02d}", "kind": kind,
                         "type": ctype, "params": params, "prose": prose})
    add("inclusion", "diagnosis", {"icd_group": icd},
        f"Adults with histologically confirmed malignancy in ICD-10 group {icd}.")
    add("inclusion", "age", {"min_age": 18, "max_age": max_age},
        f"Age between 18 and {max_age} years at enrollment.")
    add("inclusion", "ecog", {"max_ecog": max_ecog}, f"ECOG performance status 0 to {max_ecog}.")
    for lab, d in LAB_DEFS.items():
        add("inclusion", "lab", {"lab": lab, "op": d["op"], "threshold": d["base"]},
            f"{lab.upper()} {d['op']} {d['base']} at screening.")
    if min_lines:
        add("inclusion", "prior_line", {"min_lines": min_lines},
            f"At least {min_lines} prior systemic therapy line(s).")
    add("exclusion", "washout", {"days": wash_days},
        f"Chemotherapy within {wash_days} days before enrollment.")
    if contra:
        add("exclusion", "contraindication", {"drugs": contra},
            f"Concurrent use of {', '.join(contra)} is prohibited.")
    add("exclusion", "note_fact", {"fact": "active_infection", "expect": False},
        "No active infection requiring systemic treatment at enrollment.")
    add("exclusion", "note_fact", {"fact": "cns_metastases", "expect": False},
        "No active central nervous system metastases.")
    trials.append({"trial_id": tid, "title": f"Phase II study in {icd}", "icd_group": icd,
                   "sections": [{"section_id": f"{tid}-S1", "heading": "Eligibility",
                                 "text": " ".join(c["prose"] for c in criteria)}],
                   "criteria": criteria})

patients, hidden = [], {}
for p in range(1, 61):
    pid = f"PAT-{p:03d}"
    icd = ICD_GROUPS[(p - 1) % len(ICD_GROUPS)]
    labs = {}
    for lab, d in LAB_DEFS.items():
        mult = rng.choice([0.85, 0.95, 1.05, 1.3, 2.0]) if d["op"] == ">=" else rng.choice([0.6, 0.9, 0.95, 1.05, 1.6])
        labs[lab] = round(d["base"] * mult, 2)
    n_prior = rng.choice([0, 0, 1, 2, 3])
    priors = [{"regimen": rng.choice(["carboplatin", "doxorubicin", "FOLFOX"]),
               "end_date": (datetime.date.fromisoformat(EVAL_DATE) -
                            datetime.timedelta(days=rng.choice([10, 20, 35, 60, 200]))).isoformat()}
              for _ in range(n_prior)]
    infection = rng.random() < 0.2
    cns = rng.random() < 0.15
    note = ("Oncology note: " +
            ("currently treating cellulitis with IV antibiotics" if infection else "no active infection") +
            "; " + ("brain MRI shows progressive CNS metastases" if cns else "no evidence of CNS metastases") +
            f"; documented {n_prior} prior systemic line(s).")
    hidden[pid] = {"active_infection": infection, "cns_metastases": cns, "prior_lines": n_prior}
    patients.append({"patient_id": pid, "age": rng.randint(30, 90), "sex": rng.choice(["F", "M"]),
                     "icd_group": icd, "ecog": rng.choice([0, 0, 1, 1, 2, 3]), "labs": labs,
                     "medications": [d for d in DRUGS_POOL if rng.random() < 0.15],
                     "prior_therapies": priors, "eval_date": EVAL_DATE, "clinical_note": note})

def evaluate(patient, trial, facts):
    results, key = [], []
    for c in trial["criteria"]:
        t, pr = c["type"], c["params"]
        if t == "diagnosis":
            passed = patient["icd_group"] == pr["icd_group"]; reason = f"dx {patient['icd_group']}"
        elif t == "age":
            passed = pr["min_age"] <= patient["age"] <= pr["max_age"]; reason = f"age {patient['age']}"
        elif t == "ecog":
            passed = patient["ecog"] <= pr["max_ecog"]; reason = f"ECOG {patient['ecog']}"
        elif t == "lab":
            v = patient["labs"].get(pr["lab"])
            passed = (v >= pr["threshold"]) if pr["op"] == ">=" else (v <= pr["threshold"])
            reason = f"{pr['lab']}={v} vs {pr['op']}{pr['threshold']}"
        elif t == "prior_line":
            passed = len(patient["prior_therapies"]) >= pr["min_lines"]; reason = "prior lines"
        elif t == "washout":
            cut = datetime.date.fromisoformat(patient["eval_date"]) - datetime.timedelta(days=pr["days"])
            passed = not [x for x in patient["prior_therapies"]
                          if datetime.date.fromisoformat(x["end_date"]) > cut]; reason = "washout"
        elif t == "contraindication":
            passed = not (set(patient["medications"]) & set(pr["drugs"])); reason = "contraindication"
        else:
            val = facts.get(pr["fact"]); passed = (val == pr["expect"]); reason = f"note {pr['fact']}"
        results.append({"criterion_id": c["criterion_id"], "kind": c["kind"],
                        "type": t, "passed": passed, "reason": reason})
        if not passed:
            key.append(c["criterion_id"])
    eligible = all(r["passed"] for r in results)
    if eligible:
        key = [r["criterion_id"] for r in results][:2]
    return results, eligible, key

expected = {}
for tr in trials:
    for pt in patients:
        res, elig, key = evaluate(pt, tr, hidden[pt["patient_id"]])
        expected[f"{pt['patient_id']}|{tr['trial_id']}"] = {
            "eligible": elig, "criteria_results": res, "key_criteria": key,
            "extracted_facts": hidden[pt["patient_id"]]}

(ROOT / "protocols.json").write_text(json.dumps(trials, indent=2))
(ROOT / "patients.json").write_text(json.dumps(patients, indent=2))
(ROOT / "expected" / "expected.json").write_text(json.dumps(expected, indent=2))
print(f"trials={len(trials)} patients={len(patients)} pairs={len(expected)} "
      f"eligible={sum(v['eligible'] for v in expected.values())}")