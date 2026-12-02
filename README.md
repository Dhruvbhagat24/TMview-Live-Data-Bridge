# Claw — TMview Live Data Bridge

A modular, configuration-driven Python 3.12 integration that fetches live public trademark records from [TMview](https://www.tmdn.org/tmview/) through configured outbound proxies and exposes `GET /search` and `GET /health`. It is deployed live on **Render** (`src/app.py` wrapping the shared `src/handler.py` core) and also includes a validated **AWS SAM** serverless configuration (`template.yaml`).

---

## Live Cloud Deployment (Render)

- **Public Base URL:** `https://tmview-live-data-bridge-e9rf.onrender.com`
- **Health Endpoint:** `https://tmview-live-data-bridge-e9rf.onrender.com/health`
- **Search Endpoint (Page 1):** `https://tmview-live-data-bridge-e9rf.onrender.com/search?q=nike&page=1`
- **Search Endpoint (Page 2):** `https://tmview-live-data-bridge-e9rf.onrender.com/search?q=nike&page=2`
- **Internal Liveness Probe:** `https://tmview-live-data-bridge-e9rf.onrender.com/livez` (returns `{"status":"live"}` with zero external calls)

### Verified Cloud Evidence (User-Captured Live Responses)

- **`GET /livez`:** `{"status":"live"}`
- **`GET /health`:** `{"status":"ok","egress_ip":"45.38.107.97"}`
- **`GET /search?q=nike&page=1`:** `total_results=15989`, `count=30`, `egress_ip="198.23.243.226"`, `fetched_live_at="2026-12-02T17:39:59.933399+00:00"`, ST13 range `CR500002002000163` .. `AU500000000503360`.
- **`GET /search?q=nike&page=2`:** `total_results=15989`, `count=30`, `egress_ip="45.38.107.97"`, `fetched_live_at="2026-12-02T17:40:08.935119+00:00"`, ST13 range `AR500000001905325` .. `NZ500000000277855`.
- **Pagination & Rotation Integrity:** All 7 top-level keys and all 9 result keys present across all 60 returned records, `0` overlapping ST13 identifiers between pages 1 and 2, valid `source_url` construction, and distinct rotating egress IPs (`198.23.243.226` vs. `45.38.107.97`).

Illustrative single-record excerpt (organizational applicant, page 1 first record):

```json
{
  "name": "NIKE",
  "office": "CR",
  "status": "Registered",
  "application_number": "2002-000163",
  "nice_classes": [9],
  "applicant": "NIKE INNOVATE C.V.",
  "application_date": "2002-01-10T12:00:00.000Z",
  "st13": "CR500002002000163",
  "source_url": "https://www.tmdn.org/tmdsview-cdc/trademark/data/CR500002002000163"
}
```

---

## Verification Status

| Area | Status | Notes |
|---|---|---|
| Offline Unit & Integration Suite | **OFFLINE TESTED: PASSED** | 90 `pytest` tests, Ruff lint, and `compileall` syntax checks |
| TMview Endpoint & Payload Discovery | **BROWSER VERIFIED: PASSED** | Chrome DevTools Network capture (`POST /tmview/api/search/results?translate=true`) |
| Proxy Exit IPs & Round-Robin Rotation | **PROXY VERIFIED: PASSED** | Two Webshare proxies (`45.38.107.97`, `198.23.243.226`) |
| Python Adapter & Pagination | **PYTHON VERIFIED: PASSED** | Live `TMviewAdapter` and `lambda_handler` verified on pages 1 & 2 |
| Public Cloud Deployment (Render) | **CLOUD VERIFIED: PASSED** | Based on actual user-captured live responses on `tmview-live-data-bridge-e9rf.onrender.com` |
| AWS Lambda & API Gateway Deploy | **AWS DEPLOYMENT: BLOCKED BY ACCOUNT ACTIVATION** | SAM template & Python 3.12 zip validated; AWS account returned `SubscriptionRequiredException` / `OptInRequired` |

---

## Architecture

```mermaid
flowchart LR
    Client["API Client"] --> Render["Render Web Service (FastAPI + Uvicorn, src/app.py)"]
    Render --> Handler["Shared Handler (src/handler.py)"]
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

## Local Setup, Testing & Packaging

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m ruff check src tests scripts
.\.venv\Scripts\python.exe -m compileall -q src tests scripts
.\.venv\Scripts\python.exe -m pytest -v
```

---

## AWS Fallback Status

The AWS SAM template ([template.yaml](file:///c:/Users/dhruv/MYPROJECTS/TMview/template.yaml)), Secrets Manager integration (`PROXY_SECRET_ARN`), and Python 3.12 Linux deployment package ([scripts/package_lambda.py](file:///c:/Users/dhruv/MYPROJECTS/TMview/scripts/package_lambda.py)) passed `sam validate --lint`. However, `aws lambda` and `aws cloudformation` calls failed due to account-level `SubscriptionRequiredException` / `OptInRequired` errors, so Render was selected under the assignment's explicit *"any cloud is OK"* allowance.

---

## Known Limitations & Hosting Notes

- **Render Free-Tier Cold Starts:** Render Free instances sleep after ~15 minutes of inactivity, causing a ~30–60s cold start on the next request. Guaranteed uninterrupted five-day uptime cannot be claimed on a free-tier service; the Render service and Webshare proxy configuration will remain provisioned throughout the five-day evaluation window.
- **Proxy Bandwidth & Rate Limits:** Outbound requests depend on Webshare proxy availability and bandwidth quota; HTTP `403`/`429` from upstream or proxies are surfaced without circumvention.
- **Process-Local State:** `ProxyManager` round-robin rotation and the `/search` sliding-window rate limiter (`12 req/min`) are process-local (`--workers 1`) and reset on container restarts.
- **Upstream Contract Risk:** Because TMview's `/tmview/api/search/results` is an undocumented SPA API, upstream schema or parameter changes could break parsing (`502`).
