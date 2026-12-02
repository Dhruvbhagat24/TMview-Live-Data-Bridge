# Claw — TMview Live Data Bridge: Technical Write-Up

*(Note: Keep under 1.5 pages when exported. All claims below reflect actual verified results; Render cloud deployment is marked `PENDING` until live URL testing completes.)*

---

## A. How the Data Endpoint Was Discovered

A plain `GET https://www.tmdn.org/tmview/` returns only the client-side SPA shell. Automated Chrome DevTools MCP failed to attach locally (`DevToolsActivePort` missing), so I inspected `https://www.tmdn.org/tmview/` manually in Chrome DevTools (`Network` -> `Fetch/XHR`) while searching `"nike"` and clicking to page 2. Typing triggered an unnecessary autocomplete endpoint (ignored to minimize traffic); submitting the search triggered the real results API.

## B. Verified Request & Response Contract

- **Endpoint:** `POST https://www.tmdn.org/tmview/api/search/results?translate=true` (`Content-Type: application/json`)
- **Page 1 Body:** `{"page": "1", "pageSize": "30", "criteria": "C", "basicSearch": "nike", "newPage": true, "fields": ["ST13", "markImageURI", "tmName", "tmOffice", "applicationNumber", "applicationDate", "tradeMarkStatus", "niceClass", "applicantName"]}`
- **Page 2 Diff:** `"page": "2"` (1-based string) and omits `"newPage"`.
- **Headers & Session:** Standard public fetch headers (`Accept`, `Content-Type`, `Origin: https://www.tmdn.org`, `Referer: https://www.tmdn.org/tmview/`, `User-Agent`) succeeded directly from Python `requests` via proxy with HTTP `200 OK` JSON; no copied browser cookies or priming call were required.
- **Response Mapping:** `totalResults` (`15989` for `"nike"`) -> `total_results`; `tradeMarks` (30 items) -> `results` (`count = len(results)`); `niceClass` -> `int[]`; `applicantName` array -> Unicode-safe `"; "` string; `ST13` -> `source_url` (`https://www.tmdn.org/tmdsview-cdc/trademark/data/{st13}`). Live Python runs returned `0` overlapping `ST13` records between page 1 and page 2.

## C. What Broke & How It Was Fixed

1. **Empty `page` Edge Case:** `validate_search_input` initially treated `?page=` identically to omitted `page`, defaulting both to `1`. Fixed so omitted `page` defaults to `1` while explicitly empty `page=""` returns HTTP `400`.
2. **Environment Proxy & Redirect Leaks:** `requests.Session` defaults to `trust_env=True` and `allow_redirects=True`. Disabled `trust_env` so OS `HTTP_PROXY` vars cannot override `ProxyManager`, disabled implicit redirects (`allow_redirects=False`) to reject `3xx` hops, and redacted credentials from `AppConfig.__repr__` and `ProxyRoute.__repr__`.
3. **AWS Account Block (`SubscriptionRequiredException` / `OptInRequired`):** `aws sts get-caller-identity` succeeded on account `383698854497`, and `sam validate --lint` passed on `template.yaml` + Python 3.12 `dist/tmview-bridge.zip`, but `aws lambda` and `aws cloudformation` failed at the account level (`SubscriptionRequiredException` / `OptInRequired`). Per the brief (*"AWS Lambda + API Gateway preferred; any cloud is OK"*), I pivoted to **Render** via a thin FastAPI/Uvicorn wrapper (`src/app.py`) delegating directly to the same `handle_request` core.

## D. Proxy Configuration, Rotation & Evidence

- **Setup:** Two authorised Webshare datacenter proxies configured via `PROXY_URLS` (never committed). Direct egress fallback is strictly disabled (`ConfigurationError` -> HTTP `503` if unconfigured).
- **Strategy:** `ProxyManager` selects one route per logical request (`round_robin` by default, or `random`, plus optional `{session}` template expansion). It never rotates around `403` or `429` (preserving `Retry-After`). The same selected `ProxyRoute` serves both TMview and `IP_ECHO_URL` (`https://api.ipify.org?format=json`, validated via `ipaddress.ip_address`).
- **Local Live Evidence:**
  - IP-echo rotation across 3 sequential calls: `45.38.107.97` -> `198.23.243.226` -> `45.38.107.97`.
  - Live `lambda_handler` `"nike"` search: Page 1 exited `45.38.107.97` (`total_results=15989`, `count=30`); Page 2 (after `1.5s` delay) exited `198.23.243.226` (`total_results=15989`, `count=30`, `0` ST13 overlap).
- **Cloud Evidence:** `PENDING` (awaiting Render deploy).

## E. Deployment & Secrets Management

- **Render (`render.yaml`, `src/app.py`, `requirements-render.txt`):** Synchronous FastAPI routes (`def`) run in Starlette's threadpool so `requests` never blocks Uvicorn's event loop; `uvicorn src.app:app --host 0.0.0.0 --port $PORT --workers 1 --limit-concurrency 10`. `PROXY_URLS` is injected via Render's private environment variables (`sync: false`).
- **Preserved AWS SAM Setup (`template.yaml`, `docs/deployment.md`):** Validated SAM template using `PROXY_SECRET_ARN` (AWS Secrets Manager via `boto3`, avoiding `NoEcho`-only plaintext), `30s` timeout budget (`2.0s` connect + `5.0s` read + `1` retry across both calls = `28.6s < 30s`), and API Gateway throttling (`5 req/s`, burst `10`).
- **Repository Hygiene:** `.gitignore` excludes `.env*`, `.venv`, `*.pdf`, `*.zip`, `dist/`, and `build/`; secret scan returned `0` issues across all 32 tracked files.

## F. Limitations & Future Improvements

- **Render Free-Tier Cold Starts:** Free Web Services sleep after ~15 minutes idle (~30–60s cold wake-up), unlike always-warm paid tiers or AWS Lambda.
- **Process-Local State:** Round-robin rotation resets on restarts and is not shared across multiple workers/instances (Redis/DynamoDB could coordinate global rate limits if scaled horizontally).
- **Cloud Verification:** `87` offline `pytest` tests, `ruff`, `compileall`, local Uvicorn, and local live proxy/TMview runs passed; live Render HTTPS verification will be recorded immediately after deployment.
