"""Document pipeline: ingest -> mask -> scan -> extract -> verify -> match claim -> validate -> queue.

Nothing here can approve, post or pay. The pipeline's only output is a work item waiting for
a person (see review/service.py).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from dataclasses import asdict
from pathlib import Path

import httpx

from . import audit
from .config import ROOT, Settings
from .db import DB, Tx
from .extraction import evidence, extractor
from .integration.claims_client import ClaimsClient
from .llm.base import LLMProvider
from .models import NormalizedExtraction, ValidationIssue
from .retrieval import search as R
from .security import injection, redaction
from .validation import rules

SAMPLES = ROOT / "data" / "documents"
MANIFEST = ROOT / "data" / "manifest.json"
SECURITY_CODES = {"PROMPT_INJECTION_SUSPECTED", "MODEL_OUTPUT_SUSPICIOUS"}


def content_hash(text: str) -> str:
    return hashlib.sha256("\n".join(line.rstrip() for line in text.strip().splitlines()).encode()).hexdigest()


class Gateway:
    def __init__(self, settings: Settings, conn: DB, provider: LLMProvider, claims: ClaimsClient):
        self.settings = settings
        self.conn = conn
        self.provider = provider
        self.claims = claims
        audit.configure(settings.data_dir)
        if not conn.execute("SELECT 1 FROM reference_fts LIMIT 1").fetchone():
            R.index(conn)

    # ------------------------------------------------------------------ ingest
    def ingest(self, filename: str, text: str, source: str = "upload", doc_id: str | None = None) -> str:
        doc_id = doc_id or "UP-" + secrets.token_hex(3).upper()
        masked, counts = redaction.mask(text)
        with Tx(self.conn) as c:
            c.execute("INSERT INTO documents(id, filename, source, received_at, content_sha256, original_text, masked_text, "
                      "redactions, status) VALUES (?,?,?,?,?,?,?,?, 'queued')",
                      (doc_id, filename, source, audit.now(), content_hash(text), text, masked, json.dumps(counts)))
        audit.record(self.conn, "intake", "document.received", doc_id, filename=redaction.mask(filename)[0][:80], source=source,
                     chars=len(text), redactions=counts)
        return doc_id

    def ingest_samples(self) -> list[str]:
        ids = []
        for entry in json.loads(MANIFEST.read_text()):
            if self.conn.execute("SELECT 1 FROM documents WHERE id=?", (entry["doc_id"],)).fetchone():
                continue
            text = (SAMPLES / f"{entry['doc_id']}.txt").read_text(encoding="utf-8")
            ids.append(self.ingest(f"{entry['doc_id']}.txt", text, "sample", entry["doc_id"]))
        return ids

    # ------------------------------------------------------------------ process
    def process(self, doc_id: str) -> int:
        doc = self.conn.execute("SELECT rowid, * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if doc is None:
            raise KeyError(doc_id)
        wi = self.conn.execute("SELECT status FROM work_items WHERE document_id=?", (doc_id,)).fetchone()
        if wi and wi["status"] in ("approved", "rejected"):
            raise PermissionError("a decided document cannot be reprocessed")
        with Tx(self.conn) as c:
            c.execute("UPDATE documents SET status='processing' WHERE id=?", (doc_id,))
        text = doc["masked_text"]
        findings = injection.scan(text)
        issues: list[ValidationIssue] = []
        normalized = NormalizedExtraction()
        attempts_json, ok, error, model = "[]", False, None, self.provider.model

        unreadable = rules.readability_issue(text)
        if unreadable:
            issues.append(ValidationIssue(code="UNREADABLE_DOCUMENT", severity="blocking",
                                          message=f"Not sent for extraction: {unreadable}."))
            error = unreadable
        else:
            outcome = extractor.extract(self.provider, doc_id, text)
            attempts_json = json.dumps([asdict(a) for a in outcome.attempts])
            ok, error = outcome.ok, outcome.error
            if outcome.attempts and outcome.attempts[-1].model:
                model = outcome.attempts[-1].model
            if outcome.ok:
                normalized = evidence.verify(outcome.extraction, text)
            else:
                issues.append(ValidationIssue(code="EXTRACTION_FAILED", severity="blocking",
                                              message=f"No usable model output after {len(outcome.attempts)} attempt(s): {error}"))
        # model output that looks like an instruction or a link is withheld and flagged
        for f in normalized.fields.values():
            reason = injection.suspicious_value(f.raw)
            if reason and f.status != "absent":
                f.status, f.value, f.note = "unsupported", None, f"withheld: model value {reason}"
                issues.append(ValidationIssue(code="MODEL_OUTPUT_SUSPICIOUS", severity="blocking", field=f.name,
                                              message=f"{f.name.replace('_', ' ').capitalize()}: model value {reason}."))
        with Tx(self.conn) as c:
            c.execute("INSERT INTO extractions(document_id, created_at, provider, model, is_live, ok, error, attempts, result) "
                      "VALUES (?,?,?,?,?,?,?,?,?)",
                      (doc_id, audit.now(), self.provider.name, model, int(self.provider.is_live), int(ok), error,
                       attempts_json, normalized.model_dump_json()))
        audit.record(self.conn, f"model:{self.provider.name}", "document.extracted", doc_id, ok=ok, model=model,
                     live=self.provider.is_live, error=error,
                     unsupported=[f.name for f in normalized.fields.values() if f.status == "unsupported"])
        return self._evaluate(doc_id, normalized, issues, findings)

    def _evaluate(self, doc_id: str, normalized: NormalizedExtraction, base_issues: list[ValidationIssue],
                  findings: list | None = None) -> int:
        doc = self.conn.execute("SELECT rowid, * FROM documents WHERE id=?", (doc_id,)).fetchone()
        issues = list(base_issues)
        if findings is None:
            findings = injection.scan(doc["masked_text"])
        if findings:
            kinds = sorted({f.kind for f in findings})
            issues.append(ValidationIssue(
                code="PROMPT_INJECTION_SUSPECTED", severity="blocking",
                message="The document contains text addressed to an automated system (" + ", ".join(kinds) +
                        "). It has no authority; review the highlighted text."))
        claim_file = suggested = None
        claim_no = normalized.value("claim_number")
        if normalized.document_type != "unknown" and not any(i.code in {"UNREADABLE_DOCUMENT", "EXTRACTION_FAILED"} for i in issues):
            try:
                if claim_no:
                    claim_file = self.claims.get_claim(claim_no)
                if claim_file is None and normalized.value("claimant_name"):
                    hits = self.claims.find_by_claimant(normalized.value("claimant_name"))
                    suggested = hits[0] if len(hits) == 1 else None
            except (httpx.HTTPError, RuntimeError) as e:
                issues.append(ValidationIssue(code="CLAIMS_SYSTEM_UNAVAILABLE", severity="blocking",
                                              message=f"Claim file lookup failed ({type(e).__name__}); retry processing."))
            prior = [rules.PriorDocument(r["id"], r["content_sha256"], r["document_type"] or "",
                                         *self._prior_fields(r["id"]))
                     for r in self.conn.execute(
                         "SELECT d.id, d.content_sha256, w.document_type FROM documents d "
                         "LEFT JOIN work_items w ON w.document_id = d.id WHERE d.rowid < ? ORDER BY d.rowid", (doc["rowid"],))]
            ctx = rules.Context(doc_id, doc["content_sha256"], claim_file, suggested, prior, self.settings.today())
            issues += rules.validate(normalized, ctx, self.conn)
        elif normalized.document_type == "unknown" and not issues:
            issues += rules.validate(normalized, rules.Context(doc_id, doc["content_sha256"], None, None, [],
                                                               self.settings.today()), self.conn)
        # attach citations for issues raised outside the rule engine
        col = rules.Collector(self.conn)
        for i in issues:
            if i.citation is None:
                col.add(i.code, i.severity, i.message, i.field)
                i.citation, i.citation_text = col.items[-1].citation, col.items[-1].citation_text
        matched = claim_file["claim_number"] if claim_file else None
        now = audit.now()
        with Tx(self.conn) as c:
            existing = c.execute("SELECT id FROM work_items WHERE document_id=?", (doc_id,)).fetchone()
            payload = (claim_no, matched, normalized.document_type, json.dumps([i.model_dump() for i in issues]),
                       json.dumps([f.__dict__ for f in findings]), now)
            if existing:
                c.execute("UPDATE work_items SET claim_number=?, matched_claim=?, document_type=?, issues=?, "
                          "injection_findings=?, updated_at=?, version=version+1 WHERE id=?", (*payload, existing["id"]))
                wid = existing["id"]
            else:
                wid = c.execute("INSERT INTO work_items(claim_number, matched_claim, document_type, issues, injection_findings, "
                                "updated_at, document_id, status) VALUES (?,?,?,?,?,?,?, 'pending_review')",
                                (*payload, doc_id)).lastrowid
            c.execute("UPDATE documents SET status='ready' WHERE id=?", (doc_id,))
        audit.record(self.conn, "validator", "document.validated", doc_id, work_item=wid,
                     issues=sorted({i.code for i in issues}), matched_claim=matched)
        return wid

    def _prior_fields(self, doc_id: str) -> tuple[str | None, str | None, str | None]:
        r = self.conn.execute("SELECT result FROM extractions WHERE document_id=? ORDER BY id DESC LIMIT 1", (doc_id,)).fetchone()
        if not r or not r["result"]:
            return None, None, None
        ex = NormalizedExtraction.model_validate_json(r["result"])
        return ex.value("provider_npi"), ex.value("provider_name"), ex.value("invoice_number")

    # ------------------------------------------------------------------ helpers
    def latest_extraction(self, doc_id: str) -> tuple[sqlite3.Row | None, NormalizedExtraction]:
        r = self.conn.execute("SELECT * FROM extractions WHERE document_id=? ORDER BY id DESC LIMIT 1", (doc_id,)).fetchone()
        return r, (NormalizedExtraction.model_validate_json(r["result"]) if r and r["result"] else NormalizedExtraction())

    def revalidate(self, doc_id: str) -> int:
        """Re-run deterministic validation after a human correction (no model call)."""
        row, ex = self.latest_extraction(doc_id)
        base = []
        if row is not None and not row["ok"]:
            base.append(ValidationIssue(code="UNREADABLE_DOCUMENT" if row["attempts"] == "[]" else "EXTRACTION_FAILED",
                                        severity="blocking", message=f"No usable extraction: {row['error']}."))
        for f in ex.fields.values():
            if f.status == "unsupported" and f.note and f.note.startswith("withheld"):
                base.append(ValidationIssue(code="MODEL_OUTPUT_SUSPICIOUS", severity="blocking", field=f.name,
                                            message=f"{f.name.replace('_', ' ').capitalize()}: {f.note}."))
        return self._evaluate(doc_id, ex, base)

    def save_extraction(self, doc_id: str, ex: NormalizedExtraction) -> None:
        with Tx(self.conn) as c:
            last = c.execute("SELECT id FROM extractions WHERE document_id=? ORDER BY id DESC LIMIT 1", (doc_id,)).fetchone()
            c.execute("UPDATE extractions SET result=? WHERE id=?", (ex.model_dump_json(), last["id"]))


def sample_ids() -> list[str]:
    return [e["doc_id"] for e in json.loads(Path(MANIFEST).read_text())]
