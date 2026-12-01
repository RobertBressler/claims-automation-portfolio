# Emergency wording: sources

The interviewer is not a triage tool. When a caller's words match a "possible current emergency" rule it stops the
interview and plays one short instruction to seek emergency services. It does this in the same response, before and
regardless of any staff handoff. It never says help has been sent and never assesses the caller.

**Any live use would require clinical and carrier review of every rule and every sentence below.** That review has not happened.

## The two instructions (from `config/escalation_rules.v1.yaml`)

- **medical:** "This may be an emergency. Please call 911 or your local emergency number now, or have someone take you to an
  emergency department right away. Do not wait for a call back. This is an automated demo: it cannot call for help, no one
  has been sent, and it cannot give medical advice. I am stopping the interview and flagging this for a person."
- **crisis:** "I'm stopping the interview because of what you just said. If you or someone else is in immediate danger, call
  911 now. You can also call or text the 988 Suicide and Crisis Lifeline at 988 at any time. This is an automated demo: it
  cannot call for help and no one has been sent. I am flagging this for a person."

## Sources checked (2026-11-30)

Each page was read directly on 2026-11-30 (MedlinePlus, NIMH and SAMHSA by HTTP request; the three CDC pages in
Chrome, because cdc.gov refuses non-browser requests) and searched for the exact phrases quoted below. Every quoted
phrase was found verbatim in the page text.

| Source | Page date shown | Phrases confirmed on the page |
|---|---|---|
| CDC, "Symptoms of Mild TBI and Concussion" - <https://www.cdc.gov/traumatic-brain-injury/signs-symptoms/index.html> | Sept. 15, 2025 | "call 9-1-1 or take you to an emergency department right away"; "headache that gets worse and does not go away"; "convulsions, or seizures"; "Vomit repeatedly"; "slurred speech"; "one pupil ... larger than the other"; "cannot be woken up" |
| MedlinePlus, "Recognizing medical emergencies" - <https://medlineplus.gov/ency/article/001927.htm> | Review Date 1/8/2025 | "Bleeding that will not stop"; "Breathing problems (difficulty breathing, shortness of breath)"; "Chest pain or discomfort lasting for two minutes or more"; "Feeling of committing suicide or murder"; "call 911 or your local emergency number"; "DO NOT delay" |
| MedlinePlus, "Head injury - first aid" - <https://medlineplus.gov/ency/article/000028.htm> | Review Date 10/14/2025 | "call 911 or the local emergency number right away"; "Has a seizure"; "unable to move all or part of an arm or leg"; "Vomits more than once" |
| CDC, "Signs and Symptoms of Stroke" - <https://www.cdc.gov/stroke/signs-symptoms/index.html> | not found in the page text | "Call 9-1-1 right away"; "Sudden numbness or weakness in the face, arm, or leg"; "trouble speaking" |
| CDC, "About Heart Attack Symptoms, Risk, and Recovery" - <https://www.cdc.gov/heart-disease/about/heart-attack.html> | not found in the page text | "call 9-1-1 immediately"; "Chest pain or discomfort"; "Shortness of breath" |
| NIMH, "Suicide Prevention" - <https://www.nimh.nih.gov/health/topics/suicide-prevention> | Last Reviewed: August 2026 | "call or text the 988 Suicide & Crisis Lifeline at 988 or chat at 988lifeline.org"; "In life-threatening situations, call 911." |
| SAMHSA, "988 Suicide & Crisis Lifeline" - <https://www.samhsa.gov/mental-health/988> | not found in the page text | "Call or Text 988" |

What the demo's two instructions take from these sources: "call 911 or your local emergency number" (MedlinePlus), going
to an emergency department right away (CDC), not delaying (MedlinePlus), and "call or text ... 988" with 911 for immediate
danger (NIMH, SAMHSA). The sentences stating that this is an automated demo, that it cannot call for help and that no one
has been sent are this project's own wording, not taken from a source. The CDC head-injury instruction is addressed to
"the people checking on you"; the demo speaks to the caller directly, which is an adaptation.

## How the sources map to rules

The emergency rules (`EMERG_BREATHING`, `EMERG_BLEEDING`, `EMERG_CHEST`, `EMERG_SUDDEN_NEURO`, `EMERG_HEAD_DANGER_SIGNS`,
`EMERG_HARM_STATEMENT`) match everyday phrasings of the listed signs. They are keyword patterns: they will miss
emergencies described in other words and will sometimes fire on harmless statements. They are a demonstration of
"emergency overrides routine routing", not a detection system.
