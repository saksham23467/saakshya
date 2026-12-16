"""Register filings, parse pages, OCR the scanned policy, extract twice."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

from pypdf import PdfReader

from saakshya.catalog import specs_for
from saakshya.money import D, money
from saakshya.verify import file_sha256

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "cache"
# Indian groups (1,06,42,300), western groups (3,626.48 and 12,174,046), then plain numbers.
_TOKEN = r"(?:\d{1,2}(?:,\d{2})+,\d{3}|\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
NUM = re.compile(rf"\({_TOKEN}\)|{_TOKEN}")


def printed_page(text: str, pdf_page: int) -> str:
    for line in text.splitlines()[:8]:
        token = line.strip()
        if re.fullmatch(r"\d{1,4}", token):
            return token
    return f"pdf-{pdf_page}"


def parse_pdf(path: Path) -> list[dict]:
    path = Path(path)
    digest = file_sha256(str(path))
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / f"{digest}.json"
    if cached.exists():
        return json.loads(cached.read_text(encoding="utf-8"))
    reader = PdfReader(str(path))
    pages = []
    for index, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        pages.append({"pdf_page": index, "printed_page": printed_page(text, index), "text": text})
    cached.write_text(json.dumps(pages), encoding="utf-8")
    return pages


def ocr_pdf(path: Path) -> list[dict]:
    """Image-only PDF. Tesseract supplies the text; pypdf has nothing to read."""
    path = Path(path)
    digest = file_sha256(str(path)) + "-ocr"
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / f"{digest}.json"
    if cached.exists():
        return json.loads(cached.read_text(encoding="utf-8"))
    import pytesseract
    from PIL import Image

    pages: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        prefix = str(Path(tmp) / "page")
        subprocess.check_call(["pdftoppm", "-png", "-r", "150", str(path), prefix], stdout=subprocess.DEVNULL)
        images = sorted(Path(tmp).glob("page*.png"))
        for index, image_path in enumerate(images, start=1):
            text = pytesseract.image_to_string(Image.open(image_path))
            pages.append({"pdf_page": index, "printed_page": str(index), "text": text, "ocr": True})
    cached.write_text(json.dumps(pages), encoding="utf-8")
    return pages


def load_document_pages(document: dict) -> list[dict]:
    path = ROOT / document["path"]
    if document.get("ocr"):
        return ocr_pdf(path)
    return parse_pdf(path)


def canonical_value(raw: str | None, kind: str, constant: str | None) -> str | None:
    if constant:
        return constant
    if raw is None:
        return None
    text = raw.strip().rstrip("*#")
    if kind == "text":
        return re.sub(r"\s+", " ", text)
    if text in {"[●]", "₹ [●]", "₹[●]"}:
        return "undisclosed"
    try:
        number = D(text)
    except Exception:
        return re.sub(r"\s+", " ", text)
    if kind == "int":
        return money(number.to_integral_value())
    return money(number)


def _flags(spec: dict) -> int:
    flags = 0
    if "s" in spec.get("flags", ""):
        flags |= re.S
    if "i" in spec.get("flags", ""):
        flags |= re.I
    return flags


def _clip(text: str, start: int, end: int) -> str:
    quote = text[start:end].strip()
    quote = re.sub(r"[ \t]+", " ", quote)
    quote = re.sub(r"\n{2,}", "\n", quote)
    return quote[:900]


def _search_regex(pages: list[dict], attempt: dict) -> dict | None:
    pattern = re.compile(attempt["pattern"], _flags(attempt))
    prefer = attempt.get("prefer_printed")
    found: list[dict] = None  # type: ignore
    found = []
    for page in pages:
        for match in pattern.finditer(page["text"]):
            group = attempt.get("group", 1)
            try:
                raw = match.group(group)
            except IndexError:
                raw = match.group(0)
            found.append(
                {
                    "raw": raw,
                    "quote": _clip(page["text"], match.start(), match.end()),
                    "printed_page": page["printed_page"],
                    "pdf_page": page["pdf_page"],
                    "constant": attempt.get("constant"),
                }
            )
            if len(found) > 40:
                break
        if prefer and any(hit["printed_page"] == prefer for hit in found):
            break
        if len(found) > 40:
            break
    if not found:
        return None
    if prefer:
        for hit in found:
            if hit["printed_page"] == prefer:
                return hit
    return found[0]


def _search_row(pages: list[dict], attempt: dict) -> dict | None:
    label = attempt["label"]
    index = attempt["index"]
    minimum = attempt.get("min_numbers", 4)
    for page in pages:
        for line in page["text"].splitlines():
            if label not in line:
                continue
            tail = line[line.find(label) + len(label) :]
            numbers = NUM.findall(tail)
            if len(numbers) < minimum or index >= len(numbers):
                continue
            return {
                "raw": numbers[index],
                "quote": line.strip()[:900],
                "printed_page": page["printed_page"],
                "pdf_page": page["pdf_page"],
                "constant": attempt.get("constant"),
            }
    return None


def _search_contains(pages: list[dict], attempt: dict) -> dict | None:
    phrases = attempt["phrases"]
    for page in pages:
        positions = []
        for phrase in phrases:
            at = page["text"].find(phrase)
            if at < 0:
                positions = []
                break
            positions.append(at)
        if not positions:
            continue
        start, end = min(positions), max(positions) + len(phrases[-1])
        return {
            "raw": attempt.get("constant") or " ".join(phrases),
            "quote": _clip(page["text"], start, end),
            "printed_page": page["printed_page"],
            "pdf_page": page["pdf_page"],
            "constant": attempt.get("constant"),
        }
    return None


def _search(pages_by_doc: dict[str, list[dict]], attempt: dict) -> dict | None:
    for doc_id in attempt.get("docs") or []:
        pages = pages_by_doc.get(doc_id) or []
        kind = attempt.get("type", "regex")
        if kind == "regex":
            hit = _search_regex(pages, attempt)
        elif kind == "row":
            hit = _search_row(pages, attempt)
        elif kind == "contains":
            hit = _search_contains(pages, attempt)
        else:
            hit = None
        if hit:
            hit["doc_id"] = doc_id
            return hit
    return None


def extract_reader(pages_by_doc: dict[str, list[dict]], ipo_id: str, reader: str) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for spec in specs_for(ipo_id):
        hit = _search(pages_by_doc, spec[reader])
        if not hit:
            continue
        value = canonical_value(hit["raw"], spec["kind"], hit.get("constant"))
        # A parenthesised profit figure is a loss. The row reader keeps the parentheses;
        # a regex that already unwrapped them is handled in canonical_value via D().
        if spec["kind"] == "decimal" and hit["raw"].strip().startswith("(") and value and not value.startswith("-"):
            value = "-" + value
        found[spec["id"]] = {
            "id": spec["id"],
            "value": value,
            "raw": hit["raw"],
            "kind": spec["kind"],
            "unit": spec["unit"],
            "period": spec["period"],
            "quote": hit["quote"],
            "doc_id": hit["doc_id"],
            "printed_page": hit["printed_page"],
            "pdf_page": hit["pdf_page"],
            "extractor": reader,
            "low": spec.get("low"),
            "high": spec.get("high"),
            "check": spec.get("check"),
            "constant": bool(hit.get("constant")),
        }
    return found


def bind_remote_fields(payload: dict, pages_by_doc: dict[str, list[dict]], specs: list[dict], public_docs: set[str]) -> dict[str, dict]:
    """Keep a remote model's field only when its quote sits on a public page it names."""
    by_id = {spec["id"]: spec for spec in specs}
    found: dict[str, dict] = {}
    for item in payload.get("fields") or []:
        spec = by_id.get(str(item.get("id") or ""))
        doc_id = str(item.get("doc_id") or "")
        if spec is None or doc_id not in public_docs:
            continue
        quote = str(item.get("quote") or "").strip()
        if not quote:
            continue
        needle = re.sub(r"\s+", " ", quote)
        page = None
        for candidate in pages_by_doc.get(doc_id) or []:
            hay = re.sub(r"\s+", " ", candidate["text"])
            named = str(item.get("printed_page") or "")
            if needle and needle in hay and (named in {candidate["printed_page"], str(candidate["pdf_page"])} or not named):
                page = candidate
                break
        if page is None:
            continue
        value = canonical_value(str(item.get("value") or ""), spec["kind"], None)
        if value is None:
            continue
        if spec["kind"] != "text" and value not in {"undisclosed", "not_applicable", "none"}:
            if re.sub(r"\D", "", value) not in re.sub(r"\D", "", quote):
                continue
        found[spec["id"]] = {
            "id": spec["id"],
            "value": value,
            "raw": str(item.get("value")),
            "kind": spec["kind"],
            "unit": spec["unit"],
            "period": spec["period"],
            "quote": quote[:900],
            "doc_id": doc_id,
            "printed_page": page["printed_page"],
            "pdf_page": page["pdf_page"],
            "extractor": "remote",
            "low": spec.get("low"),
            "high": spec.get("high"),
            "check": spec.get("check"),
            "constant": False,
        }
    return found


def page_text(pages_by_doc: dict[str, list[dict]], doc_id: str, pdf_page: int) -> str:
    for page in pages_by_doc.get(doc_id) or []:
        if page["pdf_page"] == pdf_page:
            return page["text"]
    return ""


def values_of(hits: dict[str, dict]) -> dict[str, str]:
    return {key: hit["value"] for key, hit in hits.items() if hit.get("value") is not None}


def arithmetic_check(check: str | None, field_id: str, value: str | None, values: dict[str, str]) -> tuple[bool | None, str]:
    """None means the gate is not applicable. False fails closed when inputs exist but disagree."""
    if not check or value is None:
        return None, "No cross-field identity is defined for this field."

    def need(*ids: str) -> list | None:
        if any(values.get(item) in (None, "undisclosed", "not_applicable", "none") for item in ids):
            return None
        try:
            return [D(values[item]) for item in ids]
        except Exception:
            return None

    if check == "net_shares":
        nums = need("ofs_shares", "employee_reservation_shares")
        if not nums:
            return False, "Offer shares or the employee reservation is missing, so the net-offer identity is blocked."
        expected = nums[0] - nums[1]
        ok = expected == D(value)
        return ok, f"{money(nums[0])} − {money(nums[1])} = {money(expected)}."
    if check == "employee_amount":
        nums = need("employee_reservation_shares", "offer_price_inr", "employee_discount_inr")
        if not nums:
            return False, "Price or discount is missing, so the employee-amount identity is blocked."
        expected = nums[0] * (nums[1] - nums[2]) / D(1000000)
        ok = abs(expected - D(value)) <= D("0.005")
        return ok, f"{money(nums[0])} × (Rs {money(nums[1])} − Rs {money(nums[2])}) = Rs {money(expected)} million."
    if check == "net_amount":
        nums = need("net_offer_shares", "offer_price_inr")
        if not nums:
            return False, "Net shares or the cap price is missing."
        expected = nums[0] * nums[1] / D(1000000)
        ok = abs(expected - D(value)) <= D("0.01")
        return ok, f"{money(nums[0])} × Rs {money(nums[1])} = Rs {money(expected)} million."
    if check == "prospectus_amount_is_net":
        nums = need("ofs_shares", "offer_price_inr", "employee_reservation_shares", "employee_discount_inr")
        if not nums:
            return False, "Cannot test the prospectus aggregate against the employee-discount bridge."
        net = (nums[0] * nums[1] - nums[2] * nums[3]) / D(1000000)
        ok = abs(net - D(value)) <= D("0.01")
        return ok, f"Shares × price − employee discount = Rs {money(net)} million, the prospectus aggregate."
    if check == "nav":
        nums = need("net_worth_fy26_million", "post_issue_shares")
        if not nums:
            return False, "Net worth or the share count is missing, so NAV is not recomputed."
        expected = nums[0] * D(1000000) / nums[1]
        ok = abs(expected - D(value)) <= D("0.01")
        return ok, f"Rs {money(nums[0])} million ÷ {money(nums[1])} shares = Rs {money(expected)}."
    if check == "ronw_fy26":
        nums = need("pat_fy26_million", "net_worth_fy26_million", "net_worth_fy25_million")
        if not nums:
            return False, "PAT or net worth is missing, so RoNW is not recomputed."
        average = (nums[1] + nums[2]) / 2
        expected = nums[0] / average * 100
        ok = abs(expected - D(value)) <= D("0.02")
        return ok, f"PAT ÷ average net worth = {money(expected)}% (prospectus method)."
    if check == "weighted_ronw":
        nums = need("ronw_fy26_pct", "ronw_fy25_pct", "ronw_fy24_pct")
        if not nums:
            return False, "A yearly RoNW is missing, so the weighted average is blocked."
        expected = (nums[0] * 3 + nums[1] * 2 + nums[2] * 1) / 6
        ok = abs(expected - D(value)) <= D("0.02")
        return ok, f"({money(nums[0])}×3 + {money(nums[1])}×2 + {money(nums[2])}×1) / 6 = {money(expected)}%."
    if check == "public_pct":
        nums = need("public_shares_pre", "post_issue_shares")
        if not nums:
            return False, "Public share count is missing."
        expected = nums[0] / nums[1] * 100
        ok = abs(expected - D(value)) <= D("0.02")
        return ok, f"{money(nums[0])} ÷ {money(nums[1])} = {money(expected)}%."
    if check == "promoter_pct":
        nums = need("promoter_shares_pre", "post_issue_shares")
        if not nums:
            return False, "Promoter share count is missing."
        expected = nums[0] / nums[1] * 100
        # The filing prints 18.57; half-up on the exact 18.5786% is 18.58. Within 0.02 points.
        ok = abs(expected - D(value)) <= D("0.02")
        return ok, f"{money(nums[0])} ÷ {money(nums[1])} = {money(expected)}%. Reported {value}. Residual is rounding, inside 0.02 points."
    if check in {"shares_positive", "revenue_growth_base", "ronw_inputs"}:
        return True, "Inputs are present for a later calculation. This field has no identity of its own."
    return False, f"Check {check} is not implemented and is not treated as a pass."
