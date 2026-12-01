# Three-minute demo script

Setup beforehand: `./lab reset && ./lab start && ./lab seed`. Two browser windows side by side:
workbench (signed in as `r.alvarez`, PIN `demo-1234`) on the left, caller page on the right. Wait until
<http://127.0.0.1:8741/api/v1/health> shows `"speech_ready": true`.

**0:00 - Frame it (15 s).**
"This is a synthetic workers' comp intake demo - fictional claims, simulated carrier formats and a simulated claims
system. It shows two things I care about from adjusting: don't lose or invent information at intake, and get a person
involved the moment a 'medical-only' report isn't."

**0:15 - Conflicting sources (45 s).** Open the first *Dana Sample* claim.
"Two feeds in two different formats described this injury. They were mapped into one model, and they disagree on the date.
Nothing was overwritten - here are both values, where each came from, and the original payloads. 'Work restrictions' is
*unknown*, which is not the same as *no*, and it stays that way all the way to the receiving system."
Click **Submit** -> "The server refuses: not approved." Click **Accept this value** on one date, add a note.
Resolve the other two the same way.

**1:00 - Approval and delivery (35 s).** *Demo controls* -> "accept, then lose the response", 1 request -> Apply.
Click **Approve**, add a note, then **Submit**.
"First attempt timed out - but the receiver had already stored it. The retry sent the same idempotency key, got the original
receipt back, and there is still exactly one record. Same mechanism covers a restart mid-delivery."

**1:35 - Voice interview (50 s).** Caller window: tick the box, **Start**. Let the greeting play.
Send fixture *say_yes* (or turn the microphone on and say "yes"). At the missed-work question send *vacation_days*.
"She says she hasn't missed work - because she's using vacation days. A keyword check for 'missed work' would pass that.
Here the interview stops immediately, records missed work as *unknown* rather than *no*, and asks for a person."

**2:25 - Staff takeover (25 s).** Workbench: the handoff appears. Open it - "evidence in her own words, the rule and rule
version, what was collected" - **Accept**, type a message; it appears in the caller window. Reply from the caller side.
"That's a local text handoff between two browser sessions. It is not a phone transfer, and it isn't called one."

**2:50 - Close (10 s).**
"The escalation stays open until a named person records a disposition; nothing the caller says can clear it. Rules are a
versioned YAML file with examples the tests execute. About 220 automated tests, and a list of what is simulated and what
I did not verify."

## If asked

- *"Is the speech real?"* Yes - faster-whisper and Kokoro on CPU, measured in `docs/measurements/`. The automated runs
  use computer-generated recordings, so they say nothing about real callers.
- *"Is there an LLM?"* No. Interpretation is deterministic patterns; the server-side check that every answer quotes the
  transcript is the gate a model would have to pass.
- *"Emergency?"* New session, fixture *cant_breathe*: the instruction to call 911 is in the same response, without waiting
  for staff, and says plainly that nobody has been sent.
- *"Would a carrier accept this JSON?"* I don't claim that. It maps to one documented, simulated receiver.
