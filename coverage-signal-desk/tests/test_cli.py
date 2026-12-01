from coverage_desk import cli


def test_demo_runs_end_to_end(tmp_path, capsys):
    assert cli.main(["demo", "--workdir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "Coverage verification queue" in out
    assert "second claim refused as designed" in out
    assert "'sent': 2" in out
    assert (tmp_path / "crm.jsonl").exists()


def test_sheet_csv_masks_phone_numbers(tmp_path, capsys):
    cli.main(["demo", "--workdir", str(tmp_path)])
    capsys.readouterr()
    cli.main(["sheet", "--db", str(tmp_path / "desk.sqlite3"), "--date", "2026-11-30", "--format", "csv"])
    out = capsys.readouterr().out
    assert out.startswith("rank,work_item,business")
    assert "555-01" not in out and "***-***-" in out


def test_complete_twice_is_a_clean_refusal(tmp_path, capsys):
    cli.main(["demo", "--workdir", str(tmp_path)])
    capsys.readouterr()
    db = str(tmp_path / "desk.sqlite3")
    assert cli.main(["complete", "--db", db, "--attempt", "1", "--outcome", "QUOTE_REQUESTED"]) == 2
    assert "refused" in capsys.readouterr().err
