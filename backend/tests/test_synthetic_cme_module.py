from saakshya.synthetic_cme import SYNTHETIC, WATERMARK, Figures, bank_industries, build


def test_bank_industries_lists_the_taxonomy():
    assert bank_industries() == [
        "Consumer", "Defence & Aerospace Electronics", "Energy", "Financial Services",
        "Healthcare", "Industrial Machinery", "Information Technology", "Manufacturing",
    ]  # fmt: skip


def test_build_names_the_issuer_and_carries_the_watermark():
    wb = build("Acme")
    assert WATERMARK == "SYNTHETIC – FOR PROTOTYPE"
    for name in ("Holdings", "Capital", "Exposure", "About"):
        assert wb[name].cell(1, 1).value == WATERMARK, name
    rows = list(wb["Exposure"].iter_rows(values_only=True))
    assert ("Issuer under review (Acme)", 0, 0) in [(r[0], r[1], r[2]) for r in rows]


def test_a_banks_own_figures_carry_no_watermark():
    wb = build("Acme", Figures(**{**SYNTHETIC.__dict__, "watermark": None}))
    assert wb["Holdings"].cell(1, 1).value in (None, "")
