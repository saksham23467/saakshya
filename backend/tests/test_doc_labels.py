from datetime import date
from types import SimpleNamespace

from saakshya.domain import DocType
from saakshya.render.style import case_doc_labels


def _doc(i, doc_type, file_name, doc_date=None):
    return SimpleNamespace(id=i, doc_type=doc_type, file_name=file_name, doc_date=doc_date)


def test_two_documents_of_one_type_get_distinct_labels():
    docs = [
        _doc(1, DocType.rhp, "rhp.pdf"),
        _doc(3, DocType.exchange_filing, "nse_issue_information.pdf", date(2026, 10, 13)),
        _doc(4, DocType.exchange_filing, "nse_post_anchor_parameters.pdf", date(2026, 10, 14)),
        _doc(5, DocType.price_band_ad, "price_band_ad_financial_express.pdf", date(2026, 10, 12)),
        _doc(6, DocType.price_band_ad, "price_band_ad_jansatta.pdf", date(2026, 10, 12)),
    ]
    labels = case_doc_labels(docs)
    assert labels[1] == "RHP"
    assert labels[3] == "NSE filing (13 Oct 2026)" and labels[4] == "NSE filing (14 Oct 2026)"
    # same date: the file name tells them apart
    assert labels[5].endswith("(financial express)") and labels[6].endswith("(jansatta)")
    assert len(set(labels.values())) == len(docs)
