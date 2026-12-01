"""Drive the running app in real Chrome (headless) and record what was actually verified.

Uses the system Chrome through Playwright. The "microphone" is Chrome's fake
capture device fed from a synthetic recording, so the full browser path is
exercised: getUserMedia -> MediaRecorder -> upload -> faster-whisper.
A physical microphone and audible speakers are NOT exercised here.

Usage: ./lab start && ./lab browser-check
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = os.environ.get("CLAIMS_LAB_BASE_URL", "http://127.0.0.1:8741").rstrip("/")
WORK = ROOT / "var" / "browser"
SHOTS = ROOT / "docs" / "screenshots"
RESULTS: list[dict] = []


def check(name: str, ok: bool, observed: str = "") -> None:
    RESULTS.append({"check": name, "passed": bool(ok), "observed": str(observed)[:300]})
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   [{str(observed)[:120]}]" if not ok else ""))


def wav(name: str, fixture: str, lead_s: float, tail_s: float) -> Path:
    WORK.mkdir(parents=True, exist_ok=True)
    out = WORK / name
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(ROOT / "fixtures/audio" / f"{fixture}.ogg"),
                    "-af", f"adelay={int(lead_s * 1000)},apad=pad_dur={tail_s}", "-ar", "48000", "-ac", "1", str(out)], check=True)
    return out


def launch(p, *extra):
    return p.chromium.launch(channel="chrome", headless=True,
                             args=["--autoplay-policy=no-user-gesture-required", "--use-fake-device-for-media-stream", *extra])


def start_interview(page, by_keyboard=False):
    page.goto(BASE + "/interview")
    if by_keyboard:
        page.focus("#name")
        page.keyboard.press("Tab"); a1 = page.evaluate("document.activeElement.id")
        page.keyboard.press("Space")
        page.keyboard.press("Tab"); a2 = page.evaluate("document.activeElement.id")
        page.keyboard.press("Tab"); a3 = page.evaluate("document.activeElement.id")
        page.keyboard.press("Enter")
        check("keyboard: Tab order name -> acknowledgement -> retention -> Start, Space ticks, Enter starts",
              [a1, a2, a3] == ["ack", "retain", "start"] and page.is_checked("#ack"), [a1, a2, a3])
    else:
        page.check("#ack"); page.click("#start")
    page.wait_for_function("document.body.dataset.session", timeout=15000)


def main() -> int:
    mic_once = wav("mic_real_person.wav", "real_person", 3.0, 30.0)     # 3 s quiet, the request, then silence
    mic_loop = wav("mic_loop.wav", "no_missed_work", 0.3, 0.7)          # near-continuous speech for the barge-in check
    with sync_playwright() as p:
        # ---------------------------------------------------------------- A. microphone permission denied
        b = launch(p, "--deny-permission-prompts")
        page = b.new_page()
        start_interview(page)
        page.click("#enable-mic")
        page.wait_for_selector("#error:not(.hidden)", timeout=8000)
        err = page.inner_text("#error")
        check("mic denied: readable message, no crash", "permission was denied" in err and "type your answers" in err, err)
        check("mic denied: record button stays disabled", page.is_disabled("#record"))
        page.fill("#text-input", "yes"); page.keyboard.press("Enter")
        page.wait_for_function("document.body.dataset.action === 'ask_question' && document.querySelectorAll('#transcript .turn').length >= 3", timeout=15000)
        check("mic denied: typed fallback still advances the interview", "missed any scheduled work" in page.inner_text("#transcript"))
        b.close()

        # ---------------------------------------------------------------- B. keyboard start, playback, real mic path
        b = launch(p, "--use-fake-ui-for-media-stream", f"--use-file-for-fake-audio-capture={mic_once}%noloop")
        caller = b.new_page()
        caller.goto(BASE + "/interview")
        caller.click("#start")
        caller.wait_for_selector("#error:not(.hidden)")
        check("readable error when starting without the synthetic-data acknowledgement", "made-up information" in caller.inner_text("#error"), caller.inner_text("#error"))
        start_interview(caller, by_keyboard=True)
        caller.wait_for_function("Number(document.body.dataset.playedCount || 0) >= 1", timeout=60000)
        info = caller.evaluate("(() => { const p = document.getElementById('player'); return {t: p.currentTime, d: p.duration, err: p.error && p.error.code, src: p.currentSrc}; })()")
        check("synthesised prompt audio actually played to the end in the browser", info["d"] > 5 and info["t"] >= info["d"] - 0.5 and not info["err"] and "/api/v1/voice/tts/" in info["src"], info)
        caller.uncheck("#barge-in")
        caller.focus("#enable-mic"); caller.keyboard.press("Enter")
        caller.wait_for_function("document.body.dataset.mic === 'on'", timeout=8000)
        check("explicit microphone control: mic on only after the user enables it", "Nothing is recorded until recording starts" in caller.inner_text("#mic-state"))
        caller.focus("#record"); caller.keyboard.press("Space")
        caller.wait_for_function("document.body.dataset.recording === 'true'", timeout=5000)
        check("recording control: indicator visible and button shows pressed state",
              caller.is_visible("#rec-flag") and caller.get_attribute("#record", "aria-pressed") == "true")
        caller.wait_for_function("document.body.dataset.recording === 'false'", timeout=30000)     # end-of-speech detection stops it
        caller.wait_for_function("document.body.dataset.handoff === 'waiting'", timeout=30000)
        ev = json.loads(caller.inner_text("#inspect-event", timeout=5000) or caller.evaluate("document.getElementById('inspect-event').textContent"))
        heard = ev["payload"]["transcript"]["text"]
        check("microphone audio was transcribed by real speech recognition", "real person" in heard.lower() and ev["payload"]["transcript"]["input_mode"] == "microphone", heard)
        check("caller audio not retained by default", ev["payload"]["transcript"]["audio_ref"]["kind"] == "caller_audio_not_retained")
        check("request for a person pauses the interview and requests a handoff", caller.evaluate("document.body.dataset.state") == "paused_escalated")
        played_before = caller.evaluate("Number(document.body.dataset.playedCount)")
        caller.wait_for_function(f"Number(document.body.dataset.playedCount) > {played_before - 1}", timeout=30000)
        caller.screenshot(path=str(SHOTS / "caller_handoff_waiting.png"), full_page=True)

        # ---------------------------------------------------------------- two-session staff takeover
        staff_ctx = b.new_context()
        staff = staff_ctx.new_page()
        staff.goto(BASE + "/workbench")
        staff.wait_for_selector("#reviewer option", state="attached")
        staff.focus("#reviewer"); staff.keyboard.press("Tab"); staff.keyboard.type("wrong-pin"); staff.keyboard.press("Enter")
        staff.wait_for_selector("#login-error:not(.hidden)")
        check("staff sign-in: wrong PIN gives a readable error beside the button", "wrong demo PIN" in staff.inner_text("#login-error"), staff.inner_text("#login-error"))
        staff.fill("#pin", "demo-1234"); staff.keyboard.press("Enter")
        staff.wait_for_selector("#app:not(.hidden)")
        staff.wait_for_selector("#handoffs button[data-handoff]", timeout=10000)
        sid = caller.evaluate("document.body.dataset.session")
        staff.locator("#handoffs button[data-handoff]").first.click()
        staff.wait_for_selector("#accept-btn")
        body = staff.inner_text("#detail")
        check("staff view shows evidence and collected information before accepting",
              "HUMAN_REQUESTED" in body and "real person" in body.lower() and "Dana Sample" in body, body[:200])
        staff.click("#accept-btn")
        staff.wait_for_selector("#staff-msg:not([disabled])", timeout=10000)
        staff.fill("#staff-msg", "Hello, this is Rosa from the demo staff desk. How can I help?"); staff.keyboard.press("Enter")
        caller.wait_for_function("document.body.dataset.handoff === 'active'", timeout=15000)
        caller.wait_for_function("document.getElementById('chat').innerText.includes('Rosa from the demo staff desk')", timeout=10000)
        check("staff message reaches the caller window", True)
        caller.fill("#chat-input", "I would like to explain what happened to a person."); caller.keyboard.press("Enter")
        staff.wait_for_function("document.getElementById('staff-chat') && document.getElementById('staff-chat').innerText.includes('explain what happened to a person')", timeout=15000)
        check("caller reply reaches the staff window (two-way local text takeover)", True)
        caller.screenshot(path=str(SHOTS / "caller_staff_chat.png"), full_page=True)
        staff.screenshot(path=str(SHOTS / "staff_handoff_chat.png"), full_page=True)
        staff.click("#complete-btn")
        staff.fill("#note-text", "Took the report details by chat (synthetic browser check)."); staff.click("#note-ok")
        caller.wait_for_function("document.body.dataset.handoff === 'completed'", timeout=15000)
        check("handoff shown as completed only after staff ended an active chat", "ended the chat" in caller.inner_text("#handoff-status"))
        staff.wait_for_selector("button[data-dispose]", timeout=10000)
        staff.locator("button[data-dispose]").first.click()
        staff.select_option("#disp-select", "handled_by_staff")
        staff.fill("#note-text", "Handled in chat; no automation needed."); staff.click("#note-ok")
        caller.wait_for_function("document.body.dataset.state === 'closed_by_staff'", timeout=15000)
        check("documented staff disposition closes the escalation and the caller is told", "taken over" in caller.inner_text("#transcript"))

        # ---------------------------------------------------------------- C. workbench: intake -> refusal -> approval -> delivery
        staff.click("#new-report")
        staff.click("#tab-a")
        staff.fill("#report-text", "{ not json")
        staff.click("#report-submit")
        staff.wait_for_selector("#report-error:not(.hidden)")
        check("readable error for invalid JSON in the report dialog", "not valid JSON" in staff.inner_text("#report-error"), staff.inner_text("#report-error"))
        ref = f"NM-BROWSER-{int(time.time())}"
        payload = json.loads((ROOT / "fixtures/carrier_a/routine_back_strain.json").read_text()) | {"claimRef": ref}
        staff.fill("#report-text", json.dumps(payload)); staff.click("#report-submit")
        staff.wait_for_selector("#submit-btn", timeout=10000)
        staff.wait_for_function("document.getElementById('detail').innerText.includes('match found')", timeout=10000)
        check("claim detail shows policy lookup result, evidence and original submission",
              ref in staff.inner_text("#detail") and "Original submission" in staff.inner_text("#detail"))
        staff.click("#submit-btn")
        staff.wait_for_selector("#error:not(.hidden)")
        check("submit before approval is refused by the server and explained", "not been approved" in staff.inner_text("#error"), staff.inner_text("#error"))
        staff.focus("#approve-btn"); staff.keyboard.press("Enter")
        staff.wait_for_selector("#note-dialog[open]")
        check("keyboard: approval dialog opens with focus in the note field", staff.evaluate("document.activeElement.id") == "note-text")
        staff.keyboard.type("Reviewed synthetic claim; nothing outstanding."); staff.keyboard.press("Tab"); staff.keyboard.press("Tab"); staff.keyboard.press("Enter")
        staff.wait_for_function("document.getElementById('detail').innerText.includes('Approved by r.alvarez')", timeout=10000)
        staff.click("#submit-btn")
        staff.wait_for_function("document.getElementById('detail').innerText.includes('from the SIMULATED claims system')", timeout=20000)
        text = staff.inner_text("#detail")
        check("approved claim delivered to the simulated claims API with a receipt and delivery history",
              "Receipt SIMRCPT-" in text and "accepted" in text and "delivered" in text)
        staff.screenshot(path=str(SHOTS / "workbench_claim_delivered.png"), full_page=True)
        staff.locator("#queue button").first.focus()
        check("keyboard: queue items are focusable buttons", staff.evaluate("document.activeElement.tagName") == "BUTTON")
        b.close()

        # ---------------------------------------------------------------- D. interruption (barge-in) and fixture playback
        b = launch(p, "--use-fake-ui-for-media-stream", f"--use-file-for-fake-audio-capture={mic_loop}")
        page = b.new_page()
        start_interview(page)
        page.uncheck("#auto-listen")
        page.click("#enable-mic")
        page.wait_for_function("document.body.dataset.mic === 'on'", timeout=8000)
        page.click("#replay")
        page.wait_for_function("document.body.dataset.bargedIn === 'true'", timeout=15000)
        st = page.evaluate("({paused: document.getElementById('player').paused, t: document.getElementById('player').currentTime, d: document.getElementById('player').duration})")
        check("interruption: when the caller speaks during a prompt, playback stops and listening starts", st["paused"] and st["t"] < st["d"] - 1, st)
        b.close()

        b = launch(p, "--deny-permission-prompts")
        page = b.new_page()
        start_interview(page)
        page.wait_for_selector("#fixture-select option", state="attached", timeout=10000)
        page.select_option("#fixture-select", "/fixtures/audio/say_yes.ogg")
        page.click("#fixture-send")
        page.wait_for_function("document.body.dataset.action === 'ask_question' && document.getElementById('transcript').innerText.includes('missed any scheduled work')", timeout=30000)
        ev = json.loads(page.evaluate("document.getElementById('inspect-event').textContent"))
        check("synthetic fixture audio goes through real recognition from the browser",
              ev["payload"]["transcript"]["input_mode"] == "fixture_audio" and ev["payload"]["transcript"]["text"].lower().startswith("yes"), ev["payload"]["transcript"]["text"])
        page.click("#stop-playback") if page.is_enabled("#stop-playback") else None
        page.screenshot(path=str(SHOTS / "caller_interview.png"), full_page=True)
        b.close()

    failed = [r for r in RESULTS if not r["passed"]]
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "browser": "Google Chrome (headless) via Playwright",
           "microphone": "Chrome fake capture device fed from synthetic recordings - not a physical microphone",
           "audio_output": "playback verified by the audio element reaching its end; audible output on speakers not verified",
           "passed": len(RESULTS) - len(failed), "failed": len(failed), "checks": RESULTS}
    target = (ROOT / "docs" / "measurements" / "browser_check.json" if "127.0.0.1" in BASE
              else ROOT / "var" / "https_proxy" / "browser_check_proxy.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(out, indent=2) + "\n")
    print(f"\n{out['passed']} passed, {out['failed']} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
