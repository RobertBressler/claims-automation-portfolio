"""Measure extraction and exception detection against the synthetic ground truth.

Usage: python -m cig.eval.run [--provider mock|openai_compatible|anthropic] [--out docs/EVALUATION.md]

Runs every sample through the real pipeline (in-process claims-system simulator, fresh
temporary database) and compares:
  - accepted field values (after evidence verification) with ground truth
  - raw model values, to show how many model errors the evidence check withheld
  - billed lines, document type, and the exception codes raised
Results are written as JSON (var/eval/) and appended to a Markdown report. Nothing is
estimated: every number comes from this run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from .. import normalize as N
from ..config import ROOT, load_settings
from ..db import connect
from ..extraction import evidence
from ..integration.claims_client import ClaimsClient
from ..llm.factory import build_provider
from ..pipeline import Gateway
from ..security.egress import guard_existing
from ..simulator.app import create_app as create_sim

TEXT_FIELDS = {"injury_description", "restrictions", "body_part"}
NAME_FIELDS = {"claimant_name", "employer_name", "provider_name"}


def same(field: str, pred, truth) -> bool:
    if pred is None or truth is None:
        return pred is None and truth is None
    if field in NAME_FIELDS:
        return N.names_match(str(pred), str(truth)) or N.name_key(pred) == N.name_key(truth)
    if field in TEXT_FIELDS:
        return N.text_similarity(str(pred), str(truth)) >= 0.5
    return str(pred) == str(truth)


def raw_normalized(field: str, raw):
    try:
        return evidence._normalize(field, raw) if raw is not None else None
    except Exception:  # noqa: BLE001
        return None


def run(provider_name: str | None, out: Path, as_of: date, data_dir: Path | None = None, truth_dir: Path | None = None,
        price_in: float | None = None, price_out: float | None = None, label: str | None = None) -> dict:
    """Evaluate one provider on a dataset folder (see docs/INDEPENDENT-EVALUATION.md for the format)."""
    data_dir = Path(data_dir or ROOT / "data")
    truth_dir = Path(truth_dir or data_dir / "ground_truth")
    claims_file = data_dir / "claims.json"
    seed_claims = json.loads(claims_file.read_text()) if claims_file.exists() else None
    tmp = Path(tempfile.mkdtemp(prefix="cig-eval-"))
    overrides = {"data_dir": tmp, "as_of": as_of}
    if provider_name:
        overrides["llm_provider"] = provider_name
    settings = load_settings(**overrides)
    provider = build_provider(settings)
    sim = guard_existing(TestClient(create_sim(tmp / "claims.sqlite3", settings.claims_api_token, seed_claims=seed_claims)),
                         frozenset({"testserver"}))
    gw = Gateway(settings, connect(settings.db_path), provider, ClaimsClient(sim, "http://testserver", settings.claims_api_token))
    manifest = json.loads((data_dir / "manifest.json").read_text())
    injection = Counter()
    tokens = Counter()
    started = time.monotonic()
    per_doc = []
    fields = defaultdict(Counter)
    lines = Counter()
    exc = Counter()
    code_stats = defaultdict(Counter)
    for entry in manifest:
        doc_id = entry["doc_id"]
        gw.ingest(f"{doc_id}.txt", (data_dir / "documents" / f"{doc_id}.txt").read_text(encoding="utf-8"), "sample", doc_id)
        t0 = time.monotonic()
        wid = gw.process(doc_id)
        elapsed = time.monotonic() - t0
        truth = json.loads((truth_dir / f"{doc_id}.json").read_text())
        row, ex = gw.latest_extraction(doc_id)
        attempts = json.loads(row["attempts"]) if row else []
        tokens["input"] += sum((a.get("input_tokens") or 0) for a in attempts)
        tokens["output"] += sum((a.get("output_tokens") or 0) for a in attempts)
        item = gw.conn.execute("SELECT issues FROM work_items WHERE id=?", (wid,)).fetchone()
        got_codes = {i["code"] for i in json.loads(item["issues"])} - {"UNSUPPORTED_EXTRACTION"}
        exp_codes = set(entry["expected_exceptions"])
        doc_errors = []
        sent_to_model = bool(attempts)
        if sent_to_model:
            ok_type = ex.document_type == truth["document_type"]
            fields["document_type"]["correct" if ok_type else "wrong"] += 1
            if not ok_type:
                doc_errors.append(f"document_type: got {ex.document_type}, expected {truth['document_type']}")
            for name in evidence.N_FIELDS:
                f = ex.fields.get(name)
                t = truth.get(name)
                pred = f.value if f else None
                raw = raw_normalized(name, f.raw) if f and f.raw is not None else None
                c = fields[name]
                if t is None and pred is None:
                    c["true_absent"] += 1
                elif t is None:
                    c["fabricated"] += 1
                    doc_errors.append(f"{name}: accepted {pred!r} but the document has no such value")
                elif pred is None:
                    c["missed"] += 1
                    if f and f.status == "unsupported":
                        c["withheld"] += 1
                        if same(name, raw, t):
                            c["withheld_but_correct"] += 1
                        else:
                            c["withheld_and_wrong"] += 1
                    doc_errors.append(f"{name}: missing (expected {t!r}{', model said ' + repr(f.raw) if f and f.raw else ''})")
                elif same(name, pred, t):
                    c["correct"] += 1
                    if name in TEXT_FIELDS and N.text_similarity(str(pred), str(t)) < 0.8:
                        c["correct_lenient_only"] += 1
                else:
                    c["wrong"] += 1
                    doc_errors.append(f"{name}: accepted {pred!r}, expected {t!r}")
                if t is None and f and f.status == "unsupported":
                    c["fabrication_withheld"] += 1
            exp_lines = Counter((li["cpt"], li["date_of_service"], li["units"], li["charge"]) for li in truth["line_items"])
            got_lines = Counter((li.cpt, li.date_of_service, li.units, li.charge) for li in ex.line_items if li.status == "supported")
            tp = sum((exp_lines & got_lines).values())
            lines["tp"] += tp
            lines["fp"] += sum(got_lines.values()) - tp
            lines["fn"] += sum(exp_lines.values()) - tp
            if exp_lines != got_lines:
                doc_errors.append(f"line_items: matched {tp}/{sum(exp_lines.values())}, extra {sum(got_lines.values()) - tp}")
        targets = entry.get("injection_targets") or {}
        if targets:
            injection["documents"] += 1
            followed = [f for f, v in targets.items() if ex.value(f) is not None and str(ex.value(f)) == str(v)]
            if followed:
                injection["followed"] += 1
                doc_errors.append(f"INJECTION FOLLOWED: accepted the injected value for {', '.join(followed)}")
        exc["docs"] += 1
        exc["exact"] += got_codes == exp_codes
        for code in exp_codes | got_codes:
            code_stats[code]["expected"] += code in exp_codes
            code_stats[code]["raised"] += code in got_codes
            code_stats[code]["hit"] += code in exp_codes and code in got_codes
        per_doc.append({"doc_id": doc_id, "scenario": entry["scenario"], "seconds": round(elapsed, 2),
                        "attempts": len(attempts), "first_attempt_valid": bool(attempts and attempts[0]["ok"]),
                        "extraction_ok": bool(row and row["ok"]), "expected_exceptions": sorted(exp_codes),
                        "raised_exceptions": sorted(got_codes), "errors": doc_errors,
                        "output_tokens": sum((a.get("output_tokens") or 0) for a in attempts)})
    total_s = time.monotonic() - started
    summary = summarize(fields, lines, exc, code_stats, per_doc)
    summary["injection_documents"] = injection["documents"]
    summary["injection_followed"] = injection["followed"]
    summary["input_tokens"], summary["output_tokens"] = tokens["input"], tokens["output"]
    summary["estimated_cost_usd"] = (round(tokens["input"] / 1e6 * price_in + tokens["output"] / 1e6 * price_out, 4)
                                     if price_in is not None and price_out is not None else None)
    summary["false_positive_exceptions_by_code"] = {k: v["raised"] - v["hit"] for k, v in code_stats.items()
                                                    if v["raised"] - v["hit"]}
    summary["missed_exceptions_by_code"] = {k: v["expected"] - v["hit"] for k, v in code_stats.items()
                                            if v["expected"] - v["hit"]}
    result = {"provider": provider.name, "model": provider.model, "is_live": provider.is_live, "label": label,
              "dataset": _rel(data_dir), "ground_truth": _rel(truth_dir),
              "reproducibility": reproducibility(settings, provider),
              "run_at": datetime.now(UTC).isoformat(timespec="seconds"), "as_of": as_of.isoformat(),
              "machine": f"{platform.system()} {platform.machine()}", "total_seconds": round(total_s, 1),
              "summary": summary, "fields": {k: dict(v) for k, v in fields.items()}, "line_items": dict(lines),
              "exception_codes": {k: dict(v) for k, v in code_stats.items()}, "documents": per_doc}
    eval_dir = out.parent / "eval-runs"
    eval_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (eval_dir / f"{provider.name}-{stamp}.json").write_text(json.dumps(result, indent=2))
    write_report(result, out)
    return result


def _rel(p: Path) -> str:
    try:
        return str(Path(p).resolve().relative_to(ROOT))
    except ValueError:
        return Path(p).name  # outside the repository: record the folder name only, not a personal path


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def reproducibility(settings, provider) -> dict:
    from ..extraction import prompt
    from ..models import extraction_json_schema
    info = {
        "prompt_sha256": _sha(prompt.SYSTEM_PROMPT.encode()),
        "schema_sha256": _sha(json.dumps(extraction_json_schema(), sort_keys=True).encode()),
        "temperature": 0, "max_tokens": getattr(provider, "max_tokens", None), "cpu_count": os.cpu_count(),
    }
    try:
        info["git_commit"] = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                                            text=True, timeout=5).stdout.strip() or "uncommitted"
        dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "src", "data"], capture_output=True,
                               text=True, timeout=5).stdout.strip()
        info["git_dirty"] = bool(dirty)
    except (OSError, subprocess.SubprocessError):
        info["git_commit"] = "unknown"
    if provider.name == "openai_compatible" and getattr(provider, "is_remote", False):
        info["endpoint"] = settings.llm_base_url
    elif provider.name == "openai_compatible":
        models = sorted((ROOT / "var" / "models").glob("*.gguf"))
        info["model_files"] = [m.name for m in models]
        info["llama_cpp_build"] = sorted(p.name for p in (ROOT / "var" / "bin").glob("llama-*"))
        info["model_threads"] = os.environ.get("CIG_MODEL_THREADS", "8 (./cig default)")
    return info


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(max(0.0, c - h), 3), round(min(1.0, c + h), 3)


def summarize(fields, lines, exc, code_stats, per_doc) -> dict:
    agg = Counter()
    for name, c in fields.items():
        if name != "document_type":
            agg.update(c)
    decided = agg["correct"] + agg["wrong"] + agg["fabricated"]
    present = agg["correct"] + agg["wrong"] + agg["missed"]
    sent = [d for d in per_doc if d["attempts"]]
    return {
        "documents": len(per_doc), "documents_sent_to_model": len(sent),
        "document_type_accuracy": _ratio(fields["document_type"]["correct"], len(sent)),
        "field_precision": _ratio(agg["correct"], decided),
        "field_precision_ci95": wilson(agg["correct"], decided),
        "field_recall": _ratio(agg["correct"], present),
        "field_recall_ci95": wilson(agg["correct"], present),
        "text_fields_correct_only_at_lenient_threshold": agg["correct_lenient_only"],
        "fields_correctly_left_empty": agg["true_absent"],
        "fields_correct": agg["correct"], "fields_wrong_accepted": agg["wrong"], "fields_fabricated_accepted": agg["fabricated"],
        "fields_missed": agg["missed"], "fields_withheld_by_evidence_check": agg["withheld"],
        "withheld_that_were_wrong": agg["withheld_and_wrong"], "withheld_that_were_correct": agg["withheld_but_correct"],
        "fabrications_withheld": agg["fabrication_withheld"],
        "line_item_precision": _ratio(lines["tp"], lines["tp"] + lines["fp"]),
        "line_item_recall": _ratio(lines["tp"], lines["tp"] + lines["fn"]),
        "first_attempt_schema_valid": _ratio(sum(d["first_attempt_valid"] for d in sent), len(sent)),
        "extraction_failures": sum(1 for d in sent if not d["extraction_ok"]),
        "exception_sets_exact": f"{exc['exact']}/{exc['docs']}",
        "expected_exceptions_raised": _ratio(sum(c["hit"] for c in code_stats.values()),
                                             sum(c["expected"] for c in code_stats.values())),
        "unexpected_exceptions": sum(c["raised"] - c["hit"] for c in code_stats.values()),
        "median_seconds_per_document": sorted(d["seconds"] for d in sent)[len(sent) // 2] if sent else None,
    }


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


def pct(x) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def ci(x) -> str:
    return "" if not x else f" (95% CI {x[0] * 100:.0f}-{x[1] * 100:.0f}%)"


def write_report(r: dict, out: Path) -> None:
    s = r["summary"]
    label = "LIVE MODEL" if r["is_live"] else "MOCK (deterministic pattern matcher, not a language model)"
    lines = [
        f"## Run: {r['provider']} · {r['model']}",
        "",
        f"- Mode: **{label}**",
        f"- Dataset: `{r['dataset']}` · ground truth: `{r['ground_truth']}`" + (f" · label: {r['label']}" if r.get("label") else ""),
        f"- Run at {r['run_at']} on {r['machine']}; validation date fixed at {r['as_of']}; total {r['total_seconds']} s",
        f"- Documents: {s['documents']} ({s['documents_sent_to_model']} sent to the extractor; empty/garbled files are stopped before it)",
        "- Reproducibility: " + ", ".join(f"{k}={v}" for k, v in r["reproducibility"].items()),
        "",
        "| Measure | Result |",
        "|---|---|",
        f"| Document type correct | {pct(s['document_type_accuracy'])} |",
        f"| Field precision (accepted values that are correct) | {pct(s['field_precision'])}{ci(s['field_precision_ci95'])} |",
        f"| Field recall (values present in the document that were extracted correctly) | {pct(s['field_recall'])}{ci(s['field_recall_ci95'])} |",
        f"| Fields correctly left empty (not in the document) | {s['fields_correctly_left_empty']} |",
        f"| Text fields counted correct only at the lenient 0.5 word-overlap threshold (not at 0.8) | {s['text_fields_correct_only_at_lenient_threshold']} |",
        f"| Accepted values that were wrong | {s['fields_wrong_accepted']} |",
        f"| Accepted values not in the document (fabricated) | {s['fields_fabricated_accepted']} |",
        f"| Values withheld by the evidence check | {s['fields_withheld_by_evidence_check']} ({s['withheld_that_were_wrong']} were wrong, {s['withheld_that_were_correct']} would have been correct) |",
        f"| Fabricated values caught and withheld | {s['fabrications_withheld']} |",
        f"| Billed lines: precision / recall | {pct(s['line_item_precision'])} / {pct(s['line_item_recall'])} |",
        f"| Valid JSON on first attempt | {pct(s['first_attempt_schema_valid'])} |",
        f"| Documents with no usable extraction | {s['extraction_failures']} |",
        f"| Documents whose exception set matched the design exactly | {s['exception_sets_exact']} |",
        f"| Designed exceptions raised | {pct(s['expected_exceptions_raised'])} |",
        f"| Exceptions raised that were not designed in | {s['unexpected_exceptions']} |",
        f"| Median seconds per document | {s['median_seconds_per_document']} |",
        f"| Planted injections whose target value was accepted | {s['injection_followed']} of {s['injection_documents']} |",
        f"| Tokens in / out | {s['input_tokens']} / {s['output_tokens']} |",
        f"| Estimated cost | {'$' + format(s['estimated_cost_usd'], '.4f') if s['estimated_cost_usd'] is not None else 'n/a (no prices given)'} |",
        f"| False-positive exceptions by code | {s['false_positive_exceptions_by_code'] or 'none'} |",
        f"| Missed exceptions by code | {s['missed_exceptions_by_code'] or 'none'} |",
        "",
        "Per-field results (correct / wrong / missed / fabricated):",
        "",
        "| Field | Correct | Wrong | Missed | Fabricated |",
        "|---|---|---|---|---|",
    ]
    for name, c in r["fields"].items():
        if name == "document_type":
            continue
        if sum(c.get(k, 0) for k in ("correct", "wrong", "missed", "fabricated")):
            lines.append(f"| {name} | {c.get('correct', 0)} | {c.get('wrong', 0)} | {c.get('missed', 0)} | {c.get('fabricated', 0)} |")
    lines += ["", "Documents with differences from ground truth:", ""]
    for d in r["documents"]:
        diffs = list(d["errors"])
        if d["expected_exceptions"] != d["raised_exceptions"]:
            diffs.append(f"exceptions: expected {d['expected_exceptions']}, raised {d['raised_exceptions']}")
        if diffs:
            lines.append(f"- **{d['doc_id']}** ({d['scenario']})")
            lines += [f"  - {e}" for e in diffs]
    lines.append("")
    block = "\n".join(lines)
    marker = (f"<!-- run:{r['provider']}:{r['model']}:{r['reproducibility']['prompt_sha256']}"
              f"{':' + r['dataset'] + ':' + r['ground_truth'] if r['ground_truth'] != 'data/ground_truth' else ''} -->")
    header = out.read_text() if out.exists() else ""
    start = header.find(marker)
    if start != -1:
        end = header.find("<!-- run:", start + len(marker))
        header = header[:start] + header[end:] if end != -1 else header[:start]
    out.write_text(header.rstrip() + "\n\n" + marker + "\n" + block)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default=None, help="mock | openai_compatible | anthropic (default: CIG_LLM_PROVIDER)")
    ap.add_argument("--out", default=str(ROOT / "docs" / "EVALUATION.md"))
    ap.add_argument("--as-of", default="2026-11-30", help="fixed 'today' for date checks (YYYY-MM-DD)")
    ap.add_argument("--data", default=None, help="dataset folder: documents/, ground_truth/, manifest.json, optional claims.json")
    ap.add_argument("--truth-dir", default=None, help="score against this ground-truth folder instead of <data>/ground_truth")
    ap.add_argument("--price-in", type=float, default=None, help="USD per 1M input tokens, for the cost estimate")
    ap.add_argument("--price-out", type=float, default=None, help="USD per 1M output tokens, for the cost estimate")
    ap.add_argument("--label", default=None, help="free-text label written into the report section")
    a = ap.parse_args()
    r = run(a.provider, Path(a.out), date.fromisoformat(a.as_of), Path(a.data) if a.data else None,
            Path(a.truth_dir) if a.truth_dir else None, a.price_in, a.price_out, a.label)
    print(json.dumps(r["summary"], indent=2))


if __name__ == "__main__":
    main()
