# Domain notes: why coverage gaps matter

> Illustrative only. The jurisdictions in this project are fictional, class codes are
> examples, and workers' compensation rules vary by state. Nothing here is legal advice.

## The claims-side view

When a claim comes in, coverage verification is one of the first things an adjuster
settles: was a policy in force for this employer on the date of injury, and does it
cover this worker? Three situations produce most of the trouble:

| Situation | What happens downstream |
|---|---|
| **No policy at all** | In many states, a general contractor can be treated as the *statutory employer* of an uninsured subcontractor's injured worker, so the claim lands on the GC's carrier. |
| **Policy cancelled or lapsed** | The classic non-payment cancellation. The employer may not realise coverage ended, and the injured worker's claim is suddenly a coverage dispute. |
| **Officer exemption only** | Many states let corporate officers in construction exempt *themselves*. The exemption covers no employees, and a crew working under an exempt officer is uninsured labour. |

All three also hit **premium audit**: payroll for uninsured subcontractors is commonly
added to the hiring contractor's exposure unless certificates of insurance were collected.

## What the desk does with that

Coverage Signal Desk runs the coverage question *before* the injury, against every
newly licensed contractor:

* **COVERED**: a policy is in force on the as-of date. Coverage ends at the start of the
  earlier of the expiration and cancellation dates, so a policy cancelled *today* is not
  coverage today. The business is excluded and counted.
* **LAPSED**: no policy in force, but one ended within `recent_lapse_days` (120). This
  scores highest: a known employer that has fallen out of coverage.
* **EXEMPT_OFFICERS_ONLY**: a valid construction-officer exemption and no policy. Lower
  priority, but the opener is specific: who else is on the job?
* **NO_RECORD**: nothing on file. Brand-new licences get a **filing grace period**
  (10 days), because proof-of-coverage filings lag binding and a three-day-old licence
  with no filing yet is normal, not a gap.

An old expiration (beyond 120 days) is deliberately `NO_RECORD`, not `LAPSED`. "Lapsed
last month" and "had a policy two years ago" call for different conversations.

## Classification and hazard

`config/lanes.json` maps each licensed trade to an example class code and a hazard tier,
which feeds the score:

| Trade | Example class | Hazard tier |
|---|---|---|
| Roofing | 5551 | High |
| Residential carpentry | 5645 | High |
| Plumbing | 5183 | Medium |
| Electrical | 5190 | Medium |
| HVAC | 5537 | Medium |

Class assignment in real life needs an underwriter's review of operations, payroll
splits and governing-class rules. The mapping here is a triage signal, not a rating.

## The call is a verification call

Each queue row carries an opener chosen by coverage status, for example *"the
exemption covers named officers only. Ask about employees and subcontracted labour."*
The goal is to confirm facts, record an outcome, and honour a do-not-contact request
permanently. `DO_NOT_CONTACT` suppresses both the business and the phone number, and the
database will not let either come back.

## Licensing data realities

Regulators publish licensing data in ways that quietly mislead naive code. The
fictional jurisdictions reproduce real patterns:

* **Northbridge** keeps the original effective date across renewals and moves only the
  expiration. "Effective date in the last 30 days" would be right, but "first term only"
  is what makes *a renewal cannot look new* structural.
* **Eastmere** publishes no issue date at all. New licences are found by diffing weekly
  snapshots against a baseline, and are labelled "first appeared in the file", never
  "issued on". The schema rejects any attempt to store a guessed date.
* Individual journeymen and pending applicants are never callable. Calling a journeyman
  about the company's coverage is calling the wrong person.
