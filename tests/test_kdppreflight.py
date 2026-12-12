"""KDP CoverFix & Amazon Preflight Studio test suite (deterministic, offline)."""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_TMP = tempfile.mkdtemp(prefix="kdppreflight-test-")
os.environ["KDPPREFLIGHT_DB"] = str(Path(_TMP) / "test.db")
os.environ["KDPPREFLIGHT_STRIPE_WEBHOOK_SECRET"] = "whsec_test_secret_for_kdppreflight"
os.environ.pop("STRIPE_RESTRICTED_KEY", None)
os.environ.pop("KDPPREFLIGHT_STRIPE_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from pypdf import PdfReader, PdfWriter  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

import amazon_bulksheet as ab  # noqa: E402
import app as app_module  # noqa: E402
import billing  # noqa: E402
import cover_engine as ce  # noqa: E402
import mcp_server  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
BROWSER = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Safari/605.1.15"}
DASHES = (chr(0x2014), chr(0x2013))  # em dash, en dash


# --------------------------------------------------------------------------- fixtures
def make_cover_pdf(tw=6.0, th=9.0, pages=200, paper="white", bleed=True, texts=None, rotate=0, image_px=None):
    d = ce.compute_dimensions(tw, th, pages, paper)
    W = d["full_width"]["in"] if bleed else d["full_width"]["in"] - 0.25
    H = d["full_height"]["in"] if bleed else th
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W * 72, H * 72), invariant=1)
    c.setFillColorRGB(0.1, 0.3, 0.7)
    c.rect(0, 0, W * 72, H * 72, fill=1, stroke=0)
    bf = (0.125 if bleed else 0) + tw
    c.setFillColorRGB(0.9, 0.6, 0.1)
    c.rect(bf * 72, 0, d["spine_width"]["in"] * 72, H * 72, fill=1, stroke=0)
    if image_px:
        img = Image.new("RGB", image_px, (200, 30, 30))
        from reportlab.lib.utils import ImageReader
        c.drawImage(ImageReader(img), 0, 0, width=W * 72, height=H * 72)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica", 24)
    for text, x, y in (texts or [("MY GREAT TITLE", bf + d["spine_width"]["in"] + 0.8, H - 2.0), ("Back cover blurb", 0.8, 5.0)]):
        c.drawString(x * 72, y * 72, text)
    c.showPage()
    c.save()
    data = buf.getvalue()
    if rotate:
        r = PdfReader(io.BytesIO(data))
        w = PdfWriter()
        p = w.add_page(r.pages[0])
        p.rotate(rotate)
        out = io.BytesIO()
        w.write(out)
        data = out.getvalue()
    return data


def make_png(w_in, h_in, dpi, color=(30, 60, 120)):
    img = Image.new("RGB", (int(round(w_in * dpi)), int(round(h_in * dpi))), color)
    buf = io.BytesIO()
    img.save(buf, "PNG", dpi=(dpi, dpi))
    return buf.getvalue()


@pytest.fixture()
def client():
    store = billing.Store(str(Path(tempfile.mkdtemp(prefix="kdp-")) / "t.db"))
    app_module.app.state.store = store
    app_module.app.state.stripe = billing.StripeClient(api_key="")
    app_module.app.state.x402_verifier = None
    with TestClient(app_module.app, headers=BROWSER) as c:
        yield c


class FakeStripe:
    """Records requests and answers like the Stripe REST API."""

    def __init__(self):
        self.calls = []
        self.sessions = {}

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, body))
        if method == "POST" and url.endswith("/v1/checkout/sessions"):
            from urllib.parse import parse_qs
            form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            sid = f"cs_test_{len(self.sessions) + 1:04d}abcdef"
            self.sessions[sid] = form
            return 200, json.dumps({"id": sid, "url": f"https://checkout.stripe.com/c/pay/{sid}", "livemode": False})
        if method == "GET" and "/v1/checkout/sessions/" in url:
            sid = url.rsplit("/", 1)[-1]
            form = self.sessions[sid]
            return 200, json.dumps(paid_session(sid, form["metadata[order_id]"], form["metadata[plan]"]))
        return 404, json.dumps({"error": {"message": "not found"}})


def paid_session(sid, order_id, plan, amount=None):
    spec = billing.PLANS[plan]
    return {"id": sid, "object": "checkout.session", "status": "complete", "payment_status": "paid",
            "amount_total": amount if amount is not None else spec["amount_cents"], "currency": "usd", "livemode": False,
            "client_reference_id": order_id, "payment_intent": "pi_test_" + order_id[-8:].replace("-", "_"),
            "subscription": "sub_test_123456" if spec["mode"] == "subscription" else None, "customer": "cus_test_123456",
            "metadata": {"service": "kdppreflight", "plan": plan, "order_id": order_id}}


def signed_post(client, event):
    payload = json.dumps(event).encode()
    sig = billing.stripe_signature(payload, os.environ["KDPPREFLIGHT_STRIPE_WEBHOOK_SECRET"], int(time.time()))
    return client.post("/v1/billing/webhook", content=payload, headers={"Stripe-Signature": sig, "Content-Type": "application/json"})


def inspect_upload(client, data, name="cover.pdf", pages=240, **extra):
    form = {"trim_w": "6", "trim_h": "9", "page_count": str(pages), "paper_type": "white", **extra}
    return client.post("/v1/covers/inspect", files={"file": (name, data)}, data=form)


def ok_verifier(tx, price, service):
    assert price == billing.X402_PRICE_USDC and service == billing.SERVICE
    return True, "ok", {"network": "base-mainnet", "amount_usdc": price}


# --------------------------------------------------------------------------- geometry
def test_kdp_formula_exact_values():
    d = ce.compute_dimensions(6, 9, 240, "white")
    assert d["spine_width"]["in"] == pytest.approx(240 * 0.002252, abs=1e-4)
    assert d["full_width"]["in"] == pytest.approx(2 * 6 + 240 * 0.002252 + 0.25, abs=1e-4)
    assert d["full_height"]["in"] == pytest.approx(9.25)
    assert d["mediabox_pt"] == [0, 0, pytest.approx(12.79048 * 72, abs=0.01), 666.0]
    assert d["full_width"]["mm"] == pytest.approx(12.79048 * 25.4, abs=0.01)
    assert d["pixels_at_300_dpi"] == [3837, 2775]
    g = d["guides_in"]
    assert g["back_fold_x"] == pytest.approx(6.125) and g["front_fold_x"] == pytest.approx(6.125 + 0.54048, abs=1e-4)
    assert g["barcode"]["w"] == 2.0 and g["barcode"]["h"] == 1.2
    assert g["barcode"]["x"] + g["barcode"]["w"] == pytest.approx(6.125 - 0.25)
    assert g["back_safe"]["x"] == pytest.approx(0.25)
    assert d["spine_text_allowed"] is True


@pytest.mark.parametrize("paper,thick", [("white", 0.002252), ("cream", 0.0025), ("color_standard", 0.002252),
                                         ("color_premium", 0.002347), ("premium_color", 0.002347)])
def test_paper_thickness_table(paper, thick):
    d = ce.compute_dimensions(5.5, 8.5, 300, paper)
    assert d["paper_thickness_in"] == thick
    assert d["spine_width"]["in"] == pytest.approx(300 * thick, abs=1e-4)


@pytest.mark.parametrize("args", [(3, 9, 200, "white"), (6, 12, 200, "white"), (6, 9, 10, "white"), (6, 9, 200, "glossy"),
                                  ("x", 9, 200, "white")])
def test_dimension_validation(args):
    with pytest.raises(ce.CoverError):
        ce.compute_dimensions(*args)


def test_spine_text_forbidden_under_80_pages():
    d = ce.compute_dimensions(6, 9, 60, "white")
    assert d["spine_text_allowed"] is False and any("spine text" in w for w in d["warnings"])


# --------------------------------------------------------------------------- inspection + repair (PDF)
def test_wrong_spine_pdf_is_fixable_and_repair_is_exact_and_deterministic():
    src = make_cover_pdf(pages=200)
    r = ce.inspect_cover(src, "a.pdf", 6, 9, 240, "white")
    assert r["status"] == "fixable" and r["fixable"] and r["fix_needed"]
    assert r["delta"]["width"]["in"] == pytest.approx(-40 * 0.002252, abs=1e-4)
    assert r["delta"]["width"]["pt"] == pytest.approx(-40 * 0.002252 * 72, abs=0.01)
    assert r["delta"]["height"]["in"] == 0
    assert r["spine"]["delta"]["in"] == pytest.approx(-40 * 0.002252, abs=1e-4)
    assert r["layout"]["source_has_bleed"] is True and r["layout"]["distortion_pct"] == 0
    assert r["dpi"]["status"] == "vector"
    assert "<svg" in r["overlay_svg"] and "BARCODE" in r["overlay_svg"]
    pdf, receipt = ce.repair_cover(src, "a.pdf", 6, 9, 240, "white")
    reader = PdfReader(io.BytesIO(pdf))
    mb = reader.pages[0].mediabox
    assert len(reader.pages) == 1
    assert float(mb.width) == pytest.approx(ce.compute_dimensions(6, 9, 240)["mediabox_pt"][2], abs=0.001)
    assert float(mb.height) == pytest.approx(666.0, abs=0.001)
    assert receipt["verification"]["ok"]
    again = ce.inspect_cover(pdf, "fixed.pdf", 6, 9, 240, "white")
    assert again["status"] == "pass" and again["matches_kdp"]
    assert "MY GREAT TITLE" in reader.pages[0].extract_text()  # vector text survives, not rasterised
    pdf2, _ = ce.repair_cover(src, "a.pdf", 6, 9, 240, "white")
    assert pdf == pdf2


def test_no_bleed_pdf_gets_mirrored_bleed():
    src = make_cover_pdf(pages=240, bleed=False)
    r = ce.inspect_cover(src, "nb.pdf", 6, 9, 240)
    assert r["layout"]["source_has_bleed"] is False
    assert any(c["id"] == "bleed" and c["status"] == "fail" for c in r["checks"])
    pdf, receipt = ce.repair_cover(src, "nb.pdf", 6, 9, 240)
    assert ce.inspect_cover(pdf, "x.pdf", 6, 9, 240)["status"] == "pass"
    roles = {t["role"] for t in receipt["tiles"]}
    assert {"back_bleed_mirror", "front_bleed_mirror"} <= roles


def test_spine_shrink_with_known_source_page_count():
    src = make_cover_pdf(pages=400)
    r = ce.inspect_cover(src, "s.pdf", 6, 9, 300, source_page_count=400)
    assert r["layout"]["spine_fill"] == "centered_trim"
    assert r["layout"]["spine_trim_each_side"]["in"] == pytest.approx(50 * 0.002252, abs=1e-4)
    pdf, _ = ce.repair_cover(src, "s.pdf", 6, 9, 300, source_page_count=400)
    assert ce.inspect_cover(pdf, "x.pdf", 6, 9, 300)["matches_kdp"]


def test_matching_pdf_passes_without_fix():
    src = make_cover_pdf(pages=240)
    r = ce.inspect_cover(src, "ok.pdf", 6, 9, 240)
    assert r["status"] == "pass" and not r["fix_needed"] and r["matches_kdp"]


def test_rotated_pdf_reads_visible_size():
    d = ce.compute_dimensions(6, 9, 240)
    src = make_cover_pdf(pages=240, rotate=90)
    # the rotated page is portrait on screen, so KDP sees a 9.25 wide file
    r = ce.inspect_cover(src, "rot.pdf", 6, 9, 240)
    assert r["source"]["rotation"] == 90
    assert r["source"]["width"]["in"] == pytest.approx(d["full_height"]["in"], abs=1e-3)


def test_safe_zone_flags_barcode_bleed_and_spine_text():
    d = ce.compute_dimensions(6, 9, 60)
    spine_x = 6.125 + d["spine_width"]["in"] / 2 - 0.05
    texts = [("ISBN BLOCK", 4.3, 0.6), ("EDGE", 0.02, 4.0), ("S", spine_x, 4.0), ("Title", 8.0, 7.0)]
    src = make_cover_pdf(pages=60, texts=texts)
    r = ce.inspect_cover(src, "z.pdf", 6, 9, 60)
    zones = {i["zone"] for i in r["safe_zone"]["issues"]}
    assert {"barcode", "bleed", "spine"} <= zones
    assert r["safe_zone"]["checked"] is True


def test_low_res_raster_pdf_is_refused():
    src = make_cover_pdf(pages=240, image_px=(1200, 870))  # ~94 DPI across the full wrap
    r = ce.inspect_cover(src, "lowres.pdf", 6, 9, 240)
    assert r["status"] == "refused" and not r["fixable"]
    assert r["dpi"]["effective"] < 200
    with pytest.raises(ce.CoverError) as exc:
        ce.repair_cover(src, "lowres.pdf", 6, 9, 240)
    assert exc.value.status == 422


# --------------------------------------------------------------------------- images
def test_png_at_exact_size_passes_and_wrong_spine_png_repairs():
    d = ce.compute_dimensions(6, 9, 240)
    ok = make_png(d["full_width"]["in"], d["full_height"]["in"], 300)
    assert ce.inspect_cover(ok, "ok.png", 6, 9, 240)["status"] == "pass"
    wrong = make_png(ce.compute_dimensions(6, 9, 300)["full_width"]["in"], 9.25, 300)
    r = ce.inspect_cover(wrong, "w.png", 6, 9, 240)
    assert r["status"] == "fixable" and r["dpi"]["effective"] >= 299
    pdf, receipt = ce.repair_cover(wrong, "w.png", 6, 9, 240)
    assert receipt["verification"]["ok"]
    assert ce.inspect_cover(pdf, "x.pdf", 6, 9, 240)["matches_kdp"]


def test_low_dpi_png_is_refused():
    r = ce.inspect_cover(make_png(12.79, 9.25, 150), "low.png", 6, 9, 240)
    assert r["status"] == "refused" and any("200 DPI" in x for x in r["refusal_reasons"])


def test_front_only_jpg_is_refused_for_distortion():
    img = Image.new("RGB", (1800, 2700), (10, 10, 10))
    buf = io.BytesIO()
    img.save(buf, "JPEG", dpi=(300, 300))
    r = ce.inspect_cover(buf.getvalue(), "front.jpg", 6, 9, 240)
    assert r["status"] == "refused"
    assert r["layout"]["distortion_pct"] > 12
    assert any("single front cover" in x for x in r["refusal_reasons"])


def test_unsupported_file_rejected():
    with pytest.raises(ce.CoverError):
        ce.inspect_cover(b"GIF89a....", "x.gif", 6, 9, 240)


# --------------------------------------------------------------------------- ads engine
def _analyze(**kw):
    return ab.analyze((FIX / "search_term_report.csv").read_bytes(), "str.csv", **kw)


def test_ads_flags_and_bulk_rows():
    r = _analyze(target_acos=35, bulk_bytes=(FIX / "bulk_file.csv").read_bytes(),
                 graduate_campaign_id="333333333", graduate_ad_group_id="555555552")
    s = r["summary"]
    assert s["counts"]["wasted"] == 3 and s["counts"]["kenp_protected"] == 1
    assert s["counts"]["graduates"] == 1 and s["counts"]["bleeders"] == 2
    assert s["wasted_spend"] == pytest.approx(14.64 + 7.15 + 5.76)
    # the graduate's isolation negative waits in the review sheet until the new exact keyword is serving (E4)
    assert s["rows_needing_ids"] == 1 and s["rows_ready_to_upload"] == 6
    rows = list(__import__("csv").DictReader(io.StringIO(r["bulk_csv"])))
    assert list(rows[0].keys()) == ab.BULK_COLUMNS
    negs = [x for x in rows if x["Entity"] == "Negative keyword"]
    assert {x["Keyword Text"] for x in negs} == {"free kindle books", "cheap thriller novel"}
    review = list(__import__("csv").DictReader(io.StringIO(r["review_csv"])))
    assert [(x["Keyword Text"], x["Missing (delete before upload)"]) for x in review] == [
        ("psychological thriller books", "Confirm destination is serving")]
    assert all(x["Match Type"] == "negativeExact" and x["Campaign ID"] and x["Ad Group ID"] for x in negs)
    asin = [x for x in rows if x["Entity"] == "Negative product targeting"]
    assert asin and asin[0]["Product Targeting Expression"] == 'asin="B0ABC12345"'
    bid = [x for x in rows if x["Entity"] == "Keyword" and x["Operation"] == "Update"][0]
    assert bid["Keyword ID"] == "666666661" and bid["Bid"] == "0.60"  # 1.20 x 0.50 floor
    grad = [x for x in rows if x["Entity"] == "Keyword" and x["Operation"] == "Create"][0]
    assert grad["Match Type"] == "exact" and grad["Ad Group ID"] == "555555552"
    assert "thriller novels for adults" not in r["bulk_csv"]  # KENP reads protect it


def test_ads_without_ids_go_to_review():
    r = _analyze(target_acos=0.35)
    assert r["summary"]["rows_ready_to_upload"] == 0 and r["summary"]["rows_needing_ids"] > 0
    assert "Missing (delete before upload)" in r["review_csv"]


def test_ads_break_even_acos_from_royalty():
    r = _analyze(list_price=14.99, royalty_per_sale=4.50)
    assert r["summary"]["target_acos_source"] == "break_even"
    assert r["summary"]["target_acos"] == pytest.approx(4.50 / 14.99, abs=1e-4)


def test_ads_reads_tsv_and_xlsx():
    text = (FIX / "search_term_report.csv").read_text()
    import csv as _csv
    rows = list(_csv.reader(io.StringIO(text)))
    tsv = "\n".join("\t".join(r) for r in rows).encode()
    assert ab.analyze(tsv, "r.tsv", target_acos=35)["summary"]["counts"]["wasted"] == 3
    assert ab.analyze(make_xlsx(rows), "r.xlsx", target_acos=35)["summary"]["counts"]["wasted"] == 3


def make_xlsx(rows):
    def col(i):
        s = ""
        i += 1
        while i:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s
    from xml.sax.saxutils import escape
    sheet_rows = "".join(f'<row r="{ri + 1}">' + "".join(
        f'<c r="{col(ci)}{ri + 1}" t="inlineStr"><is><t>{escape(v)}</t></is></c>' for ci, v in enumerate(r)) + "</row>"
        for ri, r in enumerate(rows))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   '<sheet name="Sponsored Products Search Term Report" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   f"<sheetData>{sheet_rows}</sheetData></worksheet>")
    return buf.getvalue()


@pytest.mark.parametrize("raw,val", [("$1,234.50", 1234.5), ("1.234,50", 1234.5), ("12,5", 12.5), ("16.52%", 16.52),
                                     ("", 0.0), ("(3.00)", -3.0), ("1,234", 1234.0)])
def test_parse_number(raw, val):
    assert ab.parse_number(raw) == pytest.approx(val)


def test_ads_rejects_unrelated_csv():
    with pytest.raises(ab.AdsError):
        ab.analyze(b"a,b,c\n1,2,3\n", "x.csv")


# --------------------------------------------------------------------------- HTTP: pages and discovery
@pytest.mark.parametrize("path", ["/", "/ads", "/agent", "/terms", "/privacy", "/refunds", "/support", "/llms.txt",
                                  "/openapi.json", "/.well-known/mcp.json", "/.well-known/x402.json", "/robots.txt",
                                  "/sitemap.xml", "/health"])
def test_public_pages_ok_and_dash_free(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert not any(d in r.text for d in DASHES)


def test_home_has_toggle_and_design_tokens(client):
    html = client.get("/").text
    assert "HUMAN" in html and "AGENT" in html and "#111214" in html
    assert 'href="/terms"' in html and 'data-plan="cover_pack_12"' in html
    md = client.get("/", headers={"Accept": "text/markdown"})
    assert md.headers["content-type"].startswith("text/markdown") and "spine" in md.text


def test_openapi_lists_core_paths(client):
    spec = client.get("/openapi.json").json()
    for p in ("/v1/cover/dimensions", "/v1/covers/inspect", "/v1/covers/{job_id}/repair", "/v1/ads/analyze",
              "/v1/billing/webhook", "/v1/orders/{order_id}", "/mcp", "/health"):
        assert p in spec["paths"]


def test_health(client):
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["db"] is True and h["service"] == "kdppreflight"


def test_calculator_endpoint_and_template(client):
    r = client.get("/v1/cover/dimensions", params={"trim_w": 6, "trim_h": 9, "page_count": 240, "paper_type": "cream",
                                                   "include_svg": True}).json()
    assert r["spine_width"]["in"] == pytest.approx(0.6) and "<svg" in r["template_svg"]
    t = client.get("/v1/cover/template.svg", params={"trim_w": 6, "trim_h": 9, "page_count": 240})
    assert t.headers["content-type"].startswith("image/svg+xml")
    bad = client.get("/v1/cover/dimensions", params={"trim_w": 2, "trim_h": 9, "page_count": 240})
    assert bad.status_code == 400 and "trim_w" in bad.json()["error"]


# --------------------------------------------------------------------------- HTTP: cover flow + x402
def test_inspect_then_402_then_x402_repair_and_download(client):
    r = inspect_upload(client, make_cover_pdf(pages=200))
    assert r.status_code == 200
    rep = r.json()
    assert rep["status"] == "fixable" and rep["offer"]["for_sale"] and rep["job_id"].startswith("job_")
    job = rep["job_id"]
    assert client.get(f"/v1/jobs/{job}/overlay.svg").headers["content-type"].startswith("image/svg+xml")
    assert client.get(f"/v1/jobs/{job}/cover.pdf").status_code == 402
    pay = client.post(f"/v1/covers/{job}/repair")
    assert pay.status_code == 402
    assert pay.json()["x402"]["accepts"][0]["maxAmountRequired"] == "250000" and "PAYMENT-REQUIRED" in pay.headers
    app_module.app.state.x402_verifier = ok_verifier
    tx = "0x" + "ab" * 32
    done = client.post(f"/v1/covers/{job}/repair", headers={"X-Payment-TxHash": tx})
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["paid"]["rail"] == "x402" and body["verification"]["ok"]
    pdf = client.get(f"/v1/jobs/{job}/cover.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["X-Output-SHA256"] == body["output_sha256"]
    # replay of the same transaction on another job is refused
    job2 = inspect_upload(client, make_cover_pdf(pages=210)).json()["job_id"]
    again = client.post(f"/v1/covers/{job2}/repair", headers={"X-Payment-TxHash": tx})
    assert again.status_code == 402 and "already used" in again.json()["error"]


def test_refused_cover_is_never_sold(client):
    rep = inspect_upload(client, make_png(12.79, 9.25, 120), name="low.png").json()
    assert rep["status"] == "refused" and rep["offer"]["for_sale"] is False
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=FakeStripe())
    r = client.post("/v1/checkout", json={"plan": "single_cover", "job_id": rep["job_id"]})
    assert r.status_code == 422
    app_module.app.state.x402_verifier = ok_verifier
    assert client.post(f"/v1/covers/{rep['job_id']}/repair", headers={"X-Payment-TxHash": "0x" + "cd" * 32}).status_code == 422


def test_checkout_unconfigured_is_honest_503(client):
    job = inspect_upload(client, make_cover_pdf(pages=200)).json()["job_id"]
    r = client.post("/v1/checkout", json={"plan": "single_cover", "job_id": job})
    assert r.status_code == 503 and "not configured" in r.json()["error"]


# --------------------------------------------------------------------------- HTTP: Stripe loop
def test_single_cover_checkout_webhook_and_lossless_redelivery(client):
    fake = FakeStripe()
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=fake)
    job = inspect_upload(client, make_cover_pdf(pages=200)).json()["job_id"]
    co = client.post("/v1/checkout", json={"plan": "single_cover", "job_id": job}).json()
    assert co["checkout_url"].startswith("https://checkout.stripe.com/") and co["amount_usd"] == "15.00"
    form = fake.sessions[co["checkout_session_id"]]
    assert form["metadata[job_id]"] == job and form["line_items[0][price_data][unit_amount]"] == "1500"
    order_id = co["order_id"]
    session = paid_session(co["checkout_session_id"], order_id, "single_cover")
    event = {"id": "evt_test_paid_000001", "type": "checkout.session.completed", "data": {"object": session}}
    w = signed_post(client, event)
    assert w.status_code == 200 and w.json()["result"]["status"] == "paid"
    dup = signed_post(client, event)
    assert dup.json()["duplicate"] is True
    o = client.get(f"/v1/orders/{order_id}").json()
    assert o["status"] == "paid" and o["credits_remaining"] == 0
    assert len(o["deliveries"]) == 1 and o["deliveries"][0]["verification"]["ok"]
    # output deleted from disk: GET regenerates byte-identical PDF
    first = client.get(f"/v1/jobs/{job}/cover.pdf").content
    store = app_module.app.state.store
    Path(store.job(job)["output_path"]).unlink()
    assert client.get(f"/v1/jobs/{job}/cover.pdf").content == first
    assert client.get(f"/order/{order_id}").status_code == 200
    # refund revokes
    refund = {"id": "evt_test_refund_00001", "type": "charge.refunded",
              "data": {"object": {"payment_intent": session["payment_intent"], "amount": 1500, "amount_refunded": 1500}}}
    assert signed_post(client, refund).json()["result"]["status"] == "refunded"
    assert client.get(f"/v1/orders/{order_id}").json()["status"] == "refunded"


def test_webhook_rejects_bad_signature_and_wrong_amount(client):
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=FakeStripe())
    payload = json.dumps({"id": "evt_x_000001", "type": "ping"}).encode()
    bad = client.post("/v1/billing/webhook", content=payload, headers={"Stripe-Signature": "t=1,v1=deadbeef"})
    assert bad.status_code == 400
    co = client.post("/v1/checkout", json={"plan": "cover_pack_12"}).json()
    cheap = paid_session(co["checkout_session_id"], co["order_id"], "cover_pack_12", amount=100)
    r = signed_post(client, {"id": "evt_test_cheap_00001", "type": "checkout.session.completed", "data": {"object": cheap}})
    assert r.json()["result"]["handled"] is False
    row = app_module.app.state.store.one("SELECT status FROM orders WHERE order_id=?", (co["order_id"],))
    assert row["status"] == "pending"


def test_pull_sync_pays_order_without_webhook(client):
    fake = FakeStripe()
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=fake)
    co = client.post("/v1/checkout", json={"plan": "cover_pack_12"}).json()
    o = client.get(f"/v1/orders/{co['order_id']}").json()
    assert o["status"] == "paid" and o["credits_remaining"] == 12


def test_pack_credits_redeem_atomically_and_idempotently(client):
    fake = FakeStripe()
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=fake)
    co = client.post("/v1/checkout", json={"plan": "cover_pack_12"}).json()
    signed_post(client, {"id": "evt_test_pack_000001", "type": "checkout.session.completed",
                         "data": {"object": paid_session(co["checkout_session_id"], co["order_id"], "cover_pack_12")}})
    key = co["order_id"]
    j1 = inspect_upload(client, make_cover_pdf(pages=200)).json()["job_id"]
    j2 = inspect_upload(client, make_cover_pdf(pages=300), pages=320).json()["job_id"]
    assert client.post(f"/v1/covers/{j1}/repair", headers={"X-Order-Id": key}).json()["paid"]["credits_remaining"] == 11
    assert client.post(f"/v1/covers/{j1}/repair", headers={"X-Order-Id": key}).json()["paid"]["rail"] == "order"
    assert client.post(f"/v1/covers/{j2}/repair", headers={"X-Order-Id": key}).status_code == 200
    o = client.get(f"/v1/orders/{key}").json()
    assert o["credits_used"] == 2 and len(o["deliveries"]) == 2
    j3 = inspect_upload(client, make_cover_pdf(pages=220)).json()["job_id"]
    assert client.post(f"/v1/covers/{j3}/repair", headers={"X-Order-Id": "ord_" + "z" * 30}).status_code == 404


# --------------------------------------------------------------------------- HTTP: ads tiers
def test_ads_free_summary_once_then_402_then_pro(client):
    files = {"report": ("str.csv", (FIX / "search_term_report.csv").read_bytes())}
    first = client.post("/v1/ads/analyze", files=files, data={"target_acos": "35"})
    assert first.status_code == 200 and first.json()["tier"] == "free"
    assert "bulk_csv" not in first.json() and first.json()["summary"]["counts"]["wasted"] == 3
    second = client.post("/v1/ads/analyze", files=files, data={"target_acos": "35"})
    assert second.status_code == 402 and "x402" in second.json()
    fake = FakeStripe()
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=fake)
    co = client.post("/v1/checkout", json={"plan": "ads_pro_monthly"}).json()
    signed_post(client, {"id": "evt_test_pro_0000001", "type": "checkout.session.completed",
                         "data": {"object": paid_session(co["checkout_session_id"], co["order_id"], "ads_pro_monthly")}})
    files["bulk_file"] = ("bulk.csv", (FIX / "bulk_file.csv").read_bytes())
    paid = client.post("/v1/ads/analyze", files=files, data={"target_acos": "35"}, headers={"X-Order-Id": co["order_id"]})
    assert paid.status_code == 200 and paid.json()["tier"] == "paid"
    csv_resp = client.get(f"/v1/ads/{paid.json()['job_id']}/bulk.csv")
    assert csv_resp.status_code == 200 and csv_resp.text.startswith("Product,Entity,Operation")
    cancel = {"id": "evt_test_cancel_0001", "type": "customer.subscription.deleted",
              "data": {"object": {"id": "sub_test_123456", "status": "canceled"}}}
    assert signed_post(client, cancel).json()["result"]["status"] == "canceled"
    assert client.post("/v1/ads/analyze", files=files, headers={"X-Order-Id": co["order_id"]}).status_code == 402


# --------------------------------------------------------------------------- MCP
def rpc(client, method, params=None, mid=1):
    msg = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        msg["params"] = params
    return client.post("/mcp", json=msg)


def test_mcp_initialize_and_lists(client):
    init = rpc(client, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}).json()
    res = init["result"]
    assert res["protocolVersion"] == "2025-06-18" and "instructions" in res and res["serverInfo"]["name"] == "kdp-coverfix"
    assert client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    tools = rpc(client, "tools/list").json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"calculate_kdp_cover_dimensions", "inspect_kdp_cover_pdf", "generate_amazon_ads_bulksheet"} <= names
    for t in tools:
        assert "outputSchema" in t and "readOnlyHint" in t["annotations"] and t["inputSchema"]["type"] == "object"
        for prop in t["inputSchema"]["properties"].values():
            assert prop.get("description")
    assert rpc(client, "prompts/list").json()["result"]["prompts"]
    resources = rpc(client, "resources/list").json()["result"]["resources"]
    text = rpc(client, "resources/read", {"uri": resources[0]["uri"]}).json()["result"]["contents"][0]["text"]
    assert "0.002252" in text
    assert rpc(client, "nope/method").json()["error"]["code"] == -32601
    assert rpc(client, "prompts/get", {"name": "fix_rejected_kdp_cover", "arguments": {"trim_size": "6x9", "page_count": "240"}}).json()["result"]["messages"]


def test_mcp_tools_call(client):
    calc = rpc(client, "tools/call", {"name": "calculate_kdp_cover_dimensions",
                                      "arguments": {"trim_w": 6, "trim_h": 9, "page_count": 240}}).json()["result"]
    assert calc["isError"] is False and calc["structuredContent"]["full_height"]["in"] == 9.25
    b64 = base64.b64encode(make_cover_pdf(pages=200)).decode()
    ins = rpc(client, "tools/call", {"name": "inspect_kdp_cover_pdf", "arguments": {
        "file_base64": b64, "trim_w": 6, "trim_h": 9, "page_count": 240, "include_svg": False}}).json()["result"]
    assert ins["structuredContent"]["status"] == "fixable" and "overlay_svg" not in ins["structuredContent"]
    rep = rpc(client, "tools/call", {"name": "repair_kdp_cover_pdf", "arguments": {
        "file_base64": b64, "trim_w": 6, "trim_h": 9, "page_count": 240}}).json()["result"]
    assert rep["isError"] is True and "x402" in json.loads(rep["content"][0]["text"])
    app_module.app.state.x402_verifier = ok_verifier
    rep = rpc(client, "tools/call", {"name": "repair_kdp_cover_pdf", "arguments": {
        "file_base64": b64, "trim_w": 6, "trim_h": 9, "page_count": 240, "x402_base_tx_hash": "0x" + "ef" * 32}}).json()["result"]
    assert rep["isError"] is False and base64.b64decode(rep["structuredContent"]["pdf_base64"]).startswith(b"%PDF")
    csv_text = (FIX / "search_term_report.csv").read_text()
    free = rpc(client, "tools/call", {"name": "generate_amazon_ads_bulksheet", "arguments": {"report_csv": csv_text}}).json()["result"]
    assert free["structuredContent"]["tier"] == "free"
    again = rpc(client, "tools/call", {"name": "generate_amazon_ads_bulksheet", "arguments": {"report_csv": csv_text}}).json()["result"]
    assert again["structuredContent"]["tier"] == "payment_required" and again["structuredContent"]["x402"]
    paid = rpc(client, "tools/call", {"name": "generate_amazon_ads_bulksheet", "arguments": {
        "report_csv": csv_text, "x402_solana_signature": "5" * 88}}).json()["result"]
    assert paid["structuredContent"]["tier"] == "paid" and paid["structuredContent"]["bulk_csv"].startswith("Product,")
    bad = rpc(client, "tools/call", {"name": "calculate_kdp_cover_dimensions", "arguments": {"trim_w": 1, "trim_h": 9, "page_count": 240}}).json()["result"]
    assert bad["isError"] is True


def test_mcp_card_and_get(client):
    card = client.get("/.well-known/mcp.json").json()
    assert card["transport"]["url"].endswith("/mcp") and len(card["tools"]) == len(mcp_server.TOOLS)
    assert client.get("/mcp").status_code == 405


# --------------------------------------------------------------------------- funnel + hygiene
def test_funnel_filters_bots(client):
    store = app_module.app.state.store
    client.get("/", headers={"User-Agent": "Googlebot/2.1 (+http://www.google.com/bot.html)"})
    client.get("/", headers={"User-Agent": "curl/8.4.0"})
    assert store.one("SELECT COUNT(*) AS n FROM funnel_events")["n"] == 0
    client.get("/")
    client.get("/ads")
    assert store.one("SELECT COUNT(*) AS n FROM funnel_events WHERE event='page_view'")["n"] == 2
    assert billing.is_bot("") and billing.is_bot("python-requests/2.31") and not billing.is_bot(BROWSER["User-Agent"])


def test_sqlite_is_wal_with_required_tables(client):
    store = app_module.app.state.store
    assert store.one("PRAGMA journal_mode")["journal_mode"] == "wal"
    names = {r["name"] for r in store.all("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"orders", "stripe_events", "jobs", "funnel_events"} <= names


def test_no_em_or_en_dashes_in_sources():
    offenders = []
    for path in list(ROOT.glob("*.py")) + list((ROOT / "tests").glob("*.py")) + list(FIX.glob("*")):
        text = path.read_text(encoding="utf-8")
        if any(d in text for d in DASHES):
            offenders.append(path.name)
    assert offenders == []


def test_generated_outputs_are_dash_free():
    r = ce.inspect_cover(make_cover_pdf(pages=200), "a.pdf", 6, 9, 240)
    assert not any(d in json.dumps(r, ensure_ascii=False) for d in DASHES)
    a = _analyze(target_acos=35)
    assert not any(d in json.dumps(a, ensure_ascii=False) for d in DASHES)


# --------------------------------------------------------------------------- red-team regressions (E1 to E5)
def _multi_page(data, extra=1):
    r = PdfReader(io.BytesIO(data))
    w = PdfWriter()
    w.add_page(r.pages[0])
    for _ in range(extra):
        w.add_blank_page(72, 72)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def test_e1_multi_page_pdf_is_refused_never_truncated():
    src = _multi_page(make_cover_pdf(pages=200))
    r = ce.inspect_cover(src, "two.pdf", 6, 9, 240)
    assert r["status"] == "refused" and not r["fixable"]
    assert any(c["id"] == "single_page" and c["status"] == "fail" for c in r["checks"])
    with pytest.raises(ce.CoverError) as exc:
        ce.repair_cover(src, "two.pdf", 6, 9, 240)
    assert exc.value.status == 422


def test_e1_scan_errors_fail_closed(monkeypatch):
    def boom(*a, **k):
        raise ValueError("broken content stream")
    monkeypatch.setattr(ce, "_pdf_images", boom)
    r = ce.inspect_cover(make_cover_pdf(pages=200), "bad.pdf", 6, 9, 240)
    assert r["status"] == "refused" and not r["fixable"] and r["source"]["image_scan_error"] == "ValueError"
    assert {c["id"]: c["status"] for c in r["checks"]}["resolution"] == "fail"
    assert any(c["id"] == "inspection" and c["status"] == "fail" for c in r["checks"])
    with pytest.raises(ce.CoverError) as exc:
        ce.repair_cover(make_cover_pdf(pages=200), "bad.pdf", 6, 9, 240)
    assert exc.value.status == 422
    monkeypatch.undo()
    monkeypatch.setattr(ce, "_pdf_text_runs", boom)
    r = ce.inspect_cover(make_cover_pdf(pages=240), "bad.pdf", 6, 9, 240)
    assert r["status"] == "refused" and "text_scan_error" in r["source"]


def test_e1_safe_zone_fail_is_refused_but_clean_shift_still_repairs():
    texts = [("ISBN BLOCK", 4.3, 0.6), ("MY GREAT TITLE", 8.0, 7.0)]
    r = ce.inspect_cover(make_cover_pdf(pages=200, texts=texts), "z.pdf", 6, 9, 240)
    assert r["status"] == "refused" and any(c["id"] == "safe_zone" and c["status"] == "fail" for c in r["checks"])
    ok = ce.inspect_cover(make_cover_pdf(pages=200), "ok.pdf", 6, 9, 240)
    assert ok["status"] == "fixable"
    pdf, receipt = ce.repair_cover(make_cover_pdf(pages=200), "ok.pdf", 6, 9, 240)
    assert receipt["verification"]["ok"] and len(PdfReader(io.BytesIO(pdf)).pages) == 1


class ExpiringStripe(FakeStripe):
    """Sessions stay open (unpaid) until expired; the expired ones report status=expired."""

    def __init__(self):
        super().__init__()
        self.expired = set()

    def __call__(self, method, url, headers, body):
        if method == "GET" and "/v1/checkout/sessions/" in url:
            sid = url.rsplit("/", 1)[-1]
            status = "expired" if sid in self.expired else "open"
            return 200, json.dumps({"id": sid, "status": status, "payment_status": "unpaid"})
        return super().__call__(method, url, headers, body)


def test_e2_duplicate_single_checkout_conflicts_until_expired(client):
    fake = ExpiringStripe()
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=fake)
    job = inspect_upload(client, make_cover_pdf(pages=200)).json()["job_id"]
    first = client.post("/v1/checkout", json={"plan": "single_cover", "job_id": job})
    assert first.status_code == 200
    assert "expires_at" in fake.sessions[first.json()["checkout_session_id"]]
    dup = client.post("/v1/checkout", json={"plan": "single_cover", "job_id": job})
    assert dup.status_code == 409
    # pack credits and x402 cannot pay for the same cover while its $15 checkout is open
    app_module.app.state.x402_verifier = ok_verifier
    assert client.post(f"/v1/covers/{job}/repair", headers={"X-Payment-TxHash": "0x" + "a1" * 32}).status_code == 409
    store = app_module.app.state.store
    assert store.one("SELECT COUNT(*) n FROM x402_payments")["n"] == 0
    # once Stripe reports the session expired, a new checkout can start
    fake.expired.add(first.json()["checkout_session_id"])
    second = client.post("/v1/checkout", json={"plan": "single_cover", "job_id": job})
    assert second.status_code == 200
    assert store.one("SELECT status FROM orders WHERE order_id=?", (first.json()["order_id"],))["status"] == "expired"


def test_e2_checkout_refused_for_paid_or_missing_source_job(client):
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=FakeStripe())
    app_module.app.state.x402_verifier = ok_verifier
    job = inspect_upload(client, make_cover_pdf(pages=200)).json()["job_id"]
    assert client.post(f"/v1/covers/{job}/repair", headers={"X-Payment-TxHash": "0x" + "b2" * 32}).status_code == 200
    assert client.post("/v1/checkout", json={"plan": "single_cover", "job_id": job}).status_code == 409
    store = app_module.app.state.store
    gone = inspect_upload(client, make_cover_pdf(pages=210)).json()["job_id"]
    Path(store.job(gone)["source_path"]).unlink()
    assert client.post("/v1/checkout", json={"plan": "single_cover", "job_id": gone}).status_code == 410
    r = client.post(f"/v1/covers/{gone}/repair", headers={"X-Payment-TxHash": "0x" + "c3" * 32})
    assert r.status_code == 410
    assert not store.one("SELECT 1 FROM x402_payments WHERE tx_ref=?", ("0x" + "c3" * 32,))


def test_e2_paid_single_order_is_reused_not_charged_twice(client):
    fake = FakeStripe()
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=fake)
    job = inspect_upload(client, make_cover_pdf(pages=200)).json()["job_id"]
    co = client.post("/v1/checkout", json={"plan": "single_cover", "job_id": job}).json()
    signed_post(client, {"id": "evt_test_single_reuse1", "type": "checkout.session.completed",
                         "data": {"object": paid_session(co["checkout_session_id"], co["order_id"], "single_cover")}})
    app_module.app.state.x402_verifier = ok_verifier
    r = client.post(f"/v1/covers/{job}/repair", headers={"X-Payment-TxHash": "0x" + "d4" * 32})
    assert r.status_code == 200 and r.json()["paid"]["rail"] == "order"
    assert not app_module.app.state.store.one("SELECT 1 FROM x402_payments")
    o = client.get(f"/v1/orders/{co['order_id']}").json()
    assert len(o["deliveries"]) == 1 and o["deliveries"][0]["job_id"] == job


def test_e2_concurrent_claim_on_same_job_conflicts(client):
    store = app_module.app.state.store
    job = inspect_upload(client, make_cover_pdf(pages=200)).json()["job_id"]
    token = billing.claim_job(store, job, "x402")
    with pytest.raises(billing.BillingError) as exc:
        billing.claim_job(store, job, "order")
    assert exc.value.status == 409
    billing.release_job_claim(store, job, token)
    billing.release_job_claim(store, job, billing.claim_job(store, job, "order"))


def test_e3_partial_pack_refund_caps_spendable_credits(client):
    fake = FakeStripe()
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=fake)
    co = client.post("/v1/checkout", json={"plan": "cover_pack_12"}).json()
    session = paid_session(co["checkout_session_id"], co["order_id"], "cover_pack_12")
    signed_post(client, {"id": "evt_test_pack_refund1", "type": "checkout.session.completed", "data": {"object": session}})
    key = co["order_id"]
    for pages in (200, 210, 220):
        j = inspect_upload(client, make_cover_pdf(pages=pages)).json()["job_id"]
        assert client.post(f"/v1/covers/{j}/repair", headers={"X-Order-Id": key}).status_code == 200
    # refund half: 4950 of 9900 cents left pays for 6 credits; 3 are already used
    half = {"id": "evt_test_pack_refund2", "type": "charge.refunded",
            "data": {"object": {"payment_intent": session["payment_intent"], "amount": 9900, "amount_refunded": 4950}}}
    assert signed_post(client, half).json()["result"]["status"] == "paid"
    o = client.get(f"/v1/orders/{key}").json()
    assert o["credits_total"] == 6 and o["credits_used"] == 3 and o["credits_remaining"] == 3
    # refunding further never drops below credits already used
    more = {"id": "evt_test_pack_refund3", "type": "charge.refunded",
            "data": {"object": {"payment_intent": session["payment_intent"], "amount": 9900, "amount_refunded": 9000}}}
    signed_post(client, more)
    o = client.get(f"/v1/orders/{key}").json()
    assert o["credits_total"] == 3 and o["credits_remaining"] == 0
    j = inspect_upload(client, make_cover_pdf(pages=230)).json()["job_id"]
    assert client.post(f"/v1/covers/{j}/repair", headers={"X-Order-Id": key}).status_code == 402


def test_e4_isolation_negative_never_ready_and_skipped_in_same_group():
    r = _analyze(target_acos=35, bulk_bytes=(FIX / "bulk_file.csv").read_bytes(),
                 graduate_campaign_id="111111111", graduate_ad_group_id="222222222")
    grad = [a for a in r["actions"] if a["kind"] == "graduate_exact"]
    assert grad and grad[0]["ready"] and grad[0]["row"]["Ad Group ID"] == "222222222"
    term = grad[0]["row"]["Keyword Text"]
    assert not [a for a in r["actions"] if a["kind"] == "negative_exact" and a["row"]["Keyword Text"] == term]
    no_ids = _analyze(target_acos=35)
    iso = [a for a in no_ids["actions"] if "Isolate" in a["reason"]]
    assert iso and all(not a["ready"] and "Confirm destination is serving" in a["needs"] for a in iso)
    assert all(a["row"]["Keyword Text"] not in no_ids["bulk_csv"] for a in iso)


def _sheet_xlsx(sheet_rows_xml):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   '<sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   f"<sheetData>{sheet_rows_xml}</sheetData></worksheet>")
    return buf.getvalue()


@pytest.mark.parametrize("ref,status", [("AAAA1", 422), ("ZZZ1", 422), ("Aé1", 422)])
def test_e5_xlsx_rejects_bad_or_too_wide_columns(ref, status):
    data = _sheet_xlsx(f'<row r="1"><c r="{ref}"><v>1</v></c></row>')
    with pytest.raises(ab.AdsError) as exc:
        ab.read_table(data, "x.xlsx")
    assert exc.value.status == status


def test_e5_xlsx_sparse_cell_budget():
    rows = "".join(f'<row r="{i}"><c r="XFD{i}"><v>1</v></c></row>' for i in range(1, 200))
    t0 = time.time()
    with pytest.raises(ab.AdsError) as exc:
        ab.read_table(_sheet_xlsx(rows), "x.xlsx")
    assert exc.value.status == 413 and time.time() - t0 < 10


def test_mcp_repair_accepts_existing_job_id_for_single_order(client):
    fake = FakeStripe()
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=fake)
    job = inspect_upload(client, make_cover_pdf(pages=200)).json()["job_id"]
    co = client.post("/v1/checkout", json={"plan": "single_cover", "job_id": job}).json()
    signed_post(client, {"id": "evt_test_mcp_single01", "type": "checkout.session.completed",
                         "data": {"object": paid_session(co["checkout_session_id"], co["order_id"], "single_cover")}})
    rep = rpc(client, "tools/call", {"name": "repair_kdp_cover_pdf",
                                     "arguments": {"job_id": job, "order_id": co["order_id"]}}).json()["result"]
    assert rep["isError"] is False and rep["structuredContent"]["job_id"] == job
    assert base64.b64decode(rep["structuredContent"]["pdf_base64"]).startswith(b"%PDF")
    missing = rpc(client, "tools/call", {"name": "repair_kdp_cover_pdf",
                                         "arguments": {"job_id": "job_" + "q" * 24}}).json()["result"]
    assert missing["isError"] is True


def test_pages_links_and_button_restore(client):
    ads_html = client.get("/ads").text
    assert 'href="#inspect"' not in ads_html and 'href="/#inspect"' in ads_html
    home = client.get("/").text
    assert "finally{b.disabled=false" in home and "Network error" in home


def test_e1_legacy_stored_report_is_not_charged(client):
    """A job stored by an older engine (fixable=True on a multi-page PDF) must refuse before any payment."""
    store = app_module.app.state.store
    job = inspect_upload(client, make_cover_pdf(pages=200)).json()["job_id"]
    report = json.loads(store.job(job)["report_json"])
    report["source"]["page_count"] = 3
    store.update_job(job, report_json=json.dumps(report))
    app_module.app.state.x402_verifier = ok_verifier
    r = client.post(f"/v1/covers/{job}/repair", headers={"X-Payment-TxHash": "0x" + "e5" * 32})
    assert r.status_code == 422 and not store.one("SELECT 1 FROM x402_payments")
    assert client.get(f"/v1/jobs/{job}").json()["offer"]["for_sale"] is False
    app_module.app.state.stripe = billing.StripeClient(api_key="sk_test_" + "x" * 24, http=FakeStripe())
    assert client.post("/v1/checkout", json={"plan": "single_cover", "job_id": job}).status_code == 422
