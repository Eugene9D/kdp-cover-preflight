"""Curated exact-error and KDP paperback trim/page-count landing pages for high-intent search buyers."""
from __future__ import annotations

from typing import Any, Dict, List, Optional
import cover_engine as ce

EXACT_GUIDES: List[Dict[str, Any]] = [
    {
        "path": "/kdp-expected-cover-size-error",
        "title": "Fix KDP Error: Your Expected Cover Size Is XxY But Submitted File Size Is...",
        "h1": "Your expected cover size is...<br>Fix KDP size rejections.",
        "verbatim": "Your expected cover size is 12.790 x 9.250 inches, but your submitted file size is 12.000 x 9.000 inches.",
        "why": "Amazon KDP computes full-wrap width as (2 x trim width) + (page count x paper thickness) + 0.25 in bleed, and height as trim height + 0.25 in bleed. Exporting from Canva, InDesign or Affinity at trim size omits the 0.125 in outer bleed or uses the wrong paper multiplier.",
        "fix_steps": [
            "Select your exact trim size, final interior page count, and ink/paper stock in the free calculator below.",
            "Upload your rejected PDF (or click Try sample rejected cover) to inspect the exact MediaBox delta in inches, mm and points.",
            "Download the free SVG template to resize manually, or click Repair this cover ($15) for an instant deterministic vector-preserving PDF fix.",
        ],
        "trim": "6x9", "pages": 240, "paper": "white",
    },
    {
        "path": "/kdp-cover-missing-bleed",
        "title": "Fix KDP Cover Rejected 0.125 Bleed Error (Add 0.125 in / 3.2 mm)",
        "h1": "Missing 0.125 in bleed<br>on your KDP cover.",
        "verbatim": "Add 0.125 in (3.2 mm) to your book's page width and 0.25 in (6.4 mm) to the page height to extend images to the edge.",
        "why": "Every KDP paperback full-wrap cover requires 0.125 in (9 pt / 3.175 mm) bleed on top, bottom, left and right so physical trimming never leaves a white hairline strip.",
        "fix_steps": [
            "Upload your trim-sized PDF below to verify effective image DPI and confirm all live text sits inside the 0.125 in safe margin.",
            "Our deterministic repair engine adds 0.125 in mirrored edge bleed around all four outer borders without stretching your cover art or rasterizing vector text.",
        ],
        "trim": "6x9", "pages": 200, "paper": "white",
    },
    {
        "path": "/kdp-spine-width-page-count-changed",
        "title": "KDP Spine Width Wrong After Changing Page Count - Exact Recalculation & Fix",
        "h1": "Page count changed,<br>spine shifted.",
        "verbatim": "Resize spine text so there is at least 0.0625 in (1.6 mm) of space on either side of the spine fold lines.",
        "why": "Adding or removing even 20 interior pages shifts the spine width by 0.045 to 0.050 in, pushing front/back fold lines into your spine lettering.",
        "fix_steps": [
            "Enter your new final page count and (optionally) the old page count your cover was originally designed for.",
            "Inspect your PDF free to see the red vs amber spine fold shift overlay, then re-center the spine deterministically.",
        ],
        "trim": "6x9", "pages": 320, "paper": "cream",
    },
    {
        "path": "/fix/canva-kdp-cover-wrong-size",
        "title": "Canva KDP Paperback Cover Wrong Size Fix - Exact Pixels & PDF Preflight",
        "h1": "Canva KDP cover<br>wrong size fix.",
        "verbatim": "Resize background or image on your front cover so that it extends 0.125 in (3.2 mm) beyond the trim line.",
        "why": "Canva custom-dimension templates often round inches to 2 decimal places or export RGB PNG/PDF without the exact 4-decimal spine + 0.25 in bleed width KDP expects.",
        "fix_steps": [
            "Copy the exact 300 DPI pixel dimensions or download the free SVG blueprint from the calculator below into Canva.",
            "Or upload your exported Canva PDF Print file directly to repair the MediaBox, spine center and 0.125 in bleed in seconds.",
        ],
        "trim": "6x9", "pages": 240, "paper": "white",
    },
    {
        "path": "/fix/resize-background-or-image-on-your-front-cover",
        "title": "Fix KDP: Resize Background or Image on Your Front Cover (0.125 Bleed)",
        "h1": "Resize background or image<br>on your front cover.",
        "verbatim": "Resize background or image on your front cover so that it extends 0.125 in (3.2 mm) beyond the trim line. No white gaps.",
        "why": "KDP's automated preflight triggers this rejection whenever the PDF MediaBox is smaller than full-wrap bleed dimensions or background art stops at the cut line.",
        "fix_steps": [
            "Drop your rejected cover PDF into the free inspector below to highlight the exact edge gap.",
            "Generate a print-ready PDF with mirrored 0.125 in outer bleed while keeping front and back panels anchored.",
        ],
        "trim": "6x9", "pages": 250, "paper": "white",
    },
    {
        "path": "/fix/kdp-spine-text-too-large",
        "title": "Fix KDP Spine Text Too Large or Outside Spine Margins (0.0625 in Safe Zone)",
        "h1": "KDP spine text<br>margin diagnostic.",
        "verbatim": "Move text or images inside the spine margins. Books under 79 pages cannot have spine text.",
        "why": "KDP requires 0.0625 in (1.6 mm) variance clearance inside both spine fold lines, and forbids spine text altogether under 79 pages.",
        "fix_steps": [
            "Upload your vector PDF below to inspect every text run against KDP's 0.0625 in spine safe zone.",
            "If the spine shifted because page count or paper stock changed, re-center the spine panels automatically.",
        ],
        "trim": "5.5x8.5", "pages": 180, "paper": "cream",
    },
    {
        "path": "/fix/kdp-cover-no-bleed",
        "title": "KDP Paperback Cover No Bleed Fix - Convert Trim PDF to Full Bleed",
        "h1": "Convert a no-bleed cover<br>to KDP full bleed.",
        "verbatim": "Your cover file does not include the required 0.125 in (3.2 mm) bleed on the outside edges.",
        "why": "Designers frequently export front + spine + back at exact trim width (for example 12.54 x 9.00 in instead of 12.79 x 9.25 in).",
        "fix_steps": [
            "Inspect your PDF free below to verify 200+ effective DPI.",
            "Add deterministic 0.125 in mirrored bleed around all four edges without cropping title text.",
        ],
        "trim": "6x9", "pages": 240, "paper": "white",
    },
    {
        "path": "/fix/kdp-barcode-margin-error",
        "title": "Fix KDP Barcode Box Overlap & Lower-Right Back Cover Safe Zone",
        "h1": "KDP barcode box<br>safe-zone check.",
        "verbatim": "Remove any barcode or move text/important images out of the lower-right back cover barcode area (2.0 x 1.2 in).",
        "why": "KDP stamps a 2.0 x 1.2 in white ISBN barcode box 0.25 in from the bottom trim and 0.25 in from the spine fold on the back cover.",
        "fix_steps": [
            "Upload your cover PDF below to see the exact amber 2.0 x 1.2 in barcode overlay against your back-cover blurb and logos.",
        ],
        "trim": "6x9", "pages": 220, "paper": "white",
    },
    {
        "path": "/fix/indesign-kdp-cover-export-size",
        "title": "InDesign KDP Paperback Cover Export Size & Bleed Settings Preflight",
        "h1": "InDesign KDP cover<br>MediaBox preflight.",
        "verbatim": "Use Document Bleed Settings failed to include 0.125 in bleed in the exported PDF MediaBox.",
        "why": "Exporting from Adobe InDesign without checking 'Use Document Bleed Settings' (or with printer marks enabled, which inflate the MediaBox) causes immediate KDP size rejection.",
        "fix_steps": [
            "Check your exported PDF below to inspect exact MediaBox vs CropBox points before uploading to KDP.",
        ],
        "trim": "6x9", "pages": 280, "paper": "cream",
    },
    {
        "path": "/fix/affinity-publisher-kdp-cover-size",
        "title": "Affinity Publisher KDP Cover Size & Spine Calculator Preflight",
        "h1": "Affinity Publisher<br>KDP cover preflight.",
        "verbatim": "Submitted PDF spread width does not match expected KDP paperback full-wrap template.",
        "why": "Affinity Publisher spread exports must export as a single composite page with 'Include bleed' ticked and 'Include printer marks' unticked.",
        "fix_steps": [
            "Calculate exact 4-decimal spread width below and run a free PDF preflight check.",
        ],
        "trim": "5.5x8.5", "pages": 260, "paper": "cream",
    },
]

# Add 22 high-intent trim x page-count x paper paperback dimension & preflight calculators
_PRESETS = [
    ("6x9", 100, "white"), ("6x9", 120, "white"), ("6x9", 150, "white"), ("6x9", 200, "white"),
    ("6x9", 250, "white"), ("6x9", 300, "white"), ("6x9", 300, "cream"), ("6x9", 350, "cream"),
    ("6x9", 400, "cream"), ("6x9", 500, "white"),
    ("5x8", 200, "cream"), ("5x8", 300, "cream"),
    ("5.5x8.5", 150, "white"), ("5.5x8.5", 250, "cream"), ("5.5x8.5", 350, "cream"),
    ("8.5x11", 80, "white"), ("8.5x11", 100, "white"), ("8.5x11", 120, "white"), ("8.5x11", 150, "white"), ("8.5x11", 200, "white"),
    ("7x10", 150, "white"), ("8.5x8.5", 40, "color_premium"),
]

for _trim, _pg, _paper in _PRESETS:
    _tw, _th = [float(x) for x in _trim.split("x")]
    _dims = ce.compute_dimensions(_tw, _th, _pg, _paper)
    _slug_trim = _trim.replace(".", "-")
    _paper_slug = _paper.replace("_", "-")
    _paper_label = ce.PAPER_LABELS.get(_paper, _paper)
    EXACT_GUIDES.append({
        "path": f"/kdp-spine-width/{_slug_trim}-{_pg}-pages-{_paper_slug}",
        "title": f"KDP {_trim} Cover Size & Spine Width for {_pg} Pages ({_paper_label})",
        "h1": f"KDP {_trim} cover size<br>for {_pg} pages.",
        "verbatim": (f"Full wrap with bleed: {_dims['full_width']['in']:.4f} x {_dims['full_height']['in']:.4f} in "
                     f"({_dims['pixels_at_300_dpi'][0]} x {_dims['pixels_at_300_dpi'][1]} px at 300 DPI) | "
                     f"Spine width: {_dims['spine_width']['in']:.4f} in ({_dims['spine_width']['mm']:.2f} mm)."),
        "why": (f"For a {_trim} in KDP paperback with {_pg} pages on {_paper_label.lower()}, Amazon KDP expects a "
                f"{_dims['spine_width']['in']:.4f} in spine plus 0.125 in outer bleed on all four sides, totaling "
                f"{_dims['full_width']['in']:.4f} x {_dims['full_height']['in']:.4f} in (PDF MediaBox 0 0 {_dims['mediabox_pt'][2]} {_dims['mediabox_pt'][3]} pt)."),
        "fix_steps": [
            f"Download the exact {_trim} ({_pg} pages, {_paper_label}) SVG blueprint below for Canva, InDesign, Affinity or Photoshop.",
            "Already exported your cover PDF? Drop it into the free inspector below to check MediaBox, spine alignment, DPI and barcode clearance.",
        ],
        "trim": _trim, "pages": _pg, "paper": _paper,
    })

GUIDE_BY_PATH: Dict[str, Dict[str, Any]] = {g["path"]: g for g in EXACT_GUIDES}
