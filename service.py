"""Shared orchestration for the REST API and the MCP server: jobs, repairs, deliveries and ads analyses."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import amazon_bulksheet as ads
import billing
import cover_engine as ce

VERSION = "1.0.0"
BASE_URL = os.environ.get("PUBLIC_BASE_URL", "https://coverfix.agentcartfix.com").rstrip("/")
BRAND = "KDP CoverFix"
COVER_PARAM_KEYS = ("trim_w", "trim_h", "page_count", "paper_type", "source_has_bleed", "source_page_count",
                    "source_paper_type")


def _ext(kind: str) -> str:
    return {"pdf": "pdf", "png": "png", "jpeg": "jpg"}.get(kind, "bin")


def cover_offer(report: Dict[str, Any], job_id: str, base: str = BASE_URL) -> Dict[str, Any]:
    if not report["fixable"] or ce.stored_report_refusals(report):
        return {"for_sale": False, "why": report["refusal_reasons"] or ce.stored_report_refusals(report),
                "message": "We do not sell repairs that would print badly. Fix the source and inspect again (free)."}
    if not report["fix_needed"]:
        return {"for_sale": False, "why": ["Your cover already matches the KDP template."],
                "message": "Nothing to repair. Upload it to KDP as is."}
    return {
        "for_sale": True,
        "options": [
            {"plan": "single_cover", "price": "$15", "how": f"POST {base}/v1/checkout {{\"plan\":\"single_cover\",\"job_id\":\"{job_id}\"}}"},
            {"plan": "cover_pack_12", "price": "$99", "how": f"POST {base}/v1/covers/{job_id}/repair with header X-Order-Id"},
            {"plan": "x402", "price": f"{billing.X402_PRICE_USDC} USDC",
             "how": f"POST {base}/v1/covers/{job_id}/repair with X-Payment-TxHash (Base) or X-Payment-Solana-Signature"},
        ],
    }


def inspect_and_store(store: billing.Store, data: bytes, filename: str, params: Dict[str, Any]) -> Dict[str, Any]:
    clean = {k: params.get(k) for k in COVER_PARAM_KEYS if params.get(k) not in (None, "")}
    report = ce.inspect_cover(data, filename, params.get("trim_w"), params.get("trim_h"), params.get("page_count"),
                              params.get("paper_type") or "white", params.get("source_has_bleed"),
                              params.get("source_page_count"), params.get("source_paper_type"))
    kind = ce.sniff_kind(data)
    job_id = store.new_job("cover", clean, report["source"]["filename"], report["source"]["sha256"], data, _ext(kind))
    stored = {k: v for k, v in report.items() if k != "overlay_svg"}
    store.update_job(job_id, status=report["status"], report_json=json.dumps(stored, sort_keys=True))
    Path(store.job_dir(job_id) / "overlay.svg").write_text(report["overlay_svg"], encoding="utf-8")
    report["job_id"] = job_id
    report["overlay_svg_url"] = f"{BASE_URL}/v1/jobs/{job_id}/overlay.svg"
    report["offer"] = cover_offer(report, job_id)
    return report


def job_report(store: billing.Store, job_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    job = store.job(job_id)
    if not job:
        raise billing.BillingError("Unknown job", 404)
    return job, json.loads(job["report_json"] or "{}")


def repair_job(store: billing.Store, job_id: str) -> Tuple[bytes, Dict[str, Any]]:
    """Generate (or regenerate, byte-identically) the repaired PDF for a paid job."""
    job, report = job_report(store, job_id)
    if job["kind"] != "cover":
        raise billing.BillingError("Not a cover job", 400)
    if not job["paid_via"]:
        raise billing.BillingError("This repair has not been paid for", 402)
    out_path = store.job_dir(job_id) / "kdp-print-ready-cover.pdf"
    if job["output_path"] and Path(job["output_path"]).is_file():
        data = Path(job["output_path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() == job["output_sha256"]:
            receipt = json.loads((store.job_dir(job_id) / "receipt.json").read_text()) if (
                store.job_dir(job_id) / "receipt.json").is_file() else {}
            return data, receipt
    if not job["source_path"] or not Path(job["source_path"]).is_file():
        raise billing.BillingError("The source upload has passed its retention window; open a ticket at /support", 410)
    params = json.loads(job["params_json"])
    pdf, receipt = ce.repair_cover(Path(job["source_path"]).read_bytes(), job["source_name"] or "cover",
                                   params.get("trim_w"), params.get("trim_h"), params.get("page_count"),
                                   params.get("paper_type") or "white", params.get("source_has_bleed"),
                                   params.get("source_page_count"), params.get("source_paper_type"))
    out_path.write_bytes(pdf)
    (store.job_dir(job_id) / "receipt.json").write_text(json.dumps(receipt, sort_keys=True), encoding="utf-8")
    store.update_job(job_id, status="repaired", output_path=str(out_path), output_sha256=receipt["output_sha256"])
    return pdf, receipt


def delivery(job_id: str, receipt: Dict[str, Any], base: str = BASE_URL) -> Dict[str, Any]:
    return {"job_id": job_id, "download_url": f"{base}/v1/jobs/{job_id}/cover.pdf",
            "output_sha256": receipt.get("output_sha256"), "output_bytes": receipt.get("output_bytes"),
            "verification": receipt.get("verification"), "layout": receipt.get("layout"),
            "warnings": receipt.get("warnings", []),
            "next": "Upload the PDF in KDP > Paperback Content > Cover > Upload a cover you already have, then "
                    "launch the previewer and approve."}


def pay_and_repair(store: billing.Store, job_id: str, order_id: Optional[str], base_tx: Optional[str],
                   solana_sig: Optional[str], verifier=None) -> Dict[str, Any]:
    job, report = job_report(store, job_id)
    if job["kind"] != "cover":
        raise billing.BillingError("Not a cover job", 400)
    if not report.get("fixable"):
        raise billing.BillingError("Not repairable: " + " ".join(report.get("refusal_reasons", [])), 422)
    if not report.get("fix_needed", True):
        raise billing.BillingError("This cover already matches KDP; nothing to repair.", 409)
    stale = ce.stored_report_refusals(report)
    if stale and not job["paid_via"]:
        raise billing.BillingError("Not repairable: " + " ".join(stale), 422)
    paid = None
    if job["paid_via"]:
        paid = {"rail": job["paid_via"], "already_paid": True}
    elif order_id or base_tx or solana_sig:
        if not job["source_path"] or not Path(job["source_path"]).is_file():
            raise billing.BillingError("The source upload has passed its retention window. Inspect the cover again (free).", 410)
        bound = store.one("SELECT order_id FROM orders WHERE job_id=? AND plan='single_cover' AND status='paid' "
                          "ORDER BY paid_at LIMIT 1", (job_id,))
        if bound:  # a paid $15 order already covers this job: deliver through it, never charge twice
            order_id, base_tx, solana_sig = bound["order_id"], None, None
        token = billing.claim_job(store, job_id, "order" if order_id else "x402", order_id)
        try:
            job = store.job(job_id)
            if job["paid_via"]:
                paid = {"rail": job["paid_via"], "already_paid": True}
            elif order_id:
                paid = {"rail": "order", **billing.redeem_cover_credit(store, order_id, job_id)}
            else:
                paid = billing.verify_x402(store, "cover_repair", base_tx, solana_sig, job_id, verifier)
                store.update_job(job_id, paid_via="x402")
        finally:
            billing.release_job_claim(store, job_id, token)
    if paid is None:
        challenge = billing.x402_challenge(BASE_URL, f"/v1/covers/{job_id}/repair",
                                           "One KDP print-ready paperback cover PDF repair", "Payment required to repair")
        raise billing.BillingError("Payment required", 402, {"x402": challenge, "offer": cover_offer(report, job_id)})
    pdf, receipt = repair_job(store, job_id)
    return {"paid": paid, **delivery(job_id, receipt)}


def order_view(client: billing.StripeClient, store: billing.Store, order_id: str) -> Dict[str, Any]:
    """Order status plus every deliverable; repairs a bound single-cover job on first paid view (lossless)."""
    order = billing.sync_order(client, store, order_id)
    delivery_error = None
    if order["status"] == "paid" and order["plan"] == "single_cover" and order["job_id"]:
        try:
            billing.redeem_cover_credit(store, order_id, order["job_id"])
            order = billing.get_order(store, order_id)
        except billing.BillingError as exc:
            delivery_error = str(exc)
    out = billing.public_order(order)
    out["order_url"] = f"{BASE_URL}/order/{order_id}"
    if delivery_error:
        out["delivery_error"] = delivery_error
    bound_job = order["job_id"] if order["plan"] == "single_cover" else None
    jobs = store.all("SELECT job_id, kind, status, source_name, output_sha256 FROM jobs WHERE order_id=? "
                     "OR (job_id=? AND paid_via IS NOT NULL) ORDER BY created_at", (order_id, bound_job))
    deliveries = []
    for j in jobs:
        if j["kind"] != "cover" or order["status"] != "paid":
            continue
        try:
            _, receipt = repair_job(store, j["job_id"])
            deliveries.append({**delivery(j["job_id"], receipt), "source_name": j["source_name"]})
        except Exception as exc:  # report, never lose the order view
            deliveries.append({"job_id": j["job_id"], "error": str(exc)})
    out["deliveries"] = deliveries
    if order["plan"] == "ads_pro_monthly":
        out["ads_pro_active"] = order["status"] == "paid"
        out["how_to_use"] = "Send header X-Order-Id with POST /v1/ads/analyze, or pass order_id to the MCP tool."
    if order["plan"] == "single_ads_sheet" and order["status"] == "paid" and order["job_id"]:
        aj = store.job(order["job_id"])
        if aj and aj["kind"] == "ads":
            if not aj["paid_via"]:
                store.update_job(aj["job_id"], status="delivered", paid_via="order:" + order_id, order_id=order_id)
                store.execute("UPDATE orders SET credits_used=1, updated_at=strftime('%s','now') WHERE order_id=? AND credits_used=0", (order_id,))
            out["ads_delivery"] = {
                "job_id": aj["job_id"],
                "bulk_csv_url": f"{BASE_URL}/v1/ads/{aj['job_id']}/bulk.csv",
                "review_csv_url": f"{BASE_URL}/v1/ads/{aj['job_id']}/review.csv",
            }
    return out


def run_ads(store: billing.Store, report_bytes: bytes, filename: str, options: Dict[str, Any], visitor: str,
            order_id: Optional[str], base_tx: Optional[str], solana_sig: Optional[str], verifier=None,
            allow_free: bool = True) -> Dict[str, Any]:
    result = ads.analyze(report_bytes, filename, options.get("target_acos"), options.get("min_clicks", 10),
                         options.get("min_orders_graduate", 2), options.get("bulk_bytes"), options.get("bulk_filename", ""),
                         options.get("graduate_campaign_id") or "", options.get("graduate_ad_group_id") or "",
                         options.get("list_price"), options.get("royalty_per_sale"), options.get("printing_cost"),
                         options.get("royalty_rate"))
    access = None
    if order_id:
        if billing.ads_pro_active(store, order_id):
            access = {"rail": "ads_pro_monthly", "order_id": order_id}
        else:
            ord_row = store.one("SELECT * FROM orders WHERE order_id=?", (order_id,))
            if ord_row and ord_row["plan"] == "single_ads_sheet" and ord_row["status"] == "paid" and int(ord_row["credits_total"]) > int(ord_row["credits_used"]):
                cur_c = store.execute("UPDATE orders SET credits_used=credits_used+1, updated_at=strftime('%s','now') WHERE order_id=? AND credits_used < credits_total", (order_id,))
                if cur_c.rowcount == 1:
                    access = {"rail": "single_ads_sheet", "order_id": order_id}
            if not access:
                raise billing.BillingError("This order key does not have an active Ads Pro subscription or unused bulk-sheet credit", 402)
    elif base_tx or solana_sig:
        access = billing.verify_x402(store, "ads_bulksheet", base_tx, solana_sig, None, verifier)
    job_id = store.new_job("ads", {k: v for k, v in options.items() if k not in ("bulk_bytes",) and isinstance(v, (str, int, float))},
                           filename, hashlib.sha256(report_bytes).hexdigest())
    if access:
        folder = store.job_dir(job_id)
        (folder / "amazon-ads-bulk-upload.csv").write_text(result["bulk_csv"], encoding="utf-8")
        (folder / "needs-ids-review.csv").write_text(result["review_csv"], encoding="utf-8")
        store.update_job(job_id, status="delivered", paid_via=access["rail"],
                         report_json=json.dumps(result["summary"], sort_keys=True),
                         output_path=str(folder / "amazon-ads-bulk-upload.csv"),
                         output_sha256=hashlib.sha256(result["bulk_csv"].encode()).hexdigest())
        return {"tier": "paid", "access": access, "job_id": job_id, **result,
                "bulk_csv_url": f"{BASE_URL}/v1/ads/{job_id}/bulk.csv",
                "review_csv_url": f"{BASE_URL}/v1/ads/{job_id}/review.csv"}
    if allow_free and billing.claim_free(store, visitor, "ads_summary"):
        folder = store.job_dir(job_id)
        (folder / "amazon-ads-bulk-upload.csv").write_text(result["bulk_csv"], encoding="utf-8")
        (folder / "needs-ids-review.csv").write_text(result["review_csv"], encoding="utf-8")
        store.update_job(job_id, status="free_summary", paid_via=None,
                         report_json=json.dumps(result["summary"], sort_keys=True),
                         output_path=str(folder / "amazon-ads-bulk-upload.csv"),
                         output_sha256=hashlib.sha256(result["bulk_csv"].encode()).hexdigest())
        return {"tier": "free", "job_id": job_id, "summary": ads.free_summary(result),
                "upgrade": {"single_ads_sheet": "$9 one-time download", "ads_pro_monthly": "$29/mo unlimited",
                            "x402": f"{billing.X402_PRICE_USDC} USDC per bulk sheet",
                            "checkout": f"{BASE_URL}/v1/checkout"},
                "note": "This is your free bleeder summary. Unlock this upload-ready bulk sheet for $9 one-time, $29/mo unlimited Pro, or x402."}
    store.update_job(job_id, status="payment_required")
    challenge = billing.x402_challenge(BASE_URL, "/v1/ads/analyze", "One upload-ready Amazon Ads bulk sheet",
                                       "Free summary already used on this network")
    raise billing.BillingError("Payment required: the free bleeder summary has been used", 402,
                               {"x402": challenge, "summary_preview": {"counts": result["summary"]["counts"],
                                                                        "wasted_spend": result["summary"]["wasted_spend"]}})


def b64decode(value: Any, name: str, limit: int) -> bytes:
    if not isinstance(value, str) or not value.strip():
        raise ce.CoverError(f"{name} must be a base64 string")
    text = value.strip()
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    if len(text) > limit * 4 // 3 + 16:
        raise ce.CoverError(f"{name} is larger than {limit // (1024 * 1024)} MB", 413)
    try:
        return base64.b64decode(text, validate=False)
    except (ValueError, TypeError):
        raise ce.CoverError(f"{name} is not valid base64") from None
