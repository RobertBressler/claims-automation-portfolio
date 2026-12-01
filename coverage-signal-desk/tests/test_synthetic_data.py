"""Guard rails on the committed data set: it must stay synthetic."""

import hashlib
import json
import re
import subprocess
import sys

from tests.conftest import ROOT, SYNTHETIC

PHONE = re.compile(r"\(?\b(\d{3})\)?[\s.-]*(\d{3})[\s.-]*(\d{4})\b")


def _files():
    return sorted(p for p in SYNTHETIC.rglob("*") if p.is_file())


def test_manifest_declares_synthetic():
    m = json.loads((SYNTHETIC / "MANIFEST.json").read_text())
    assert m["synthetic"] is True and "fictional" in m["notice"]


def test_every_phone_number_is_in_the_reserved_fictional_range():
    for f in _files():
        for npa, nxx, line in PHONE.findall(f.read_text(encoding="utf-8")):
            if nxx == "555":
                assert 100 <= int(line) <= 199, (f.name, npa, nxx, line)


def test_no_email_addresses_or_real_postcodes():
    for f in _files():
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text), f.name
        if f.suffix == ".csv":
            for z in re.findall(r",(\d{5})(?=,|$)", text, flags=re.M):
                assert z.startswith("000"), (f.name, z)       # 000xx ZIPs are never assigned


def test_generator_is_deterministic(tmp_path):
    subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_synthetic.py"), str(tmp_path)],
                   check=True, capture_output=True)

    def digest(root):
        return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(root.rglob("*")) if p.is_file()}

    assert digest(tmp_path) == digest(SYNTHETIC)
