"""Server-rendered pages for KDP CoverFix (Swiss-Industrial playrockets.com design system, #111214).

ASCII hyphens only in all copy: no em or en dashes anywhere in rendered output.
"""
from __future__ import annotations

import html
import json
from typing import Any, Dict, List

import billing
import cover_engine as ce
import mcp_server
import seo_guides
import service

BASE = service.BASE_URL
BRAND = service.BRAND


def e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def js(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True).replace("</", "<\\/")


CSS = """
@font-face{font-family:Inter;src:url(/assets/inter-latin.woff2) format("woff2");font-weight:100 900;font-display:swap}
:root{--bg:#111214;--panel:#191a1d;--term:#141518;--line:#303135;--text:#e8e8ea;--muted:#8d8f96;--dim:#5f6168;
--cobalt:#4875ff;--green:#2fd07c;--amber:#f5a524;--red:#ff5c6c;--mono:"JetBrains Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.55 Inter,system-ui,-apple-system,"Segoe UI",sans-serif;-webkit-font-smoothing:antialiased}
a{color:var(--text);text-decoration:underline;text-decoration-color:var(--line);text-underline-offset:3px}a:hover{text-decoration-color:var(--cobalt)}
.wrap{max-width:1180px;margin:0 auto;padding:0 28px}
header.top{border-bottom:1px solid var(--line);position:sticky;top:0;background:rgba(17,18,20,.94);backdrop-filter:blur(8px);z-index:10}
header.top .wrap{display:flex;align-items:center;gap:28px;height:58px}
.brand{display:flex;align-items:center;gap:10px;font-weight:650;letter-spacing:-.02em;text-decoration:none;font-size:15px}
.brand i{width:14px;height:14px;border:1.5px solid var(--text);display:inline-block;position:relative}
.brand i:after{content:"";position:absolute;top:3px;bottom:3px;left:5px;width:2px;background:var(--amber)}
nav.links{display:flex;gap:22px;font-size:13px}nav.links a{color:var(--muted);text-decoration:none}nav.links a:hover,nav.links a.on{color:var(--text)}
.toggle{margin-left:auto;display:flex;align-items:center;font:500 11px/1 var(--mono);letter-spacing:.08em;color:var(--dim)}
.toggle a{padding:7px 10px;text-decoration:none;color:var(--muted);border:1px solid var(--line)}
.toggle a+a{border-left:0}.toggle a.on{background:var(--text);color:var(--bg);border-color:var(--text)}.toggle .br{padding:0 6px}
.eyebrow{font:500 11px/1.4 var(--mono);letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}.eyebrow b{color:var(--amber);font-weight:500}
h1,h2,h3{font-weight:650;margin:0;color:#f4f4f5}
h1{font-size:clamp(38px,6vw,74px);line-height:.98;letter-spacing:-.055em}
h2{font-size:clamp(26px,3.4vw,40px);line-height:1.04;letter-spacing:-.05em}h3{font-size:17px;letter-spacing:-.02em}
.lede{font-size:18px;color:var(--muted);max-width:660px;margin:22px 0 0}
section{border-bottom:1px solid var(--line);padding:60px 0;scroll-margin-top:58px}.hero{padding:76px 0 56px}
.grid{display:grid;border:1px solid var(--line)}.g2{grid-template-columns:1fr 1fr}.g3{grid-template-columns:repeat(3,1fr)}.g4{grid-template-columns:repeat(4,1fr)}
.cell{padding:22px;border-right:1px solid var(--line);background:var(--panel)}.cell:last-child{border-right:0}
.term{background:var(--term);border:1px solid var(--line);font:12.5px/1.6 var(--mono);color:#cfd0d4;padding:16px 18px;overflow:auto;white-space:pre;max-height:440px;margin:0}
.label{display:flex;justify-content:space-between;align-items:center;padding:10px 14px;border:1px solid var(--line);border-bottom:0;background:var(--panel);
font:500 11px/1 var(--mono);letter-spacing:.1em;text-transform:uppercase;color:var(--muted)}
.btn{display:inline-flex;align-items:center;gap:8px;height:42px;padding:0 18px;border:1px solid var(--line);background:var(--panel);color:var(--text);
font:600 14px/1 Inter,sans-serif;letter-spacing:-.01em;cursor:pointer;text-decoration:none}.btn:hover{border-color:var(--muted)}
.btn.primary{background:var(--cobalt);border-color:var(--cobalt);color:#fff}.btn.primary:hover{background:#5a85ff}.btn[disabled]{opacity:.5;cursor:wait}
.row{display:flex;gap:12px;flex-wrap:wrap;align-items:center}
.badge{display:inline-flex;align-items:center;font:600 10.5px/1 var(--mono);letter-spacing:.06em;padding:5px 7px;border:1px solid currentColor;text-transform:uppercase;white-space:nowrap}
.badge.red{color:var(--red)}.badge.green{color:var(--green)}.badge.amber{color:var(--amber)}.badge.blue{color:var(--cobalt)}.badge.gray{color:var(--muted)}
.verdict{display:flex;align-items:center;justify-content:space-between;gap:18px;padding:22px;border:1px solid var(--line);flex-wrap:wrap;margin-top:22px}
.verdict.bad{border-color:rgba(255,92,108,.5);background:linear-gradient(90deg,rgba(255,92,108,.07),transparent)}
.verdict.ok{border-color:rgba(47,208,124,.5);background:linear-gradient(90deg,rgba(47,208,124,.07),transparent)}
.verdict.warn{border-color:rgba(245,165,36,.5);background:linear-gradient(90deg,rgba(245,165,36,.07),transparent)}
.big{font:650 40px/1 Inter;letter-spacing:-.05em}.stat{display:flex;flex-direction:column;gap:6px}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th{text-align:left;font:500 10.5px/1 var(--mono);letter-spacing:.1em;text-transform:uppercase;color:var(--muted);padding:12px 14px;border-bottom:1px solid var(--line);background:var(--panel)}
td{padding:11px 14px;border-bottom:1px solid var(--line);vertical-align:top}.num{font-family:var(--mono);font-size:12.5px;text-align:right;white-space:nowrap}
tr.fail td:first-child{box-shadow:inset 2px 0 0 var(--red)}tr.pass td:first-child{box-shadow:inset 2px 0 0 var(--green)}tr.warn td:first-child{box-shadow:inset 2px 0 0 var(--amber)}
.mono{font-family:var(--mono);font-size:12.5px}.muted{color:var(--muted)}.dim{color:var(--dim)}
.tablewrap{border:1px solid var(--line);overflow:auto;margin-top:18px}
input[type=text],input[type=number],input[type=email],select,textarea{width:100%;background:var(--term);border:1px solid var(--line);color:var(--text);
font:14px/1.4 Inter,sans-serif;padding:11px 12px;outline:none;border-radius:0}input:focus,select:focus,textarea:focus{border-color:var(--cobalt)}
input[type=file]{width:100%;background:var(--term);border:1px dashed var(--line);color:var(--muted);padding:18px 12px;font:13px var(--mono)}
label.f{display:flex;flex-direction:column;gap:7px;font:500 11px/1 var(--mono);letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}
.form{display:grid;gap:14px;grid-template-columns:repeat(4,1fr)}.form .span2{grid-column:span 2}.form .span4{grid-column:1/-1}
.overlay{border:1px solid var(--line);background:#111214;margin-top:18px}.overlay svg{display:block;width:100%;height:auto}
.price .amt{font:650 44px/1 Inter;letter-spacing:-.05em;display:block;margin:14px 0 6px}.price ul{padding-left:18px;color:var(--muted);font-size:13.5px;margin:12px 0 20px}
.note{font-size:13px;color:var(--muted)}.hidden{display:none!important}.err{color:var(--red);font:13px var(--mono);margin-top:12px;white-space:pre-wrap}
.kv{display:grid;grid-template-columns:repeat(4,1fr);border:1px solid var(--line);margin-top:18px}.kv>div{padding:16px 18px;border-right:1px solid var(--line);background:var(--panel)}
.kv>div:last-child{border-right:0}.kv b{display:block;font:650 24px/1.1 Inter;letter-spacing:-.04em;margin-top:8px}.kv small{color:var(--muted);font:12px var(--mono)}
footer{padding:36px 0 60px;color:var(--muted);font-size:13px}footer .row{justify-content:space-between}footer a{color:var(--muted)}
details{border-top:1px solid var(--line);padding:16px 0}details summary{cursor:pointer;font-weight:600}details p{color:var(--muted);margin:10px 0 0;max-width:820px}
.legal{max-width:820px}.legal h2{margin:36px 0 12px;font-size:22px}.legal p,.legal li{color:#c9cad0}
@media(max-width:900px){.g3,.g4,.g2,.kv{grid-template-columns:1fr}.cell{border-right:0;border-bottom:1px solid var(--line)}.form{grid-template-columns:1fr 1fr}
nav.links{display:none}.kv>div{border-right:0;border-bottom:1px solid var(--line)}}
"""


def shell(title: str, body: str, active: str = "", description: str = "", agent: bool = False, scripts: str = "",
          noindex: bool = False, canonical_path: str = "/") -> str:
    desc = description or ("Check and fix Amazon KDP paperback covers to the exact point: spine width, bleed, safe zone "
                           "and barcode box. Plus an Amazon Ads bulk-sheet optimizer built on your own exported reports.")
    nav = "".join(f'<a href="{href}" class="{"on" if key == active else ""}">{label}</a>' for key, href, label in (
        ("cover", "/#inspect", "Cover check"), ("calc", "/#calculator", "Calculator"), ("ads", "/ads", "Ads bulk sheet"),
        ("pricing", "/#pricing", "Pricing"), ("support", "/support", "Support")))
    robots = '<meta name="robots" content="noindex">' if noindex else ""
    canon = f"{BASE}{'' if canonical_path == '/' else (canonical_path if canonical_path.startswith('/') else ('/' + canonical_path))}"
    jld = json.dumps({
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": title,
        "applicationCategory": "DesignApplication",
        "operatingSystem": "Web",
        "url": canon,
        "description": desc,
        "offers": {"@type": "Offer", "price": "0.00", "priceCurrency": "USD"},
    })
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)}</title>
<meta name="description" content="{e(desc)}">{robots}<link rel="canonical" href="{e(canon)}">
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(desc)}"><meta property="og:url" content="{e(canon)}">
<script type="application/ld+json">{jld}</script>
<link rel="alternate" type="text/markdown" href="/llms.txt"><link rel="service-desc" href="/openapi.json">
<style>{CSS}</style></head><body>
<header class="top"><div class="wrap"><a class="brand" href="/"><i></i>{e(BRAND)}</a><nav class="links">{nav}</nav>
<div class="toggle" aria-label="View mode"><span class="br">[</span><a href="/" class="{'' if agent else 'on'}">HUMAN</a><a href="/agent" class="{'on' if agent else ''}">AGENT</a><span class="br">]</span></div>
</div></header>
<main>{body}</main>
<footer><div class="wrap"><div class="row"><span>{e(BRAND)} by <a href="https://www.playrockets.com/">Play Rockets LLC</a>. Not affiliated with Amazon. KDP and Amazon Ads are trademarks of Amazon.com, Inc.</span>
<span class="row" style="gap:18px"><a href="/terms">Terms</a><a href="/privacy">Privacy</a><a href="/refunds">Refunds</a><a href="/support">Support</a><a href="/llms.txt">llms.txt</a><a href="/openapi.json">OpenAPI</a><a href="/.well-known/mcp.json">MCP</a></span></div></div></footer>
<script>{COMMON_JS}</script>{scripts}</body></html>"""


COMMON_JS = r"""
const $=s=>document.querySelector(s);
const esc=v=>String(v==null?'':v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(url,opts){let r;try{r=await fetch(url,opts)}catch(_){return {ok:false,status:0,body:{error:'Network error. Check your connection and try again.'}}}let b=null;try{b=await r.json()}catch(_){b={error:'HTTP '+r.status}}return {ok:r.ok,status:r.status,body:b}}
function badge(s){const m={pass:'green',warn:'amber',fail:'red',fixable:'amber',refused:'red',paid:'green',pending:'amber'};return '<span class="badge '+(m[s]||'gray')+'">'+esc(s)+'</span>'}
function fmtIn(m){return m?esc(m.in.toFixed(4))+' in':''}
async function checkout(plan,jobId,btn){if(btn)btn.disabled=true;let go=false;try{const r=await api('/v1/checkout',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({plan:plan,job_id:jobId||null})});
const cu=(r.body&&(r.body.checkout_url||r.body.resume_checkout_url));if(cu){go=true;location.href=cu;return}alert((r.body&&r.body.error)||'Checkout unavailable')}finally{if(btn&&!go)btn.disabled=false}}
document.addEventListener('click',ev=>{const b=ev.target.closest('[data-plan]');if(b){ev.preventDefault();checkout(b.dataset.plan,b.dataset.job||null,b)}});
"""


def _trim_options() -> str:
    opts = []
    for w, h in ce.COMMON_TRIMS:
        sel = " selected" if (w, h) == (6.0, 9.0) else ""
        opts.append(f'<option value="{w}x{h}"{sel}>{w:g} x {h:g} in</option>')
    opts.append('<option value="custom">Custom size</option>')
    return "".join(opts)


def _paper_options() -> str:
    return "".join(f'<option value="{k}">{e(v)}</option>' for k, v in ce.PAPER_LABELS.items())


def _spec_fields(prefix: str) -> str:
    return f"""
<label class="f">Trim size<select id="{prefix}trim">{_trim_options()}</select></label>
<label class="f">Page count<input type="number" id="{prefix}pages" min="24" max="828" value="240"></label>
<label class="f span2">Ink and paper<select id="{prefix}paper">{_paper_options()}</select></label>
<label class="f hidden" id="{prefix}cw">Custom width (in)<input type="number" step="0.01" id="{prefix}tw" value="6"></label>
<label class="f hidden" id="{prefix}ch">Custom height (in)<input type="number" step="0.01" id="{prefix}th" value="9"></label>"""


def pricing_cells() -> str:
    tiers = [
        ("Free", "$0", "", ["KDP dimension calculator + SVG template", "Instant rejected-cover overlay diagnostic",
                            "Width, height, spine, DPI and safe-zone checks", "1 free search-term bleeder summary"],
         '<a class="btn" href="/#inspect">Check a cover</a>'),
        ("Single cover", "$15", "", ["1 print-ready KDP cover PDF", "Exact MediaBox to the point", "Spine re-centred, bleed added",
                                     "Lossless re-download with your order key"],
         '<a class="btn primary" href="/#inspect">Inspect, then repair</a>'),
        ("12-Cover Formatter Pack", "$99", "", ["12 cover repairs ($8.25 each)", "Series, box sets, client work",
                                                "Redeem with X-Order-Id or MCP", "Credits never expire"],
         '<button class="btn" type="button" data-plan="cover_pack_12">Buy 12-pack</button>'),
        ("Amazon Ads Bulk Sheet", "$9", " / $29 mo", ["$9 single upload-ready bulk CSV, or $29/mo unlimited",
                                              "Negatives, bid cuts, exact graduations", "Works from your exported files", "Zero Amazon login needed"],
         '<a class="btn" href="/ads">Analyze ads free</a>'),
    ]
    cells = []
    for name, price, unit, feats, cta in tiers:
        u = f'<span style="font-size:18px">{e(unit)}</span>' if unit else ""
        cells.append(f'<div class="cell price"><span class="eyebrow">{e(name)}</span><span class="amt">{e(price)}{u}</span>'
                     f'<ul>{"".join(f"<li>{e(x)}</li>" for x in feats)}</ul>{cta}</div>')
    return "".join(cells)


HOME_JS = r"""
function spec(p){const t=$('#'+p+'trim').value;let w,h;if(t==='custom'){w=$('#'+p+'tw').value;h=$('#'+p+'th').value}else{[w,h]=t.split('x')}
return {trim_w:w,trim_h:h,page_count:$('#'+p+'pages').value,paper_type:$('#'+p+'paper').value}}
['c','i'].forEach(p=>{const s=$('#'+p+'trim');if(s)s.addEventListener('change',()=>{const c=s.value==='custom';$('#'+p+'cw').classList.toggle('hidden',!c);$('#'+p+'ch').classList.toggle('hidden',!c)})});
async function calc(){const q=new URLSearchParams({...spec('c'),include_svg:'1'});const r=await api('/v1/cover/dimensions?'+q);
if(!r.ok){$('#calcout').innerHTML='<div class="err">'+esc(r.body.error)+'</div>';return}const d=r.body;
$('#calcout').innerHTML='<div class="kv"><div><small>FULL WIDTH</small><b>'+d.full_width.in.toFixed(4)+' in</b><small>'+d.full_width.mm.toFixed(2)+' mm / '+d.full_width.pt.toFixed(2)+' pt</small></div>'+
'<div><small>FULL HEIGHT</small><b>'+d.full_height.in.toFixed(4)+' in</b><small>'+d.full_height.mm.toFixed(2)+' mm / '+d.full_height.pt.toFixed(2)+' pt</small></div>'+
'<div><small>SPINE</small><b>'+d.spine_width.in.toFixed(4)+' in</b><small>'+esc(d.formula.spine_in)+'</small></div>'+
'<div><small>300 DPI CANVAS</small><b>'+d.pixels_at_300_dpi[0]+' x '+d.pixels_at_300_dpi[1]+'</b><small>pixels</small></div></div>'+
(d.warnings.length?'<p class="note">'+d.warnings.map(esc).join('<br>')+'</p>':'')+
'<div class="overlay">'+d.template_svg+'</div><div class="row" style="margin-top:12px"><a class="btn" href="/v1/cover/template.svg?'+new URLSearchParams(spec('c'))+'" download>Download SVG template</a><span class="note mono">MediaBox [0 0 '+d.mediabox_pt[2]+' '+d.mediabox_pt[3]+']</span></div>'}
$('#calcbtn').addEventListener('click',calc);
$('#inspectform').addEventListener('submit',async ev=>{ev.preventDefault();const f=$('#file').files[0];if(!f){alert('Choose a cover file');return}
const fd=new FormData();fd.append('file',f);const s=spec('i');for(const k in s)fd.append(k,s[k]);const sp=$('#srcpages').value;if(sp)fd.append('source_page_count',sp);
const b=$('#inspectbtn');b.disabled=true;b.textContent='Inspecting...';let r;try{r=await api('/v1/covers/inspect',{method:'POST',body:fd})}finally{b.disabled=false;b.textContent='Inspect cover (free)'}
if(!r.ok){$('#result').innerHTML='<div class="err">'+esc(r.body.error||'Error')+'</div>';return}render(r.body)});
function render(d){const cls=d.status==='pass'?'ok':(d.status==='fixable'?'warn':'bad');
const title=d.status==='pass'?'Matches KDP. Upload it as is.':(d.status==='fixable'?'Will be rejected as is. We can fix it.':'Not fixable automatically.');
let offer='';if(d.offer&&d.offer.for_sale){offer='<div class="note" style="margin-bottom:8px"><b>Repaired PDF preview spec:</b> '+d.expected.full_width.in.toFixed(4)+' x '+d.expected.full_height.in.toFixed(4)+' in ('+d.expected.mediabox_pt[2]+' x '+d.expected.mediabox_pt[3]+' pt), centered '+d.spine.expected_width.in.toFixed(4)+' in spine, +0.125 in mirrored bleed, vector text preserved.</div><div class="row"><button class="btn primary" data-plan="single_cover" data-job="'+esc(d.job_id)+'">Repair this cover: $15</button>'+
'<span class="row"><input type="text" id="orderkey" placeholder="ord_... (12-pack key)" style="width:230px"><button class="btn" id="redeem">Use pack credit</button></span></div>'}
else if(d.offer){offer='<p class="note">'+d.offer.why.map(esc).join('<br>')+'</p>'}
const rows=d.checks.map(c=>'<tr class="'+c.status+'"><td>'+esc(c.id.replace('_',' '))+'</td><td>'+badge(c.status)+'</td><td>'+esc(c.message)+'</td></tr>').join('');
const dl=(n,m)=>'<tr><td>'+n+'</td><td class="num">'+(m.in>=0?'+':'')+m.in.toFixed(4)+' in</td><td class="num">'+(m.mm>=0?'+':'')+m.mm.toFixed(3)+' mm</td><td class="num">'+(m.pt>=0?'+':'')+m.pt.toFixed(2)+' pt</td></tr>';
$('#result').innerHTML='<div class="verdict '+cls+'"><div class="stat"><span class="eyebrow">Verdict '+badge(d.status)+'</span><span class="big">'+esc(title)+'</span>'+
(d.refusal_reasons.length?'<span class="note">'+d.refusal_reasons.map(esc).join('<br>')+'</span>':'')+'</div>'+offer+'</div>'+
'<div class="kv"><div><small>YOUR FILE</small><b>'+d.source.width.in.toFixed(4)+' x '+d.source.height.in.toFixed(4)+'</b><small>inches</small></div>'+
'<div><small>KDP EXPECTS</small><b>'+d.expected.full_width.in.toFixed(4)+' x '+d.expected.full_height.in.toFixed(4)+'</b><small>inches</small></div>'+
'<div><small>SPINE FILE / KDP</small><b>'+d.spine.source_width.in.toFixed(4)+' / '+d.spine.expected_width.in.toFixed(4)+'</b><small>inches</small></div>'+
'<div><small>EFFECTIVE DPI</small><b>'+(d.dpi.effective==null?'vector':Math.round(d.dpi.effective))+'</b><small>min 200, best 300</small></div></div>'+
'<div class="overlay">'+d.overlay_svg+'</div><p class="note">Blue: KDP bleed edge. White dashed: trim. Green dotted: safe zone. Amber: spine and barcode box. Red: your file, centred, with its fold lines.</p>'+
'<div class="tablewrap"><table><tr><th>Delta</th><th class="num">Inches</th><th class="num">Millimeters</th><th class="num">Points</th></tr>'+dl('Width',d.delta.width)+dl('Height',d.delta.height)+dl('Spine',d.spine.delta)+dl('Back fold shift',d.spine.back_fold_shift)+'</table></div>'+
'<div class="tablewrap"><table><tr><th>Check</th><th>Status</th><th>Detail</th></tr>'+rows+'</table></div>'+
(d.warnings.length?'<div class="label" style="margin-top:18px"><span>Warnings</span></div><div class="term">'+d.warnings.map(esc).join('\n')+'</div>':'')+'<div id="delivery"></div>';
const rb=$('#redeem');if(rb)rb.addEventListener('click',async()=>{const k=$('#orderkey').value.trim();if(!k)return;rb.disabled=true;
let r;try{r=await api('/v1/covers/'+d.job_id+'/repair',{method:'POST',headers:{'X-Order-Id':k}})}finally{rb.disabled=false}
$('#delivery').innerHTML=r.ok?'<div class="verdict ok"><span class="big">Print-ready PDF</span><a class="btn primary" href="'+esc(r.body.download_url)+'">Download cover PDF</a></div>':'<div class="err">'+esc(r.body.error)+'</div>'})}
['trim','pages','paper','tw','th'].forEach(k=>{const ce=$('#c'+k),ie=$('#i'+k);if(ce&&ie)ce.addEventListener('change',()=>{ie.value=ce.value;ie.dispatchEvent(new Event('change'))})});
const scb=$('#samplecoverbtn');if(scb)scb.addEventListener('click',async()=>{scb.disabled=true;scb.textContent='Loading sample...';
try{const resp=await fetch('/v1/cover/sample-rejected.pdf');const blob=await resp.blob();
$('#itrim').value='6x9';$('#ipages').value='240';$('#ipaper').value='white';
const fd=new FormData();fd.append('file',blob,'sample-6x9-no-bleed.pdf');fd.append('trim_w','6');fd.append('trim_h','9');fd.append('page_count','240');fd.append('paper_type','white');
const r=await api('/v1/covers/inspect',{method:'POST',body:fd});if(r.ok)render(r.body)}finally{scb.disabled=false;scb.textContent='Try sample rejected 6x9 cover'}});
const qjob=new URLSearchParams(location.search).get('job');
if(qjob){api('/v1/jobs/'+encodeURIComponent(qjob)).then(r=>{if(r.ok&&r.body&&r.body.report&&r.body.kind==='cover'){const rep=r.body.report;rep.job_id=r.body.job_id;rep.offer=r.body.offer;render(rep)}})}
calc();
"""


def home_page() -> str:
    body = f"""
<section class="hero"><div class="wrap">
<div class="eyebrow"><b>KDP paperback cover preflight</b> / spine / bleed / safe zone / barcode</div>
<h1>Your KDP cover,<br>to the exact point.</h1>
<p class="lede">KDP rejected your cover because the spine moved, the bleed is missing or the size is off by a few points. Upload it and see exactly where it misses the KDP template, in inches, millimeters and points. If it is fixable, get a print-ready PDF in seconds.</p>
<div class="row" style="margin-top:28px"><a class="btn primary" href="#inspect">Check my cover free</a><a class="btn" href="#calculator">Calculate dimensions</a><a class="btn" href="/ads">Cut wasted ad spend</a></div>
</div></section>
<section id="calculator"><div class="wrap">
<div class="eyebrow"><b>01</b> / free calculator</div><h2>Exact full-wrap size.</h2>
<p class="lede">Spine = pages x paper thickness. Width = 2 x trim + spine + 0.25 in bleed. Height = trim + 0.25 in.</p>
<div class="form" style="margin-top:26px">{_spec_fields("c")}<div class="span4"><button class="btn primary" id="calcbtn" type="button">Calculate</button></div></div>
<div id="calcout"></div>
</div></section>
<section id="inspect"><div class="wrap">
<div class="eyebrow"><b>02</b> / free diagnostic</div><h2>Why was it rejected?</h2>
<p class="lede">PDF, PNG or JPG. We read the PDF MediaBox, CropBox, rotation, every placed image's DPI and every text position, then overlay KDP's cut, bleed, spine and safe lines on your file.</p>
<form id="inspectform" class="form" style="margin-top:26px">
<label class="f span4">Cover file (PDF, PNG or JPG, max 60 MB)<input type="file" id="file" accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"></label>
{_spec_fields("i")}
<label class="f span2">Page count the cover was designed for (optional)<input type="number" id="srcpages" min="24" max="828" placeholder="only if the page count changed"></label>
<div class="span4 row"><button class="btn primary" id="inspectbtn" type="submit">Inspect cover (free)</button><button class="btn" id="samplecoverbtn" type="button">Try sample rejected 6x9 cover</button><span class="note">Free diagnostic. Optional deterministic repair is $15 (refused and never charged if under 200 DPI or over 12% stretch; unpaid uploads auto-deleted after 30 days).</span></div></form>
<div id="result"></div>
</div></section>
<section><div class="wrap"><div class="eyebrow"><b>03</b> / how the repair works</div><h2>Deterministic. No AI redraw.</h2>
<div class="grid g3" style="margin-top:26px">
<div class="cell"><h3>Re-anchor the panels</h3><p class="note">Front and back panels are pinned to their fold lines with one uniform scale. Nothing is stretched beyond the 12% gate, nothing is re-drawn.</p></div>
<div class="cell"><h3>Re-centre the spine</h3><p class="note">The spine moves to KDP's exact width for your page count and paper. Wider spines are filled by mirroring the spine's own edges; narrower ones are trimmed symmetrically.</p></div>
<div class="cell"><h3>Generate missing bleed</h3><p class="note">A cover made at trim size gets 0.125 in mirrored bleed on every edge. Vector PDFs stay vector: text and shapes are preserved, not rasterised.</p></div>
</div>
<p class="note" style="margin-top:18px">Safety gate: we refuse payment when the source is under 200 DPI at the printed size or the panels would need more than 12% distortion. You only pay for files that will print well.</p>
</div></section>
<section id="pricing"><div class="wrap"><div class="eyebrow"><b>04</b> / pricing</div><h2>Pay per cover, not per month.</h2>
<div class="grid g4" style="margin-top:26px">{pricing_cells()}</div>
<p class="note" style="margin-top:14px">Agents and scripts: {e(billing.X402_PRICE_USDC)} USDC per repair or bulk sheet over x402 on Base or Solana. See <a href="/agent">the agent view</a>.</p>
</div></section>
<section><div class="wrap"><div class="eyebrow"><b>05</b> / questions</div><h2>FAQ</h2>
<details><summary>Which paper thickness values do you use?</summary><p>White 0.002252 in, cream 0.0025 in, standard color 0.002252 in and premium color 0.002347 in per page, the values KDP publishes for its cover calculator.</p></details>
<details><summary>Does this replace the KDP previewer?</summary><p>No. Always approve the proof in the KDP previewer. We make sure the file matches the template before you get there, and tell you exactly what to look at.</p></details>
<details><summary>What happens to my upload?</summary><p>Unpaid uploads are deleted after 30 days, paid ones after 180 days so you can re-download. Nothing is used for training. See <a href="/privacy">Privacy</a>.</p></details>
<details><summary>Can it fix text that sits in the barcode box or too close to the trim?</summary><p>No, moving your text would change your design. We flag every text run in a vector PDF that sits outside the safe zone, on the spine of a book under 80 pages, or inside the barcode area so you can move it.</p></details>
</div></section>"""
    return shell(f"{BRAND}: KDP paperback cover checker, spine calculator and repair", body, "cover",
                 scripts=f"<script>{HOME_JS}</script>")


ADS_JS = r"""
$('#adsform').addEventListener('submit',async ev=>{ev.preventDefault();const f=$('#report').files[0];if(!f){alert('Choose your Search Term Report');return}
const fd=new FormData();fd.append('report',f);const bf=$('#bulk').files[0];if(bf)fd.append('bulk_file',bf);
['target_acos','min_clicks','list_price','royalty_per_sale','graduate_campaign_id','graduate_ad_group_id'].forEach(k=>{const v=$('#'+k).value;if(v)fd.append(k,v)});
const h={};const key=$('#adskey').value.trim();if(key)h['X-Order-Id']=key;const b=$('#adsbtn');b.disabled=true;
let r;try{r=await api('/v1/ads/analyze',{method:'POST',body:fd,headers:h})}finally{b.disabled=false}
if(!r.ok){$('#adsout').innerHTML='<div class="verdict bad"><span class="big">'+esc(r.body.error||'Error')+'</span><button class="btn primary" data-plan="ads_pro_monthly">Start Pro: $29/mo</button></div>';return}
const d=r.body;const s=d.summary;const cur=esc(s.currency);
let html='<div class="kv"><div><small>SPEND</small><b>'+cur+' '+s.totals.spend.toFixed(2)+'</b><small>'+s.search_terms+' search terms</small></div>'+
'<div><small>WASTED SPEND</small><b>'+cur+' '+s.wasted_spend.toFixed(2)+'</b><small>'+(s.wasted_spend_share*100).toFixed(1)+'% of spend</small></div>'+
'<div><small>ACCOUNT ACOS</small><b>'+(s.account_acos==null?'n/a':(s.account_acos*100).toFixed(1)+'%')+'</b><small>target '+(s.target_acos*100).toFixed(1)+'% ('+esc(s.target_acos_source)+')</small></div>'+
'<div><small>FLAGS</small><b>'+s.counts.wasted+' / '+s.counts.bleeders+' / '+s.counts.graduates+'</b><small>wasted / bleeders / graduates</small></div></div>';
const terms=(d.tier==='paid'?d.flags.wasted:s.top_wasted_terms)||[];
html+='<div class="tablewrap"><table><tr><th>Wasted search term</th><th>Campaign / ad group</th><th class="num">Clicks</th><th class="num">Spend</th></tr>'+
terms.map(t=>'<tr class="fail"><td>'+esc(t.search_term)+'</td><td class="muted">'+esc(t.campaign)+' / '+esc(t.ad_group)+'</td><td class="num">'+t.clicks+'</td><td class="num">'+t.spend.toFixed(2)+'</td></tr>').join('')+'</table></div>';
if(d.tier==='paid'){html+='<div class="tablewrap"><table><tr><th>Bleeder target</th><th class="num">ACOS</th><th class="num">Orders</th><th class="num">Spend</th></tr>'+
d.flags.bleeders.map(t=>'<tr class="warn"><td>'+esc(t.targeting)+' <span class="dim">'+esc(t.match_type)+'</span></td><td class="num">'+(t.acos*100).toFixed(1)+'%</td><td class="num">'+t.orders+'</td><td class="num">'+t.spend.toFixed(2)+'</td></tr>').join('')+'</table></div>'+
'<div class="verdict ok"><div class="stat"><span class="eyebrow">Bulk sheet ready</span><span class="big">'+s.rows_ready_to_upload+' rows ready, '+s.rows_needing_ids+' need IDs</span></div><div class="row"><a class="btn primary" href="'+esc(d.bulk_csv_url)+'">Download bulk CSV</a><a class="btn" href="'+esc(d.review_csv_url)+'">Rows needing IDs</a></div></div>'+
'<div class="label" style="margin-top:18px"><span>Before you upload</span></div><div class="term">'+d.instructions.map((x,i)=>(i+1)+'. '+esc(x)).join('\n')+'</div>'}
else{const rdy=s.rows_ready_to_upload||0,rev=s.rows_needing_ids||0;
const idNote=rdy>0?(rdy+' upload-ready bulk rows + '+rev+' review rows matched to your Campaign/Ad Group IDs.'):('0 rows have Campaign IDs yet ('+rev+' action rows generated). Attach your Bulk Operations file above so every row is 1-click uploadable, or unlock the review CSV as is.');
html+='<div class="verdict warn"><div class="stat"><span class="eyebrow">Free summary: '+cur+' '+s.wasted_spend.toFixed(2)+' wasted spend found</span><span class="big">'+(rdy>0?('Download '+rdy+' upload-ready bulk rows'):('Attach Bulk File for IDs, or download '+rev+' review rows'))+'</span><span class="note">'+esc(idNote)+'</span></div><div class="row"><button class="btn primary" data-plan="single_ads_sheet" data-job="'+esc(d.job_id)+'">Download this CSV: $9</button><button class="btn" data-plan="ads_pro_monthly">Unlimited Pro: $29/mo</button></div></div>'}
$('#adsout').innerHTML=html});
const sab=$('#sampleadsbtn');if(sab)sab.addEventListener('click',async()=>{sab.disabled=true;sab.textContent='Running sample...';
try{const sf=await api('/v1/ads/sample-files');if(sf.ok){const fd=new FormData();
fd.append('report',new Blob([sf.body.search_term_report],{type:'text/csv'}),'sample_search_terms.csv');
fd.append('bulk_file',new Blob([sf.body.bulk_file],{type:'text/csv'}),'sample_bulk_export.csv');
const r=await api('/v1/ads/analyze?demo=1',{method:'POST',body:fd});
if(r.ok){const d=r.body,s=d.summary,cur=esc(s.currency);
$('#adsout').innerHTML='<div class="kv"><div><small>SPEND</small><b>'+cur+' '+s.totals.spend.toFixed(2)+'</b><small>'+s.search_terms+' search terms</small></div><div><small>WASTED SPEND</small><b>'+cur+' '+s.wasted_spend.toFixed(2)+'</b><small>'+(s.wasted_spend_share*100).toFixed(1)+'% of spend</small></div><div><small>UPLOAD-READY ROWS</small><b>'+(s.rows_ready_to_upload||0)+' ready</b><small>'+(s.rows_needing_ids||0)+' review rows</small></div><div><small>FLAGS</small><b>'+s.counts.wasted+' / '+s.counts.bleeders+' / '+s.counts.graduates+'</b><small>wasted / bleeders / graduates</small></div></div><div class="verdict ok"><div class="stat"><span class="eyebrow">Sample result (with Bulk File attached)</span><span class="big">'+(s.rows_ready_to_upload||0)+' upload-ready Amazon Ads rows generated</span><span class="note">Upload your own Search Term Report + Bulk Operations file above to generate your live sheet ($9 one-time or $29/mo Pro).</span></div></div>'}}}finally{sab.disabled=false;sab.textContent='Try sample Search Term + Bulk files'}});
"""


def ads_page() -> str:
    body = f"""
<section class="hero"><div class="wrap">
<div class="eyebrow"><b>Amazon Ads for KDP authors</b> / search term report / bulk operations</div>
<h1>Stop paying for clicks<br>that never buy.</h1>
<p class="lede">Upload the Sponsored Products Search Term Report you download yourself. We flag zero-order spend, ACOS bleeders and exact-match winners, and hand back an Amazon Ads bulk sheet you review and upload. No Amazon login, no browser automation, no scraping.</p>
</div></section>
<section><div class="wrap">
<div class="eyebrow"><b>01</b> / your exported files</div><h2>Analyze a report.</h2>
<form id="adsform" class="form" style="margin-top:26px">
<label class="f span2">Search Term Report (CSV, TSV or XLSX)<input type="file" id="report" accept=".csv,.tsv,.txt,.xlsx"></label>
<label class="f span2">Bulk file export (optional, fills IDs and current bids)<input type="file" id="bulk" accept=".csv,.xlsx"></label>
<label class="f">Target ACOS %<input type="number" id="target_acos" step="0.1" placeholder="30"></label>
<label class="f">Min clicks, 0 orders<input type="number" id="min_clicks" value="10"></label>
<label class="f">List price (optional)<input type="number" id="list_price" step="0.01" placeholder="14.99"></label>
<label class="f">Royalty per sale (optional)<input type="number" id="royalty_per_sale" step="0.01" placeholder="4.20"></label>
<label class="f span2">Graduate to campaign ID (optional)<input type="text" id="graduate_campaign_id"></label>
<label class="f span2">Graduate to ad group ID (optional)<input type="text" id="graduate_ad_group_id"></label>
<label class="f span2">Pro order key (ord_...)<input type="text" id="adskey" placeholder="leave empty for the free summary"></label>
<div class="span4 row"><button class="btn primary" id="adsbtn" type="submit">Analyze my files (free summary)</button><button class="btn" id="sampleadsbtn" type="button">Try sample Search Term + Bulk files</button></div></form>
<div id="adsout"></div>
<p class="note" style="margin-top:18px">Where to find the files: Amazon Ads console &gt; Measurement and Reporting &gt; Sponsored ads reports &gt; Sponsored Products &gt; Search term. For IDs: Bulk operations &gt; Create spreadsheet for download. With no target ACOS and a list price plus royalty, the break-even ACOS is used.</p>
</div></section>
<section><div class="wrap"><div class="eyebrow"><b>02</b> / the rules</div><h2>Every row has a reason.</h2>
<div class="grid g4" style="margin-top:26px">
<div class="cell"><h3>Wasted spend</h3><p class="note">10+ clicks, 0 orders and no Kindle Unlimited page reads: negative exact in that ad group (negative ASIN for product terms).</p></div>
<div class="cell"><h3>KENP protected</h3><p class="note">Zero orders but KENP reads means KU readers are borrowing. We flag these for review instead of negating them.</p></div>
<div class="cell"><h3>Bleeders</h3><p class="note">ACOS above target: bid x target / ACOS, never below 0.50x per pass, from your real current bid when the bulk file is attached.</p></div>
<div class="cell"><h3>Graduations</h3><p class="note">2+ orders under target ACOS from broad, phrase or auto: an exact keyword in your destination ad group. The isolating negative exact at the source goes to the review sheet until the new keyword is serving.</p></div>
</div></div></section>
<section id="pricing"><div class="wrap"><div class="eyebrow"><b>03</b> / pricing</div><h2>First summary free.</h2>
<div class="grid g4" style="margin-top:26px">{pricing_cells()}</div></div></section>"""
    return shell(f"{BRAND}: Amazon Ads search term bulk-sheet optimizer for KDP", body, "ads",
                 description="Turn your exported Amazon Ads Search Term Report into negative exact keywords, bid cuts and "
                             "exact-match graduations as a bulk sheet you review and upload.",
                 scripts=f"<script>{ADS_JS}</script>", canonical_path="/ads")


def agent_page() -> str:
    mcp_cfg = {"mcpServers": {"kdp-coverfix": {"type": "http", "url": f"{BASE}/mcp"}}}
    tools = "".join(f"<tr><td class='mono'>{e(t['name'])}</td><td>{'yes' if t['annotations']['readOnlyHint'] else 'no'}</td>"
                    f"<td class='muted'>{e(t['description'])}</td></tr>" for t in mcp_server.TOOLS)
    curl = f"""# 1. free: exact KDP geometry
curl "{BASE}/v1/cover/dimensions?trim_w=6&trim_h=9&page_count=240&paper_type=cream"

# 2. free: inspect a cover (multipart)
curl -F file=@cover.pdf -F trim_w=6 -F trim_h=9 -F page_count=240 -F paper_type=cream {BASE}/v1/covers/inspect

# 3. paid: repair with a 12-pack order key or x402
curl -X POST -H "X-Order-Id: ord_..." {BASE}/v1/covers/JOB_ID/repair
curl -X POST -H "X-Payment-TxHash: 0x..." {BASE}/v1/covers/JOB_ID/repair
curl -o cover.pdf {BASE}/v1/jobs/JOB_ID/cover.pdf

# 4. ads: exported Search Term Report -> bulk sheet
curl -F report=@search_terms.csv -F bulk_file=@bulk.xlsx -F target_acos=35 -H "X-Order-Id: ord_..." {BASE}/v1/ads/analyze"""
    body = f"""
<section class="hero"><div class="wrap"><div class="eyebrow"><b>Agent view</b> / MCP 2025-06-18 / OpenAPI 3.1 / x402</div>
<h1>KDP preflight<br>for agents.</h1>
<p class="lede">Four tools over Streamable HTTP. Calculator and inspection are free and read-only. Repairs and bulk sheets cost {e(billing.X402_PRICE_USDC)} USDC over x402 or an order key. The server never logs in to Amazon and never scrapes; sellers upload what they export.</p>
</div></section>
<section><div class="wrap"><div class="grid g2">
<div><div class="label"><span>MCP client config</span></div><pre class="term">{e(json.dumps(mcp_cfg, indent=2))}</pre></div>
<div><div class="label"><span>Discovery</span></div><pre class="term">MCP endpoint   {e(BASE)}/mcp
Server card    {e(BASE)}/.well-known/mcp.json
OpenAPI        {e(BASE)}/openapi.json
llms.txt       {e(BASE)}/llms.txt
x402 manifest  {e(BASE)}/.well-known/x402.json
Health         {e(BASE)}/health</pre></div></div>
<div class="tablewrap"><table><tr><th>Tool</th><th>Read only</th><th>What it does</th></tr>{tools}</table></div>
<div class="label" style="margin-top:22px"><span>REST quickstart</span></div><pre class="term">{e(curl)}</pre>
<div class="label" style="margin-top:22px"><span>Payment rails</span></div><pre class="term">Free      calculate_kdp_cover_dimensions, inspect_kdp_cover_pdf, 1 ads bleeder summary per network
x402      {e(billing.X402_PRICE_USDC)} USDC per repair_kdp_cover_pdf or generate_amazon_ads_bulksheet (Base or Solana, exact scheme)
          proof header X-Payment-TxHash (Base) or X-Payment-Solana-Signature, or MCP args x402_base_tx_hash / x402_solana_signature
Orders    $15 single cover, $99 12-cover pack, $29/mo Ads Pro; send X-Order-Id or MCP arg order_id
Gate      repairs refused (never charged) under {int(ce.MIN_FIX_DPI)} DPI effective or over {int(ce.MAX_DISTORTION_PCT)}% panel distortion</pre>
</div></section>"""
    return shell(f"{BRAND}: agent and MCP access", body, agent=True, canonical_path="/agent")


ORDER_JS = r"""
async function load(){const id=document.body.dataset.order;const r=await api('/v1/orders/'+encodeURIComponent(id));
if(!r.ok){$('#ord').innerHTML='<div class="err">'+esc(r.body.error)+'</div>';return}const o=r.body;
let h='<div class="kv"><div><small>STATUS</small><b>'+badge(o.status)+'</b></div><div><small>PLAN</small><b style="font-size:16px">'+esc(o.plan_name)+'</b></div>'+
'<div><small>AMOUNT</small><b>$'+esc(o.amount_usd)+'</b></div><div><small>CREDITS LEFT</small><b>'+(o.credits_remaining==null?'unlimited':o.credits_remaining)+'</b></div></div>';
(o.deliveries||[]).forEach(d=>{h+=d.error?'<div class="err">'+esc(d.error)+'</div>':'<div class="verdict ok"><div class="stat"><span class="eyebrow">'+esc(d.source_name||d.job_id)+'</span><span class="big">Print-ready cover</span><span class="note mono">sha256 '+esc(d.output_sha256)+'</span></div><a class="btn primary" href="'+esc(d.download_url)+'">Download PDF</a></div>'});
if(o.ads_delivery){h+='<div class="verdict ok"><div class="stat"><span class="eyebrow">Amazon Ads Bulk Sheet</span><span class="big">Upload-ready CSV</span></div><div class="row"><a class="btn primary" href="'+esc(o.ads_delivery.bulk_csv_url)+'">Download bulk CSV</a><a class="btn" href="'+esc(o.ads_delivery.review_csv_url)+'">Rows needing IDs</a></div></div>'}if(o.plan==='ads_pro_monthly'&&o.status==='paid')h+='<p class="note">Ads Pro is active. Use this order key on <a href="/ads">/ads</a> or as X-Order-Id.</p>';
if(o.plan==='cover_pack_12'&&o.status==='paid')h+='<p class="note">Inspect covers on <a href="/#inspect">the home page</a> and redeem with this order key.</p>';
$('#ord').innerHTML=h;if(o.status==='pending')setTimeout(load,2500)}
load();
"""


def order_page(order_id: str) -> str:
    body = f"""<section class="hero"><div class="wrap"><div class="eyebrow"><b>Order</b> / keep this page</div>
<h1 style="font-size:clamp(30px,4vw,48px)">Your order key</h1>
<p class="lede mono" style="font-size:15px;color:var(--text)">{e(order_id)}</p>
<p class="note">This key re-downloads your files and redeems pack credits. Store it like a password.</p>
<div id="ord"><p class="note">Loading...</p></div></div></section>"""
    page = shell(f"{BRAND}: order", body, noindex=True, scripts=f"<script>{ORDER_JS}</script>")
    return page.replace("<body>", f'<body data-order="{e(order_id)}">', 1)


LEGAL: Dict[str, Dict[str, Any]] = {
    "terms": {"title": "Terms of Service", "sections": [
        ("Who we are", [f"{BRAND} is operated by Play Rockets LLC, a California company. By using the site, API or MCP "
                        "server you accept these terms."]),
        ("What the service does", ["We measure cover files against the published Amazon KDP paperback template and, "
                                   "when you pay, rebuild the file at the exact template size. We analyze Amazon Ads "
                                   "reports that you export and upload, and generate bulk sheets that you review and upload "
                                   "yourself. We never log in to Amazon on your behalf.",
                                   "We are not affiliated with Amazon. KDP may change its requirements; always approve the "
                                   "proof in the KDP previewer before publishing."]),
        ("Your files", ["You keep all rights to your covers and reports and confirm you may upload them. You grant us a "
                        "limited license to process them only to deliver the service."]),
        ("Payments", ["Prices are shown before checkout. Card payments run through Stripe. x402 payments are final once "
                      "confirmed on chain. Subscriptions renew monthly until cancelled."]),
        ("Limits", ["The service is provided as is. Our total liability is limited to the amount you paid in the 30 days "
                    "before a claim. We are not liable for ad spend, print costs or lost sales."]),
        ("Contact", ["Open a ticket at /support."]),
    ]},
    "privacy": {"title": "Privacy Policy", "sections": [
        ("What we store", ["Uploaded covers and reports, the reports we generate, order records from Stripe (no card "
                           "numbers), and a salted hash of your network address used only for the free-tier limit and "
                           "abuse prevention."]),
        ("Retention", ["Unpaid uploads are deleted after 30 days. Paid uploads and outputs are kept 180 days so you can "
                       "re-download them, then deleted. Order records are kept as long as tax law requires."]),
        ("Analytics", ["We count page views and product events without cookies. Known bots are excluded."]),
        ("Sharing", ["We do not sell data and do not use your files to train models. Processors: Stripe (payments) and our "
                     "hosting provider."]),
        ("Your rights", ["Ask for deletion of any job or order at /support or privacy@playrockets.com."]),
    ]},
    "refunds": {"title": "Refund Policy", "sections": [
        ("Covers", ["If KDP rejects a repaired cover for a size, spine or bleed reason, send us the rejection at /support "
                    "within 30 days and we refund the repair in full. We never charge for covers our gate refuses."]),
        ("12-cover pack", ["Unused credits are refundable within 30 days of purchase, pro rata."]),
        ("Ads Pro", ["Cancel any time; you keep access until the end of the paid month. First-month refunds on request "
                     "within 7 days."]),
        ("x402", ["On-chain payments cannot be reversed by us automatically; open a ticket with the transaction hash and "
                  "we will review it."]),
    ]},
}


def legal_page(kind: str) -> str:
    spec = LEGAL[kind]
    parts = "".join(f"<h2>{e(h)}</h2>" + "".join(f"<p>{e(p)}</p>" for p in ps) for h, ps in spec["sections"])
    body = (f'<section class="hero"><div class="wrap legal"><div class="eyebrow"><b>Legal</b> / {e(kind)}</div>'
            f'<h1 style="font-size:clamp(32px,4vw,52px)">{e(spec["title"])}</h1>'
            f'<p class="note">Play Rockets LLC. Effective 2026-12-12.</p>{parts}</div></section>')
    return shell(f"{BRAND}: {spec['title']}", body, canonical_path=f"/{kind}")


SUPPORT_JS = r"""
$('#sform').addEventListener('submit',async ev=>{ev.preventDefault();const b={email:$('#semail').value,topic:$('#stopic').value,order_id:$('#sorder').value,message:$('#smsg').value};
const r=await api('/v1/support',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});
$('#sout').innerHTML=r.ok?'<div class="verdict ok"><span class="big">Ticket #'+esc(r.body.ticket_id)+' received.</span></div>':'<div class="err">'+esc(r.body.error)+'</div>'});
"""


def support_page() -> str:
    body = """<section class="hero"><div class="wrap legal"><div class="eyebrow"><b>Support</b> / tickets answered within 1 business day</div>
<h1 style="font-size:clamp(32px,4vw,52px)">How can we help?</h1>
<form id="sform" class="form" style="margin-top:26px">
<label class="f span2">Email<input type="email" id="semail" required></label>
<label class="f span2">Topic<select id="stopic"><option value="cover">Cover repair</option><option value="ads">Ads bulk sheet</option><option value="refund">Refund</option><option value="billing">Billing</option><option value="other">Other</option></select></label>
<label class="f span4">Order key (optional)<input type="text" id="sorder" placeholder="ord_..."></label>
<label class="f span4">Message<textarea id="smsg" rows="7" required></textarea></label>
<div class="span4"><button class="btn primary" type="submit">Send</button></div></form><div id="sout"></div>
<p class="note">Lost your order key? Include the email you paid with and the date; we can find the order in Stripe.</p></div></section>"""
    return shell(f"{BRAND}: support", body, "support", scripts=f"<script>{SUPPORT_JS}</script>", canonical_path="/support")


def llms_txt() -> str:
    tools = "\n".join(f"- {t['name']}: {t['description']}" for t in mcp_server.TOOLS)
    return f"""# {BRAND}

> KDP paperback cover calculator, inspector and deterministic repair, plus an Amazon Ads search-term bulk-sheet optimizer that works only from files the seller exports. Operated by Play Rockets LLC.

## Cover math
- spine = page_count x thickness (white 0.002252, cream 0.0025, color_standard 0.002252, color_premium 0.002347 in per page)
- full width = 2 x trim_w + spine + 0.25 in; full height = trim_h + 0.25 in; 72 pt = 1 in
- safe zone 0.125 in inside trim and folds; spine text 0.0625 in from folds, 80+ pages only; barcode box 2.0 x 1.2 in bottom-right of back cover
- repair refused under {int(ce.MIN_FIX_DPI)} DPI effective or over {int(ce.MAX_DISTORTION_PCT)}% panel distortion

## Endpoints
- GET {BASE}/v1/cover/dimensions?trim_w=6&trim_h=9&page_count=240&paper_type=white (free)
- POST {BASE}/v1/covers/inspect multipart file + trim_w, trim_h, page_count, paper_type (free)
- POST {BASE}/v1/covers/{{job_id}}/repair with X-Order-Id or x402 proof header (paid)
- POST {BASE}/v1/ads/analyze multipart report (+ bulk_file) (1 free summary, then Pro or x402)
- POST {BASE}/mcp (MCP 2025-06-18, JSON-RPC 2.0)
- {BASE}/openapi.json, {BASE}/.well-known/mcp.json, {BASE}/.well-known/x402.json

## MCP tools
{tools}

## Pricing
- Free: calculator, inspection with SVG overlay, 1 ads bleeder summary
- $15 single cover repair, $99 12-cover pack, $29/mo Ads Bulk-Sheet Pro
- x402: {billing.X402_PRICE_USDC} USDC per repair or bulk sheet on Base or Solana

## Policies
- {BASE}/terms, {BASE}/privacy, {BASE}/refunds, {BASE}/support
"""


def guide_page(g: Dict[str, Any]) -> str:
    steps_html = "".join(f"<li>{e(s)}</li>" for s in g["fix_steps"])
    related = "".join(
        f'<a class="cell" href="{e(x["path"])}" style="text-decoration:none;display:block"><b>{e(x["title"][:68])}</b><p class="note" style="margin-top:6px">{e(x["verbatim"][:110])}</p></a>'
        for x in seo_guides.EXACT_GUIDES[:6] if x["path"] != g["path"]
    )[:4000]
    preset_js = (
        f"<script>document.addEventListener('DOMContentLoaded',()=>{{['c','i'].forEach(p=>{{const t=$('#'+p+'trim'),pg=$('#'+p+'pages'),pa=$('#'+p+'paper');"
        f"if(t)t.value='{e(g['trim'])}';if(pg)pg.value='{int(g['pages'])}';if(pa)pa.value='{e(g['paper'])}'}});calc()}});</script>"
    )
    body = f"""
<section class="hero"><div class="wrap">
<div class="eyebrow"><b>KDP rejection &amp; dimension guide</b> / exact preflight</div>
<h1>{g['h1']}</h1>
<div class="term" style="margin-top:18px">KDP message / spec: {e(g['verbatim'])}</div>
<p class="lede" style="margin-top:16px">{e(g['why'])}</p>
<ul style="margin-top:16px;color:var(--muted);line-height:1.7">{steps_html}</ul>
<div class="row" style="margin-top:24px"><a class="btn primary" href="#inspect">Inspect my rejected PDF free</a><a class="btn" href="#calculator">Download exact SVG blueprint</a></div>
</div></section>
<section id="calculator"><div class="wrap">
<div class="eyebrow"><b>01</b> / prefilled calculator ({e(g['trim'])} in, {int(g['pages'])} pages)</div><h2>Exact full-wrap dimensions.</h2>
<div class="form" style="margin-top:20px">{_spec_fields("c")}<div class="span4"><button class="btn primary" id="calcbtn" type="button">Recalculate</button></div></div>
<div id="calcout"></div>
</div></section>
<section id="inspect"><div class="wrap">
<div class="eyebrow"><b>02</b> / free PDF overlay diagnostic</div><h2>Check your cover file before re-submitting to KDP.</h2>
<form id="inspectform" class="form" style="margin-top:20px">
<label class="f span4">Cover file (PDF, PNG or JPG, max 60 MB)<input type="file" id="file" accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"></label>
{_spec_fields("i")}
<label class="f span2">Page count the cover was designed for (optional)<input type="number" id="srcpages" min="24" max="828" placeholder="only if the page count changed"></label>
<div class="span4 row"><button class="btn primary" id="inspectbtn" type="submit">Inspect cover (free)</button><button class="btn" id="samplecoverbtn" type="button">Try sample rejected 6x9 cover</button><span class="note">Optional print-ready PDF repair: $15 (refused and never charged if under 200 DPI or over 12% distortion).</span></div></form>
<div id="result"></div>
</div></section>
<section><div class="wrap"><div class="eyebrow"><b>03</b> / related KDP fixes</div><h2>Common KDP preflight errors</h2>
<div class="grid g3" style="margin-top:18px">{related}</div></div></section>
"""
    return shell(f"{g['title']} | {BRAND}", body, "cover", description=g["why"][:160],
                 scripts=f"<script>{HOME_JS}</script>{preset_js}", canonical_path=g["path"])

