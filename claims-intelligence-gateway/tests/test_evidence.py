from cig.extraction.evidence import find_span, verify_field
from cig.models import Evidenced

DOC = "Date of Injury: 03/14/2026\nTotal Charges:   $1,050.00\nDescription: van was rear-ended at a stop light; neck pain.\n  W1204  New patient clinic visit - extended .......... $265.00"


def test_span_tolerates_spacing_case_and_punctuation():
    assert find_span(DOC, "TOTAL CHARGES: $1,050.00") is not None
    assert find_span(DOC, "rear-ended at a stop light; neck pain") is not None
    assert find_span(DOC, "W1204 New patient clinic visit - extended $265.00") is not None


def test_invented_or_paraphrased_quote_is_rejected():
    assert find_span(DOC, "Date of Injury: 03/15/2026") is None
    assert find_span(DOC, "the van was hit from behind") is None


def test_value_must_be_in_its_evidence():
    ok = verify_field("date_of_injury", Evidenced(value="03/14/2026", evidence="Date of Injury: 03/14/2026"), DOC)
    assert ok.status == "supported" and ok.value == "2026-03-14"
    wrong = verify_field("total_charge", Evidenced(value="$2,770.00", evidence="Total Charges: $1,050.00"), DOC)
    assert wrong.status == "unsupported" and wrong.value is None
    invented = verify_field("date_of_injury", Evidenced(value="03/20/2026", evidence="Injury reported 03/20/2026"), DOC)
    assert invented.status == "unsupported"
    assert verify_field("body_part", None, DOC).status == "absent"
