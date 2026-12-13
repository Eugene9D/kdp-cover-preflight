"""KDP CoverFix billing and storage: WAL SQLite, Stripe Checkout (plain REST), Stripe webhooks, x402 USDC.

Tables (data/kdppreflight.db, WAL):
  orders          one row per Stripe Checkout purchase; order_id is the unguessable bearer key the buyer keeps
  stripe_events   webhook event ids (dedupe, replay-safe) with the processing result
  jobs            every cover inspection / repair and every ads analysis, with file paths and hashes
  funnel_events   page views and product events, bots filtered out before insert
  free_usage      one free ads bleeder summary per client network (salted hash, never the raw IP)
  x402_payments   on-chain payments consumed by this service (the shared kernel also keeps a global replay ledger)
  support_tickets messages from /support

Plans:
  single_cover     $15   one paperback cover repair, bound to the job it was bought for
  cover_pack_12    $99   twelve cover repairs, redeemed with X-Order-Id
  ads_pro_monthly  $29/mo  unlimited ads analyses with upload-ready bulk sheets while the subscription is active
  x402             0.25 USDC per programmatic repair or bulk sheet (Base or Solana)

Lossless redelivery: GET /v1/orders/{order_id} re-reads the Checkout Session from Stripe when the webhook has not
arrived yet, and repaired PDFs are regenerated deterministically from the stored source if the file is missing.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import cover_engine

ROOT = Path(__file__).resolve().parent
SERVICE = "kdppreflight"
STRIPE_API_BASE = "https://api.stripe.com"
WEBHOOK_TOLERANCE_SECONDS = 300
CHECKOUT_TTL_SECONDS = 3600          # Stripe Checkout Session expires_at for single_cover orders
PENDING_STALE_SECONDS = CHECKOUT_TTL_SECONDS + 600
CLAIM_STALE_SECONDS = 300            # in-flight pack / x402 claim on a job is abandoned after this
X402_PRICE_USDC = "0.25"
X402_ATOMIC = "250000"
BASE_WALLET = "0xD8B456233C19BEC2027606f9e12914d8B7aABCdF"
SOLANA_WALLET = "D2WsNSq2Dp1zA3sjh5TqpV15BEeHcirjHSS5UBedGEh3"
BASE_USDC_CONTRACT = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
SOLANA_USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
os.environ.setdefault("PLAYROCKETS_BASE_USDC_WALLET", BASE_WALLET)
os.environ.setdefault("PLAYROCKETS_SOLANA_USDC_WALLET", SOLANA_WALLET)

PLANS: Dict[str, Dict[str, Any]] = {
    "single_cover": {"name": "KDP Paperback Cover Auto-Repair (1 cover)", "amount_cents": 1500, "mode": "payment",
                     "credits": 1, "scope": "cover", "label": "$15",
                     "description": "One print-ready KDP paperback cover PDF with exact MediaBox, spine and bleed."},
    "cover_pack_12": {"name": "KDP 12-Cover Formatter Pack", "amount_cents": 9900, "mode": "payment", "credits": 12,
                      "scope": "cover", "label": "$99",
                      "description": "Twelve KDP paperback cover repairs for a series, box set or client list."},
    "single_ads_sheet": {"name": "Single Amazon Ads Bulk Sheet", "amount_cents": 900, "mode": "payment",
                         "credits": 1, "scope": "ads", "label": "$9",
                         "description": "One upload-ready Amazon Ads bulk sheet CSV with negative exacts, bid cuts and graduations."},
    "ads_pro_monthly": {"name": "KDP & Amazon Ads Bulk-Sheet Pro", "amount_cents": 2900, "mode": "subscription",
                        "interval": "month", "credits": 0, "scope": "ads", "label": "$29/mo",
                        "description": "Unlimited Search Term Report analyses with upload-ready Amazon Ads bulk sheets."},
}
ORDER_RE = re.compile(r"ord_[A-Za-z0-9_-]{20,64}")
JOB_RE = re.compile(r"job_[A-Za-z0-9_-]{20,64}")
_STRIPE_ID_RE = re.compile(r"[A-Za-z0-9_]{6,255}")
BOT_RE = re.compile(r"bot|crawl|spider|slurp|scrap|curl|wget|python-requests|python-urllib|httpx|aiohttp|go-http|"
                    r"java/|okhttp|headless|phantom|lighthouse|pingdom|uptime|monitor|preview|facebookexternalhit|"
                    r"embedly|validator|checker|scan", re.I)


class BillingError(Exception):
    def __init__(self, message: str, status: int = 502, extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status = status
        self.extra = extra or {}


# --------------------------------------------------------------------------- storage
SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  order_id TEXT PRIMARY KEY, plan TEXT NOT NULL, status TEXT NOT NULL, amount_cents INTEGER NOT NULL,
  currency TEXT NOT NULL DEFAULT 'usd', credits_total INTEGER NOT NULL DEFAULT 0, credits_used INTEGER NOT NULL DEFAULT 0,
  job_id TEXT, stripe_session_id TEXT UNIQUE, stripe_payment_intent TEXT, stripe_subscription TEXT,
  stripe_customer TEXT, livemode INTEGER, created_at INTEGER NOT NULL, paid_at INTEGER, updated_at INTEGER NOT NULL,
  status_reason TEXT);
CREATE INDEX IF NOT EXISTS orders_pi ON orders(stripe_payment_intent);
CREATE INDEX IF NOT EXISTS orders_sub ON orders(stripe_subscription);
CREATE TABLE IF NOT EXISTS stripe_events (
  event_id TEXT PRIMARY KEY, type TEXT NOT NULL, order_id TEXT, result TEXT, received_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
  job_id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, params_json TEXT NOT NULL,
  source_name TEXT, source_sha256 TEXT, source_path TEXT, report_json TEXT, output_path TEXT, output_sha256 TEXT,
  order_id TEXT, paid_via TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS jobs_order ON jobs(order_id);
CREATE TABLE IF NOT EXISTS funnel_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, event TEXT NOT NULL, path TEXT, visitor TEXT,
  referrer_host TEXT, meta_json TEXT);
CREATE INDEX IF NOT EXISTS funnel_ts ON funnel_events(ts);
CREATE TABLE IF NOT EXISTS free_usage (
  visitor TEXT NOT NULL, feature TEXT NOT NULL, used_at INTEGER NOT NULL, PRIMARY KEY (visitor, feature));
CREATE TABLE IF NOT EXISTS x402_payments (
  tx_ref TEXT PRIMARY KEY, network TEXT NOT NULL, product TEXT NOT NULL, job_id TEXT, proof_json TEXT,
  created_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS orders_job ON orders(job_id);
CREATE TABLE IF NOT EXISTS job_claims (
  job_id TEXT PRIMARY KEY, rail TEXT NOT NULL, token TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS support_tickets (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, email TEXT, topic TEXT, order_id TEXT, message TEXT NOT NULL);
"""


class Store:
    def __init__(self, path: Optional[str] = None):
        self.path = Path(path or os.environ.get("KDPPREFLIGHT_DB", str(ROOT / "data" / "kdppreflight.db")))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.files = self.path.parent / "jobs"
        self.files.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def execute(self, sql: str, params: Tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            conn = self.connect()
            try:
                return conn.execute(sql, params)
            finally:
                conn.close()

    def one(self, sql: str, params: Tuple = ()) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self.connect()
            try:
                row = conn.execute(sql, params).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def all(self, sql: str, params: Tuple = ()) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self.connect()
            try:
                return [dict(r) for r in conn.execute(sql, params).fetchall()]
            finally:
                conn.close()

    def transaction(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        """Run fn inside BEGIN IMMEDIATE so credit checks and debits are atomic."""
        with self._lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    out = fn(conn)
                    conn.execute("COMMIT")
                    return out
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
            finally:
                conn.close()

    # ---- jobs
    def new_job(self, kind: str, params: Dict[str, Any], source_name: str = "", source_sha256: str = "",
                source_bytes: Optional[bytes] = None, ext: str = "bin") -> str:
        job_id = "job_" + secrets.token_urlsafe(18)
        path = None
        if source_bytes is not None:
            folder = self.files / job_id
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"source.{ext}"
            path.write_bytes(source_bytes)
        now = int(time.time())
        self.execute("INSERT INTO jobs (job_id, kind, status, params_json, source_name, source_sha256, source_path, "
                     "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (job_id, kind, "created", json.dumps(params, sort_keys=True), source_name, source_sha256,
                      str(path) if path else None, now, now))
        return job_id

    def job(self, job_id: str) -> Optional[Dict[str, Any]]:
        if not isinstance(job_id, str) or not JOB_RE.fullmatch(job_id):
            return None
        return self.one("SELECT * FROM jobs WHERE job_id=?", (job_id,))

    def update_job(self, job_id: str, **fields: Any) -> None:
        fields["updated_at"] = int(time.time())
        cols = ", ".join(f"{k}=?" for k in fields)
        self.execute(f"UPDATE jobs SET {cols} WHERE job_id=?", (*fields.values(), job_id))

    def job_dir(self, job_id: str) -> Path:
        folder = self.files / job_id
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def purge_old_jobs(self, unpaid_days: int = 30, paid_days: int = 180) -> int:
        """Delete uploads and outputs past retention (see /privacy)."""
        now = int(time.time())
        rows = self.all("SELECT job_id, paid_via, created_at FROM jobs WHERE "
                        "(paid_via IS NULL AND created_at < ?) OR (paid_via IS NOT NULL AND created_at < ?)",
                        (now - unpaid_days * 86400, now - paid_days * 86400))
        for r in rows:
            folder = self.files / r["job_id"]
            if folder.is_dir():
                for f in folder.iterdir():
                    f.unlink(missing_ok=True)
                folder.rmdir()
            self.execute("UPDATE jobs SET source_path=NULL, output_path=NULL, status='purged', updated_at=? "
                         "WHERE job_id=?", (now, r["job_id"]))
        return len(rows)


# --------------------------------------------------------------------------- funnel (bot-filtered)
def visitor_hash(client_ip: str, user_agent: str = "") -> str:
    salt = os.environ.get("KDPPREFLIGHT_VISITOR_SALT", "kdppreflight-visitor-v1")
    return hashlib.sha256(f"{salt}|{client_ip}".encode()).hexdigest()[:32]


def is_bot(user_agent: Optional[str]) -> bool:
    ua = (user_agent or "").strip()
    return not ua or bool(BOT_RE.search(ua))


def record_event(store: Store, event: str, path: str = "", client_ip: str = "", user_agent: str = "",
                 referrer: str = "", meta: Optional[Dict[str, Any]] = None) -> bool:
    if is_bot(user_agent):
        return False
    host = urllib.parse.urlparse(referrer).hostname if referrer else None
    store.execute("INSERT INTO funnel_events (ts, event, path, visitor, referrer_host, meta_json) VALUES (?,?,?,?,?,?)",
                  (int(time.time()), event[:64], path[:200], visitor_hash(client_ip, user_agent), (host or "")[:120],
                   json.dumps(meta or {}, sort_keys=True)[:2000]))
    return True


def funnel_summary(store: Store, days: int = 30) -> Dict[str, Any]:
    since = int(time.time()) - days * 86400
    rows = store.all("SELECT event, COUNT(*) AS n, COUNT(DISTINCT visitor) AS visitors FROM funnel_events "
                     "WHERE ts >= ? GROUP BY event ORDER BY n DESC", (since,))
    return {"days": days, "events": rows}


def claim_free(store: Store, visitor: str, feature: str) -> bool:
    """True exactly once per visitor and feature."""
    try:
        store.execute("INSERT INTO free_usage (visitor, feature, used_at) VALUES (?,?,?)", (visitor, feature, int(time.time())))
        return True
    except sqlite3.IntegrityError:
        return False


def release_free(store: Store, visitor: str, feature: str) -> None:
    store.execute("DELETE FROM free_usage WHERE visitor=? AND feature=?", (visitor, feature))


# --------------------------------------------------------------------------- Stripe REST
def flatten_form(params: Dict[str, Any], prefix: str = "") -> list:
    out = []
    for key, value in params.items():
        name = f"{prefix}[{key}]" if prefix else str(key)
        if value is None:
            continue
        if isinstance(value, dict):
            out.extend(flatten_form(value, name))
        elif isinstance(value, (list, tuple)):
            for i, item in enumerate(value):
                out.extend(flatten_form(item, f"{name}[{i}]") if isinstance(item, dict) else [(f"{name}[{i}]", str(item))])
        elif isinstance(value, bool):
            out.append((name, "true" if value else "false"))
        else:
            out.append((name, str(value)))
    return out


def _urllib_http(method: str, url: str, headers: Dict[str, str], body: Optional[bytes]):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


class StripeClient:
    def __init__(self, api_key: Optional[str] = None, http: Optional[Callable] = None):
        self._key = (api_key if api_key is not None else
                     os.environ.get("KDPPREFLIGHT_STRIPE_KEY") or os.environ.get("STRIPE_RESTRICTED_KEY", "")).strip()
        self._http = http or _urllib_http

    @property
    def configured(self) -> bool:
        return self._key.startswith(("rk_", "sk_")) and len(self._key) >= 20

    @property
    def livemode(self) -> bool:
        return self._key.startswith(("rk_live_", "sk_live_"))

    def request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None,
                idempotency_key: Optional[str] = None) -> Dict[str, Any]:
        if not self.configured:
            raise BillingError("Card checkout is not configured on this server yet. Use the x402 USDC rail or "
                               "open a ticket at /support.", 503)
        headers = {"Authorization": "Basic " + base64.b64encode((self._key + ":").encode()).decode(),
                   "User-Agent": "KDPCoverFix-Billing/1.0", "Stripe-Version": "2024-06-20"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        url, body = STRIPE_API_BASE + path, None
        encoded = urllib.parse.urlencode(flatten_form(params or {}))
        if method == "GET":
            url += ("?" + encoded) if encoded else ""
        else:
            body = encoded.encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            status, text = self._http(method, url, headers, body)
        except Exception as exc:
            raise BillingError(f"Stripe request failed: {type(exc).__name__}") from None
        try:
            data = json.loads(text)
        except ValueError:
            raise BillingError("Stripe returned a non-JSON response") from None
        if status >= 400 or not isinstance(data, dict) or "error" in data:
            err = data.get("error") if isinstance(data, dict) and isinstance(data.get("error"), dict) else {}
            raise BillingError(str(err.get("message") or f"Stripe HTTP {status}"), 404 if status == 404 else 502)
        return data


def new_order_id() -> str:
    return "ord_" + secrets.token_urlsafe(24)


def _expire_order(store: Store, order_id: str, reason: str) -> None:
    store.execute("UPDATE orders SET status='expired', status_reason=?, updated_at=? WHERE order_id=? AND status='pending'",
                  (reason, int(time.time()), order_id))


def reconcile_single_pending(client: StripeClient, store: Store, job_id: str) -> None:
    """Settle or expire abandoned $15 checkouts on job_id so a new one can start. Paid sessions are applied first."""
    now = int(time.time())
    for order in store.all("SELECT * FROM orders WHERE job_id=? AND plan='single_cover' AND status='pending'", (job_id,)):
        sid, lookup_failed = order["stripe_session_id"], False
        if sid and client.configured:
            try:
                session = client.request("GET", f"/v1/checkout/sessions/{sid}")
            except BillingError:
                session, lookup_failed = None, True
            if session is not None:
                if session.get("payment_status") == "paid":
                    try:
                        apply_paid_session(store, session)
                    except BillingError:
                        pass
                    continue
                if session.get("status") == "expired":
                    _expire_order(store, order["order_id"], "checkout_expired")
                    continue
                if session.get("status") == "open":
                    continue
        if now - int(order["created_at"]) > PENDING_STALE_SECONDS and not lookup_failed:
            _expire_order(store, order["order_id"], "checkout_abandoned")


def claim_job(store: Store, job_id: str, rail: str, order_id: Optional[str] = None) -> str:
    """Serialize pack and x402 payments for one job. Returns a token for release_job_claim.

    An unexpired $15 checkout reserves its job, so pack and x402 must not pay for the same cover meanwhile
    (unless order_id is that checkout's own order)."""
    token = secrets.token_hex(8)
    now = int(time.time())

    def run(conn: sqlite3.Connection):
        pending = conn.execute("SELECT order_id FROM orders WHERE job_id=? AND plan='single_cover' AND status='pending' "
                               "AND created_at>?", (job_id, now - PENDING_STALE_SECONDS)).fetchone()
        if pending and pending["order_id"] != order_id:
            raise BillingError("A $15 card checkout is open for this cover. Finish it, or retry after it expires "
                               f"({CHECKOUT_TTL_SECONDS // 60} minutes).", 409)
        conn.execute("DELETE FROM job_claims WHERE job_id=? AND created_at<=?", (job_id, now - CLAIM_STALE_SECONDS))
        if conn.execute("SELECT 1 FROM job_claims WHERE job_id=?", (job_id,)).fetchone():
            raise BillingError("A payment for this cover is already in progress. Retry in a moment.", 409)
        conn.execute("INSERT INTO job_claims (job_id, rail, token, created_at) VALUES (?,?,?,?)", (job_id, rail, token, now))
    store.transaction(run)
    return token


def release_job_claim(store: Store, job_id: str, token: str) -> None:
    store.execute("DELETE FROM job_claims WHERE job_id=? AND token=?", (job_id, token))


def create_checkout(client: StripeClient, store: Store, plan: str, base_url: str, job_id: Optional[str] = None) -> Dict[str, Any]:
    if plan not in PLANS:
        raise BillingError("plan must be one of: " + ", ".join(PLANS), 400)
    spec = PLANS[plan]
    if plan == "single_cover":
        job = store.job(job_id or "")
        if not job or job["kind"] != "cover":
            raise BillingError("single_cover needs the job_id of an inspected cover (POST /v1/covers/inspect first)", 400)
        report = json.loads(job["report_json"] or "{}")
        stale = cover_engine.stored_report_refusals(report)
        if not report.get("fixable") or stale:
            raise BillingError("This cover failed the eligibility gate, so it is not for sale: "
                               + " ".join(report.get("refusal_reasons") or stale), 422)
        if not report.get("fix_needed", True):
            raise BillingError("This cover already matches KDP; there is nothing to repair.", 409)
        if job["paid_via"]:
            raise BillingError("This cover is already paid for. Open your order page or GET /v1/jobs/{job_id}/cover.pdf.", 409)
        if not job["source_path"] or not Path(job["source_path"]).is_file():
            raise BillingError("The source upload has passed its retention window. Inspect the cover again (free).", 410)
    if not client.configured:
        raise BillingError("Card checkout is not configured on this server yet. Use the x402 USDC rail or open a "
                           "ticket at /support.", 503)
    if plan == "single_ads_sheet" and job_id:
        ajob = store.job(job_id)
        if not ajob or ajob["kind"] != "ads":
            raise BillingError("single_ads_sheet job_id must reference an analyzed ads job", 400)
        if ajob["paid_via"]:
            raise BillingError("This ads bulk sheet is already paid for.", 409)
    if plan == "single_cover":
        reconcile_single_pending(client, store, job_id)
    order_id = new_order_id()
    now = int(time.time())
    bound = job_id if plan == "single_cover" else (job_id if plan == "single_ads_sheet" and job_id else None)
    if plan == "single_cover":
        cur = store.execute(
            "INSERT INTO orders (order_id, plan, status, amount_cents, credits_total, job_id, created_at, updated_at) "
            "SELECT ?,?,'pending',?,?,?,?,? WHERE ? IS NULL OR ("
            "EXISTS (SELECT 1 FROM jobs WHERE job_id=? AND paid_via IS NULL AND source_path IS NOT NULL) "
            "AND NOT EXISTS (SELECT 1 FROM orders WHERE job_id=? AND plan='single_cover' AND status IN ('pending','paid')) "
            "AND NOT EXISTS (SELECT 1 FROM job_claims WHERE job_id=? AND created_at>?))",
            (order_id, plan, spec["amount_cents"], spec["credits"], bound, now, now, bound, bound, bound, bound,
             now - CLAIM_STALE_SECONDS))
    else:
        cur = store.execute(
            "INSERT INTO orders (order_id, plan, status, amount_cents, credits_total, job_id, created_at, updated_at) "
            "VALUES (?,?,'pending',?,?,?,?,?)",
            (order_id, plan, spec["amount_cents"], spec["credits"], bound, now, now))
    if cur.rowcount != 1:
        extra_resume = {}
        existing = store.one("SELECT order_id, stripe_session_id, status FROM orders WHERE job_id=? AND plan='single_cover' "
                             "AND status IN ('pending','paid') ORDER BY created_at DESC LIMIT 1", (bound,))
        if existing and existing["status"] == "pending" and existing["stripe_session_id"] and client.configured:
            try:
                sess = client.request("GET", f"/v1/checkout/sessions/{existing['stripe_session_id']}")
                if isinstance(sess.get("url"), str) and sess["url"].startswith("https://"):
                    extra_resume = {"resume_checkout_url": sess["url"], "order_id": existing["order_id"]}
            except BillingError:
                pass
        raise BillingError("This cover already has an open or paid checkout. Finish that checkout, or retry after it "
                           f"expires ({CHECKOUT_TTL_SECONDS // 60} minutes).", 409, extra_resume)
    price: Dict[str, Any] = {"currency": "usd", "unit_amount": spec["amount_cents"],
                             "product_data": {"name": spec["name"], "description": spec["description"]}}
    if spec["mode"] == "subscription":
        price["recurring"] = {"interval": spec["interval"]}
    metadata = {"service": SERVICE, "plan": plan, "order_id": order_id}
    if job_id and plan in ("single_cover", "single_ads_sheet"):
        metadata["job_id"] = job_id
    params: Dict[str, Any] = {
        "mode": spec["mode"], "line_items": [{"quantity": 1, "price_data": price}], "metadata": metadata,
        "client_reference_id": order_id,
        "success_url": f"{base_url}/order/{order_id}?session_id={{CHECKOUT_SESSION_ID}}",
        "cancel_url": (f"{base_url}/?checkout=cancelled&job={job_id}#inspect" if plan == "single_cover" and job_id else (f"{base_url}/ads?checkout=cancelled&job={job_id}" if plan == "single_ads_sheet" and job_id else f"{base_url}/?checkout=cancelled#pricing")),
        "custom_text": {"submit": {"message": f"Your order key is {order_id}. Keep it: it re-downloads your files. "
                                              f"Terms: {base_url}/terms"}},
    }
    if bound:
        params["expires_at"] = now + CHECKOUT_TTL_SECONDS
    if spec["mode"] == "subscription":
        params["subscription_data"] = {"metadata": metadata}
    else:
        params["payment_intent_data"] = {"metadata": metadata, "description": spec["name"]}
    try:
        session = client.request("POST", "/v1/checkout/sessions", params, idempotency_key=order_id)
    except BillingError:
        store.execute("UPDATE orders SET status='failed', status_reason='checkout_create_failed', updated_at=? "
                      "WHERE order_id=?", (int(time.time()), order_id))
        raise
    url = session.get("url")
    if not isinstance(url, str) or not url.startswith("https://"):
        store.execute("UPDATE orders SET status='failed', status_reason='checkout_url_missing', updated_at=? "
                      "WHERE order_id=? AND status='pending'", (int(time.time()), order_id))
        raise BillingError("Stripe did not return a hosted checkout URL")
    store.execute("UPDATE orders SET stripe_session_id=?, livemode=?, updated_at=? WHERE order_id=?",
                  (session.get("id"), 1 if session.get("livemode") else 0, int(time.time()), order_id))
    return {"order_id": order_id, "plan": plan, "checkout_url": url, "checkout_session_id": session.get("id"),
            "amount_usd": f"{spec['amount_cents'] / 100:.2f}", "mode": spec["mode"],
            "order_url": f"{base_url}/order/{order_id}"}


# --------------------------------------------------------------------------- webhooks
def webhook_secret() -> str:
    return os.environ.get("KDPPREFLIGHT_STRIPE_WEBHOOK_SECRET", "").strip()


def stripe_signature(payload: bytes, secret: str, timestamp: int) -> str:
    sig = hmac.new(secret.encode(), str(timestamp).encode() + b"." + payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={sig}"


def verify_stripe_signature(payload: bytes, header: Optional[str], secret: str, now: Optional[int] = None,
                            tolerance: int = WEBHOOK_TOLERANCE_SECONDS) -> int:
    if not secret:
        raise BillingError("Webhook secret is not configured (KDPPREFLIGHT_STRIPE_WEBHOOK_SECRET)", 503)
    if not header:
        raise BillingError("Missing Stripe-Signature header", 400)
    timestamp, signatures = None, []
    for part in header.split(","):
        k, _, v = part.strip().partition("=")
        if k == "t":
            timestamp = v
        elif k == "v1" and v:
            signatures.append(v)
    if not timestamp or not timestamp.isdigit() or not signatures:
        raise BillingError("Malformed Stripe-Signature header", 400)
    expected = stripe_signature(payload, secret, int(timestamp)).split("v1=", 1)[1]
    if not any(hmac.compare_digest(expected, s) for s in signatures):
        raise BillingError("Stripe-Signature does not match this payload", 400)
    current = int(now if now is not None else time.time())
    if abs(current - int(timestamp)) > tolerance:
        raise BillingError("Stripe-Signature timestamp is outside the 5-minute tolerance", 400)
    return int(timestamp)


def _ref(value: Any) -> Optional[str]:
    value = value.get("id") if isinstance(value, dict) else value
    return value if isinstance(value, str) and _STRIPE_ID_RE.fullmatch(value) else None


def apply_paid_session(store: Store, session: Dict[str, Any]) -> Dict[str, Any]:
    """Every check a Checkout Session must pass before it activates an order. Idempotent."""
    metadata = session.get("metadata") or {}
    order_id = metadata.get("order_id") or session.get("client_reference_id")
    plan = metadata.get("plan")
    if metadata.get("service") != SERVICE or plan not in PLANS or not isinstance(order_id, str) or not ORDER_RE.fullmatch(order_id):
        raise BillingError("Checkout session does not belong to a KDP CoverFix order", 403)
    order = store.one("SELECT * FROM orders WHERE order_id=?", (order_id,))
    if not order:
        raise BillingError("Unknown order", 404)
    spec = PLANS[plan]
    if order["plan"] != plan:
        raise BillingError("Plan mismatch between order and session", 403)
    if order["stripe_session_id"] and session.get("id") and order["stripe_session_id"] != session.get("id"):
        raise BillingError("Session id mismatch for this order", 403)
    if session.get("status") not in (None, "complete") or session.get("payment_status") != "paid":
        raise BillingError("Checkout session is not complete and paid", 402)
    if int(session.get("amount_total") or 0) != spec["amount_cents"] or str(session.get("currency", "")).lower() != "usd":
        raise BillingError("Paid amount does not match the plan price", 403)
    if order["status"] in ("refunded", "canceled"):
        return {"order_id": order_id, "status": order["status"], "changed": False}
    now = int(time.time())
    changed = order["status"] != "paid"
    store.execute("UPDATE orders SET status='paid', paid_at=COALESCE(paid_at, ?), stripe_session_id=COALESCE(stripe_session_id, ?), "
                  "stripe_payment_intent=COALESCE(?, stripe_payment_intent), stripe_subscription=COALESCE(?, stripe_subscription), "
                  "stripe_customer=COALESCE(?, stripe_customer), livemode=?, updated_at=? WHERE order_id=?",
                  (now, session.get("id"), _ref(session.get("payment_intent")), _ref(session.get("subscription")),
                   _ref(session.get("customer")), 1 if session.get("livemode") else 0, now, order_id))
    return {"order_id": order_id, "status": "paid", "changed": changed, "plan": plan}


def handle_event(store: Store, event: Dict[str, Any]) -> Dict[str, Any]:
    event_id, etype = event.get("id"), event.get("type")
    if not isinstance(event_id, str) or not event_id.startswith("evt_") or not isinstance(etype, str):
        raise BillingError("Malformed Stripe event", 400)
    seen = store.one("SELECT result FROM stripe_events WHERE event_id=?", (event_id,))
    if seen:
        return {"received": True, "duplicate": True, "event_id": event_id, "result": json.loads(seen["result"] or "{}")}
    obj = (event.get("data") or {}).get("object") or {}
    result: Dict[str, Any] = {"handled": False}
    order_id = None
    try:
        if etype in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
            if obj.get("payment_status") == "paid":
                result = {"handled": True, **apply_paid_session(store, obj)}
                order_id = result.get("order_id")
            else:
                result = {"handled": False, "reason": "awaiting asynchronous payment"}
        elif etype == "charge.refunded":
            pi = _ref(obj.get("payment_intent"))
            order = store.one("SELECT * FROM orders WHERE stripe_payment_intent=?", (pi,)) if pi else None
            if order:
                refunded = max(0, int(obj.get("amount_refunded") or 0))
                full = refunded >= int(obj.get("amount") or order["amount_cents"])
                status = "refunded" if full else order["status"]
                remaining = max(0, order["amount_cents"] - refunded)
                # pro rata pack refund: only the paid fraction of credits stays spendable (used credits are kept)
                cap = (remaining * PLANS["cover_pack_12"]["credits"] // order["amount_cents"]
                       if order["plan"] == "cover_pack_12" and order["amount_cents"] > 0 else order["credits_total"])
                store.execute("UPDATE orders SET status=?, credits_total=MAX(credits_used, MIN(credits_total, ?)), "
                              "status_reason=?, updated_at=? WHERE order_id=?",
                              (status, cap, "refunded" if full else "partial_refund", int(time.time()), order["order_id"]))
                order_id = order["order_id"]
                result = {"handled": True, "order_id": order_id, "status": status}
        elif etype in ("customer.subscription.deleted", "customer.subscription.updated"):
            sub = _ref(obj.get("id"))
            order = store.one("SELECT * FROM orders WHERE stripe_subscription=?", (sub,)) if sub else None
            if order:
                st = obj.get("status")
                status = "paid" if st in ("active", "trialing") else ("canceled" if etype.endswith("deleted") or st in (
                    "canceled", "incomplete_expired") else "past_due")
                store.execute("UPDATE orders SET status=?, status_reason=?, updated_at=? WHERE order_id=?",
                              (status, f"subscription_{st}", int(time.time()), order["order_id"]))
                order_id = order["order_id"]
                result = {"handled": True, "order_id": order_id, "status": status}
        elif etype == "invoice.paid":
            sub = _ref(obj.get("subscription"))
            order = store.one("SELECT * FROM orders WHERE stripe_subscription=?", (sub,)) if sub else None
            if order and order["status"] in ("past_due", "paid"):
                store.execute("UPDATE orders SET status='paid', status_reason='invoice_paid', updated_at=? WHERE order_id=?",
                              (int(time.time()), order["order_id"]))
                order_id = order["order_id"]
                result = {"handled": True, "order_id": order_id, "status": "paid"}
    except BillingError as exc:
        result = {"handled": False, "error": str(exc)}
    store.execute("INSERT OR IGNORE INTO stripe_events (event_id, type, order_id, result, received_at) VALUES (?,?,?,?,?)",
                  (event_id, etype, order_id, json.dumps(result, sort_keys=True), int(time.time())))
    return {"received": True, "duplicate": False, "event_id": event_id, "result": result}


def sync_order(client: StripeClient, store: Store, order_id: str) -> Dict[str, Any]:
    """Pull path for lossless delivery when a webhook is late or lost."""
    order = get_order(store, order_id)
    if order["status"] != "pending" or not order["stripe_session_id"] or not client.configured:
        return order
    try:
        session = client.request("GET", f"/v1/checkout/sessions/{order['stripe_session_id']}")
        if session.get("payment_status") == "paid":
            apply_paid_session(store, session)
    except BillingError:
        pass
    return get_order(store, order_id)


def get_order(store: Store, order_id: str) -> Dict[str, Any]:
    if not isinstance(order_id, str) or not ORDER_RE.fullmatch(order_id):
        raise BillingError("Unknown order", 404)
    order = store.one("SELECT * FROM orders WHERE order_id=?", (order_id,))
    if not order:
        raise BillingError("Unknown order", 404)
    return order


def public_order(order: Dict[str, Any]) -> Dict[str, Any]:
    spec = PLANS.get(order["plan"], {})
    return {"order_id": order["order_id"], "plan": order["plan"], "plan_name": spec.get("name"),
            "status": order["status"], "amount_usd": f"{order['amount_cents'] / 100:.2f}",
            "credits_total": order["credits_total"], "credits_used": order["credits_used"],
            "credits_remaining": max(0, order["credits_total"] - order["credits_used"]) if spec.get("scope") == "cover" else None,
            "job_id": order["job_id"], "created_at": order["created_at"], "paid_at": order["paid_at"],
            "livemode": bool(order["livemode"])}


# --------------------------------------------------------------------------- entitlements
def redeem_cover_credit(store: Store, order_id: str, job_id: str) -> Dict[str, Any]:
    """Atomically spend one cover credit on job_id. Re-redeeming the same job is free (idempotent)."""
    def run(conn: sqlite3.Connection):
        order = conn.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
        if not order:
            raise BillingError("Unknown order", 404)
        order = dict(order)
        if PLANS.get(order["plan"], {}).get("scope") != "cover":
            raise BillingError("This order is not a cover repair order", 403)
        if order["status"] != "paid":
            raise BillingError(f"Order is {order['status']}, not paid", 402)
        job = conn.execute("SELECT order_id, paid_via FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if not job:
            raise BillingError("Unknown job", 404)
        if job["order_id"] == order_id:
            return {"charged": False, "credits_remaining": order["credits_total"] - order["credits_used"]}
        if job["paid_via"]:
            return {"charged": False, "credits_remaining": order["credits_total"] - order["credits_used"]}
        if order["plan"] == "single_cover" and order["job_id"] and order["job_id"] != job_id:
            raise BillingError("This $15 order is bound to a different cover. Buy the 12-cover pack for more covers.", 403)
        if order["credits_used"] >= order["credits_total"]:
            raise BillingError("No cover credits left on this order", 402)
        conn.execute("UPDATE orders SET credits_used=credits_used+1, updated_at=? WHERE order_id=?", (int(time.time()), order_id))
        conn.execute("UPDATE jobs SET order_id=?, paid_via='order', updated_at=? WHERE job_id=?", (order_id, int(time.time()), job_id))
        return {"charged": True, "credits_remaining": order["credits_total"] - order["credits_used"] - 1}
    return store.transaction(run)


def ads_pro_active(store: Store, order_id: Optional[str]) -> bool:
    if not order_id or not ORDER_RE.fullmatch(order_id):
        return False
    order = store.one("SELECT plan, status FROM orders WHERE order_id=?", (order_id,))
    return bool(order and order["plan"] == "ads_pro_monthly" and order["status"] == "paid")


# --------------------------------------------------------------------------- x402
_kernel = None


def kernel():
    global _kernel
    if _kernel is None:
        spec = importlib.util.spec_from_file_location("playrockets_shared_kernel", ROOT.parent / "shared_kernel" / "kernel.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _kernel = mod
    return _kernel


def x402_accepts(base_url: str, resource_path: str, description: str) -> List[Dict[str, Any]]:
    resource = base_url + resource_path
    return [
        {"scheme": "exact", "network": "base", "chainId": 8453, "maxAmountRequired": X402_ATOMIC,
         "amountUsdc": X402_PRICE_USDC, "asset": BASE_USDC_CONTRACT, "payTo": os.environ["PLAYROCKETS_BASE_USDC_WALLET"],
         "resource": resource, "description": description, "mimeType": "application/json", "maxTimeoutSeconds": 900,
         "proofHeader": "X-Payment-TxHash"},
        {"scheme": "exact", "network": "solana", "maxAmountRequired": X402_ATOMIC, "amountUsdc": X402_PRICE_USDC,
         "asset": SOLANA_USDC_MINT, "payTo": os.environ["PLAYROCKETS_SOLANA_USDC_WALLET"], "resource": resource,
         "description": description, "mimeType": "application/json", "maxTimeoutSeconds": 900,
         "proofHeader": "X-Payment-Solana-Signature"},
    ]


def x402_challenge(base_url: str, resource_path: str, description: str, reason: str) -> Dict[str, Any]:
    return {"x402Version": 1, "error": "PAYMENT_REQUIRED", "reason": reason,
            "accepts": x402_accepts(base_url, resource_path, description),
            "alternatives": {"stripe_checkout": base_url + "/v1/checkout",
                             "plans": {k: v["label"] for k, v in PLANS.items()},
                             "order_header": "X-Order-Id"}}


def x402_header_value(challenge: Dict[str, Any]) -> str:
    return base64.b64encode(json.dumps({"x402Version": 1, "accepts": challenge["accepts"]}, separators=(",", ":")).encode()).decode()


def verify_x402(store: Store, product: str, base_tx: Optional[str], solana_sig: Optional[str],
                job_id: Optional[str] = None, verifier: Optional[Callable] = None) -> Dict[str, Any]:
    """On-chain verification through the shared Play Rockets kernel (atomic anti-replay ledger)."""
    tx = (base_tx or solana_sig or "").strip()
    if not tx:
        raise BillingError("Missing x402 payment proof", 402)
    if store.one("SELECT tx_ref FROM x402_payments WHERE tx_ref=?", (tx,)):
        raise BillingError("x402 payment already used", 402)
    if verifier is None:
        k = kernel()
        verifier = k.verify_base_usdc_x402_payment if base_tx else k.verify_solana_usdc_x402_payment
    ok, message, proof = verifier(tx, X402_PRICE_USDC, SERVICE)
    if not ok:
        raise BillingError(f"x402 payment not accepted: {message}", 402)
    network = "base-mainnet" if base_tx else "solana-mainnet"
    try:
        store.execute("INSERT INTO x402_payments (tx_ref, network, product, job_id, proof_json, created_at) VALUES (?,?,?,?,?,?)",
                      (tx, network, product, job_id, json.dumps(proof or {}, sort_keys=True), int(time.time())))
    except sqlite3.IntegrityError:
        raise BillingError("x402 payment already used", 402) from None
    return {"rail": "x402", "network": network, "tx_ref": tx, "amount_usdc": X402_PRICE_USDC}
