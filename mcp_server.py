"""MCP 2025-06-18 Streamable HTTP server (JSON response mode) for KDP CoverFix.

POST /mcp takes one JSON-RPC 2.0 message per request. Requests get a JSON response; notifications and client
responses get an empty 202. GET /mcp returns 405 (no server-initiated stream). Every tool declares annotations,
an inputSchema and an outputSchema, and returns structuredContent plus a JSON text block.
"""
from __future__ import annotations

import base64
import json
from typing import Any, Callable, Dict, Optional, Tuple

import amazon_bulksheet as ads
import billing
import cover_engine as ce
import service

PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "kdp-coverfix", "title": "KDP CoverFix and Amazon Ads Preflight", "version": service.VERSION}
INSTRUCTIONS = (
    "KDP CoverFix checks Amazon KDP paperback covers and Amazon Ads search-term reports. "
    "1) calculate_kdp_cover_dimensions: exact full-wrap size, spine width, bleed, safe zones and barcode box for a trim "
    "size, page count and paper type (free). "
    "2) inspect_kdp_cover_pdf: send a cover PDF, PNG or JPG as base64 with the book specs; returns width, height and "
    "spine deltas in inches, millimeters and points, effective DPI, safe-zone text issues and a fixable verdict (free). "
    "3) repair_kdp_cover_pdf: returns the corrected print-ready PDF as base64; needs an order_id (cover pack) or an x402 "
    "payment of 0.25 USDC on Base or Solana. For a $15 single-cover order pass its job_id with the order_id. Covers under 200 DPI or needing more than 12% stretch are refused, never sold. "
    "4) generate_amazon_ads_bulksheet: send the seller's own exported Search Term Report (CSV, TSV or XLSX as text or "
    "base64); returns wasted-spend negatives, bid cuts and exact-match graduations as an Amazon Ads bulk CSV. The first "
    "call per network gets a free summary; the CSV needs an Ads Pro order_id or 0.25 USDC x402. "
    "This server never logs in to Amazon and never scrapes: the seller reviews and uploads every file. "
    "Read kdp://formulas for the math."
)

_MEASURE = {"type": "object", "description": "One length in inches, millimeters and points.",
            "properties": {"in": {"type": "number", "description": "Inches."}, "mm": {"type": "number", "description": "Millimeters."},
                           "pt": {"type": "number", "description": "PostScript points (72 per inch)."}},
            "required": ["in", "mm", "pt"]}
_COVER_SPEC_PROPS = {
    "trim_w": {"type": "number", "minimum": 4, "maximum": 8.5, "description": "Trim width in inches, for example 6."},
    "trim_h": {"type": "number", "minimum": 6, "maximum": 11.69, "description": "Trim height in inches, for example 9."},
    "page_count": {"type": "integer", "minimum": 24, "maximum": 828, "description": "Interior page count exactly as KDP reports it."},
    "paper_type": {"type": "string", "enum": list(ce.PAPER_THICKNESS_IN), "default": "white",
                   "description": "Interior ink and paper: white, cream, color_standard or color_premium."},
}
_FILE_PROPS = {
    "file_base64": {"type": "string", "description": "The cover file (PDF, PNG or JPG) as base64 or a data: URI. Max 60 MB."},
    "filename": {"type": "string", "description": "Original file name, used only for labels."},
    "source_has_bleed": {"type": "boolean", "description": "Optional override: whether the file already includes 0.125 in bleed."},
    "source_page_count": {"type": "integer", "description": "Optional: the page count the cover was originally designed for."},
    "source_paper_type": {"type": "string", "enum": list(ce.PAPER_THICKNESS_IN), "description": "Optional: paper the cover was designed for."},
}
_DIMENSIONS_OUT = {
    "type": "object", "description": "KDP paperback full-wrap geometry.",
    "properties": {
        "trim_w_in": {"type": "number", "description": "Trim width in inches."},
        "trim_h_in": {"type": "number", "description": "Trim height in inches."},
        "page_count": {"type": "integer", "description": "Interior page count."},
        "paper_type": {"type": "string", "description": "Normalized paper type."},
        "paper_thickness_in": {"type": "number", "description": "Per-page thickness used for the spine."},
        "spine_width": _MEASURE, "full_width": _MEASURE, "full_height": _MEASURE,
        "mediabox_pt": {"type": "array", "items": {"type": "number"}, "description": "Exact PDF MediaBox [0 0 w h] in points."},
        "pixels_at_300_dpi": {"type": "array", "items": {"type": "integer"}, "description": "Canvas size for 300 DPI artwork."},
        "spine_text_allowed": {"type": "boolean", "description": "KDP allows spine text from 80 pages."},
        "guides_in": {"type": "object", "description": "Trim, panel, safe, spine and barcode rectangles in inches (origin bottom-left)."},
        "formula": {"type": "object", "description": "The arithmetic, spelled out."},
        "warnings": {"type": "array", "items": {"type": "string"}, "description": "Page-count or spine-text warnings."},
    },
    "required": ["spine_width", "full_width", "full_height", "mediabox_pt", "guides_in"],
}
_INSPECT_OUT = {
    "type": "object", "description": "Cover inspection verdict.",
    "properties": {
        "status": {"type": "string", "enum": ["pass", "fixable", "refused"], "description": "pass: matches KDP; fixable: we can repair; refused: eligibility gate failed."},
        "matches_kdp": {"type": "boolean", "description": "File size equals the KDP size within 0.5 pt."},
        "fixable": {"type": "boolean", "description": "False when resolution < 200 DPI or panel distortion > 12%."},
        "fix_needed": {"type": "boolean", "description": "True when the size, spine or bleed is wrong."},
        "refusal_reasons": {"type": "array", "items": {"type": "string"}, "description": "Why a repair is not sold."},
        "delta": {"type": "object", "description": "Width and height deltas (file minus KDP) in in, mm and pt."},
        "spine": {"type": "object", "description": "Spine width in the file vs KDP and fold-line shifts."},
        "dpi": {"type": "object", "description": "Effective DPI at the printed size (null effective means vector)."},
        "safe_zone": {"type": "object", "description": "Text placement issues found in vector PDFs."},
        "checks": {"type": "array", "items": {"type": "object"}, "description": "Each check with pass, warn or fail."},
        "warnings": {"type": "array", "items": {"type": "string"}, "description": "Non-blocking warnings."},
        "expected": _DIMENSIONS_OUT,
        "overlay_svg": {"type": "string", "description": "SVG blueprint: KDP bleed, trim, safe, spine and barcode vs your file."},
    },
    "required": ["status", "matches_kdp", "fixable", "fix_needed", "delta", "checks"],
}
_PAYMENT_PROPS = {
    "order_id": {"type": "string", "description": "Order key from a paid cover pack or Ads Pro subscription (ord_...)."},
    "x402_base_tx_hash": {"type": "string", "description": "Base mainnet USDC transfer hash paying 0.25 USDC to the payTo wallet."},
    "x402_solana_signature": {"type": "string", "description": "Solana USDC transfer signature paying 0.25 USDC to the payTo wallet."},
}
TOOLS = [
    {
        "name": "calculate_kdp_cover_dimensions",
        "title": "Calculate KDP paperback cover dimensions",
        "description": "Exact KDP paperback full-wrap cover size: spine = pages x paper thickness, width = 2 x trim + "
                       "spine + 0.25 in bleed, height = trim + 0.25 in. Returns inches, mm, points, guides and an SVG template.",
        "inputSchema": {"type": "object", "properties": {**_COVER_SPEC_PROPS,
                                                         "include_svg": {"type": "boolean", "default": False, "description": "Also return the SVG template."}},
                        "required": ["trim_w", "trim_h", "page_count"], "additionalProperties": False},
        "outputSchema": _DIMENSIONS_OUT,
        "annotations": {"title": "KDP cover calculator", "readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": False},
    },
    {
        "name": "inspect_kdp_cover_pdf",
        "title": "Inspect a KDP paperback cover file",
        "description": "Reads a cover PDF (MediaBox, CropBox, rotation, placed image DPI, text positions) or PNG/JPG "
                       "(pixels and DPI) and compares it with the KDP template for the given book. Free and stateless.",
        "inputSchema": {"type": "object", "properties": {**_FILE_PROPS, **_COVER_SPEC_PROPS,
                                                         "include_svg": {"type": "boolean", "default": True, "description": "Return the SVG overlay."}},
                        "required": ["file_base64", "trim_w", "trim_h", "page_count"], "additionalProperties": False},
        "outputSchema": _INSPECT_OUT,
        "annotations": {"title": "Inspect KDP cover", "readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": False},
    },
    {
        "name": "repair_kdp_cover_pdf",
        "title": "Repair a KDP paperback cover (paid)",
        "description": "Deterministically rebuilds the cover at the exact KDP MediaBox: panels re-anchored to the folds, "
                       "spine re-centred, missing bleed mirrored. Vector PDFs stay vector. Needs order_id or x402 (0.25 USDC). "
                       "Pass job_id (from POST /v1/covers/inspect or a $15 single-cover order) to repair or re-download "
                       "that stored job instead of uploading the file again.",
        "inputSchema": {"type": "object", "properties": {
            **_FILE_PROPS, **_COVER_SPEC_PROPS, **_PAYMENT_PROPS,
            "job_id": {"type": "string", "description": "Existing inspected cover job (job_...). Replaces file_base64 and "
                                                        "the cover spec; required for a $15 single-cover order key."}},
            "anyOf": [{"required": ["job_id"]}, {"required": ["file_base64", "trim_w", "trim_h", "page_count"]}],
            "additionalProperties": False},
        "outputSchema": {"type": "object", "description": "Repaired cover delivery.", "properties": {
            "pdf_base64": {"type": "string", "description": "The print-ready PDF, base64."},
            "download_url": {"type": "string", "description": "Re-download URL (job id is the bearer key)."},
            "job_id": {"type": "string", "description": "Job id for redelivery."},
            "output_sha256": {"type": "string", "description": "SHA-256 of the PDF bytes."},
            "verification": {"type": "object", "description": "Re-opened MediaBox proof."},
            "warnings": {"type": "array", "items": {"type": "string"}, "description": "Things to eyeball in the KDP previewer."},
            "paid": {"type": "object", "description": "Payment rail used."}},
            "required": ["pdf_base64", "job_id", "output_sha256", "verification"]},
        "annotations": {"title": "Repair KDP cover", "readOnlyHint": False, "destructiveHint": False,
                        "idempotentHint": False, "openWorldHint": True},
    },
    {
        "name": "generate_amazon_ads_bulksheet",
        "title": "Generate an Amazon Ads bulk sheet from a Search Term Report",
        "description": "Parses the seller's exported Sponsored Products Search Term Report and finds zero-order wasted "
                       "spend (clicks >= min_clicks, 0 orders), ACOS bleeders above target and exact-match graduation "
                       "winners. Returns bulksheets 2.0 rows for the seller to review and upload. No Amazon login, no scraping.",
        "inputSchema": {"type": "object", "properties": {
            "report_csv": {"type": "string", "description": "Search Term Report as CSV or TSV text."},
            "report_base64": {"type": "string", "description": "Search Term Report file (CSV, TSV or XLSX) as base64."},
            "bulk_file_base64": {"type": "string", "description": "Optional bulk file export (CSV or XLSX) to fill Campaign, Ad Group and Keyword IDs and current bids."},
            "target_acos": {"type": "number", "description": "Target ACOS as a percent (30) or fraction (0.3). Defaults to break-even or 30%."},
            "min_clicks": {"type": "integer", "default": 10, "description": "Clicks with zero orders before a term is negated."},
            "min_orders_graduate": {"type": "integer", "default": 2, "description": "Orders needed to graduate a term to exact match."},
            "graduate_campaign_id": {"type": "string", "description": "Destination campaign id for graduated exact keywords."},
            "graduate_ad_group_id": {"type": "string", "description": "Destination ad group id for graduated exact keywords."},
            "list_price": {"type": "number", "description": "Book list price, for break-even ACOS."},
            "royalty_per_sale": {"type": "number", "description": "Royalty per sale from the KDP pricing page."},
            **_PAYMENT_PROPS},
            "additionalProperties": False},
        "outputSchema": {"type": "object", "description": "Analysis result.", "properties": {
            "tier": {"type": "string", "enum": ["free", "paid", "payment_required"], "description": "What this call returned."},
            "summary": {"type": "object", "description": "Totals, counts, wasted spend, target ACOS."},
            "flags": {"type": "object", "description": "Wasted, KENP-protected, bleeders, zero-order keywords, graduates (paid)."},
            "bulk_csv": {"type": "string", "description": "Upload-ready Amazon Ads bulk CSV (paid)."},
            "review_csv": {"type": "string", "description": "Rows that still need IDs (paid)."},
            "x402": {"type": "object", "description": "Payment challenge when payment is required."}},
            "required": ["tier", "summary"]},
        "annotations": {"title": "Amazon Ads bulk sheet", "readOnlyHint": True, "destructiveHint": False,
                        "idempotentHint": True, "openWorldHint": False},
    },
]
_TOOL_NAMES = {t["name"] for t in TOOLS}

PROMPTS = [
    {"name": "fix_rejected_kdp_cover", "title": "Fix a cover KDP rejected",
     "description": "Walk an author from a KDP cover rejection to a print-ready PDF.",
     "arguments": [{"name": "rejection_message", "description": "The KDP rejection text.", "required": False},
                   {"name": "trim_size", "description": "Trim size such as 6x9.", "required": True},
                   {"name": "page_count", "description": "Interior page count.", "required": True}]},
    {"name": "cut_wasted_ad_spend", "title": "Cut wasted Amazon Ads spend",
     "description": "Turn an exported Search Term Report into negatives, bid cuts and graduations.",
     "arguments": [{"name": "target_acos", "description": "Target ACOS percent.", "required": False}]},
]
RESOURCES = [
    {"uri": "kdp://formulas", "name": "kdp-cover-formulas", "title": "KDP paperback cover formulas",
     "description": "Spine, bleed, safe zone and barcode math used by every tool.", "mimeType": "text/markdown"},
    {"uri": "kdp://paper-types", "name": "kdp-paper-types", "title": "KDP paper thickness table",
     "description": "Per-page thickness for each ink and paper option.", "mimeType": "application/json"},
    {"uri": "kdp://bulksheet-columns", "name": "amazon-bulksheet-columns", "title": "Bulk sheet columns",
     "description": "Columns of the generated Sponsored Products bulk CSV and the rules behind each row.", "mimeType": "text/markdown"},
]


def formulas_markdown() -> str:
    rows = "\n".join(f"| {k} | {ce.PAPER_LABELS[k]} | {v} in |" for k, v in ce.PAPER_THICKNESS_IN.items())
    return (
        "# KDP paperback cover formulas\n\n"
        "- spine width = page_count x paper thickness\n"
        "- full width = (2 x trim width) + spine width + 0.25 in (0.125 in bleed left and right)\n"
        "- full height = trim height + 0.25 in (0.125 in bleed top and bottom)\n"
        "- PDF MediaBox = [0 0 full_width x 72, full_height x 72] points (72 pt = 1 in)\n"
        "- safe zone: keep text 0.125 in inside the trim and the folds\n"
        "- spine text: 0.0625 in from each fold; only for books with 80 pages or more\n"
        "- barcode area: 2.0 x 1.2 in, bottom-right of the back cover, 0.25 in from the spine and bottom trim\n"
        f"- eligibility gate: refuse repair under {int(ce.MIN_FIX_DPI)} DPI effective or over {int(ce.MAX_DISTORTION_PCT)}% panel distortion\n\n"
        "| paper_type | KDP option | thickness per page |\n|---|---|---|\n" + rows + "\n"
    )


def bulksheet_markdown() -> str:
    return (
        "# Generated bulk sheet\n\nColumns (Sponsored Products, bulksheets 2.0): " + ", ".join(ads.BULK_COLUMNS) + "\n\n"
        "- Negative keyword / Create / negativeExact: search terms with clicks >= min_clicks and 0 orders and no KENP reads\n"
        "- Negative product targeting / Create / asin=\"B0...\": the same rule for ASIN search terms\n"
        "- Keyword or Product targeting / Update / Bid: ACOS above target (bid x target/ACOS, between 0.50x and 0.95x), "
        "or 2 x min_clicks with 0 orders (bid x 0.50); minimum bid 0.02\n"
        "- Keyword / Create / exact plus Negative keyword in the source ad group: graduation winners from broad, phrase or auto\n"
        "- Rows without Campaign, Ad Group or Keyword IDs go to review_csv; add the bulk file export to fill them\n"
    )


def _result(payload: Dict[str, Any], is_error: bool = False) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=True)[:200000]}],
            "structuredContent": payload, "isError": is_error}


def _tool_error(message: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = {"error": message, **(extra or {})}
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=True)}], "isError": True}


def call_tool(store: billing.Store, name: str, args: Dict[str, Any], visitor: str, verifier: Optional[Callable] = None) -> Dict[str, Any]:
    if not isinstance(args, dict):
        return _tool_error("arguments must be an object")
    try:
        if name == "calculate_kdp_cover_dimensions":
            dims = ce.compute_dimensions(args.get("trim_w"), args.get("trim_h"), args.get("page_count"),
                                         args.get("paper_type", "white"))
            if args.get("include_svg"):
                dims = {**dims, "template_svg": ce.blueprint_svg(dims)}
            return _result(dims)
        if name == "inspect_kdp_cover_pdf":
            data = service.b64decode(args.get("file_base64"), "file_base64", ce.MAX_UPLOAD_BYTES)
            report = ce.inspect_cover(data, args.get("filename") or "cover", args.get("trim_w"), args.get("trim_h"),
                                      args.get("page_count"), args.get("paper_type", "white"), args.get("source_has_bleed"),
                                      args.get("source_page_count"), args.get("source_paper_type"),
                                      include_svg=args.get("include_svg", True) is not False)
            return _result(report)
        if name == "repair_kdp_cover_pdf":
            if args.get("job_id"):
                job_id = str(args["job_id"])
                job_row, report = service.job_report(store, job_id)
                if job_row["kind"] != "cover":
                    return _tool_error("job_id is not a cover job", {"job_id": job_id})
                status = report.get("status")
                offer = service.cover_offer(report, job_id) if report else None
            else:
                data = service.b64decode(args.get("file_base64"), "file_base64", ce.MAX_UPLOAD_BYTES)
                params = {k: args.get(k) for k in service.COVER_PARAM_KEYS}
                report = service.inspect_and_store(store, data, args.get("filename") or "cover", params)
                job_id, status, offer = report["job_id"], report["status"], report["offer"]
            if not report.get("fixable") or not report.get("fix_needed", True):
                return _tool_error("No paid repair for this cover", {"status": status, "job_id": job_id, "offer": offer})
            out = service.pay_and_repair(store, job_id, args.get("order_id"), args.get("x402_base_tx_hash"),
                                         args.get("x402_solana_signature"), verifier)
            pdf, _ = service.repair_job(store, job_id)
            return _result({**out, "pdf_base64": base64.b64encode(pdf).decode()})
        if name == "generate_amazon_ads_bulksheet":
            if args.get("report_base64"):
                data = service.b64decode(args["report_base64"], "report_base64", ads.MAX_INPUT_BYTES)
            elif isinstance(args.get("report_csv"), str) and args["report_csv"].strip():
                data = args["report_csv"].encode("utf-8")
            else:
                return _tool_error("Send report_csv (text) or report_base64 (file)")
            options = {k: args.get(k) for k in ("target_acos", "min_clicks", "min_orders_graduate", "graduate_campaign_id",
                                                "graduate_ad_group_id", "list_price", "royalty_per_sale") if args.get(k) is not None}
            if args.get("bulk_file_base64"):
                options["bulk_bytes"] = service.b64decode(args["bulk_file_base64"], "bulk_file_base64", ads.MAX_INPUT_BYTES)
            try:
                out = service.run_ads(store, data, "report", options, visitor, args.get("order_id"),
                                      args.get("x402_base_tx_hash"), args.get("x402_solana_signature"), verifier)
            except billing.BillingError as exc:
                if exc.status == 402:
                    return _result({"tier": "payment_required", "summary": exc.extra.get("summary_preview", {}),
                                    "x402": exc.extra.get("x402"), "message": str(exc)})
                raise
            if out["tier"] == "free":
                return _result({"tier": "free", "summary": out["summary"], "upgrade": out["upgrade"]})
            return _result({k: out[k] for k in ("tier", "summary", "flags", "bulk_csv", "review_csv", "job_id",
                                                 "bulk_csv_url", "instructions")})
        return _tool_error(f"Unknown tool: {name}")
    except (ce.CoverError, ads.AdsError) as exc:
        return _tool_error(str(exc))
    except billing.BillingError as exc:
        return _tool_error(str(exc), {k: v for k, v in exc.extra.items() if k in ("x402", "offer")})


def _rpc_error(mid: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def handle(store: billing.Store, message: Any, visitor: str, verifier: Optional[Callable] = None
           ) -> Tuple[int, Optional[Dict[str, Any]]]:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return 400, _rpc_error(None, -32600, "Invalid Request: expected one JSON-RPC 2.0 object")
    method = message.get("method")
    mid = message.get("id")
    if method is None:  # a client response
        return 202, None
    if "id" not in message:  # notification
        return 202, None
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return 200, _rpc_error(mid, -32602, "params must be an object")
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_VERSIONS else PROTOCOL_VERSION
        return 200, {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}, "prompts": {"listChanged": False},
                             "resources": {"listChanged": False, "subscribe": False}, "logging": {}},
            "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS}}
    if method == "ping":
        return 200, {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return 200, {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        if name not in _TOOL_NAMES:
            return 200, _rpc_error(mid, -32602, f"Unknown tool: {name}")
        return 200, {"jsonrpc": "2.0", "id": mid, "result": call_tool(store, name, params.get("arguments") or {}, visitor, verifier)}
    if method == "prompts/list":
        return 200, {"jsonrpc": "2.0", "id": mid, "result": {"prompts": PROMPTS}}
    if method == "prompts/get":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "fix_rejected_kdp_cover":
            text = (f"My KDP paperback cover was rejected{': ' + str(args.get('rejection_message')) if args.get('rejection_message') else ''}. "
                    f"Trim size {args.get('trim_size', '6x9')}, {args.get('page_count', '?')} pages. First call "
                    "calculate_kdp_cover_dimensions, then inspect_kdp_cover_pdf with my file, explain every failed check "
                    "in plain words, and only offer repair_kdp_cover_pdf if the verdict is fixable.")
        elif name == "cut_wasted_ad_spend":
            text = (f"Here is my exported Sponsored Products Search Term Report. Target ACOS {args.get('target_acos', '30')}%. "
                    "Call generate_amazon_ads_bulksheet, list the wasted-spend terms, bleeders and graduation winners, and "
                    "remind me to review the CSV before I upload it in Bulk operations.")
        else:
            return 200, _rpc_error(mid, -32602, f"Unknown prompt: {name}")
        return 200, {"jsonrpc": "2.0", "id": mid, "result": {"description": name, "messages": [
            {"role": "user", "content": {"type": "text", "text": text}}]}}
    if method == "resources/list":
        return 200, {"jsonrpc": "2.0", "id": mid, "result": {"resources": RESOURCES}}
    if method == "resources/templates/list":
        return 200, {"jsonrpc": "2.0", "id": mid, "result": {"resourceTemplates": []}}
    if method == "resources/read":
        uri = params.get("uri")
        if uri == "kdp://formulas":
            body, mime = formulas_markdown(), "text/markdown"
        elif uri == "kdp://paper-types":
            body = json.dumps({k: {"thickness_in": v, "label": ce.PAPER_LABELS[k]} for k, v in ce.PAPER_THICKNESS_IN.items()})
            mime = "application/json"
        elif uri == "kdp://bulksheet-columns":
            body, mime = bulksheet_markdown(), "text/markdown"
        else:
            return 200, _rpc_error(mid, -32002, f"Resource not found: {uri}")
        return 200, {"jsonrpc": "2.0", "id": mid, "result": {"contents": [{"uri": uri, "mimeType": mime, "text": body}]}}
    if method == "logging/setLevel":
        return 200, {"jsonrpc": "2.0", "id": mid, "result": {}}
    return 200, _rpc_error(mid, -32601, f"Method not found: {method}")


def server_card(base: str) -> Dict[str, Any]:
    return {
        "name": SERVER_INFO["name"], "title": SERVER_INFO["title"], "version": SERVER_INFO["version"],
        "description": "KDP paperback cover calculator, inspector and repair plus an Amazon Ads bulk-sheet optimizer "
                       "that works from the seller's own exported reports.",
        "protocolVersion": PROTOCOL_VERSION,
        "transport": {"type": "streamable-http", "url": f"{base}/mcp"},
        "endpoints": {"mcp": f"{base}/mcp", "openapi": f"{base}/openapi.json", "llms": f"{base}/llms.txt"},
        "tools": [{"name": t["name"], "title": t["title"], "description": t["description"],
                   "readOnlyHint": t["annotations"]["readOnlyHint"]} for t in TOOLS],
        "prompts": [p["name"] for p in PROMPTS], "resources": [r["uri"] for r in RESOURCES],
        "pricing": {"free": ["calculate_kdp_cover_dimensions", "inspect_kdp_cover_pdf", "1 ads bleeder summary"],
                    "x402_usdc_per_call": billing.X402_PRICE_USDC,
                    "plans": {k: v["label"] for k, v in billing.PLANS.items()}},
        "publisher": {"name": "Play Rockets LLC", "url": "https://www.playrockets.com/"},
    }
