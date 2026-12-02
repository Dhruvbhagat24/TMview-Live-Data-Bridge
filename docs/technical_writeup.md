# Claw — TMview Live Data Bridge: Technical Write-Up

*(Verification status: `OFFLINE TESTED`, `BROWSER VERIFIED`, `PROXY VERIFIED`, `PYTHON VERIFIED`; Render `CLOUD VERIFIED` is `PENDING` deployment.)*

## A. Endpoint Discovery

A plain `GET https://www.tmdn.org/tmview/` returns only the SPA shell. Because Chrome DevTools MCP could not attach (`DevToolsActivePort` missing), I inspected `https://www.tmdn.org/tmview/` manually in Chrome DevTools (`Network` -> `Fetch/XHR`) while searching `"nike"` and navigating to page 2. Typing triggered an unnecessary autocomplete endpoint (ignored to minimize traffic); submitting the search triggered the results endpoint.

## B. Verified Request & Response Contract

- **Request:** `POST https://www.tmdn.org/tmview/api/search/results?translate=true` (`Content-Type: application/json`)
- **Page 1 Payload:** `{"page": "1", "pageSize": "30", "criteria": "C", "basicSearch": "nike", "newPage": true, "fields": ["ST13", "markImageURI", "tmName", "tmOffice", "applicationNumber", "applicationDate", "tradeMarkStatus", "niceClass", "applicantName"]}`
- **Page 2 Diff:** `"page": "2"` (1-based string) and omits `"newPage"`.
- **Headers/Session:** Public fetch headers (`Accept`, `Content-Type`, `Origin`, `Referer`, `User-Agent`) succeeded directly from Python `requests` via proxy (`HTTP 200`, `application/json`) with no copied cookies or priming GET.
- **Mapping:** `totalResults` (`15989`) -> `total_results`; `tradeMarks` (30 rows) -> `results` (`count = len(results)`); `niceClass` -> `int[]`; `applicantName` -> Unicode-safe `"; "` string; `ST13` -> `source_url` (`https://www.tmdn.org/tmdsview-cdc/trademark/data/{st13}`).

## C. What Broke & Fixes Applied

1. **Empty `page` Validation:** `?page=` initially defaulted to `1`. Fixed `validate_search_input` so omitted `page` defaults to `1` while explicit `page=""` returns HTTP `400`.
2. **Proxy & Redirect Isolation:** Disabled `requests.Session.trust_env` (prevents OS `HTTP_PROXY` overrides), disabled implicit redirects (`allow_redirects=False`), and redacted credentials from `AppConfig.__repr__` and `ProxyRoute.__repr__`.
3. **AWS Account Block -> Render Pivot:** `aws sts get-caller-identity` succeeded and `sam validate --lint` passed on `template.yaml` + Python 3.12 `dist/tmview-bridge.zip`, but AWS Lambda/CloudFormation failed with `SubscriptionRequiredException` / `OptInRequired`. Using the brief's allowance (*"any cloud is OK"*), I added a thin FastAPI/Uvicorn wrapper (`src/app.py`) delegating directly to `handle_request`.

## D. Proxy, Rotation & Verification Evidence

- **Config:** Two authorised Webshare datacenter proxies in `PROXY_URLS` (never committed). Direct egress fallback is disabled (`503` if unset).
- **Strategy:** `ProxyManager` picks one route per request (`round_robin` by default, or `random`, plus `{session}` templates) with thread-safe locking. It never rotates around `403` or `429` (`Retry-After` preserved). The same selected `ProxyRoute` serves TMview and `IP_ECHO_URL` (`ipaddress` validated).
- **Local Live Evidence:**
  - IP-echo rotation (3 calls): `45.38.107.97` -> `198.23.243.226` -> `45.38.107.97`.
  - Live `"nike"` search: Page 1 exited `45.38.107.97` (`total_results=15989`, `count=30`); Page 2 (after `1.5s` delay) exited `198.23.243.226` (`count=30`, `0` ST13 overlap).

## E. Deployment & Secrets Management

- **Render (`render.yaml`):** Synchronous FastAPI routes (`def`) run in Starlette's threadpool; `--workers 1 --limit-concurrency 10` plus an in-memory sliding-window `/search` rate limiter (`12 req/min`) protect TMview; `/livez` handles platform liveness without calling `/health` or proxies; `PROXY_URLS` lives in Render private env vars.
- **AWS Fallback (`template.yaml`):** Validated SAM template using `PROXY_SECRET_ARN` (Secrets Manager) and a `28.6s` combined 4-attempt timeout budget (`< 30s`).
- **Repo Hygiene:** `.gitignore` excludes `.env*`, `.venv`, `*.pdf`, `*.zip`, `dist/`, and `build/`; secret audit found `0` exposures.

## F. Limitations & Future Improvements

- Render Free sleeps after ~15m idle (~30–60s cold wake-up); a paid tier or activated AWS account eliminates sleep.
- In-memory rotation and rate limits are process-local (`--workers 1`); multi-instance scaling would use Redis/DynamoDB.
- Cloud URL verification on Render remains `PENDING` deployment.
