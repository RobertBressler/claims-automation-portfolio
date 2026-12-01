from coverage_desk import normalize as nz


def test_phone_e164_accepts_common_formats():
    assert nz.phone_e164("(201) 555-0150") == "+12015550150"
    assert nz.phone_e164("1-201-555-0150") == "+12015550150"
    assert nz.phone_e164("201.555.0150") == "+12015550150"


def test_phone_e164_refuses_to_guess():
    assert nz.phone_e164("555-0150") is None          # no area code
    assert nz.phone_e164("(101) 555-0150") is None    # area code cannot start with 1
    assert nz.phone_e164("") is None and nz.phone_e164(None) is None


def test_company_key_is_order_and_suffix_insensitive():
    assert nz.company("Harbor Ridge Plumbing, LLC") == nz.company("Plumbing Harbor Ridge Inc.")
    assert nz.company("A & B Electric Co") == nz.company("A and B Electric")


def test_address_key_normalises_street_words_and_zip():
    assert nz.address("100 Quarry Street, Suite 4", "00011-1234") == nz.address("100 quarry st", "00011")
    assert nz.address("100 Quarry St", None) is None


def test_demojibake_repairs_only_lossless_latin1_damage():
    damaged = "Étoile Carpentry".encode("utf-8").decode("latin-1")
    assert damaged != "Étoile Carpentry"
    assert nz.demojibake(damaged) == "Étoile Carpentry"
    assert nz.demojibake("Plain Name LLC") == "Plain Name LLC"
    assert nz.demojibake("Ã is a letter here") == "Ã is a letter here"   # not a lossless round trip


def test_credential_and_fein():
    assert nz.credential("nb", "pc", "pc-0012 ") == "NB:PC:PC0012"
    assert nz.fein("00-0123456") == "000123456"
    assert nz.fein("12-345") is None
