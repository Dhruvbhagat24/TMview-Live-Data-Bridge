# Claw — TMview Live Data Bridge: Technical Write-Up

**Live Service:** `https://tmview-live-data-bridge-e9rf.onrender.com` (`/health`, `/search?q=nike&page=1`)  
**Status:** `OFFLINE TESTED: PASSED` (90 pytest, Ruff) · `BROWSER VERIFIED` · `PROXY VERIFIED` · `PYTHON VERIFIED` · `CLOUD VERIFIED` (Render) · `AWS DEPLOYMENT: BLOCKED BY ACCOUNT ACTIVATION`

## A. Endpoint Discovery

A plain `GET https://www.tmdn.org/tmview/` returns only the SPA shell. Because Chrome DevTools MCP could not attach locally (`DevToolsActivePort` missing), I inspected `https://www.tmdn.org/tmview/` manually in Chrome DevTools (`Network` -> `Fetch/XHR`) while searching `"nike"` and advancing to page 2. Typing triggered an autocomplete endpoint (not needed; ignored to minimize traffic); submitting the search triggered the trademark results API.

## B. Verified Request & Response Contract

- **Request:** `POST https://www.tmdn.org/tmview/api/search/results?translate=true` (`Content-Type: application/json`)
- **Page 1 Body:** `{"page": "1", "pageSize": "30", "criteria": "C", "basicSearch": "nike", "newPage": true, "fields": ["ST13", "markImageURI", "tmName", "tmOffice", "applicationNumber", "applicationDate", "tradeMarkStatus", "niceClass", "applicantName"]}`
- **Page 2 Diff:** `"page": "2"` (1-based string) and omits `"newPage"`.
- **Headers/Session:** Standard public fetch headers (`Accept`, `Content-Type`, `Origin`, `Referer`, `User-Agent`) succeeded directly from Python `requests` via proxy (`HTTP 200`, `application/json`) without copied browser cookies or priming calls.
- **Mapping & Excerpt:** `totalResults` (`15989`) -> `total_results`; `tradeMarks` (30 rows) -> `results` (`count = len(results)`); `niceClass` -> `int[]`; `applicantName` -> Unicode-safe `"; "` string; `ST13` -> `source_url` (`https://www.tmdn.org/tmdsview-cdc/trademark/data/{st13}`). Example organizational record (page 1 excerpt): `{"name": "NIKE", "office": "CR", "status": "Registered", "application_number": "2002-000163", "nice_classes": [9], "applicant": "NIKE INNOVATE C.V.", "application_date": "2002-01-10T12:00:00.000Z", "st13": "CR500002002000163", "source_url": "https://www.tmdn.org/tmdsview-cdc/trademark/data/CR500002002000163"}`.

## C. What Broke & Fixes Applied

1. **Empty `page` Edge Case:** `?page=` initially defaulted to `1`; fixed `validate_search_input` so missing `page` defaults to `1` while explicit `page=""` returns `400`.
2. **Proxy & Redirect Isolation:** Disabled `requests.Session.trust_env` (prevents OS proxy overrides), set `allow_redirects=False` (rejects `3xx` hops), and redacted credentials in `AppConfig.__repr__` and `ProxyRoute.__repr__`.
3. **AWS Account Block -> Render Pivot:** `aws sts get-caller-identity` succeeded and `sam validate --lint` passed on `template.yaml` + Python 3.12 `dist/tmview-bridge.zip`, but AWS Lambda/CloudFormation failed with `SubscriptionRequiredException` and `OptInRequired`. Under the brief's *"any cloud is OK"* allowance, I wrapped the shared `handle_request` core in FastAPI/Uvicorn (`src/app.py`) and deployed to Render.

## D. Proxy, Rotation & Cloud Verification Evidence

- **Setup:** Two authorised Webshare datacenter proxies in `PROXY_URLS` (never committed); direct egress fallback is disabled (`503` if unset). `ProxyManager` uses thread-safe `round_robin` per request, never rotates on `403`/`429` (`Retry-After` preserved), and routes TMview and `IP_ECHO_URL` (`ipaddress` validated) through the same `ProxyRoute`.
- **Deployed Cloud Evidence (`https://tmview-live-data-bridge-e9rf.onrender.com`):**
  - `/livez`: `{"status":"live"}` · `/health`: `{"status":"ok","egress_ip":"45.38.107.97"}`
  - `/search?q=nike&page=1`: `total_results=15989`, `count=30`, `egress_ip="198.23.243.226"`, `fetched_live_at="2026-12-02T17:39:59.933399+00:00"`, ST13 `CR500002002000163` .. `AU500000000503360`.
  - `/search?q=nike&page=2`: `total_results=15989`, `count=30`, `egress_ip="45.38.107.97"`, `fetched_live_at="2026-12-02T17:40:08.935119+00:00"`, ST13 `AR500000001905325` .. `NZ500000000277855` (`0` ST13 overlap across all 60 records).

## E. Deployment & Secrets Management

Render runs `uvicorn src.app:app --host 0.0.0.0 --port $PORT --workers 1 --limit-concurrency 10`, synchronous `def` routes (threadpool-safe for `requests`), `/livez` for platform liveness (avoiding proxy drain), a `12 req/min` sliding-window limiter on `/search`, and private Render env vars for `PROXY_URLS`. `.gitignore` excludes `.env*`, `.venv`, `*.pdf`, `*.zip`, and `dist/`.

## F. Limitations & Future Improvements

Render Free sleeps after ~15m idle (~30–60s cold starts), so uninterrupted uptime is not guaranteed, though the service and Webshare proxies remain provisioned for evaluation. Proxy bandwidth caps, process-local rotation/rate-limit state (`--workers 1`), and undocumented upstream TMview schema changes remain operational risks; future work would activate AWS Secrets Manager + Lambda/API Gateway and add Redis-backed global rate limiting.
