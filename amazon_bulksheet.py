"""Amazon Ads search-term optimizer for KDP authors, driven only by files the seller exports themselves.

Inputs (no scraping, no browser automation, no Amazon login):
  * Sponsored Products Search Term Report (CSV, TSV or XLSX as downloaded from the advertising console)
  * optional Sponsored Products bulk file export (CSV or XLSX), used only to look up Campaign, Ad Group, Keyword
    and Product Targeting IDs plus current bids, so the generated rows upload without edits.

Rules (deterministic):
  * wasted spend    clicks >= min_clicks and orders == 0 and no KENP page reads   -> Negative exact (or negative ASIN)
  * bleeder         keyword/target ACOS > target_acos with orders > 0             -> Bid update (proportional cut)
  * zero-order kw   keyword/target clicks >= 2 x min_clicks and orders == 0       -> Bid update (halved)
  * graduation      search term orders >= min_orders and ACOS <= target_acos from a broad, phrase or auto source
                    -> Keyword create (exact) in the destination ad group + Negative exact in the source ad group

Output: an Amazon Ads bulksheets 2.0 compatible "Sponsored Products" CSV the seller reviews and uploads.
"""
from __future__ import annotations

import csv
import io
import math
import re
import zipfile
from decimal import ROUND_DOWN, Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple
from xml.etree import ElementTree as ET

ENGINE_VERSION = "kdp-ads-bulksheet/1.0.0"
MAX_INPUT_BYTES = 15 * 1024 * 1024
MAX_ROWS = 200_000
MAX_XLSX_COLUMNS = 16_384            # Excel's own limit (column XFD)
MAX_XLSX_CELLS = 2_000_000           # aggregate expanded cell budget per sheet (sparse XLSX memory bomb guard)
XLSX_REF_RE = re.compile(r"[A-Z]{1,3}[0-9]{0,7}")
MIN_BID = Decimal("0.02")
DEFAULT_TARGET_ACOS = 0.30
AUTO_TARGETS = {"close-match", "loose-match", "substitutes", "complements", "*"}
ASIN_RE = re.compile(r"^b0[0-9a-z]{8}$", re.I)

BULK_COLUMNS = [
    "Product", "Entity", "Operation", "Campaign ID", "Ad Group ID", "Portfolio ID", "Ad ID", "Keyword ID",
    "Product Targeting ID", "Campaign Name", "Ad Group Name", "Campaign Name (Informational only)",
    "Ad Group Name (Informational only)", "Start Date", "End Date", "Targeting Type", "State", "Daily Budget", "SKU",
    "ASIN", "Ad Group Default Bid", "Bid", "Keyword Text", "Match Type", "Bidding Strategy", "Placement",
    "Percentage", "Product Targeting Expression",
]

FIELD_ALIASES: Dict[str, List[str]] = {
    "campaign": ["campaign name", "campaign", "campaign name informational only"],
    "campaign_id": ["campaign id"],
    "ad_group": ["ad group name", "ad group", "ad group name informational only"],
    "ad_group_id": ["ad group id"],
    "portfolio": ["portfolio name", "portfolio"],
    "targeting": ["targeting", "keyword", "keyword text", "target", "keyword or product targeting"],
    "match_type": ["match type"],
    "search_term": ["customer search term", "search term", "customer search terms"],
    "impressions": ["impressions"],
    "clicks": ["clicks"],
    "spend": ["spend", "cost", "total spend"],
    "sales": ["total sales", "sales", "attributed sales"],
    "orders": ["total orders", "orders", "attributed orders", "purchases"],
    "units": ["total units", "units", "units sold"],
    "kenp_read": ["kindle edition normalized pages kenp read", "kenp read", "kindle edition normalized pages read",
                  "kenp pages read", "kenp page reads"],
    "kenp_royalties": ["estimated kenp royalties", "kenp royalties"],
    "currency": ["currency"],
}
_DAY_PREFIX = re.compile(r"^\d+ day ")


class AdsError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- file reading
def _norm_header(h: Any) -> str:
    text = str(h or "").replace("﻿", "").strip().lower()
    text = re.sub(r"\(#\)|\(\$\)|\(%\)", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    return text


def _decode(data: bytes) -> str:
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise AdsError("Could not decode the file; export it as CSV (UTF-8)")


def _xlsx_rows(data: bytes, prefer_sheet: Optional[str] = None) -> List[List[str]]:
    """Minimal, dependency-free XLSX reader (shared strings, inline strings, numbers)."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
          "rel": "http://schemas.openxmlformats.org/package/2006/relationships"}
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        names = set(zf.namelist())
        total = sum(i.file_size for i in zf.infolist())
        if total > 250 * 1024 * 1024:
            raise AdsError("The XLSX file expands beyond 250 MB; export a CSV instead", 413)
        shared: List[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        targets = {r.get("Id"): r.get("Target") for r in rels.findall("rel:Relationship", ns)}
        sheets = [(s.get("name") or "", targets.get(s.get(f"{{{ns['r']}}}id"), "")) for s in wb.findall("m:sheets/m:sheet", ns)]
        if not sheets:
            raise AdsError("The XLSX file has no sheets")
        chosen = sheets[0]
        if prefer_sheet:
            for s in sheets:
                if s[0].strip().lower() == prefer_sheet.lower():
                    chosen = s
                    break
        path = chosen[1].lstrip("/")
        path = path if path.startswith("xl/") else "xl/" + path
        root = ET.fromstring(zf.read(path))
    except AdsError:
        raise
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as exc:
        raise AdsError(f"Could not read the XLSX file ({type(exc).__name__})") from None
    rows: List[List[str]] = []
    budget = MAX_XLSX_CELLS
    for row in root.iter(f"{{{ns['m']}}}row"):
        cells: Dict[int, str] = {}
        for c in row.findall("m:c", ns):
            ref = (c.get("r") or "").strip()
            letters = "".join(ch for ch in ref if ch.isalpha())
            if ref and not XLSX_REF_RE.fullmatch(ref.upper()):
                raise AdsError(f"Invalid XLSX cell reference {ref[:16]!r}", 422)
            idx = 0
            for ch in letters:
                idx = idx * 26 + (ord(ch.upper()) - 64)
            idx = idx - 1 if letters else len(cells)
            t = c.get("t")
            v = c.find("m:v", ns)
            if t == "s" and v is not None:
                val = shared[int(v.text)] if v.text and v.text.isdigit() and int(v.text) < len(shared) else ""
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(f"{{{ns['m']}}}t"))
            else:
                val = v.text if v is not None and v.text is not None else ""
            cells[idx] = val
        if cells:
            width = max(cells) + 1
            budget -= width
            if width > MAX_XLSX_COLUMNS:
                raise AdsError(f"The sheet is wider than {MAX_XLSX_COLUMNS} columns; export a CSV instead", 422)
            if budget < 0:
                raise AdsError("The sheet is too large to analyze. Split the report by date range or export a CSV.", 413)
            rows.append([cells.get(i, "") for i in range(width)])
        if len(rows) > MAX_ROWS:
            raise AdsError(f"More than {MAX_ROWS} rows; split the report by date range", 413)
    return rows


def read_table(data: bytes, filename: str = "", prefer_sheet: Optional[str] = None) -> List[List[str]]:
    if not data:
        raise AdsError("The report file is empty")
    if len(data) > MAX_INPUT_BYTES:
        raise AdsError(f"File is larger than {MAX_INPUT_BYTES // (1024 * 1024)} MB", 413)
    if data[:2] == b"PK":
        return _xlsx_rows(data, prefer_sheet)
    text = _decode(data)
    first = text.split("\n", 1)[0]
    delim = "\t" if first.count("\t") > first.count(",") else (";" if first.count(";") > first.count(",") else ",")
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = []
    for i, row in enumerate(reader):
        if i > MAX_ROWS:
            raise AdsError(f"More than {MAX_ROWS} rows; split the report by date range", 413)
        rows.append(row)
    return rows


def _map_headers(header: List[str]) -> Dict[str, int]:
    norm = [_norm_header(h) for h in header]
    stripped = [_DAY_PREFIX.sub("", h) for h in norm]
    out: Dict[str, int] = {}
    for fld, aliases in FIELD_ALIASES.items():
        for alias in aliases:
            for i, (h, hs) in enumerate(zip(norm, stripped)):
                if h == alias or hs == alias:
                    out.setdefault(fld, i)
            if fld in out:
                break
    # sales/orders: prefer the longest attribution window present (14 day for KDP book ads)
    for fld, word in (("sales", "total sales"), ("orders", "total orders")):
        windows = [(int(h.split(" ", 1)[0]), i) for i, h in enumerate(norm) if _DAY_PREFIX.match(h) and h.endswith(word)]
        if windows:
            out[fld] = max(windows)[1]
    return out


def _find_header_row(rows: List[List[str]], required: Iterable[str]) -> Tuple[int, Dict[str, int]]:
    for i, row in enumerate(rows[:15]):
        mapping = _map_headers(row)
        if all(r in mapping for r in required):
            return i, mapping
    raise AdsError("Could not find the Search Term Report columns. Required: " + ", ".join(required) +
                   ". Download it from Amazon Ads > Measurement & Reporting > Sponsored ads reports > "
                   "Sponsored Products > Search term.")


def parse_number(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else 0.0
    text = str(value).strip()
    if not text or text in ("-", "--", "N/A", "n/a"):
        return 0.0
    negative = text.startswith("(") and text.endswith(")")
    text = re.sub(r"[^\d.,\-]", "", text)
    if not text or text in ("-", ".", ","):
        return 0.0
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".") if text.rfind(",") > text.rfind(".") else text.replace(",", "")
    elif "," in text:
        text = text.replace(",", "") if re.fullmatch(r"-?\d{1,3}(,\d{3})+", text) else text.replace(",", ".")
    try:
        out = float(text)
    except ValueError:
        return 0.0
    return -abs(out) if negative else out


def _cell(row: List[str], mapping: Dict[str, int], fld: str) -> str:
    i = mapping.get(fld)
    return str(row[i]).strip() if i is not None and i < len(row) and row[i] is not None else ""


def parse_search_term_report(data: bytes, filename: str = "") -> Dict[str, Any]:
    rows = read_table(data, filename)
    start, mapping = _find_header_row(rows, ("search_term", "clicks", "spend"))
    agg: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    currency = ""
    parsed = 0
    for row in rows[start + 1:]:
        if not row or not any(str(c).strip() for c in row):
            continue
        term = _cell(row, mapping, "search_term")
        if not term:
            continue
        parsed += 1
        currency = currency or _cell(row, mapping, "currency")
        key = (_cell(row, mapping, "campaign"), _cell(row, mapping, "ad_group"), _cell(row, mapping, "targeting"),
               _cell(row, mapping, "match_type").upper(), term.lower(), _cell(row, mapping, "campaign_id"),
               _cell(row, mapping, "ad_group_id"))
        rec = agg.get(key)
        if rec is None:
            rec = agg[key] = {"campaign": key[0], "ad_group": key[1], "targeting": key[2], "match_type": key[3],
                              "search_term": term.lower(), "campaign_id": key[5], "ad_group_id": key[6],
                              "impressions": 0.0, "clicks": 0.0, "spend": 0.0, "sales": 0.0, "orders": 0.0,
                              "kenp_read": 0.0, "kenp_royalties": 0.0}
        for fld in ("impressions", "clicks", "spend", "sales", "orders", "kenp_read", "kenp_royalties"):
            if fld in mapping:
                rec[fld] += parse_number(_cell(row, mapping, fld))
    if not agg:
        raise AdsError("The report has a header but no search-term rows")
    return {"rows": list(agg.values()), "row_count": parsed, "currency": currency or "USD",
            "columns_found": sorted(mapping), "has_kenp": "kenp_read" in mapping or "kenp_royalties" in mapping,
            "has_ids": "campaign_id" in mapping and "ad_group_id" in mapping}


# --------------------------------------------------------------------------- bulk file (IDs + current bids)
def parse_bulk_file(data: bytes, filename: str = "") -> Dict[str, Any]:
    rows = read_table(data, filename, prefer_sheet="Sponsored Products Campaigns")
    start, mapping = None, None
    for i, row in enumerate(rows[:10]):
        norm = [_norm_header(h) for h in row]
        if "entity" in norm and "campaign id" in norm:
            start, mapping = i, {h: j for j, h in enumerate(norm)}
            break
    if start is None:
        raise AdsError("The bulk file needs the Sponsored Products sheet with Entity and Campaign ID columns. "
                       "Download it from Amazon Ads > Bulk operations > Create spreadsheet for download.")

    def get(row, *names):
        for n in names:
            j = mapping.get(n)
            if j is not None and j < len(row) and str(row[j]).strip():
                return str(row[j]).strip()
        return ""

    out = {"campaigns": {}, "ad_groups": {}, "keywords": {}, "targets": {}, "negatives": set(),
           "targeting_type": {}, "exact_keywords": set()}
    for row in rows[start + 1:]:
        entity = get(row, "entity").lower()
        cid = get(row, "campaign id")
        agid = get(row, "ad group id")
        cname = get(row, "campaign name", "campaign name informational only")
        agname = get(row, "ad group name", "ad group name informational only")
        if entity == "campaign" and cid:
            out["campaigns"][cname.lower()] = cid
            out["targeting_type"][cid] = get(row, "targeting type").upper()
        elif entity == "ad group" and cid and agid:
            out["ad_groups"][(cid, agname.lower())] = agid
        elif entity == "keyword" and cid and agid:
            text, mt = get(row, "keyword text").lower(), get(row, "match type").lower()
            out["keywords"][(cid, agid, text, mt)] = {"id": get(row, "keyword id"), "bid": get(row, "bid"),
                                                      "state": get(row, "state").lower()}
            if mt == "exact":
                out["exact_keywords"].add(text)
        elif entity == "product targeting" and cid and agid:
            expr = get(row, "product targeting expression", "resolved product targeting expression informational only").lower()
            out["targets"][(cid, agid, expr)] = {"id": get(row, "product targeting id"), "bid": get(row, "bid")}
        elif entity in ("negative keyword", "campaign negative keyword") and cid:
            out["negatives"].add((cid, agid, get(row, "keyword text").lower()))
        elif entity in ("negative product targeting", "campaign negative product targeting") and cid:
            out["negatives"].add((cid, agid, get(row, "product targeting expression").lower()))
        if cname and cid:
            out["campaigns"].setdefault(cname.lower(), cid)
        if agname and cid and agid:
            out["ad_groups"].setdefault((cid, agname.lower()), agid)
    return out


# --------------------------------------------------------------------------- economics
def _pct(value: Any, name: str) -> Optional[float]:
    if value in (None, ""):
        return None
    v = parse_number(value)
    if v <= 0:
        raise AdsError(f"{name} must be greater than 0")
    v = v / 100 if v > 1 else v
    if v >= 5:
        raise AdsError(f"{name} looks wrong")
    return v


def kdp_economics(list_price: Any = None, royalty_per_sale: Any = None, printing_cost: Any = None,
                  royalty_rate: Any = None) -> Dict[str, Any]:
    """Break-even ACOS from the author's own numbers (KDP royalty = rate x list price minus printing cost)."""
    price = parse_number(list_price) if list_price not in (None, "") else None
    royalty = parse_number(royalty_per_sale) if royalty_per_sale not in (None, "") else None
    if royalty is None and price:
        rate = _pct(royalty_rate, "royalty_rate") if royalty_rate not in (None, "") else 0.60
        cost = parse_number(printing_cost) if printing_cost not in (None, "") else None
        if cost is not None:
            royalty = rate * price - cost
    out: Dict[str, Any] = {"list_price": price, "royalty_per_sale": None if royalty is None else round(royalty, 2)}
    if price and royalty is not None:
        if royalty <= 0:
            raise AdsError("Royalty per sale must be positive; check list price and printing cost")
        out["break_even_acos"] = round(royalty / price, 4)
    return out


def _bid(value: Decimal) -> Decimal:
    return max(MIN_BID, value.quantize(Decimal("0.01"), rounding=ROUND_DOWN))


def _acos(spend: float, sales: float) -> Optional[float]:
    return (spend / sales) if sales > 0 else None


def _is_auto(rec: Dict[str, Any]) -> bool:
    return rec["targeting"].strip().lower() in AUTO_TARGETS or rec["match_type"] in ("-", "", "AUTO")


# --------------------------------------------------------------------------- analysis
def analyze(report_bytes: bytes, filename: str = "", target_acos: Any = None, min_clicks: Any = 10,
            min_orders_graduate: Any = 2, bulk_bytes: Optional[bytes] = None, bulk_filename: str = "",
            graduate_campaign_id: str = "", graduate_ad_group_id: str = "", list_price: Any = None,
            royalty_per_sale: Any = None, printing_cost: Any = None, royalty_rate: Any = None) -> Dict[str, Any]:
    report = parse_search_term_report(report_bytes, filename)
    econ = kdp_economics(list_price, royalty_per_sale, printing_cost, royalty_rate)
    tacos = _pct(target_acos, "target_acos")
    target_source = "input"
    if tacos is None:
        tacos, target_source = (econ["break_even_acos"], "break_even") if econ.get("break_even_acos") else (
            DEFAULT_TARGET_ACOS, "default")
    try:
        mclicks = max(1, int(parse_number(min_clicks) or 10))
        morders = max(1, int(parse_number(min_orders_graduate) or 2))
    except (TypeError, ValueError):
        raise AdsError("min_clicks and min_orders_graduate must be whole numbers") from None
    bulk = parse_bulk_file(bulk_bytes, bulk_filename) if bulk_bytes else None
    rows = report["rows"]

    def ids_for(rec) -> Tuple[str, str]:
        cid, agid = rec.get("campaign_id", ""), rec.get("ad_group_id", "")
        if bulk:
            cid = cid or bulk["campaigns"].get(rec["campaign"].lower(), "")
            if cid and not agid:
                agid = bulk["ad_groups"].get((cid, rec["ad_group"].lower()), "")
        return cid, agid

    flags: Dict[str, List[Dict[str, Any]]] = {"wasted": [], "kenp_protected": [], "bleeders": [], "zero_order_keywords": [],
                                              "graduates": []}
    actions: List[Dict[str, Any]] = []
    totals = {"spend": 0.0, "sales": 0.0, "orders": 0.0, "clicks": 0.0, "impressions": 0.0, "kenp_read": 0.0}
    for rec in rows:
        for k in totals:
            totals[k] += rec.get(k, 0.0)

    # 1) term level: wasted spend and graduation
    for rec in sorted(rows, key=lambda r: (-r["spend"], r["search_term"])):
        acos = _acos(rec["spend"], rec["sales"])
        base = {"search_term": rec["search_term"], "campaign": rec["campaign"], "ad_group": rec["ad_group"],
                "targeting": rec["targeting"], "match_type": rec["match_type"], "clicks": int(rec["clicks"]),
                "spend": round(rec["spend"], 2), "sales": round(rec["sales"], 2), "orders": int(rec["orders"]),
                "acos": None if acos is None else round(acos, 4)}
        own_exact = rec["match_type"] == "EXACT" and rec["search_term"] == rec["targeting"].strip().lower()
        if rec["clicks"] >= mclicks and rec["orders"] == 0 and not own_exact:
            if rec["kenp_read"] > 0 or rec["kenp_royalties"] > 0:
                flags["kenp_protected"].append({**base, "kenp_read": int(rec["kenp_read"]),
                                                "note": "Zero orders but Kindle Unlimited page reads: review before negating."})
                continue
            flags["wasted"].append(base)
            cid, agid = ids_for(rec)
            asin = bool(ASIN_RE.match(rec["search_term"]))
            neg_key = (cid, agid, f'asin="{rec["search_term"].upper()}"'.lower() if asin else rec["search_term"])
            if bulk and neg_key in bulk["negatives"]:
                base["note"] = "Already negated in your bulk file; skipped."
                continue
            actions.append(_negative_row(rec, cid, agid, asin, f"Wasted spend: {int(rec['clicks'])} clicks, "
                                                                f"{rec['spend']:.2f} spend, 0 orders"))
        elif (rec["orders"] >= morders and acos is not None and acos <= tacos
              and (rec["match_type"] in ("BROAD", "PHRASE") or _is_auto(rec)) and not ASIN_RE.match(rec["search_term"])):
            already = bool(bulk and rec["search_term"] in bulk["exact_keywords"])
            flags["graduates"].append({**base, "roas": round(rec["sales"] / rec["spend"], 2) if rec["spend"] else None,
                                       "already_exact": already})
            if already:
                continue
            cid, agid = ids_for(rec)
            dest_c, dest_ag = graduate_campaign_id.strip(), graduate_ad_group_id.strip()
            if not (dest_c and dest_ag) and bulk and cid and bulk["targeting_type"].get(cid) == "MANUAL":
                dest_c, dest_ag = cid, agid
            cpc = Decimal(str(rec["spend"] / rec["clicks"])) if rec["clicks"] else Decimal("0.50")
            row = _blank("Keyword", "Create")
            row.update({"Campaign ID": dest_c, "Ad Group ID": dest_ag, "State": "enabled",
                        "Bid": str(_bid(cpc * Decimal("1.10"))), "Keyword Text": rec["search_term"], "Match Type": "exact"})
            actions.append({"kind": "graduate_exact", "row": row, "ready": bool(dest_c and dest_ag),
                            "reason": f"Graduate winner: {int(rec['orders'])} orders at {acos * 100:.1f}% ACOS",
                            "needs": [] if dest_c and dest_ag else ["graduate_campaign_id", "graduate_ad_group_id"]})
            # Isolation negative is never upload-ready: negating the source before the new exact keyword is live
            # (or inside the very ad group that receives it) would switch off a profitable term.
            if dest_c and dest_ag and (dest_c, dest_ag) == (cid, agid):
                continue
            neg = _negative_row(rec, cid, agid, False,
                                "Isolate graduated term only after confirming the new exact keyword is live")
            neg["ready"] = False
            neg["needs"].append("Confirm destination is serving")
            actions.append(neg)

    # 2) keyword / target level: bid changes
    kw: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    for rec in rows:
        if _is_auto(rec) and not rec["targeting"]:
            continue
        key = (rec["campaign"], rec["ad_group"], rec["targeting"], rec["match_type"])
        a = kw.setdefault(key, {"campaign": rec["campaign"], "ad_group": rec["ad_group"], "targeting": rec["targeting"],
                                "match_type": rec["match_type"], "clicks": 0.0, "spend": 0.0, "sales": 0.0,
                                "orders": 0.0, "kenp_read": 0.0, "campaign_id": rec.get("campaign_id", ""),
                                "ad_group_id": rec.get("ad_group_id", "")})
        for f in ("clicks", "spend", "sales", "orders", "kenp_read"):
            a[f] += rec[f]
    for a in sorted(kw.values(), key=lambda r: (-r["spend"], r["targeting"])):
        acos = _acos(a["spend"], a["sales"])
        cpc = a["spend"] / a["clicks"] if a["clicks"] else 0.0
        info = {"targeting": a["targeting"], "campaign": a["campaign"], "ad_group": a["ad_group"],
                "match_type": a["match_type"], "clicks": int(a["clicks"]), "spend": round(a["spend"], 2),
                "sales": round(a["sales"], 2), "orders": int(a["orders"]), "acos": None if acos is None else round(acos, 4)}
        if a["orders"] > 0 and acos is not None and acos > tacos:
            factor = max(Decimal("0.50"), min(Decimal("0.95"), Decimal(str(tacos / acos)).quantize(Decimal("0.01"))))
            flags["bleeders"].append({**info, "bid_factor": float(factor)})
            actions.append(_bid_row(a, factor, cpc, bulk, ids_for(a),
                                    f"ACOS {acos * 100:.1f}% > target {tacos * 100:.1f}%"))
        elif a["orders"] == 0 and a["kenp_read"] == 0 and a["clicks"] >= 2 * mclicks:
            flags["zero_order_keywords"].append(info)
            actions.append(_bid_row(a, Decimal("0.50"), cpc, bulk, ids_for(a),
                                    f"{int(a['clicks'])} clicks and 0 orders on this target"))

    ready = [x for x in actions if x["ready"]]
    review = [x for x in actions if not x["ready"]]
    wasted_spend = sum(f["spend"] for f in flags["wasted"])
    days_note = "per report period"
    summary = {
        "engine": ENGINE_VERSION,
        "currency": report["currency"],
        "search_terms": len(rows), "report_rows": report["row_count"],
        "totals": {k: round(v, 2) for k, v in totals.items()},
        "account_acos": None if totals["sales"] <= 0 else round(totals["spend"] / totals["sales"], 4),
        "target_acos": round(tacos, 4), "target_acos_source": target_source,
        "economics": econ,
        "thresholds": {"min_clicks": mclicks, "min_orders_graduate": morders},
        "counts": {k: len(v) for k, v in flags.items()},
        "wasted_spend": round(wasted_spend, 2),
        "wasted_spend_share": round(wasted_spend / totals["spend"], 4) if totals["spend"] else 0.0,
        "wasted_spend_basis": days_note,
        "top_wasted_terms": flags["wasted"][:3],
        "rows_ready_to_upload": len(ready), "rows_needing_ids": len(review),
        "bulk_file_used": bulk is not None, "report_has_ids": report["has_ids"],
        "kenp_columns": report["has_kenp"],
    }
    return {"summary": summary, "flags": flags, "actions": actions,
            "bulk_csv": to_csv([x["row"] for x in ready]),
            "review_csv": to_csv([x["row"] for x in review], extra=[(x["reason"], ", ".join(x["needs"])) for x in review]),
            "instructions": UPLOAD_STEPS}


UPLOAD_STEPS = [
    "Open the generated CSV and review every row; delete anything you do not want changed.",
    "Amazon Ads console > Bulk operations > Upload, choose the file, and let Amazon validate it.",
    "Fix any rows Amazon reports as errors (most often a paused campaign or an ID from another profile).",
    "Re-run this analysis on next week's Search Term Report to measure the change.",
]


def _blank(entity: str, operation: str) -> Dict[str, str]:
    row = {c: "" for c in BULK_COLUMNS}
    row.update({"Product": "Sponsored Products", "Entity": entity, "Operation": operation})
    return row


def _negative_row(rec: Dict[str, Any], cid: str, agid: str, asin: bool, reason: str) -> Dict[str, Any]:
    if asin:
        row = _blank("Negative product targeting", "Create")
        row.update({"Campaign ID": cid, "Ad Group ID": agid, "State": "enabled",
                    "Product Targeting Expression": f'asin="{rec["search_term"].upper()}"'})
    else:
        row = _blank("Negative keyword", "Create")
        row.update({"Campaign ID": cid, "Ad Group ID": agid, "State": "enabled", "Keyword Text": rec["search_term"],
                    "Match Type": "negativeExact"})
    row["Campaign Name (Informational only)"] = rec["campaign"]
    row["Ad Group Name (Informational only)"] = rec["ad_group"]
    needs = [n for n, v in (("Campaign ID", cid), ("Ad Group ID", agid)) if not v]
    return {"kind": "negative_asin" if asin else "negative_exact", "row": row, "ready": not needs, "reason": reason,
            "needs": needs}


def _bid_row(a: Dict[str, Any], factor: Decimal, cpc: float, bulk, ids: Tuple[str, str], reason: str) -> Dict[str, Any]:
    cid, agid = ids
    target = a["targeting"].strip()
    is_kw = a["match_type"] in ("EXACT", "PHRASE", "BROAD")
    found = None
    if bulk and cid and agid:
        if is_kw:
            found = bulk["keywords"].get((cid, agid, target.lower(), a["match_type"].lower()))
        else:
            found = bulk["targets"].get((cid, agid, target.lower()))
    current = Decimal(str(parse_number(found["bid"]))) if found and found.get("bid") else None
    basis = "current bid" if current else "average CPC"
    start = (current if current else Decimal(str(round(cpc, 2) or 0.5))).quantize(Decimal("0.01"))
    new_bid = _bid(start * factor)
    row = _blank("Keyword" if is_kw else "Product targeting", "Update")
    row.update({"Campaign ID": cid, "Ad Group ID": agid, "Bid": str(new_bid),
                "Campaign Name (Informational only)": a["campaign"], "Ad Group Name (Informational only)": a["ad_group"]})
    if is_kw:
        row["Keyword ID"] = found["id"] if found else ""
    else:
        row["Product Targeting ID"] = found["id"] if found else ""
    id_col = "Keyword ID" if is_kw else "Product Targeting ID"
    needs = [n for n in ("Campaign ID", "Ad Group ID", id_col) if not row[n]]
    return {"kind": "bid_down", "row": row, "ready": not needs,
            "reason": f"{reason}; bid {start} -> {new_bid} ({basis} x {factor})", "needs": needs,
            "targeting": target, "old_bid": str(start), "new_bid": str(new_bid)}


def to_csv(rows: List[Dict[str, str]], extra: Optional[List[Tuple[str, str]]] = None) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    cols = BULK_COLUMNS + (["Reason (delete before upload)", "Missing (delete before upload)"] if extra is not None else [])
    writer.writerow(cols)
    for i, row in enumerate(rows):
        vals = [row.get(c, "") for c in BULK_COLUMNS]
        if extra is not None:
            vals += list(extra[i])
        writer.writerow(vals)
    return buf.getvalue()


def free_summary(result: Dict[str, Any]) -> Dict[str, Any]:
    """The free tier: the bleeder summary without the upload-ready rows."""
    s = result["summary"]
    return {**s, "preview_actions": [{"kind": a["kind"], "reason": a["reason"]} for a in result["actions"][:5]]}
