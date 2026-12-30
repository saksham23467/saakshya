"""Peer comparison: RHP table extraction, the allow-listed web fallback, gate 2 for list values,
and the Peer Comparison table in the IC note (PDF, DOCX, JSON). No LLM, no network."""

import json
from pathlib import Path

import pymupdf as fitz
import pytest
from docx import Document as Docx
from sqlalchemy import select

from saakshya.db import utc_now
from saakshya.domain import Confidentiality, DocType, IssueProfile, LifecycleStage, ParseStatus
from saakshya.extract import peers as P
from saakshya.extract.market_web import _peer_source_ok, market_web
from saakshya.extract.rules import RULE_EXTRACTORS, peers_rhp
from saakshya.models import Case, Document, FieldCandidate, Page, SectionSpan
from saakshya.verify.gates import list_value_in_quote, quote_on_page
from saakshya.verify.score import classify, evaluate
from tests.test_note import LK, make, lines
from tests.test_policy_engine import CATALOG
from tests.test_working import analysis, facts_for

FX = Path(__file__).parent / "fixtures"
RHP_P146 = (FX / "tonbo_rhp_p146_peers.txt").read_text()
RHP_P145 = (FX / "tonbo_rhp_p145_peers.txt").read_text()
IG_BLOCK = (FX / "investorgain_tonbo_peer_block.txt").read_text()
ROOT = Path(__file__).resolve().parents[2]

PEERS = [
    "Paras Defence and Space Technologies Limited",
    "Data Patterns (India) Limited",
    "Astra Microwave Products Limited",
    "Zen Technologies Limited",
    "Bharat Electronics Limited",
]
PE = ["117.74", "87.29", "83.92", "73.44", "45.70"]


@pytest.fixture
def case(session):
    c = Case(slug="t", issuer_name="Tonbo Imaging India Limited", issue_profile=IssueProfile.mainboard,
             lifecycle_stage=LifecycleStage.bidding, as_of=utc_now())  # fmt: skip
    session.add(c)
    session.commit()
    return c


def _doc(session, case, pages, *, doc_type=DocType.rhp, spans=(), storage_path="p", source_url=None):
    d = Document(
        case_id=case.id, doc_type=doc_type, file_name="x", source_owner="x",
        confidentiality=Confidentiality.public, sha256="0" * 64, storage_path=storage_path,
        parse_status=ParseStatus.parsed, source_url=source_url,
        retrieved_at=utc_now() if source_url else None,
    )  # fmt: skip
    session.add(d)
    session.flush()
    for i, text in enumerate(pages, 1):
        session.add(Page(document_id=d.id, page_no=i, width_pt=612, height_pt=792, text=text,
                         words_json="[]"))  # fmt: skip
    for key, a, b in spans:
        session.add(SectionSpan(document_id=d.id, section_key=key, title_as_found=key,
                                start_page=a, end_page=b, method="toc"))  # fmt: skip
    session.commit()
    return d


def _gates(session, c):
    page = session.scalar(
        select(Page).where(Page.document_id == c.document_id, Page.page_no == c.page_no)
    )
    return evaluate(c, page, CATALOG.get(c.field_id), [], [])


def _by_field(cands):
    return {c.field_id: c for c in cands}


# --- RHP: Comparison with listed industry peers -------------------------------------------------


def test_registry_has_peers_rhp():
    assert RULE_EXTRACTORS["peers_rhp"] is peers_rhp
    assert "market_web" in RULE_EXTRACTORS


def test_tonbo_rhp_peers_all_gates_usable(session, case):
    d = _doc(session, case, [RHP_P145, RHP_P146], spans=[("basis_for_offer_price", 1, 2)])
    got = _by_field(peers_rhp(session, case.id, d, catalog=CATALOG))
    assert set(got) == set(P.PEER_FIELDS)
    for c in got.values():
        assert c.extractor == "rule:peers_rhp" and c.page_no == 2 and c.status == "found"
        results = _gates(session, c)
        assert classify(results) == "usable", [(r.gate, r.result, r.detail) for r in results]
        assert [r.result for r in results][:2] == ["pass", "pass"]
    assert got[P.NAMES_FIELD].value == ", ".join(PEERS)  # the issuer's own row is not a peer
    rows = {r.name: r.cells for r in P.decode_rows(got[P.TABLE_FIELD].value)}
    assert [rows[n]["P/E"] for n in PEERS] == PE
    assert rows["Our Company"]["P/E"] == "NA" and rows["Our Company"]["NAV"] == "96.57"
    assert rows["Data Patterns (India) Limited"] == {
        "FV": "2.00", "P/E": "87.29", "EPS_B": "48.47", "EPS_D": "48.47", "RoNW": "17.00", "NAV": "310.08",
    }
    ronw = {r.name: r.cells["RoNW"] for r in P.decode_rows(got[P.RONW_FIELD].value)}
    assert ronw == dict(zip(PEERS, ["NA", "17.00", "NA", "NA", "NA"], strict=True))  # NA is kept
    # the quote is one contiguous piece of the page: the header and every row
    assert got[P.NAMES_FIELD].quote.startswith("Name of the Company")
    assert got[P.NAMES_FIELD].quote.endswith("45.70 8.29 8.29 NA 32.82")


def test_peers_rhp_falls_back_to_the_whole_document_without_section_spans(session, case):
    d = _doc(session, case, [RHP_P145, RHP_P146])
    assert {c.field_id for c in peers_rhp(session, case.id, d, catalog=CATALOG)} == set(P.PEER_FIELDS)


def test_peers_rhp_ignores_other_documents_and_the_industry_pe_summary(session, case):
    d = _doc(session, case, [RHP_P145], doc_type=DocType.price_band_ad)
    assert peers_rhp(session, case.id, d, catalog=CATALOG) == []
    d2 = _doc(session, case, [RHP_P145], spans=[("basis_for_offer_price", 1, 1)])
    assert peers_rhp(session, case.id, d2, catalog=CATALOG) == []  # industry P/E prose, no table


def test_peers_rhp_emits_nothing_when_the_table_is_cut_off_at_the_page_end(session, case):
    cut = RHP_P146[: RHP_P146.index("Source: All the financial")]
    d = _doc(session, case, [cut], spans=[("basis_for_offer_price", 1, 1)])
    assert peers_rhp(session, case.id, d, catalog=CATALOG) == []


def test_peers_rhp_emits_nothing_for_a_column_it_cannot_place(session, case):
    odd = RHP_P146.replace("P/E \nEPS", "P/E \nPromoter Holding (%) \nEPS", 1)
    assert odd != RHP_P146
    d = _doc(session, case, [odd], spans=[("basis_for_offer_price", 1, 1)])
    assert peers_rhp(session, case.id, d, catalog=CATALOG) == []


def test_peers_rhp_two_different_tables_emit_nothing(session, case):
    other = RHP_P146.replace("117.74", "117.75")
    d = _doc(session, case, [RHP_P146, other], spans=[("basis_for_offer_price", 1, 2)])
    got = peers_rhp(session, case.id, d, catalog=CATALOG)
    assert P.TABLE_FIELD not in {c.field_id for c in got}  # the two tables disagree: no table text
    assert {c.value for c in got if c.field_id == P.NAMES_FIELD} == {", ".join(PEERS)}  # names agree


def test_peers_rhp_keeps_na_variants_footnotes_and_an_eps_column_as_printed():
    flat = (
        "Comparison with listed industry peers Name of the Company Face Value (Rs) P/E EPS (Rs) RoNW (%) NAV (Rs) "
        "Our Company 10.00 NA 5.10 12.5 40.00 "
        "Alpha Industries Limited(1) 10.00 22.40* 3.10 N.A. 55.20 "
        "Beta Corporation 5.00 NM 1.20 - 12.00 "
        "Source: filings. Notes: i. ..."
    )
    t = P.parse_rhp_peer_table(flat)
    assert t is not None
    assert [r.name for r in t.peers] == ["Alpha Industries Limited", "Beta Corporation"]
    assert t.peers[0].cells == {"FV": "10.00", "P/E": "22.40", "EPS": "3.10", "RoNW": "N.A.", "NAV": "55.20"}
    assert t.peers[1].cells["P/E"] == "NM" and t.peers[1].cells["RoNW"] == "-"
    assert P.comparison_grid(P.peer_values(t)[P.TABLE_FIELD])[2] == (
        "Alpha Industries Limited", "10.00", "3.10", "22.40", "N.A.", "55.20",
    )


# --- gate 2 for list values ---------------------------------------------------------------------


def test_list_value_in_quote_needs_every_piece_in_order():
    q = "Name of the Company Alpha Limited Consolidated 12.5 3.1 Beta Limited Standalone NA 4.2 Source: x"
    assert list_value_in_quote("Alpha Limited, Beta Limited", q)
    assert list_value_in_quote("Alpha Limited | P/E=12.5; Beta Limited | P/E=NA", q)
    assert not list_value_in_quote("Beta Limited, Alpha Limited", q)  # wrong order
    assert not list_value_in_quote("Alpha Limited, Gamma Limited", q)  # a name that is not there
    assert not list_value_in_quote("Alpha Limited | P/E=12.55", q)  # a number that is not there
    assert not list_value_in_quote("Alpha Limited | P/E=1", q)  # 12.5 is not 1
    assert not list_value_in_quote("", q)


def test_list_values_pass_gate_2_only_for_the_peer_rule_extractors(session, case):
    d = _doc(session, case, [RHP_P146], spans=[("basis_for_offer_price", 1, 1)])
    c = _by_field(peers_rhp(session, case.id, d, catalog=CATALOG))[P.NAMES_FIELD]
    assert classify(_gates(session, c)) == "usable"
    for extractor in ("llm:bedrock:x", "rule:the_offer"):
        other = FieldCandidate(**{k: getattr(c, k) for k in (
            "case_id", "field_id", "period", "value", "unit", "scale", "document_id", "page_no",
            "quote", "row_label", "basis", "status", "run_id")}, extractor=extractor)  # fmt: skip
        assert _gates(session, other)[1].result == "fail"
    # a list value on any other text field is not read this way either
    page = session.scalar(select(Page).where(Page.document_id == d.id))
    spec = CATALOG.get("issuer.promoters")
    promo = FieldCandidate(case_id=case.id, field_id="issuer.promoters", value="Zen Technologies Limited, Bharat Electronics Limited",
                           unit=spec.unit, scale="none", document_id=d.id, page_no=1, quote=c.quote,
                           extractor="rule:peers_rhp", status="found", run_id="r")  # fmt: skip
    assert evaluate(promo, page, spec, [], [])[1].result == "fail"


# --- InvestorGain / Chittorgarh fallback --------------------------------------------------------


def test_web_peer_block_parse():
    t = P.parse_web_peer_table(IG_BLOCK)
    assert t is not None
    assert [r.name for r in t.peers] == [
        "Bharat Electronics Ltd", "Zen Technologies Ltd", "Astra Microwave Products Ltd",
        "Data Patterns (india) Ltd", "Paras Defence And Space Technologies Ltd",
    ]
    by = {r.name: r.cells for r in t.rows}
    assert by["Bharat Electronics Ltd"] == {"EPS_B": "8.29", "EPS_D": "8.29", "NAV": "32.82", "P/E": "45.7"}
    assert by["Data Patterns (india) Ltd"]["RoNW"] == "17"  # "17%" as the page prints it, no % sign
    assert "RoNW" not in by["Zen Technologies Ltd"]  # not printed: left out, never filled in
    issuer = [r for r in t.rows if r.is_issuer]
    assert [r.name for r in issuer] == ["Tonbo Imaging India Ltd. Subject IPO"]
    assert issuer[0].cells["RoNW"] == "9.75"
    vals = P.peer_values(t)
    assert vals[P.RONW_FIELD] == "Data Patterns (india) Ltd | RoNW=17"  # only peers that print it


def test_web_peer_block_cut_off_by_the_page_end_is_not_read():
    cut = "\n".join(IG_BLOCK.splitlines()[:-8])  # ends inside the Tonbo block
    assert P.parse_web_peer_table(cut) is None


def test_pipe_table_parse():
    text = "\n".join([
        "Peer Comparison",
        "Company | EPS (Basic) | P/E (x) | RoNW (%) | NAV",
        "Alpha Ltd | 4.1 | 20.5 | NA | 33",
        "Beta Ltd | 2.0 | 31.2 | 11.1 | 20",
        "Other heading",
    ])
    t = P.parse_pipe_peer_table(text)
    assert t is not None
    assert [(r.name, r.cells["P/E"], r.cells["RoNW"]) for r in t.peers] == [
        ("Alpha Ltd", "20.5", "NA"), ("Beta Ltd", "31.2", "11.1"),
    ]


def test_peer_source_hosts():
    def ok(url):
        return _peer_source_ok(Document(source_url=url))

    assert ok("https://www.investorgain.com/ipo/tonbo-imaging-india-ipo/2369/")
    assert ok("https://www.chittorgarh.com/ipo/x/1/")
    assert ok("https://www.nseindia.com/x")
    assert ok("https://web.archive.org/web/20261014230242/https://www.chittorgarh.com/ipo/x/3215/")
    assert not ok("https://www.moneycontrol.com/ipo/x")
    assert not ok("https://evil.example/investorgain.com/x")
    assert not ok("https://investorgain.com.evil.example/x")
    assert not ok("https://web.archive.org/web/2026/https://www.moneycontrol.com/x")
    assert not ok(None)


def _snapshot(session, case, url="https://www.investorgain.com/ipo/tonbo-imaging-india-ipo/2369/"):
    return _doc(session, case, [IG_BLOCK], doc_type=DocType.market_snapshot,
                storage_path="snapshot.html", source_url=url)  # fmt: skip


def test_market_web_fills_peers_when_the_rhp_has_none(session, case):
    rhp = _doc(session, case, ["no peer table on this page"], spans=[("basis_for_offer_price", 1, 1)])
    snap = _snapshot(session, case)
    got = _by_field(market_web(session, case.id, snap, catalog=CATALOG))
    assert {P.NAMES_FIELD, P.TABLE_FIELD, P.RONW_FIELD} <= set(got)
    assert rhp.id != snap.id
    c = got[P.NAMES_FIELD]
    assert c.extractor == "rule:market_web" and c.document_id == snap.id
    assert c.value.startswith("Bharat Electronics Ltd, Zen Technologies Ltd")
    assert quote_on_page(c.quote, session.scalar(select(Page).where(Page.document_id == snap.id)).text)
    for f in (P.NAMES_FIELD, P.TABLE_FIELD, P.RONW_FIELD):
        assert classify(_gates(session, got[f])) == "usable"
    # provenance: the document carries the page's URL and retrieval time
    assert snap.source_url.startswith("https://www.investorgain.com/") and snap.retrieved_at is not None


def test_market_web_leaves_peers_to_the_rhp(session, case):
    _doc(session, case, [RHP_P145, RHP_P146], spans=[("basis_for_offer_price", 1, 2)])
    snap = _snapshot(session, case)
    got = market_web(session, case.id, snap, catalog=CATALOG)
    assert [c for c in got if c.field_id in P.PEER_FIELDS] == []  # RHP is authoritative


def test_market_web_never_reads_peers_from_other_sites(session, case):
    snap = _snapshot(session, case, url="https://www.moneycontrol.com/ipo/tonbo")
    assert [c for c in market_web(session, case.id, snap, catalog=CATALOG) if c.field_id in P.PEER_FIELDS] == []


# --- Peer Comparison table in the IC note -------------------------------------------------------

TABLE_TEXT = (
    "Our Company | FV=2.00 | P/E=NA | EPS_B=9.19 | EPS_D=8.88 | RoNW=9.75 | NAV=96.57; "
    + "; ".join(
        f"{n} | FV={fv} | P/E={pe} | EPS_B={b} | EPS_D={dd} | RoNW={r} | NAV={nav}"
        for n, fv, pe, b, dd, r, nav in zip(
            PEERS, ["5.00", "2.00", "2.00", "1.00", "1.00"], PE,
            ["10.93", "48.47", "20.32", "21.52", "8.29"], ["10.93", "48.47", "20.27", "21.52", "8.29"],
            ["NA", "17.00", "NA", "NA", "NA"], ["90.02", "310.08", "138.46", "209.22", "32.82"],
            strict=True,
        )
    )
)
RONW_TEXT = "; ".join(f"{n} | RoNW={r}" for n, r in zip(PEERS, ["NA", "17.00", "NA", "NA", "NA"], strict=True))


def peer_note(over=None):
    extra = {
        ("valuation.peer_names", None): ", ".join(PEERS),
        ("valuation.peer_pe_table_text", None): TABLE_TEXT,
        ("valuation.peer_ronw_table_text", None): RONW_TEXT,
    }
    extra.update(over or {})
    return make(analysis(facts_for(extra)))


def peer_line(note):
    return next(ln for ln in lines(note, "Valuation") if ln.grid)


def test_valuation_section_has_the_peer_comparison_table():
    n = peer_note()
    ln = peer_line(n)
    assert ln.label == "Peer comparison" and not ln.exception
    assert ln.grid[0] == ("Company", "FV (\u20b9)", "EPS (\u20b9) basic / diluted", "P/E (x)", "RoNW (%)", "NAV (\u20b9)")
    assert len(ln.grid) == 1 + 1 + 5
    assert ln.grid[1][0] == "Tonbo Imaging (issuer)" and ln.grid[1][3] == "NA"  # issuer first
    assert ln.grid[2] == ("Paras Defence and Space Technologies Limited", "5.00", "10.93", "117.74", "NA", "90.02")
    assert ln.grid[3] == ("Data Patterns (India) Limited", "2.00", "48.47", "87.29", "17.00", "310.08")
    assert ln.grid[4][2] == "20.32 / 20.27"  # basic differs from diluted: both shown
    names = next(x for x in lines(n, "Valuation") if x.label == "Listed peer companies")
    assert names.text == ", ".join(PEERS) and not names.exception  # not "[not available] - MISSING"


def test_peer_table_missing_is_marked_not_invented():
    ln = next(x for x in lines(make(), "Valuation") if x.label == "Peer comparison")
    assert "[not available]" in ln.text and ln.exception and not ln.grid
    # a column the source did not print is a dash
    n = peer_note({("valuation.peer_pe_table_text", None): "Alpha Ltd | P/E=20.5 | NAV=33; Beta Ltd | P/E=NA",
                   ("valuation.peer_ronw_table_text", None): "Alpha Ltd | RoNW=11.1"})  # fmt: skip
    g = peer_line(n).grid
    assert g[1] == ("Alpha Ltd", "\u2014", "\u2014", "20.5", "11.1", "33")
    assert g[2] == ("Beta Ltd", "\u2014", "\u2014", "NA", "\u2014", "\u2014")


def test_peer_table_under_review_is_marked():
    from dataclasses import replace

    a = analysis(facts_for({("valuation.peer_pe_table_text", None): TABLE_TEXT}))
    a.facts = [replace(f, status="REVIEW") if f.field_id == "valuation.peer_pe_table_text" else f for f in a.facts]
    ln = peer_line(make(a))
    assert ln.label == "Peer comparison (under review)" and ln.exception and len(ln.grid) == 7


def test_peer_table_in_json_docx_and_pdf_without_sources(tmp_path):
    from saakshya.render.note import note_to_dict, write_docx, write_json, write_pdf

    n = peer_note()
    write_json(n, tmp_path / "n.json")
    sec = next(s for s in json.loads((tmp_path / "n.json").read_text())["sections"] if s["name"] == "Valuation")
    jl = next(x for x in sec["lines"] if x["grid"])
    assert jl["grid"][0][0] == "Company" and jl["grid"][3][0] == "Data Patterns (India) Limited"
    assert "Data Patterns (India) Limited | 2.00" in jl["text"]  # plain-text form for a text viewer
    assert note_to_dict(n)["sections"]

    write_docx(n, tmp_path / "n.docx")
    doc = Docx(str(tmp_path / "n.docx"))
    peer_tables = [t for t in doc.tables if t.rows[0].cells[0].text == "Company"]
    assert len(peer_tables) == 1
    t = peer_tables[0]
    full_grid = peer_line(n).grid
    keep = [i for i, h in enumerate(full_grid[0]) if not h.startswith("FV")]
    assert [c.text for c in t.rows[0].cells] == [full_grid[0][i] for i in keep]
    assert [c.text for c in t.rows[3].cells] == [full_grid[3][i] for i in keep]
    assert any("Full table: IPO Working, sheet" in c.text
               for tb in doc.tables for row in tb.rows for c in row.cells)
    assert len(t.rows) == 8  # header + issuer + 5 peers + computed peer average

    write_pdf(n, tmp_path / "n.pdf")
    text = "".join(p.get_text() for p in fitz.open(tmp_path / "n.pdf"))
    for name in PEERS:
        assert name.split(" (")[0] in text or name.split()[0] in text
    assert "Peer comparison" in text and "117.74" in text and "310.08" in text
    # source-free note: no citations or page markers are drawn anywhere in the prose or the tables
    docx_text = " ".join(p.text for p in doc.paragraphs) + " ".join(c.text for tb in doc.tables for r in tb.rows for c in r.cells)
    for rendered in (docx_text, text):
        assert "RHP p." not in rendered and "Sources" not in rendered and "rhp.pdf" not in rendered


def test_output_map_may_name_the_block_without_doubling_the_table(tmp_path):
    from saakshya.output_map import load_output_map
    from saakshya.render.note import build_note
    from tests.test_note import narratives
    from tests.test_policy_engine import CONFIG, RULES
    from tests.test_working import SPECS

    text = (CONFIG / "output_map.yaml").read_text(encoding="utf-8")
    needle = '"field:valuation.peer_names", '
    assert needle in text
    (tmp_path / "output_map.yaml").write_text(
        text.replace(needle, needle + '"special:peer_comparison", ', 1), encoding="utf-8"
    )
    (tmp_path / "rhp_sections.yaml").write_text((CONFIG / "rhp_sections.yaml").read_text(encoding="utf-8"))
    omap = load_output_map(tmp_path / "output_map.yaml", CATALOG, RULES)  # the ref is a known block
    a = analysis(facts_for({("valuation.peer_pe_table_text", None): TABLE_TEXT}))
    n = build_note(a, omap, narratives(), version=1, synthetic=True, case_name="Tonbo Imaging",
                   lookups=LK, catalog=CATALOG, specs=SPECS)  # fmt: skip
    # the analysis layer adds its own peer-implied price table beside the peer comparison
    assert len([ln for ln in lines(n, "Valuation") if ln.grid and (ln.label or "").startswith("Peer comparison")]) == 1
