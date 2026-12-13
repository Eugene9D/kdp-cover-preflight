"""KDP CoverFix & Amazon Preflight Studio: FastAPI app (127.0.0.1:18105).

Run:  .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 18105
Env:  PUBLIC_BASE_URL, STRIPE_RESTRICTED_KEY (or KDPPREFLIGHT_STRIPE_KEY), KDPPREFLIGHT_STRIPE_WEBHOOK_SECRET,
      KDPPREFLIGHT_DB, KDPPREFLIGHT_TRUST_PROXY=1 (only behind a proxy that sets X-Forwarded-For),
      KDPPREFLIGHT_ADMIN_TOKEN (enables GET /v1/admin/funnel)
"""
from __future__ import annotations

import hmac
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.concurrency import run_in_threadpool

import amazon_bulksheet as ads
import billing
import cover_engine as ce
import mcp_server
import pages
import seo_guides
import service

ROOT = Path(__file__).resolve().parent
STARTED = time.time()

app = FastAPI(
    title="KDP CoverFix & Amazon Preflight API",
    version=service.VERSION,
    description=("Amazon KDP paperback cover calculator, inspector and deterministic repair, plus an Amazon Ads "
                 "search-term bulk-sheet optimizer that works only from files the seller exports. MCP at /mcp."),
    docs_url="/docs", redoc_url=None,
)
app.state.store = billing.Store()
app.state.stripe = billing.StripeClient()
app.state.x402_verifier = None
app.state.store.purge_old_jobs()

PAGE_PATHS = {"/", "/ads", "/agent", "/terms", "/privacy", "/refunds", "/support"} | set(seo_guides.GUIDE_BY_PATH.keys())


# --------------------------------------------------------------------------- helpers
def client_ip(request: Request) -> str:
    if os.environ.get("KDPPREFLIGHT_TRUST_PROXY") == "1":
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "0.0.0.0"


def visitor(request: Request) -> str:
    return billing.visitor_hash(client_ip(request), request.headers.get("user-agent", ""))


def track(request: Request, event: str, meta: Optional[Dict[str, Any]] = None) -> None:
    try:
        billing.record_event(request.app.state.store, event, request.url.path, client_ip(request),
                             request.headers.get("user-agent", ""), request.headers.get("referer", ""), meta)
    except Exception:
        pass


def err(status: int, message: str, extra: Optional[Dict[str, Any]] = None) -> JSONResponse:
    body = {"error": message, **(extra or {})}
    headers = {}
    if status == 402 and extra and extra.get("x402"):
        headers["PAYMENT-REQUIRED"] = billing.x402_header_value(extra["x402"])
    return JSONResponse(body, status_code=status, headers=headers)


@app.exception_handler(ce.CoverError)
async def _cover_error(request: Request, exc: ce.CoverError):
    return err(exc.status, str(exc))


@app.exception_handler(ads.AdsError)
async def _ads_error(request: Request, exc: ads.AdsError):
    return err(exc.status, str(exc))


@app.exception_handler(billing.BillingError)
async def _billing_error(request: Request, exc: billing.BillingError):
    return err(exc.status, str(exc), exc.extra)


@app.middleware("http")
async def _headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if request.method == "GET" and request.url.path in PAGE_PATHS and response.status_code == 200:
        track(request, "page_view")
    return response


async def read_upload(upload: Optional[UploadFile], limit: int, name: str) -> bytes:
    if upload is None:
        raise ce.CoverError(f"Missing {name} file")
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise ce.CoverError(f"{name} is larger than {limit // (1024 * 1024)} MB", 413)
    return data


# --------------------------------------------------------------------------- pages
@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
def home(request: Request):
    if "text/markdown" in request.headers.get("accept", ""):
        return PlainTextResponse(pages.llms_txt(), media_type="text/markdown; charset=utf-8")
    return HTMLResponse(pages.home_page())


@app.get("/ads", response_class=HTMLResponse, include_in_schema=False)
def ads_page():
    return HTMLResponse(pages.ads_page())


@app.get("/agent", response_class=HTMLResponse, include_in_schema=False)
def agent_page():
    return HTMLResponse(pages.agent_page())


@app.get("/terms", response_class=HTMLResponse, include_in_schema=False)
def terms():
    return HTMLResponse(pages.legal_page("terms"))


@app.get("/privacy", response_class=HTMLResponse, include_in_schema=False)
def privacy():
    return HTMLResponse(pages.legal_page("privacy"))


@app.get("/refunds", response_class=HTMLResponse, include_in_schema=False)
def refunds():
    return HTMLResponse(pages.legal_page("refunds"))


@app.get("/support", response_class=HTMLResponse, include_in_schema=False)
def support():
    return HTMLResponse(pages.support_page())


@app.get("/order/{order_id}", response_class=HTMLResponse, include_in_schema=False)
def order_page(order_id: str):
    if not billing.ORDER_RE.fullmatch(order_id):
        return HTMLResponse("Unknown order", status_code=404)
    return HTMLResponse(pages.order_page(order_id), headers={"X-Robots-Tag": "noindex", "Cache-Control": "no-store"})


@app.get("/llms.txt", include_in_schema=False)
def llms():
    return PlainTextResponse(pages.llms_txt(), media_type="text/plain; charset=utf-8")


@app.get("/robots.txt", include_in_schema=False)
def robots():
    return PlainTextResponse(f"User-agent: *\nAllow: /\nDisallow: /order/\nDisallow: /v1/\nSitemap: {service.BASE_URL}/sitemap.xml\n")


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap():
    all_paths = ("/", "/ads", "/agent", "/terms", "/privacy", "/refunds", "/support", "/llms.txt") + tuple(seo_guides.GUIDE_BY_PATH.keys())
    urls = "".join(f"<url><loc>{service.BASE_URL}{p}</loc></url>" for p in all_paths)
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>',
                    media_type="application/xml")


@app.get("/assets/inter-latin.woff2", include_in_schema=False)
def font():
    return FileResponse(ROOT / "assets" / "inter-latin.woff2", media_type="font/woff2",
                        headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/.well-known/mcp.json", include_in_schema=False)
def mcp_card():
    return JSONResponse(mcp_server.server_card(service.BASE_URL))


@app.get("/.well-known/x402.json", include_in_schema=False)
def x402_manifest():
    return JSONResponse({"x402Version": 1, "service": billing.SERVICE, "resources": [
        {"path": "/v1/covers/{job_id}/repair", "method": "POST",
         "accepts": billing.x402_accepts(service.BASE_URL, "/v1/covers/{job_id}/repair", "One KDP cover repair")},
        {"path": "/v1/ads/analyze", "method": "POST",
         "accepts": billing.x402_accepts(service.BASE_URL, "/v1/ads/analyze", "One Amazon Ads bulk sheet")}]})


@app.get("/health")
def health(request: Request):
    store = request.app.state.store
    try:
        store.one("SELECT 1 AS ok")
        db_ok = True
    except Exception:
        db_ok = False
    return {"status": "ok" if db_ok else "degraded", "service": billing.SERVICE, "version": service.VERSION,
            "engine": {"cover": ce.ENGINE_VERSION, "ads": ads.ENGINE_VERSION}, "db": db_ok,
            "stripe_configured": request.app.state.stripe.configured,
            "webhook_configured": bool(billing.webhook_secret()), "uptime_s": int(time.time() - STARTED)}


# --------------------------------------------------------------------------- cover API
@app.get("/v1/cover/dimensions", tags=["cover"], summary="KDP paperback full-wrap dimensions (free)")
def dimensions(request: Request, trim_w: float, trim_h: float, page_count: int, paper_type: str = "white",
               include_svg: bool = False):
    dims = ce.compute_dimensions(trim_w, trim_h, page_count, paper_type)
    track(request, "calculator", {"trim": f"{trim_w}x{trim_h}", "pages": page_count})
    return {**dims, "template_svg": ce.blueprint_svg(dims)} if include_svg else dims


@app.get("/v1/cover/template.svg", tags=["cover"], summary="KDP cover template as SVG (free)")
def template_svg(trim_w: float, trim_h: float, page_count: int, paper_type: str = "white"):
    dims = ce.compute_dimensions(trim_w, trim_h, page_count, paper_type)
    name = f"kdp-cover-template-{trim_w:g}x{trim_h:g}-{page_count}p-{dims['paper_type']}.svg"
    return Response(ce.blueprint_svg(dims), media_type="image/svg+xml",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/v1/covers/inspect", tags=["cover"], summary="Inspect a cover PDF/PNG/JPG against KDP (free)")
async def inspect(request: Request, file: UploadFile = File(...), trim_w: float = Form(...), trim_h: float = Form(...),
                  page_count: int = Form(...), paper_type: str = Form("white"), source_has_bleed: Optional[str] = Form(None),
                  source_page_count: Optional[int] = Form(None), source_paper_type: Optional[str] = Form(None)):
    data = await read_upload(file, ce.MAX_UPLOAD_BYTES, "cover")
    params = {"trim_w": trim_w, "trim_h": trim_h, "page_count": page_count, "paper_type": paper_type,
              "source_has_bleed": source_has_bleed, "source_page_count": source_page_count,
              "source_paper_type": source_paper_type}
    report = await run_in_threadpool(service.inspect_and_store, request.app.state.store, data, file.filename or "cover",
                                     params)
    track(request, "cover_inspect", {"status": report["status"], "kind": report["source"]["kind"]})
    return report


@app.get("/v1/jobs/{job_id}", tags=["cover"], summary="Stored inspection report")
def job(request: Request, job_id: str):
    job_row, report = service.job_report(request.app.state.store, job_id)
    if job_row["kind"] == "cover" and isinstance(report, dict):
        ov = request.app.state.store.job_dir(job_id) / "overlay.svg"
        if ov.is_file():
            report = {**report, "overlay_svg": ov.read_text(encoding="utf-8")}
    return {"job_id": job_id, "kind": job_row["kind"], "status": job_row["status"], "paid": bool(job_row["paid_via"]),
            "report": report, "offer": service.cover_offer(report, job_id) if job_row["kind"] == "cover" and report else None}


@app.get("/v1/jobs/{job_id}/overlay.svg", tags=["cover"], summary="SVG blueprint overlay for an inspected cover")
def overlay(request: Request, job_id: str):
    job_row, _ = service.job_report(request.app.state.store, job_id)
    path = request.app.state.store.job_dir(job_id) / "overlay.svg"
    if not path.is_file():
        return err(410, "Overlay no longer stored")
    return Response(path.read_text(encoding="utf-8"), media_type="image/svg+xml")


@app.post("/v1/covers/{job_id}/repair", tags=["cover"], summary="Repair an inspected cover (order key or x402)")
def repair(request: Request, job_id: str):
    out = service.pay_and_repair(request.app.state.store, job_id, request.headers.get("x-order-id"),
                                 request.headers.get("x-payment-txhash"), request.headers.get("x-payment-solana-signature"),
                                 request.app.state.x402_verifier)
    track(request, "cover_repair", {"rail": out["paid"].get("rail")})
    return out


@app.get("/v1/jobs/{job_id}/cover.pdf", tags=["cover"], summary="Download a paid, repaired cover PDF")
def download(request: Request, job_id: str):
    pdf, receipt = service.repair_job(request.app.state.store, job_id)
    track(request, "cover_download")
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": 'attachment; filename="kdp-print-ready-cover.pdf"',
        "X-Output-SHA256": receipt.get("output_sha256", ""), "Cache-Control": "private, no-store"})


# --------------------------------------------------------------------------- ads API
@app.post("/v1/ads/analyze", tags=["ads"], summary="Search Term Report to Amazon Ads bulk sheet")
async def ads_analyze(request: Request, report: UploadFile = File(...), bulk_file: Optional[UploadFile] = File(None),
                      target_acos: Optional[str] = Form(None), min_clicks: Optional[str] = Form(None),
                      min_orders_graduate: Optional[str] = Form(None), graduate_campaign_id: Optional[str] = Form(None),
                      graduate_ad_group_id: Optional[str] = Form(None), list_price: Optional[str] = Form(None),
                      royalty_per_sale: Optional[str] = Form(None), printing_cost: Optional[str] = Form(None),
                      royalty_rate: Optional[str] = Form(None)):
    data = await read_upload(report, ads.MAX_INPUT_BYTES, "report")
    options: Dict[str, Any] = {k: v for k, v in {
        "target_acos": target_acos, "min_clicks": min_clicks, "min_orders_graduate": min_orders_graduate,
        "graduate_campaign_id": graduate_campaign_id, "graduate_ad_group_id": graduate_ad_group_id,
        "list_price": list_price, "royalty_per_sale": royalty_per_sale, "printing_cost": printing_cost,
        "royalty_rate": royalty_rate}.items() if v not in (None, "")}
    if bulk_file is not None and bulk_file.filename:
        options["bulk_bytes"] = await read_upload(bulk_file, ads.MAX_INPUT_BYTES, "bulk file")
        options["bulk_filename"] = bulk_file.filename
    out = await run_in_threadpool(service.run_ads, request.app.state.store, data, report.filename or "report", options,
                                  visitor(request), request.headers.get("x-order-id"), request.headers.get("x-payment-txhash"),
                                  request.headers.get("x-payment-solana-signature"), request.app.state.x402_verifier)
    track(request, "ads_analyze", {"tier": out["tier"]})
    return out


def _ads_file(request: Request, job_id: str, name: str, download_name: str):
    job_row = request.app.state.store.job(job_id)
    if not job_row or job_row["kind"] != "ads" or not job_row["paid_via"]:
        return err(404, "Unknown or unpaid ads job")
    path = request.app.state.store.job_dir(job_id) / name
    if not path.is_file():
        return err(410, "File past its retention window")
    return Response(path.read_bytes(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{download_name}"', "Cache-Control": "private, no-store"})


@app.get("/v1/ads/{job_id}/bulk.csv", tags=["ads"], summary="Download the upload-ready bulk CSV")
def ads_bulk(request: Request, job_id: str):
    return _ads_file(request, job_id, "amazon-ads-bulk-upload.csv", "amazon-ads-bulk-upload.csv")


@app.get("/v1/ads/{job_id}/review.csv", tags=["ads"], summary="Download rows that still need IDs")
def ads_review(request: Request, job_id: str):
    return _ads_file(request, job_id, "needs-ids-review.csv", "needs-ids-review.csv")


# --------------------------------------------------------------------------- billing
@app.post("/v1/checkout", tags=["billing"], summary="Create a Stripe Checkout session")
async def checkout(request: Request):
    try:
        body = await request.json()
    except ValueError:
        return err(400, "Body must be JSON: {\"plan\": \"single_cover\", \"job_id\": \"job_...\"}")
    if not isinstance(body, dict):
        return err(400, "Body must be a JSON object")
    out = await run_in_threadpool(billing.create_checkout, request.app.state.stripe, request.app.state.store,
                                  str(body.get("plan", "")), service.BASE_URL, body.get("job_id"))
    track(request, "checkout_created", {"plan": out["plan"]})
    return out


@app.get("/v1/orders/{order_id}", tags=["billing"], summary="Order status and lossless redelivery")
def order(request: Request, order_id: str):
    out = service.order_view(request.app.state.stripe, request.app.state.store, order_id)
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


@app.post("/v1/billing/webhook", tags=["billing"], summary="Stripe webhook (signature verified)")
async def webhook(request: Request):
    payload = await request.body()
    billing.verify_stripe_signature(payload, request.headers.get("stripe-signature"), billing.webhook_secret())
    try:
        event = json.loads(payload)
    except ValueError:
        return err(400, "Invalid JSON")
    out = await run_in_threadpool(billing.handle_event, request.app.state.store, event)
    result = out.get("result") or {}
    if result.get("handled") and result.get("status") == "paid" and result.get("changed"):
        track(request, "order_paid", {"plan": result.get("plan")})
    return out


@app.post("/v1/support", tags=["support"], summary="Open a support ticket")
async def support_ticket(request: Request):
    try:
        body = await request.json()
    except ValueError:
        return err(400, "Body must be JSON")
    message = str(body.get("message", "")).strip() if isinstance(body, dict) else ""
    email = str(body.get("email", "")).strip()[:200] if isinstance(body, dict) else ""
    if len(message) < 5 or "@" not in email:
        return err(400, "A valid email and a message are required")
    cur = request.app.state.store.execute(
        "INSERT INTO support_tickets (ts, email, topic, order_id, message) VALUES (?,?,?,?,?)",
        (int(time.time()), email, str(body.get("topic", ""))[:40], str(body.get("order_id", ""))[:80], message[:5000]))
    track(request, "support_ticket")
    return {"ticket_id": cur.lastrowid, "status": "received"}


@app.get("/v1/admin/funnel", include_in_schema=False)
def admin_funnel(request: Request, days: int = 30):
    token = os.environ.get("KDPPREFLIGHT_ADMIN_TOKEN", "")
    given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not token or not hmac.compare_digest(token, given):
        return err(404, "Not found")
    return billing.funnel_summary(request.app.state.store, days)


# --------------------------------------------------------------------------- MCP
@app.post("/mcp", tags=["mcp"], summary="MCP 2025-06-18 Streamable HTTP (JSON-RPC 2.0)")
async def mcp(request: Request):
    try:
        message = json.loads(await request.body())
    except ValueError:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status_code=400)
    status, body = await run_in_threadpool(mcp_server.handle, request.app.state.store, message, visitor(request),
                                           request.app.state.x402_verifier)
    if isinstance(message, dict) and message.get("method") == "tools/call":
        track(request, "mcp_tool", {"tool": (message.get("params") or {}).get("name")})
    headers = {"MCP-Protocol-Version": mcp_server.PROTOCOL_VERSION}
    if body is None:
        return Response(status_code=status, headers=headers)
    return JSONResponse(body, status_code=status, headers=headers)


@app.get("/mcp", include_in_schema=False)
def mcp_get():
    return JSONResponse({"error": "This server does not offer a server-initiated SSE stream; POST JSON-RPC messages."},
                        status_code=405, headers={"Allow": "POST"})



@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" fill="#111214"/><rect x="6" y="6" width="20" height="20" fill="none" stroke="#4875ff" stroke-width="3"/></svg>'
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/v1/cover/sample-rejected.pdf", include_in_schema=False)
def sample_rejected_pdf():
    import io
    from reportlab.pdfgen import canvas
    dims = ce.compute_dimensions(6.0, 9.0, 240, "white")
    w_in = dims["full_width"]["in"] - 0.25
    h_in = 9.0
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(w_in * 72, h_in * 72), invariant=1)
    c.setFillColorRGB(0.11, 0.18, 0.34)
    c.rect(0, 0, w_in * 72, h_in * 72, fill=1, stroke=0)
    c.setFillColorRGB(0.85, 0.55, 0.12)
    c.rect(6.0 * 72, 0, dims["spine_width"]["in"] * 72, h_in * 72, fill=1, stroke=0)
    c.setFillColorRGB(0.95, 0.95, 0.95)
    c.setFont("Helvetica-Bold", 22)
    c.drawString((6.0 + dims["spine_width"]["in"] + 0.75) * 72, 6.8 * 72, "SAMPLE KDP PAPERBACK")
    c.setFont("Helvetica", 12)
    c.drawString(0.8 * 72, 5.2 * 72, "Exported at 6x9 trim without 0.125 in outer bleed.")
    c.showPage()
    c.save()
    return Response(buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="sample-6x9-no-bleed.pdf"'})


@app.get("/v1/ads/sample-files", include_in_schema=False)
def ads_sample_files():
    fix = ROOT / "tests" / "fixtures"
    return {
        "search_term_report": (fix / "search_term_report.csv").read_text(encoding="utf-8"),
        "bulk_file": (fix / "bulk_file.csv").read_text(encoding="utf-8"),
    }


for _gpath, _gspec in seo_guides.GUIDE_BY_PATH.items():
    app.add_api_route(
        _gpath,
        (lambda spec: (lambda: HTMLResponse(pages.guide_page(spec))))(_gspec),
        methods=["GET", "HEAD"],
        response_class=HTMLResponse,
        include_in_schema=False,
    )
