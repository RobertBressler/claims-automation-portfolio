"""Load a few fictional reports into the running app so the workbench has something to show.
Usage: ./lab start && ./lab seed"""
import json
import os
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = f"http://127.0.0.1:{os.environ.get('CLAIMS_LAB_APP_PORT', '8741')}/api/v1"
load = lambda rel: json.loads((ROOT / "fixtures" / rel).read_text())


def post(path, body):
    r = httpx.post(BASE + path, json=body, timeout=10)
    r.raise_for_status()
    out = r.json()
    print(f"{path:55s} -> claim {out['claim_id']}  duplicate={out['duplicate']}  issues={len(out['issues'])}  "
          f"conflicts={out['open_discrepancies']}  policy={out['policy_lookup']}")
    return out["claim_id"]


if __name__ == "__main__":
    first = post("/intake/carrier/sim-carrier-a", load("carrier_a/routine_back_strain.json"))
    post(f"/intake/carrier/sim-carrier-b?claim_id={first}", load("carrier_b/conflicting_date_same_worker.json"))   # same worker, different date
    post("/intake/carrier/sim-carrier-a", load("carrier_a/unparseable_date_and_unknown_flags.json"))
    post("/intake/carrier/sim-carrier-b", load("carrier_b/month_only_date.json"))
    post("/intake/form", {"source_record_id": "FORM-DEMO-1", "claimant_name": "Avery Placeholder", "employer_name": "Lakeside Assisted Living",
                          "date_of_injury": "2026-11-18", "incident_description": "Strained shoulder helping a resident transfer",
                          "body_part": "right shoulder", "treatment_received": "no", "missed_work": "no", "restrictions": "no",
                          "reduced_hours": "no"})
