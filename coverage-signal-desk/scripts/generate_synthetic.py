#!/usr/bin/env python3
"""Generate the synthetic data set in data/synthetic/ (deterministic).

Every record is fictional:
* jurisdictions (Northbridge, Eastmere), towns, companies and carriers are invented;
* phone numbers use only the 555-01XX line range that NANPA reserves for fiction;
* ZIP codes start with 000 (never assigned); FEINs use the unassigned 00 prefix.

The set is shaped to exercise every rule: first-term vs renewal, reinstated
and individual licences, multi-credential businesses, an identity conflict,
lapses, officer exemptions, a late cancellation filing, the filing grace
period, the reachability gate and the do-not-contact list.
"""

from __future__ import annotations

import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "synthetic"
SEED = 20261130
DEMO = date(2026, 11, 30)          # a Monday
rng = random.Random(SEED)

NPAS = ["201", "305", "415", "512", "617", "702", "808", "919"]
_phones = iter(f"({npa}) 555-01{n:02d}" for npa in NPAS for n in rng.sample(range(100), 100))
NB_TOWNS = {"Harlow": "00011", "Pine Hollow": "00012", "Easton Bay": "00013", "Marrow Creek": "00014"}
EM_TOWNS = {"Corvale": "00021", "Ashby Point": "00022", "Wren Harbor": "00023"}
STREETS = ["Quarry", "Lantern", "Orchard", "Mill", "Beacon", "Tidewater", "Foundry", "Kiln", "Cooper", "Ferry"]
KINDS = ["St", "Ave", "Rd", "Ln", "Way"]
WORDS = ["Harbor", "Ridge", "Summit", "Cedar", "Pinecrest", "Ironwood", "Bluewater", "Copper", "Granite", "Maple",
         "Northstar", "Lakeside", "Redfern", "Silverline", "Oakmont", "Westbrook", "Foxglove", "Brightwater",
         "Stonegate", "Juniper", "Kestrel", "Larkspur", "Meadowlark", "Driftwood", "Alder", "Bramble", "Cobalt",
         "Dunmore", "Elmstead", "Fairhaven", "Glenrock", "Hollis", "Inkwell", "Jasper", "Keystone", "Linden",
         "Millbrook", "Norcross", "Osprey", "Pembrook", "Quill", "Rowan", "Sable", "Thistle", "Umber", "Vale"]
TRADE_WORD = {"PC": "Plumbing", "EC": "Electric", "MC": "Air & Heat", "RC": "Roofing",
              "PLB": "Plumbing", "ELE": "Electrical", "HVA": "Comfort Systems", "CAR": "Carpentry"}
SUFFIX = ["LLC", "Inc", "Co", "Services LLC", "Group Inc"]
CARRIERS = ["Example Mutual (synthetic)", "Specimen Casualty (synthetic)", "Placeholder Indemnity (synthetic)"]
_words = iter(rng.sample(WORDS, len(WORDS))
              + rng.sample([f"{a} {b}" for a in WORDS for b in WORDS if a != b], 200))


def phone() -> str:
    return next(_phones)


def street() -> str:
    return f"{rng.randint(100, 9899)} {rng.choice(STREETS)} {rng.choice(KINDS)}"


def name(code: str) -> str:
    return f"{next(_words)} {TRADE_WORD[code]} {rng.choice(SUFFIX)}"


def d(days_ago: int) -> str:
    return (DEMO - timedelta(days=days_ago)).isoformat()


def write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def nb_row(i, lic_type, *, kind="business", status="ACTIVE", age=10, term_years=2, nm=None, dba="",
           entity=True, ph=True, town=None, st=None):
    town = town or rng.choice(list(NB_TOWNS))
    eff = DEMO - timedelta(days=age)
    return {"license_no": f"{lic_type}{1000 + i:05d}", "license_type": lic_type, "holder_kind": kind,
            "legal_name": nm or name(lic_type) if lic_type in TRADE_WORD else nm or f"{next(_words)} Builders LLC",
            "dba": dba, "entity_id": f"NB-E{4000000 + i}" if entity and kind == "business" else "",
            "phone": phone() if ph else "", "street": st or street(), "city": town, "postal": NB_TOWNS[town],
            "status": status, "effective_date": eff.isoformat(),
            "expiration_date": (eff + timedelta(days=365 * term_years)).isoformat()}


def main(out: Path = OUT) -> None:
    global OUT
    OUT = Path(out)
    truth: dict[str, list[str]] = {}       # expected outcome per business, for the README and tests
    nb: list[dict] = []
    i = 0

    def add(row, label):
        nonlocal i
        nb.append(row)
        truth.setdefault(label, []).append(row["legal_name"])
        i += 1

    lanes = ["PC", "EC", "MC", "RC"]
    for k in range(20):                                    # clean first-term launches, 2..28 days old
        add(nb_row(i, lanes[k % 4], age=2 + (k * 7) % 27), "nb_new")
    for k in range(6):                                     # renewals: effective date never advanced
        add(nb_row(i, lanes[k % 4], age=900 + 40 * k, term_years=4), "rejected_renewal")
    for k in range(3):
        add(nb_row(i, lanes[k], status="REINSTATED", age=5), "rejected_reinstated")
    for k in range(4):
        add(nb_row(i, lanes[k], kind="individual", age=6, nm=f"{next(_words)} J. Example"), "rejected_individual")
    for k in range(2):
        add(nb_row(i, lanes[k], kind="applicant", age=3), "rejected_applicant")
    add(nb_row(i, "GC", age=4, nm=f"{next(_words)} Builders LLC"), "rejected_lane")
    add(nb_row(i, "PC", age=44), "outside_window")
    add(nb_row(i, "EC", age=9, ph=False), "no_phone")
    dnc = nb_row(i, "RC", age=12)
    add(dnc, "do_not_contact")

    # one business, two credentials, two phones, one registry id -> one canonical
    multi = nb_row(i, "PC", age=16, nm=f"{next(_words)} Plumbing & Mechanical LLC")
    add(multi, "multi_credential")
    second = dict(nb_row(i, "MC", age=13), legal_name=multi["legal_name"], entity_id=multi["entity_id"],
                  city=multi["city"], postal=multi["postal"])
    add(second, "multi_credential")

    # identity conflict: phone of one business, registry-free, street of another
    a, b = nb[0], nb[1]
    conflict = dict(nb_row(i, "EC", age=4), entity_id="", phone=a["phone"], street=b["street"],
                    city=b["city"], postal=b["postal"])
    add(conflict, "identity_review")

    write(OUT / "northbridge" / "licenses_2026-11-27.csv", nb)

    # ---------------------------------------------------------------- Eastmere snapshots
    def em_row(j, lic_type, town=None, nm=None, mojibake=False):
        town = town or rng.choice(list(EM_TOWNS))
        nm = nm or name(lic_type)
        if mojibake:
            nm = nm.encode("utf-8").decode("latin-1")
        return {"lic_number": f"EM-{lic_type}-{7000 + j}", "lic_type": lic_type, "lic_status": "Current",
                "entity_type": "Business", "business_name": nm, "trade_name": "",
                "registry_id": f"EMR-{600000 + j}", "phone": phone(), "address": street(), "city": town,
                "zip": EM_TOWNS[town]}

    em_lanes = ["PLB", "ELE", "HVA", "CAR"]
    base = [em_row(j, em_lanes[j % 4]) for j in range(12)]
    wk2 = [em_row(100 + j, em_lanes[j % 4]) for j in range(5)]
    wk3 = [em_row(200 + j, em_lanes[j % 4]) for j in range(4)]
    wk3.append(em_row(299, "CAR", nm="Étoile Fine Carpentry LLC", mojibake=True))
    write(OUT / "eastmere" / "snapshot_2026-11-09.csv", base)
    write(OUT / "eastmere" / "snapshot_2026-11-16.csv", base + wk2)
    write(OUT / "eastmere" / "snapshot_2026-11-23.csv", base + wk2 + wk3)
    truth["em_new_first_seen_2026-11-16"] = [r["business_name"] for r in wk2]
    truth["em_new_first_seen_2026-11-23"] = [r["business_name"] for r in wk3]

    # ---------------------------------------------------------------- coverage filings
    pol: list[dict] = []
    p_no = iter(range(880000, 889999))

    def policy(target, *, eff_ago, years=1, cancel_ago=None, match="entity", carrier=None):
        row = {"policy_number": f"WC-{next(p_no)}", "carrier": carrier or rng.choice(CARRIERS),
               "employer_name": target.get("legal_name") or target.get("business_name"),
               "fein": f"00-0{rng.randint(100000, 999999)}", "entity_id": "", "phone": "", "street": "",
               "city": target.get("city", ""), "postal": target.get("postal") or target.get("zip", ""),
               "effective_date": d(eff_ago), "expiration_date": d(eff_ago - 365 * years),
               "cancellation_date": d(cancel_ago) if cancel_ago is not None else ""}
        if match == "entity":
            row["entity_id"] = target.get("entity_id") or target.get("registry_id", "")
        elif match == "phone":
            row["phone"] = target["phone"]
        elif match == "address":
            row["street"] = target.get("street") or target.get("address", "")
        pol.append(row)
        return row

    new_nb = [r for r in nb if r["legal_name"] in truth["nb_new"]]
    for k, r in enumerate(new_nb[2:9]):                    # in force, matched three different ways
        policy(r, eff_ago=3 + k, match=["entity", "phone", "address"][k % 3])
        truth.setdefault("covered", []).append(r["legal_name"])
    for r in new_nb[9:12]:                                 # cancelled for non-payment 20-60 days ago
        policy(r, eff_ago=200, cancel_ago=rng.randint(20, 60))
        truth.setdefault("lapsed", []).append(r["legal_name"])
    for r in new_nb[12:13]:                                # expired long ago -> no current record
        policy(r, eff_ago=700)
        truth.setdefault("no_record_old_policy", []).append(r["legal_name"])
    late = policy(new_nb[13], eff_ago=40)                  # looks covered...
    for r in wk2[:2]:
        policy(r, eff_ago=10)
        truth.setdefault("covered", []).append(r["business_name"])
    for k in range(8):                                     # employers with no licence event at all
        policy({"legal_name": f"{next(_words)} Logistics LLC", "city": "Harlow", "postal": "00011"},
               eff_ago=rng.randint(10, 300), match="none")
    write(OUT / "coverage" / "policies_2026-11-27.csv", pol)

    # ...until a cancellation is filed the next day (same policy number, corrected row)
    write(OUT / "coverage" / "policies_2026-11-28_cancellations.csv",
          [dict(late, cancellation_date=d(6))])
    truth.setdefault("lapsed", []).append(new_nb[13]["legal_name"] + " (late cancellation filing)")

    ex = []
    for k, r in enumerate(new_nb[14:16] + wk2[2:3]):
        ex.append({"certificate_no": f"EX-{51000 + k}", "exemption_type": "construction_officer",
                   "entity_name": r.get("legal_name") or r.get("business_name"),
                   "entity_id": r.get("entity_id") or r.get("registry_id"), "officer_name": "Officer (synthetic)",
                   "effective_date": d(30), "expiration_date": d(30 - 730), "revoked_date": ""})
        truth.setdefault("exempt_officers_only", []).append(ex[-1]["entity_name"])
    write(OUT / "coverage" / "exemptions_2026-11-27.csv", ex)

    write(OUT / "do_not_contact.csv", [{"phone": dnc["phone"], "reason": "synthetic do-not-contact entry"}])

    (OUT / "MANIFEST.json").write_text(json.dumps({
        "synthetic": True,
        "notice": "Every name, number, address and identifier in this directory is fictional.",
        "seed": SEED, "demo_cohort_date": DEMO.isoformat(), "expected": truth,
    }, indent=2) + "\n", encoding="utf-8")
    print(f"wrote synthetic data set to {OUT}")


if __name__ == "__main__":
    import sys
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT)
