# KDP CoverFix & Amazon Ads Bulk-Sheet MCP (`kdp-cover-preflight`)

Deterministic Amazon KDP paperback cover PDF spine/bleed dimension calculator, visual trim/barcode inspector, and zero-scraping Amazon Sponsored Products Bulksheets 2.0 optimizer (HTTP + MCP `2025-06-18`).

- **Live Hosted Studio & PDF Auto-Repair:** https://coverfix.agentcartfix.com
- **Interactive GitHub Pages Spine & Bleed Calculator:** https://eugene9d.github.io/kdp-cover-preflight/
- **Remote Streamable-HTTP MCP Endpoint:** `https://coverfix.agentcartfix.com/mcp`
- **Agent Manual (`llms.txt`):** https://coverfix.agentcartfix.com/llms.txt

## Why This Exists

1. **Exact KDP Paperback Cover Rejection Math:** KDP rejects paperback cover PDFs when total width `(2 * trim_w) + (page_count * paper_thickness) + 0.25"` or height `trim_h + 0.25"` drifts by even `0.015"` after manuscript page-count edits, or when text intrudes into the `0.0625"` spine margin, `0.125"` trim safe zone, or `2.0" x 1.2"` back-cover barcode reserve.
2. **Zero-Scraping Amazon Ads Bulk-Sheet Workflow:** Processes seller-exported Sponsored Products Search Term Reports (`.csv`, `.tsv`, `.xlsx`) locally/deterministically (KENP-read aware!) and emits ready-to-upload **Amazon Ads Bulksheets 2.0** CSVs (negative exact terms, ACOS bid clamps, exact-match graduations) with zero browser automation or credentials.

## Connect via Claude Code / Cursor / MCP (`2025-06-18`)

```json
{
  "mcpServers": {
    "kdp-coverfix": {
      "type": "http",
      "url": "https://coverfix.agentcartfix.com/mcp"
    }
  }
}
```

### Exposed MCP Tools
- `calculate_kdp_cover_dimensions` (read-only): Exact KDP full cover width/height, spine width, fold coordinates, and barcode reserve box in inches, millimeters, and PDF points (`72 pt/in`).
- `inspect_kdp_cover_pdf` (read-only): Inspects PDF MediaBox/CropBox/CTM effective DPI and returns pass/fail diagnostics + SVG blueprint overlay.
- `repair_kdp_cover_pdf`: Vector Form XObject panel & spine re-anchoring (`$15` Stripe Checkout or `0.25 USDC` `x402`; refuses `<200 DPI` or `>12%` distortion).
- `generate_amazon_ads_bulksheet`: Converts Sponsored Products Search Term Report rows into a reviewable Amazon Ads Bulksheets 2.0 CSV.

## Run Tests Locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest httpx
.venv/bin/pytest -q
```

Built by **Play Rockets LLC** (San Francisco, CA).
