"""Command line: ``python -m coverage_desk <command>``."""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
import tempfile
from datetime import date
from pathlib import Path

from . import cohort, config, db, identity, ledger, outbox, pipeline, report

ROOT = Path(__file__).resolve().parent.parent
SYNTHETIC = ROOT / "data" / "synthetic"


def _demo_date() -> date:
    manifest = json.loads((SYNTHETIC / "MANIFEST.json").read_text(encoding="utf-8"))
    return date.fromisoformat(manifest["demo_cohort_date"])


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def cmd_demo(args) -> int:
    """End to end on synthetic data: ingest, build the cohort, claim and close
    one contact, prove a second claim is refused, deliver the outbox."""
    cfg = config.load(args.config)
    work = Path(args.workdir or tempfile.mkdtemp(prefix="coverage-desk-"))
    work.mkdir(parents=True, exist_ok=True)
    conn = db.connect(work / "desk.sqlite3")
    db.init(conn)
    day = _demo_date()

    with pipeline.run_guard(conn, "ingest") as stats:
        stats.update(pipeline.ingest(conn, SYNTHETIC, cfg))
    print(f"== ingest: {stats['files_new']} files, identity {_pick(stats, 'identity_')},"
          f" coverage {_pick(stats, 'coverage_')}")
    for a in stats["adapters"]:
        print(f"   {a['source']}: {a['rows']} rows, {a['kept']} kept, rejected {a['rejected']}")

    with pipeline.run_guard(conn, "cohort") as cstats:
        res = cohort.build(conn, day, cfg, run_id=cstats["run_id"])
    print(f"\n== cohort {day}: {len(res.entries)} businesses; excluded {res.exclusions}\n")
    print(report.markdown(conn, day))

    if res.entries:
        top = res.entries[0]
        attempt = ledger.claim_initial(conn, canonical_id=top.canonical_id, work_item_id=top.work_item_id,
                                       cohort_date=day, claimed_by="desk-1")
        print(f"== claimed initial contact #{attempt['id']} for {top.display_name} (desk-1)")
        try:
            ledger.claim_initial(conn, canonical_id=top.canonical_id, work_item_id=top.work_item_id,
                                 cohort_date=day, claimed_by="desk-2")
        except ledger.AlreadyClaimed as exc:
            print(f"== second claim refused as designed: {exc}")
        ledger.complete(conn, attempt["id"], "QUOTE_REQUESTED", notes="synthetic demo outcome")

    crm = outbox.JsonlCRM(work / "crm.jsonl")
    print(f"== outbox delivered: {outbox.drain(conn, crm)}")
    reviews = conn.execute("SELECT count(*) FROM identity_review WHERE status = 'OPEN'").fetchone()[0]
    print(f"== identity reviews waiting for a human: {reviews}")
    print(f"\nWorking files: {work}")
    return 0


def _pick(stats: dict, prefix: str) -> dict:
    return {k[len(prefix):]: v for k, v in stats.items() if k.startswith(prefix)}


def _conn(args):
    conn = db.connect(args.db)
    db.init(conn)
    return conn


def cmd_ingest(args) -> int:
    conn = _conn(args)
    with pipeline.run_guard(conn, "ingest") as stats:
        stats.update(pipeline.ingest(conn, Path(args.data), config.load(args.config)))
    _print(stats)
    return 0


def cmd_cohort(args) -> int:
    conn = _conn(args)
    day = date.fromisoformat(args.date)
    with pipeline.run_guard(conn, "cohort") as stats:
        res = cohort.build(conn, day, config.load(args.config), run_id=stats["run_id"], preview=args.preview)
        stats.update(size=len(res.entries), already_frozen=res.already_frozen, exclusions=res.exclusions,
                     short_reason=res.short_reason)
    _print(stats)
    return 0


def cmd_sheet(args) -> int:
    conn = _conn(args)
    day = date.fromisoformat(args.date)
    sys.stdout.write(report.csv_text(conn, day) if args.format == "csv" else report.markdown(conn, day))
    return 0


def cmd_claim(args) -> int:
    conn = _conn(args)
    try:
        a = ledger.claim_initial(conn, canonical_id=args.business, work_item_id=args.work_item,
                                 cohort_date=date.fromisoformat(args.date), claimed_by=args.by)
    except ledger.LedgerError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    _print(dict(a))
    return 0


def cmd_complete(args) -> int:
    try:
        ledger.complete(_conn(args), args.attempt, args.outcome, args.notes)
    except (ledger.LedgerError, ValueError, sqlite3.IntegrityError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    return 0


def cmd_reviews(args) -> int:
    conn = _conn(args)
    if args.resolve:
        with db.tx(conn):
            identity.resolve_review(conn, args.resolve, args.business)
    _print([dict(r) for r in conn.execute("SELECT * FROM identity_review WHERE status = 'OPEN' ORDER BY id")])
    return 0


def cmd_outbox(args) -> int:
    conn = _conn(args)
    with pipeline.run_guard(conn, "outbox") as stats:
        stats.update(outbox.drain(conn, outbox.JsonlCRM(Path(args.crm))))
    _print(stats)
    return 0


def cmd_serve(args) -> int:
    from . import api
    api.serve(db_path=args.db, data_dir=Path(args.data), cfg=config.load(args.config), crm_path=Path(args.crm),
              host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="coverage_desk", description=__doc__)
    p.add_argument("--config", default=None, help="path to lanes.json (default: config/lanes.json)")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("demo", help="run the whole pipeline on the synthetic data set")
    d.add_argument("--workdir", help="keep the demo database here instead of a temp dir")
    d.set_defaults(fn=cmd_demo)

    def with_db(sp):
        sp.add_argument("--db", required=True)
        return sp

    s = with_db(sub.add_parser("ingest")); s.add_argument("--data", default=str(SYNTHETIC)); s.set_defaults(fn=cmd_ingest)
    s = with_db(sub.add_parser("cohort")); s.add_argument("--date", required=True)
    s.add_argument("--preview", action="store_true"); s.set_defaults(fn=cmd_cohort)
    s = with_db(sub.add_parser("sheet")); s.add_argument("--date", required=True)
    s.add_argument("--format", choices=["md", "csv"], default="md"); s.set_defaults(fn=cmd_sheet)
    s = with_db(sub.add_parser("claim")); s.add_argument("--business", type=int, required=True)
    s.add_argument("--work-item", type=int, required=True); s.add_argument("--date", required=True)
    s.add_argument("--by", required=True); s.set_defaults(fn=cmd_claim)
    s = with_db(sub.add_parser("complete")); s.add_argument("--attempt", type=int, required=True)
    s.add_argument("--outcome", choices=sorted(ledger.OUTCOMES), required=True); s.add_argument("--notes")
    s.set_defaults(fn=cmd_complete)
    s = with_db(sub.add_parser("reviews")); s.add_argument("--resolve", type=int)
    s.add_argument("--business", type=int); s.set_defaults(fn=cmd_reviews)
    s = with_db(sub.add_parser("outbox")); s.add_argument("--crm", required=True); s.set_defaults(fn=cmd_outbox)
    s = with_db(sub.add_parser("serve")); s.add_argument("--data", default=str(SYNTHETIC))
    s.add_argument("--crm", required=True); s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765); s.set_defaults(fn=cmd_serve)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.cmd == "serve" else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    return args.fn(args)
