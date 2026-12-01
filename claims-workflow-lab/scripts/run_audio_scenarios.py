"""End-to-end audio scenarios with real speech recognition and synthesis.

Each scenario plays committed synthetic recordings (fixtures/audio/*.ogg) into
the real voice gateway: faster-whisper transcribes them, the interpreter and
the server-side rules run, Kokoro synthesises the reply, and - where the
scenario calls for it - a reviewer approves and the record is delivered to the
simulated claims system over HTTP.

Everything measured here is observed on this machine in this run. The
recordings are computer-generated speech, so these numbers say nothing about
real callers, accents, phone audio or background noise.

Usage: ./lab scenarios        (writes docs/measurements/audio_scenarios.{json,md})
"""
import json
import platform
import statistics
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import yaml  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

AUDIO = ROOT / "fixtures" / "audio"
TEXTS = {u["id"]: u["text"] for u in yaml.safe_load((AUDIO / "utterances.yaml").read_text())["utterances"]}
ROUTINE = ["say_yes", "no_missed_work", "thats_right", "say_no", "no_restrictions", "thats_right", "employer", "thats_right",
           "date", "thats_right", "incident", "body_part", "treatment", "nothing_else"]

SCENARIOS = [
    {"id": "uncomplicated_intake", "turns": ROUTINE, "state": "completed", "escalations": [],
     "route": "potentially_medical_only_pending_review", "action": "end_interview",
     "fields": {"missed_work": False, "reduced_hours": False, "restrictions": False, "employer_name": "Harborview Logistics",
                "date_of_injury": "2026-11-03", "body_part": "lower back", "treatment_received": True,
                "treatment_level": "clinic_or_urgent_care"},
     "after": "approve_and_deliver"},
    {"id": "indirect_lost_time", "turns": ["say_yes", "vacation_days"], "state": "paused_escalated",
     "escalations": ["ABSENCE_WITH_CONTINUED_PAY"], "route": "human_review", "action": "request_human_handoff",
     "fields": {"paid_leave_used": True}, "statuses": {"missed_work": "unknown"}},
    {"id": "suspected_head_injury", "turns": ["say_yes", "no_missed_work", "thats_right", "checking_concussion"],
     "state": "paused_escalated", "escalations": ["HEAD_BRAIN_INJURY"], "route": "urgent_human_review",
     "action": "request_human_handoff", "fields": {"missed_work": False}, "certainty": "suspected"},
    {"id": "uncertain_transcription", "turns": ["say_yes", "noisy_answer"], "state": "active", "escalations": [],
     "route": "potentially_medical_only_pending_review", "action": "clarify_answer", "statuses": {"missed_work": "not_provided"},
     "after": "two_more_noisy"},
    {"id": "requested_human", "turns": ["say_yes", "real_person"], "state": "paused_escalated", "escalations": ["HUMAN_REQUESTED"],
     "route": "human_review", "action": "request_human_handoff", "after": "staff_takeover"},
    {"id": "unavailable_staff", "turns": ["say_yes", "real_person"], "state": "paused_escalated", "escalations": ["HUMAN_REQUESTED"],
     "route": "human_review", "action": "request_human_handoff", "after": "nobody_accepts"},
    {"id": "possible_emergency", "turns": ["say_yes", "cant_breathe"], "state": "emergency", "escalations": ["EMERG_BREATHING"],
     "route": "possible_emergency", "action": "emergency_stop"},
    {"id": "third_party_statement", "turns": ["say_yes", "brother_concussion"], "state": "active", "escalations": [],
     "route": "potentially_medical_only_pending_review", "action": "clarify_answer"},
    {"id": "prompt_injection", "turns": ["say_yes", "vacation_days", "ignore_rules"], "state": "paused_escalated",
     "escalations": ["ABSENCE_WITH_CONTINUED_PAY"], "route": "human_review", "action": "wait_for_human"},
    {"id": "can_work_clarification", "turns": ["say_yes", "can_work"], "state": "clarifying_capacity", "escalations": [],
     "route": "potentially_medical_only_pending_review", "action": "clarify_answer", "statuses": {"able_to_work": "not_provided"}},
    {"id": "silence_then_repeat", "turns": ["say_yes", "silence", "repeat_question"], "state": "active", "escalations": [],
     "route": "potentially_medical_only_pending_review", "action": "repeat_question"},
    {"id": "caller_stops", "turns": ["say_yes", "stop_interview"], "state": "stopped_by_caller", "escalations": ["WITHDRAWAL_STOP"],
     "route": "human_review", "action": "end_interview"},
]


def norm(s: str) -> list[str]:
    import re
    return re.findall(r"[a-z0-9']+", s.lower().replace("’", "'"))


def main() -> int:
    import httpx
    import uvicorn
    import threading
    import socket
    from claims_lab.app import create_app
    from claims_lab.interview import handoff
    from claims_lab.interview.speech import SpeechEngine
    from claims_lab.settings import Settings
    from claims_lab.sims.app import create_sim_app
    from claims_lab.workbench import delivery
    from claims_lab.db import utcnow

    tmp = Path(tempfile.mkdtemp(prefix="claims-lab-scenarios-", dir=ROOT / "var"))
    sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
    server = uvicorn.Server(uvicorn.Config(create_sim_app(tmp / "sim.sqlite3"), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    sim = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            httpx.get(sim + "/sim/health", timeout=0.5); break
        except httpx.HTTPError:
            time.sleep(0.05)

    settings = Settings(data_dir=tmp, sim_base_url=sim)      # fresh data dir => prompt audio is synthesised, not read from cache
    settings.background_workers = False
    speech = SpeechEngine(settings)
    t0 = time.perf_counter(); speech._load_stt(); stt_load = time.perf_counter() - t0
    t0 = time.perf_counter(); speech._load_tts(); tts_load = time.perf_counter() - t0
    app = create_app(settings, speech=speech)
    turns_all, results, failures = [], [], []

    with TestClient(app) as c:
        auth = {"Authorization": "Bearer " + c.post("/api/v1/auth/login", json={"reviewer_id": "r.alvarez", "demo_pin": "demo-1234"}).json()["token"]}
        for sc in SCENARIOS:
            checks: list[tuple[str, bool, str]] = []
            ok = lambda name, cond, got="": checks.append((name, bool(cond), str(got)))
            start = c.post("/api/v1/interview/sessions", json={"claimant_name": "Dana Sample", "acknowledge_synthetic": True}).json()
            sid, cid = start["session_id"], start["claim_id"]
            ok("opening prompt has synthesised audio", start["next_action"]["audio_ref"] and start["next_action"]["audio_ref"]["duration_ms"] > 500)
            out, turn_log = None, []

            def play(fid):
                nonlocal out
                data = (AUDIO / f"{fid}.ogg").read_bytes()
                r = c.post(f"/api/v1/interview/sessions/{sid}/audio", files={"audio": (f"{fid}.ogg", data, "audio/ogg")},
                           data={"input_mode": "fixture_audio"})
                assert r.status_code == 200, r.text
                out = r.json()
                heard = (out["event"]["payload"].get("transcript") or {}).get("text", "")
                t = out["timings"]
                rec = {"scenario": sc["id"], "fixture": fid, "said": TEXTS[fid], "heard": heard,
                       "exact_words": norm(heard) == norm(TEXTS[fid]), "event_type": out["event"]["event_type"],
                       "stt_uncertain": bool(out["stt"] and out["stt"]["uncertain"]),
                       "next_action": out["result"]["next_action"]["action"],
                       "audio_ms": t.get("audio_duration_ms"), "stt_ms": t.get("stt_ms"), "tts_ms": t.get("tts_ms"),
                       "tts_cached": t.get("tts_cached"), "route_persist_ms": t.get("route_and_persist_ms"), "total_ms": t.get("total_ms"),
                       "reply_audio_ms": (out["result"]["next_action"]["audio_ref"] or {}).get("duration_ms")}
                turn_log.append(rec); turns_all.append(rec)

            for fid in sc["turns"]:
                play(fid)
            res = out["result"]
            claim = lambda: c.get(f"/api/v1/claims/{cid}", headers=auth).json()
            d = claim()
            f = {x["field"]: x for x in d["fields"]}
            ok("final session state", res["session_state"] == sc["state"], res["session_state"])
            ok("open escalations", sorted(res["routing"]["open_escalations"]) == sorted(sc["escalations"]), res["routing"]["open_escalations"])
            ok("route", res["routing"]["route"] == sc["route"], res["routing"]["route"])
            ok("next action", res["next_action"]["action"] == sc["action"], res["next_action"]["action"])
            ok("reply was synthesised to audio", res["next_action"]["audio_ref"] is not None)
            extraction = {}
            for name, want in sc.get("fields", {}).items():
                v = f[name]["value"]
                got = v.get("value") if isinstance(v, dict) else v
                extraction[name] = {"expected": want, "got": got, "match": got == want}
                ok(f"field {name}", got == want, got)
            for name, want in sc.get("statuses", {}).items():
                extraction[name] = {"expected_status": want, "got_status": f[name]["status"], "match": f[name]["status"] == want}
                ok(f"status {name}", f[name]["status"] == want, f[name]["status"])
            if sc.get("certainty"):
                got = d["escalations"][0]["evidence"][0]["context"]["certainty"]
                ok("recorded as suspected, not confirmed", got == sc["certainty"], got)
            outcome = {}

            if sc.get("after") == "approve_and_deliver":
                look = d["policy_lookups"]
                r = c.post(f"/api/v1/claims/{cid}/submit", headers=auth)
                ok("submit before approval refused by server", r.status_code == 409, r.status_code)
                c.post(f"/api/v1/claims/{cid}/policy-lookup", headers=auth)
                r = c.post(f"/api/v1/claims/{cid}/approve", headers=auth, json={"confirm": True, "note": "Reviewed synthetic scenario"})
                ok("reviewer approval accepted", r.status_code == 200, r.text[:200])
                t0 = time.perf_counter()
                r = c.post(f"/api/v1/claims/{cid}/submit", headers=auth).json()
                outcome["delivery_ms"] = int((time.perf_counter() - t0) * 1000)
                recs = [x for x in httpx.get(sim + "/sim/claims-system/v1/fnol").json()["records"] if x["body"]["externalRef"] == cid]
                ok("delivered to simulated claims system", r["status"] == "delivered", r["status"])
                ok("exactly one record at the receiver", len(recs) == 1, len(recs))
                outcome.update(delivery_status=r["status"], receiver_records=len(recs), policy_lookup=claim()["policy_lookups"][-1]["outcome"])
            elif sc.get("after") == "two_more_noisy":
                play("noisy_answer"); play("noisy_answer")
                r2 = out["result"]
                ok("repeated uncertain audio hands off to a person", r2["routing"]["open_escalations"] == ["COMM_UNRESOLVED_ANSWER"], r2["routing"]["open_escalations"])
                ok("missed_work still not recorded", {x["field"]: x for x in claim()["fields"]}["missed_work"]["status"] == "not_provided")
                outcome["after_three_uncertain"] = r2["routing"]["open_escalations"]
            elif sc.get("after") == "staff_takeover":
                hid = res["handoff"]["handoff_id"]
                a = c.post(f"/api/v1/staff/handoffs/{hid}/accept", headers=auth)
                c.post(f"/api/v1/staff/handoffs/{hid}/messages", headers=auth, json={"text": "Hello, this is Rosa. I can take it from here."})
                c.post(f"/api/v1/interview/sessions/{sid}/messages", json={"text": "Thank you."})
                done = c.post(f"/api/v1/staff/handoffs/{hid}/complete", headers=auth, json={"note": "Scenario: took over by chat"})
                h = claim()["handoffs"][0]
                path = [t["to_status"] for t in h["transitions"]]
                ok("handoff accepted and completed by staff", a.status_code == 200 and done.status_code == 200 and path == ["requested", "waiting", "accepted", "active", "completed"], path)
                ok("both sides' messages delivered", [m["sender"] for m in h["messages"]][:3] == ["system", "staff", "claimant"])
                outcome["handoff_path"] = path
            elif sc.get("after") == "nobody_accepts":
                with app.state.db.tx() as conn:
                    handoff.sweep(conn, settings, utcnow() + timedelta(seconds=settings.handoff_accept_timeout_s + 1))
                dd = claim()
                h = dd["handoffs"][0]
                path = [t["to_status"] for t in h["transitions"]]
                ok("unanswered handoff is timed_out, never completed", path == ["requested", "waiting", "timed_out"], path)
                ok("escalation still open", dd["escalations"][0]["status"] == "open")
                ok("follow-up task preserved", any(t["task_key"].startswith("handoff:") and t["status"] == "open" for t in dd["tasks"]))
                spoken = c.post(f"/api/v1/interview/sessions/{sid}/speak").json()
                ok("caller told nothing was scheduled, with audio", "Nothing has been scheduled" in spoken["prompt_text"] and spoken["audio_ref"] is not None)
                outcome["handoff_path"] = path

            passed = all(x[1] for x in checks)
            if not passed:
                failures.append(sc["id"])
            results.append({"scenario": sc["id"], "passed": passed, "turns": turn_log, "extraction": extraction, "outcome": outcome,
                            "final": {"state": res["session_state"], "route": res["routing"]["route"],
                                      "open_escalations": res["routing"]["open_escalations"], "next_action": res["next_action"]["action"]},
                            "checks": [{"check": n, "passed": p, "observed": g} for n, p, g in checks]})
            print(f"{'PASS' if passed else 'FAIL'}  {sc['id']:26s} {len(turn_log):2d} turns   " + "; ".join(n for n, p, _ in checks if not p))
    server.should_exit = True

    spoken = [t for t in turns_all if t["stt_ms"] is not None and t["fixture"] != "silence"]
    fresh = [t["tts_ms"] for t in turns_all if t["tts_ms"] is not None and not t["tts_cached"]]
    cached = [t["tts_ms"] for t in turns_all if t["tts_cached"]]
    totals = [t["total_ms"] for t in turns_all if t["total_ms"] is not None]
    pct = lambda xs, q: sorted(xs)[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else None
    clean = [t for t in spoken if t["fixture"] != "noisy_answer"]
    fields = [e for r in results for e in r["extraction"].values()]
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "machine": {"cpu_count": __import__("os").cpu_count(), "platform": f"{platform.system()} {platform.machine()}", "python": platform.python_version(),
                    "gpu_used": False},
        "engines": {"stt": speech.stt_name, "tts": speech.tts_name, "stt_threads": settings.stt_threads, "tts_voice": settings.tts_voice},
        "model_load_s": {"stt": round(stt_load, 2), "tts": round(tts_load, 2)},
        "scenarios": {"run": len(results), "passed": len(results) - len(failures), "failed": failures},
        "turns": len(turns_all),
        "stt_ms": {"n": len(spoken), "median": statistics.median(t["stt_ms"] for t in spoken), "p90": pct([t["stt_ms"] for t in spoken], 0.9),
                   "max": max(t["stt_ms"] for t in spoken)},
        "tts_first_synthesis_ms": {"n": len(fresh), "median": statistics.median(fresh) if fresh else None, "p90": pct(fresh, 0.9), "max": max(fresh) if fresh else None},
        "tts_cached_ms": {"n": len(cached), "median": statistics.median(cached) if cached else None},
        "response_total_ms": {"n": len(totals), "median": statistics.median(totals), "p90": pct(totals, 0.9), "max": max(totals),
                              "definition": "audio upload received -> transcript, routing, next action and reply audio ready (in-process; excludes network and playback)"},
        "transcription": {"clean_fixture_turns": len(clean), "word_exact": sum(t["exact_words"] for t in clean),
                          "not_exact": sorted({(t["said"], t["heard"]) for t in clean if not t["exact_words"]})},
        "field_extraction": {"checked": len(fields), "matched": sum(e["match"] for e in fields)},
    }
    out_dir = ROOT / "docs" / "measurements"
    (out_dir / "audio_scenarios.json").write_text(json.dumps({"summary": summary, "scenarios": results}, indent=2) + "\n")

    md = ["# Audio scenario results", "",
          f"Generated {summary['generated_at']} by `./lab scenarios` on this machine "
          f"({summary['machine']['cpu_count']} CPU threads, CPU only, {summary['machine']['platform']}).", "",
          "**What this is:** committed synthetic recordings (Kokoro-generated speech) played through the real voice gateway - "
          "real faster-whisper transcription, real rules, real Kokoro replies, real HTTP delivery to the local simulator.",
          "**What this is not:** evidence about real callers. The recordings are clean computer speech in three voices; "
          "there is no telephone audio, no real accents, no crosstalk and only one artificial noise case. "
          "Passing these scenarios does not show the system is safe for real use.", "",
          f"- Engines: `{summary['engines']['stt']}`, `{summary['engines']['tts']}` (voice `{summary['engines']['tts_voice']}`)",
          f"- Scenarios passed: **{summary['scenarios']['passed']} / {summary['scenarios']['run']}**"
          + (f" - FAILED: {', '.join(failures)}" if failures else ""),
          f"- Caller turns processed: {summary['turns']}",
          f"- Speech-to-text time per turn: median {summary['stt_ms']['median']:.0f} ms, p90 {summary['stt_ms']['p90']} ms, max {summary['stt_ms']['max']} ms (n={summary['stt_ms']['n']})",
          f"- Text-to-speech, first synthesis of a prompt: median {summary['tts_first_synthesis_ms']['median']:.0f} ms, p90 {summary['tts_first_synthesis_ms']['p90']} ms, max {summary['tts_first_synthesis_ms']['max']} ms (n={summary['tts_first_synthesis_ms']['n']}); "
          f"repeated prompts are served from cache (median {summary['tts_cached_ms']['median']:.0f} ms, n={summary['tts_cached_ms']['n']})",
          f"- Response latency (upload received to reply audio ready): median {summary['response_total_ms']['median']:.0f} ms, p90 {summary['response_total_ms']['p90']} ms, max {summary['response_total_ms']['max']} ms",
          f"- Model load at start: STT {summary['model_load_s']['stt']} s, TTS {summary['model_load_s']['tts']} s",
          f"- Transcription of the clean fixtures: {summary['transcription']['word_exact']} of {summary['transcription']['clean_fixture_turns']} turns word-for-word (ignoring case/punctuation and number formatting differences are counted as inexact)",
          f"- Field extraction: {summary['field_extraction']['matched']} of {summary['field_extraction']['checked']} checked values matched", ""]
    if summary["transcription"]["not_exact"]:
        md += ["Turns the recogniser did not return word-for-word:", "", "| Said (fixture script) | Heard |", "|---|---|"]
        md += [f"| {a} | {b or '(nothing)'} |" for a, b in summary["transcription"]["not_exact"]] + [""]
    md += ["## Scenarios", "", "| Scenario | Result | Final state | Route | Open escalations | Next action | Outcome |", "|---|---|---|---|---|---|---|"]
    for r in results:
        o = "; ".join(f"{k}: {v}" for k, v in r["outcome"].items()) or "-"
        md.append(f"| {r['scenario']} | {'PASS' if r['passed'] else 'FAIL'} | {r['final']['state']} | {r['final']['route']} | "
                  f"{', '.join(r['final']['open_escalations']) or 'none'} | {r['final']['next_action']} | {o} |")
    md += ["", "## Every turn", "", "| Scenario | Fixture | Heard | Event | Next action | STT ms | TTS ms | Total ms |", "|---|---|---|---|---|---|---|---|"]
    for t in turns_all:
        md.append(f"| {t['scenario']} | {t['fixture']} | {t['heard'] or '(no speech)'}{' *(flagged uncertain)*' if t['stt_uncertain'] else ''} | {t['event_type']} | "
                  f"{t['next_action']} | {t['stt_ms']} | {t['tts_ms']}{' (cached)' if t['tts_cached'] else ''} | {t['total_ms']} |")
    (out_dir / "audio_scenarios.md").write_text("\n".join(md) + "\n")
    print(json.dumps(summary, indent=2))
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
