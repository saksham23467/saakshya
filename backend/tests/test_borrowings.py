"""The borrowings reader binds each amount to its own period-end date."""

from decimal import Decimal

from saakshya.extract.borrowings import (
    Cell,
    assign_amount,
    bind_columns,
    classify_label,
    columns_from_words,
    parse_amount,
    resolve_period,
)
from saakshya.parse.types import WordBox


def _cell(period: str, raw: str, label: str, page: int = 1) -> Cell:
    return Cell(
        period=period, period_end=period, raw=raw, amount=parse_amount(raw),
        page_no=page, row_label=label, parent="", scope="consolidated", unit="million",
    )


def test_blank_and_dash():
    assert parse_amount("") is None
    assert parse_amount("-") == Decimal(0)
    assert parse_amount("1,297.16") == Decimal("1297.16")


def test_labels():
    assert classify_label("Total borrowings (III = I + II)") == "total"
    assert classify_label("a. Short Term Borrowings") == "current"
    assert classify_label("-Long Term Borrowings") == "noncurrent"
    assert classify_label("Total debt / shareholders funds") is None


def test_reversed_years_and_a_blank_middle_header():
    # Column order is not the period. A blank middle header stays unbound.
    bound = bind_columns(["Particulars", "As at March 31, 2024", "", "As at March 31, 2026"])
    assert bound == [None, "FY2024", None, "FY2026"]


def test_note_column_is_not_a_period():
    assert bind_columns(["Particulars", "Notes No.", "As at June 30, 2026"]) == [None, None, "Q1FY2027"]


def _word(text: str, x: float, y: float) -> WordBox:
    return WordBox(text=text, x0=x, y0=y, x1=x + 8 * len(text), y1=y + 10)


def test_year_under_its_own_month_including_a_glued_day():
    words = [
        _word("June", 260, 120), _word("30,", 290, 120), _word("2026", 270, 134),
        _word("March", 330, 120), _word("31,", 360, 120), _word("2026", 345, 134),
        _word("March", 400, 120), _word("31,2025", 400, 134),
        _word("March", 470, 120), _word("31,", 500, 120), _word("2024", 485, 134),
    ]
    cols = columns_from_words(words)
    assert [c[0] for c in cols] == ["Q1FY2027", "FY2026", "FY2025", "FY2024"]
    # An amount under the FY2025 header stays in FY2025.
    fy2025 = next(c for c in cols if c[0] == "FY2025")
    assert assign_amount((fy2025[1] + fy2025[2]) / 2, cols) == "FY2025"


def test_printed_total_wins_and_disagreeing_totals_conflict():
    totals = [_cell("FY2026", "1,160.64", "Total Borrowings")]
    got = resolve_period("FY2026", totals, [], [])
    assert got.status == "explicit"
    assert got.value == Decimal("116.064")
    clash = totals + [_cell("FY2026", "999.00", "Total Borrowings", page=2)]
    assert resolve_period("FY2026", clash, [], []).status == "conflict"


def test_missing_component_is_unknown_and_two_cells_add():
    cur = [_cell("FY2025", "781.35", "Short Term Borrowings")]
    assert resolve_period("FY2025", [], cur, []).status == "unknown"
    non = [_cell("FY2025", "-", "Long Term Borrowings")]
    got = resolve_period("FY2025", [], cur, non)
    assert got.status == "derived"
    assert got.value == Decimal("78.135")
    assert "781.35 + -" in got.calculation


def test_parenthetical_c_is_part_of_total_debts():
    from pathlib import Path

    from saakshya.catalog import load_field_catalog
    from saakshya.verify.gates_345 import _field_then_connectors, _label_patterns

    root = Path(__file__).resolve().parents[2]
    spec = load_field_catalog(root / "config" / "field_catalog.yaml", root / "config" / "rhp_sections.yaml").get(
        "financial.total_borrowings"
    )
    assert _field_then_connectors("Total debts (C)", _label_patterns(spec))


def test_maturity_line_without_a_date_header_stays_unbound():
    """The same amount on a maturity line with several numbers and no year binding is not a total."""
    import json
    from pathlib import Path

    from saakshya.catalog import load_field_catalog
    from saakshya.models import FieldCandidate, Page
    from saakshya.verify.gates_345 import gate3
    from tests.fixtures.tables import make_page

    words, text = make_page([
        (40, 80, "Total Borrowings"),
        (200, 80, "1,297.16"),
        (280, 80, "1,297.16"),
        (360, 80, "-"),
    ])
    page = Page(
        document_id=1, page_no=1, width_pt=612, height_pt=792, text=text,
        words_json=json.dumps([w.model_dump() for w in words]), is_scanned=False,
        ocr_b_text="", ocr_b_confidence=None,
    )
    root = Path(__file__).resolve().parents[2]
    spec = load_field_catalog(root / "config" / "field_catalog.yaml", root / "config" / "rhp_sections.yaml").get(
        "financial.total_borrowings"
    )
    cand = FieldCandidate(
        case_id=1, field_id=spec.id, period="Q1FY2027", value="129.716", unit=spec.unit,
        scale="million", document_id=1, page_no=1, quote="Total Borrowings 1,297.16",
        row_label="Total Borrowings", extractor="rule:borrowings_v2", status="found", run_id="t",
    )
    result = gate3(cand, page, spec)
    assert result.result == "fail"


def test_flag_off_emits_nothing(monkeypatch):
    monkeypatch.delenv("SAAKSHYA_BORROWINGS_V2", raising=False)
    from saakshya.extract.borrowings import borrowings_v2_enabled

    assert borrowings_v2_enabled() is False
