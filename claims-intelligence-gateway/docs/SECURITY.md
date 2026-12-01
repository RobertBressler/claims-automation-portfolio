# Security

Documents and model output are treated as untrusted input. The controls are layered so that no
single one has to be perfect; detection heuristics are signals for the reviewer, while the
structural controls are what keep the system safe.

| Threat | Controls | Tests |
|---|---|---|
| Prompt injection in a document | Document wrapped in a random boundary and described as data; the model has **no tools**; output must match a schema with no action fields; every value needs a verbatim quote; arithmetic and dates are re-checked deterministically; suspected injection is highlighted and becomes a blocking issue that only a supervisor can override. | `test_security.py::test_model_that_obeys_the_injection_is_caught_by_deterministic_checks`, injection variants in `test_review_findings.py` |
| Unauthorized tool execution | There is no tool interface. The pipeline cannot call review or outbox code; only `review/service.py` creates postings, and only for a signed-in human. | `test_pipeline_has_no_path_to_decisions`, `test_non_human_actors_cannot_decide` |
| Malformed model output | Strict JSON + schema parse, one repair attempt, then `EXTRACTION_FAILED` (cannot be accepted). Truncated output (`finish_reason=length`) is not retried. | `test_extractor.py`, provider tests in `test_review_findings.py` |
| Fabricated values | Quote must be located in the document and contain the value; quotes with several dates must name the field; a bare value with no context is rejected. Unsupported values are withheld. | `test_evidence.py`, `test_evidence_with_several_dates_must_name_the_field` |
| Suspicious model output | Values containing links or instruction-like text are withheld and flagged; only a supervisor can correct those fields, and corrections are screened the same way. | `test_model_value_containing_link_or_instruction_is_withheld`, `test_adjuster_cannot_clear_security_flag_by_correcting` |
| Sensitive data | SSNs masked to the last four and dates of birth removed before the model, the UI, logs and payloads; the SSN is not re-sent downstream; the audit log stores ids and codes, not document text; upload filenames are masked. | `test_ssn_and_dob_are_masked_before_the_model`, redaction tests |
| Unauthorized outbound requests | Every HTTP client is created by `security/egress.py` with an allowlist of host:port built from configuration; plain HTTP is refused for non-loopback hosts; redirects are not followed; remote LLM providers are refused unless `CIG_ALLOW_REMOTE_LLM=true`. | `test_egress_*`, `test_only_the_egress_module_constructs_http_clients` |
| Approval bypass | Server-side checks: signed-in human only, CSRF token bound to the session, version must match, blocking issues need written overrides, security overrides need a supervisor, some issues are not overridable, one outbox row per work item. | `test_review.py`, `test_pages_require_sign_in_and_sessions_expire` |
| Duplicate downstream transactions | Unique outbox row per work item; stable idempotency key; the claims API replays the original receipt and rejects a reused key with a different body. | `test_outbox.py` |
| Audit tampering | HMAC chain with the key and latest head stored outside the database; edits, re-hashing and deleting the newest rows are detected. | `test_audit_*` |
| XSS from document content | All document text is HTML-escaped before highlighting; Jinja auto-escaping elsewhere. | Covered by the adversarial review below (no finding). |

## Adversarial review

A separate adversarial review pass (arranged by the author with AI assistance; not a third-party audit) was run against an earlier build. It reproduced nine issues; the ones
that weakened the approval controls were fixed and now have regression tests in
`tests/test_review_findings.py`: an adjuster could clear a security flag by correcting the
field; pages were readable without signing in; a Referer-based open redirect; incomplete SSN/DOB
masking and an SSN in an audit-logged filename; an unkeyed audit chain that could be recomputed
or truncated; an unvalidated claim number in a request path; host-only and cleartext egress
gaps; and easily evaded injection patterns.

## Not solved here (by design or scope)

- **Sign-in is a demo identity selector, not authentication.** Sessions are signed, expire after
  8 hours and carry a per-session CSRF token, but anyone who can reach the port can choose a
  user. A deployment would use the organisation's single sign-on and role mapping. The app binds
  to 127.0.0.1 by default.
- **Evidence proves a value is in the document, not that it is true.** A forged document with a
  wrong date on a properly labelled line will pass the evidence check; the claim-file
  comparisons and the adjuster are the controls for that.
- **Injection detection is heuristic.** It catches common phrasing, line-split and
  character-substitution variants; it will miss novel wording. It is not relied on for safety.
- **Pattern-based masking** can miss unusual identifier formats; masked and original text are
  both kept in the local database.
- **The audit chain** is tamper-evident only while the key file is protected; it is not anchored
  externally.
- **The simulator** is a demo stand-in, mounted in the same process; it is not a security
  boundary.
