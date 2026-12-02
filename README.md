# Claw — TMview Live Data Bridge

A modular, configuration-driven Python 3.12 backend bridge that fetches live public trademark search results from [TMview](https://www.tmdn.org/tmview/) via configured outbound proxies and exposes `GET /search` and `GET /health`. It runs identically on **Render** (via a thin FastAPI/Uvicorn wrapper `src/app.py`) and **AWS Lambda + API Gateway HTTP API v2.0** (`src/handler.py` + `template.yaml`).

---

## Verification Status

| Area | Status | Notes |
|---|---|---|
| Upstream endpoint & payload discovery | **BROWSER VERIFIED** | Chrome DevTools Network capture (`POST /tmview/api/search/results?translate=true`) |
| Offline unit & integration suite | **OFFLINE TESTED** | 87 `pytest` tests (mocked `requests.Session`, synthetic fixtures, FastAPI `TestClient`) |
| Local Uvicorn startup & routing | **LOCAL VERIFIED** | `uvicorn src.app:app --workers 1 --limit-concurrency 10` tested locally |
| Live Python search & pagination | **PYTHON VERIFIED** | Live `"nike"` page 1 & page 2 returned 30 non-overlapping `ST13` records each (`total_results: 15989`) |
| Live proxy egress & rotation | **PROXY VERIFIED** | Round-robin rotation across 2 Webshare datacenter proxies (`45.38.107.97` and `198.23.243.226`) |
| AWS SAM template & Lambda zip | **PREPARED (BLOCKED BY ACCOUNT)** | `sam validate --lint` passed; `aws lambda`/`cloudformation` blocked by `SubscriptionRequiredException`/`OptInRequired` |
| Render public cloud endpoint | **PENDING** | `render.yaml` & `src/app.py` ready; awaiting GitHub push + Render deployment |

---

## Architecture

```mermaid
flowchart LR
    Client["API Client"] --> RenderOrAPIGW["Render FastAPI (src/app.py) OR API Gateway HTTP API v2.0"]
    RenderOrAPIGW --> Handler["Shared Handler (src/handler.py)"]
    Handler --> ProxyMgr["ProxyManager (src/services/proxy.py)"]
    Handler --> Adapter["TMviewAdapter (src/adapters/tmview.py)"]
    Adapter --> Http["HttpClient (src/services/http_client.py)"]
    ProxyMgr --> Http
    Http -->|"Selected proxy route (TLS verified)"| Proxy["Webshare Outbound Proxies"]
    Proxy -->|"POST /tmview/api/search/results"| TMview["TMview Upstream API"]
    Proxy -->|"GET IP-Echo"| Echo["IP-Echo Service"]
```

---

## Project Structure

```text
TMview/
├── .env.example
├── .gitignore
├── .samignore
├── README.md
├── render.yaml
├── requirements.txt
├── requirements-render.txt
├── requirements-dev.txt
├── template.yaml
├── docs/
│   ├── deployment.md
│   ├── endpoint_discovery.md
│   └── technical_writeup.md
├── scripts/
│   ├── package_lambda.py
│   └── verify_tmview.py
├── src/
│   ├── __init__.py
│   ├── app.py
│   ├── config.py
│   ├── exceptions.py
│   ├── handler.py
│   ├── schemas.py
│   ├── adapters/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   └── tmview.py
│   └── services/
│       ├── __init__.py
│       ├── http_client.py
│       └── proxy.py
└── tests/
    ├── fixtures/
    │   ├── __init__.py
    │   └── tmview_synthetic.py
    ├── test_app.py
    ├── test_handler.py
    ├── test_health.py
    ├── test_proxy.py
    └── test_tmview.py
```

---

## Local Setup & Running

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Run offline tests, linting, and syntax checks (zero live requests):

```powershell
.\.venv\Scripts\python.exe -m ruff check src tests scripts
.\.venv\Scripts\python.exe -m compileall -q src tests scripts
.\.venv\Scripts\python.exe -m pytest -v
```

Run the FastAPI server locally (with `.env` or `$env:PROXY_URLS` configured):

```powershell
.\.venv\Scripts\python.exe -m uvicorn src.app:app --host 127.0.0.1 --port 8000 --workers 1 --limit-concurrency 10
```

---

## Render Deployment (Primary Cloud Target)

1. Push the repository to GitHub (confirm `.env`, `.venv`, `*.pdf`, `dist/`, and `*.zip` are ignored).
2. In the **Render Dashboard**, choose **New + -> Web Service** (or **Blueprint** using `render.yaml`) and connect your GitHub repository.
3. Configure service settings:
   - **Environment / Runtime:** `Python 3` (`PYTHON_VERSION=3.12.8`)
   - **Plan:** `Free` (`$0/month`; note free instances spin down after ~15 minutes of inactivity and incur a ~30–60s cold start on the next request)
   - **Build Command:** `pip install -r requirements-render.txt`
   - **Start Command:** `uvicorn src.app:app --host 0.0.0.0 --port $PORT --workers 1 --limit-concurrency 10`
   - **Health Check Path:** `/livez` (internal liveness probe returning `200` `{"status":"live"}` with zero proxy or TMview calls, leaving the assignment's `GET /health` endpoint unchanged)
4. Add private **Environment Variables** in Render Dashboard (never commit credentials):
   - `PROXY_URLS` (your rotated Webshare proxy URLs, comma-separated)
   - `PROXY_ROTATION_STRATEGY=round_robin`
   - `TMVIEW_SEARCH_URL=https://www.tmdn.org/tmview/api/search/results?translate=true`
   - `TMVIEW_SOURCE_URL_BASE=https://www.tmdn.org/tmdsview-cdc/trademark/data`
   - `TMVIEW_PAGE_SIZE=30`
   - `TMVIEW_MAX_QUERY_LENGTH=200`
   - `TMVIEW_REQUEST_DELAY_SECONDS=0.3`
   - `HTTP_CONNECT_TIMEOUT=3.0`
   - `HTTP_READ_TIMEOUT=7.0`
   - `HTTP_MAX_RETRIES=1`
   - `IP_ECHO_URL=https://api.ipify.org?format=json`
   - `SEARCH_RATE_LIMIT_PER_MINUTE=12` (conservative `/search` sliding-window limit)
   - `LOG_LEVEL=INFO`

---

## AWS SAM Deployment (Prepared Fallback)

AWS SAM (`template.yaml` + `scripts/package_lambda.py` + `docs/deployment.md`) is validated (`sam validate --lint` passed) and packaged (`dist/tmview-bridge.zip`), with Secrets Manager integration (`PROXY_SECRET_ARN`), but could not be deployed because the AWS account returned `SubscriptionRequiredException`/`OptInRequired` during Lambda/CloudFormation calls.

---

## Known Limitations

- **Render Free-Tier Sleep:** Render Free Web Services sleep after ~15 minutes of inactivity, causing a ~30–60s cold-start delay on the first request after idle (outbound HTTP/HTTPS proxies are permitted on Render Free, and the service stays reachable for the 5-day evaluation period as long as proxy credits remain active).
- **Process-Local Round-Robin:** In-memory round-robin index resets on container restarts/cold starts (`--workers 1` keeps rotation deterministic within a running instance).
- **No Block Circumvention:** HTTP `403` and `429` immediately return sanitized `502`/`429` responses without rotating proxies to bypass limits.
