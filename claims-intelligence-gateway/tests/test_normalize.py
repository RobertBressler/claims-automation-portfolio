from datetime import date
from decimal import Decimal

from cig import normalize as N


def test_dates_in_several_formats():
    assert N.parse_date("03/14/2026") == date(2026, 3, 14)
    assert N.parse_date("2026-03-14") == date(2026, 3, 14)
    assert N.parse_date("March 14, 2026") == date(2026, 3, 14)
    assert N.parse_date("Effective 05/20/2026 through 06/17/2026") == date(2026, 5, 20)
    assert N.parse_date("13/45/2026") is None
    assert N.parse_date("as needed") is None


def test_amounts():
    assert N.parse_amount("$1,050.00") == Decimal("1050.00")
    assert N.parse_amount("862.62") == Decimal("862.62")
    assert N.parse_amount("$185") == Decimal("185.00")
    assert N.parse_amount("about $5 or $6") is None  # ambiguous: two amounts
    assert N.parse_amount("none") is None


def test_npi_check_digit():
    assert N.npi_is_valid("1234567893")  # the standard's published example
    assert not N.npi_is_valid("1234567890")
    assert not N.npi_is_valid("12345")


def test_work_status():
    assert N.work_status("MODIFIED DUTY") == "modified_duty"
    assert N.work_status("NO WORK - totally restricted from work") == "no_work"
    assert N.work_status("FULL DUTY - no restrictions") == "full_duty"
    assert N.work_status("pending") is None


def test_claim_number_and_names():
    assert N.claim_number("wc 2026 004117") == "WC-2026-004117"
    assert N.names_match("Dana R. Whitfield", "Dana Whitfield")
    assert not N.names_match("Dana Whitfield", "Dana Okafor")
