# TMview Endpoint Discovery

**Target Website:** `https://www.tmdn.org/tmview/`  
**Upstream Contract Status:** `BROWSER VERIFIED` & `PYTHON VERIFIED`  
**Proxy & Rotation Status:** `PROXY VERIFIED` (two Webshare datacenter proxies, round-robin verified live)  
**Cloud Deployment Status:** Original assessment deployment `CLOUD VERIFIED` on Render (`https://tmview-live-data-bridge-e9rf.onrender.com`, 2026-12-02); additional post-assessment AWS Lambda + API Gateway deployment `CLOUD VERIFIED` (`https://m095jc12af.execute-api.ap-southeast-2.amazonaws.com`, 2026-12-08)

---

## 1. Discovery Methodology

1. Automated Chrome DevTools MCP inspection could not attach locally (`DevToolsActivePort` missing because Chrome remote debugging was not active).
2. The legitimate public search workflow was inspected manually in Google Chrome DevTools (`Network` tab -> `Fetch/XHR` filter) on `https://www.tmdn.org/tmview/`.
3. A single search for `"nike"` was captured on page 1, followed by one navigation to page 2.
4. The exact request was subsequently reproduced from Python `requests` (`TMviewAdapter` and `lambda_handler`) through two configured Webshare datacenter proxies.
5. No cookies, personal tokens, credentials, or raw HAR files were persisted or committed.

---

## 2. Observed Request Details (`BROWSER VERIFIED` & `PYTHON VERIFIED`)

- **HTTP Method:** `POST`
- **Exact Endpoint URL:** `https://www.tmdn.org/tmview/api/search/results?translate=true`
- **Request `Content-Type`:** `application/json`
- **Observed Upstream Response:** `HTTP 200 OK`, `Content-Type: application/json`

### Page 1 Request Payload (`BROWSER VERIFIED` & `PYTHON VERIFIED`)

```json
{
  "page": "1",
  "pageSize": "30",
  "criteria": "C",
  "basicSearch": "nike",
  "newPage": true,
  "fields": [
    "ST13",
    "markImageURI",
    "tmName",
    "tmOffice",
    "applicationNumber",
    "applicationDate",
    "tradeMarkStatus",
    "niceClass",
    "applicantName"
  ]
}
```

### Page 1 vs. Page 2 Differences (`BROWSER VERIFIED` & `PYTHON VERIFIED`)

| Parameter | Page 1 | Page 2 | Notes |
|---|---|---|---|
| `page` | `"1"` | `"2"` | **1-based** page index serialized as a **string** |
| `pageSize` | `"30"` | `"30"` | Default page size (`30`), serialized as a **string** |
| `newPage` | `true` (boolean) | *omitted* | Present on page 1, omitted on page 2 |
| `criteria`, `basicSearch`, `fields` | unchanged | unchanged | Preserved identically across pages |

### Request Headers & Session Priming (`PYTHON VERIFIED`)

- Sending public browser headers (`Accept: application/json, text/plain, */*`, `Content-Type: application/json`, `Origin: https://www.tmdn.org`, `Referer: https://www.tmdn.org/tmview/`, and a standard `User-Agent`) **without** copying any browser cookies succeeded directly with HTTP `200 OK` JSON through the configured Webshare proxies.
- No separate cookie-priming `GET` request was required for `POST /tmview/api/search/results?translate=true`.

### Autocomplete Endpoint (`DISCOVERED — DO NOT CALL UNNECESSARILY`)

- Typing in the TMview search bar triggers an autocomplete suggestion endpoint.
- It is unnecessary for `/search` and is never called by the backend bridge.

---

## 3. Verified Response Contract (`BROWSER VERIFIED` & `PYTHON VERIFIED`)

- `totalResults` (`int`): `15989` (observed for `"nike"` in both browser and live Python runs)
- `tradeMarks` (`list[dict]`): `30` trademark records per page (page 1 & page 2 verified)

### Field Mapping (`BROWSER VERIFIED` & `PYTHON VERIFIED`)

| Upstream Key | Upstream Type | Target Key | Target Type / Transformation |
|---|---|---|---|
| `totalResults` | `int` | `total_results` | `int` (validated non-negative integer) |
| `tradeMarks` | `list[dict]` | `results` | `list[dict]`; `count` set to `len(results)` |
| `tmName` | `str \| None` | `name` | `str \| None` (missing preserved as `None`) |
| `tmOffice` | `str \| None` | `office` | `str \| None` |
| `tradeMarkStatus` | `str \| None` | `status` | `str \| None` |
| `applicationNumber` | `str \| None` | `application_number` | `str \| None` (preserved as string) |
| `niceClass` | `list[int \| str] \| None` | `nice_classes` | `list[int]` (`[]` if absent) |
| `applicantName` | `list[str] \| str \| None` | `applicant` | `str \| None` (joined with `"; "`, preserving Unicode) |
| `applicationDate` | `str \| None` | `application_date` | `str \| None` (preserved as string) |
| `ST13` | `str \| None` | `st13` | `str \| None` |
| *(derived from `ST13`)* | `str` | `source_url` | `https://www.tmdn.org/tmdsview-cdc/trademark/data/{st13}` (or `None`) |

---

## 4. Live Verification Evidence (2026-12-02 UTC)

### Proxy & Round-Robin Verification (`PROXY VERIFIED`)

- `scripts/verify_tmview.py --health-only` succeeded: `egress_ip: "45.38.107.97"` (`http://***:***@45.38.107.97:6014`).
- Three sequential IP-echo calls through `ProxyManager` (`round_robin`, 2 configured Webshare proxies) produced:
  - Step 0 (`route_index=0`): `45.38.107.97`
  - Step 1 (`route_index=1`): `198.23.243.226`
  - Step 2 (`route_index=0`): `45.38.107.97`
- Confirmed distinct exit IPs across routes and stable egress IP per static proxy route.

### Live Python Search & Pagination Verification (`PYTHON VERIFIED`)

Executed via `lambda_handler` (`GET /search?q=nike` and `GET /search?q=nike&page=2` with a `1.5s` pause):

- **Page 1:** HTTP `200`, `total_results=15989`, `count=30`, `egress_ip="45.38.107.97"`, `fetched_live_at="2026-12-02T16:32:46.381795+00:00"`, first `st13="CR500002002000163"`, last `st13="AU500000000503360"`.
- **Page 2:** HTTP `200`, `total_results=15989`, `count=30`, `egress_ip="198.23.243.226"`, `fetched_live_at="2026-12-02T16:32:52.649423+00:00"`, first `st13="AR500000001905325"`, last `st13="NZ500000000277855"`.
- **Pagination check:** `0` overlapping `ST13` records between page 1 (`30` rows) and page 2 (`30` rows); round-robin rotated cleanly between `45.38.107.97` and `198.23.243.226`.

---

## 5. Issues Encountered & Resolutions

| Issue | Status | Resolution |
|---|---|---|
| `chrome_devtools` MCP could not attach (`DevToolsActivePort` ENOENT) | Resolved | Captured exact XHR request/response manually in Chrome DevTools. |
| Raw `requests.Session().get('https://www.tmdn.org/robots.txt')` via proxy closed connection (`RemoteDisconnected`) | Observed | Single bare `GET /robots.txt` closed by remote/proxy; `TMviewAdapter` with browser-like headers + `HttpClient` (`max_retries=1`) succeeded cleanly on `POST /tmview/api/search/results?translate=true`. |
| `scripts/package_lambda.py` initially flagged `certifi/tests/__init__.py` | Resolved | Scoped exclusion check to top-level paths (`tests`, `docs`, `scripts`, `.env*`, `*.pdf`). |
| AWS Lambda & CloudFormation deployment | **BLOCKED BY ACCOUNT ACTIVATION** | `aws sts` and `sam validate --lint` passed, but AWS Lambda/CloudFormation returned `SubscriptionRequiredException` / `OptInRequired`. Render deployed instead. |

---

## 6. Verification Status Matrix

| Component | Status | Notes |
|---|---|---|
| Target search endpoint, payloads, pagination & schema | **BROWSER VERIFIED** | Verified via Chrome DevTools capture |
| Adapter, proxy manager, `/health`, Lambda & FastAPI wrappers | **OFFLINE TESTED** | 91 mocked `pytest` tests passing |
| Live Python TMview search, field mapping & pagination | **PYTHON VERIFIED** | Verified live for `"nike"` pages 1 & 2 |
| Live proxy routing, paired egress & round-robin rotation | **PROXY VERIFIED** | Verified live across `45.38.107.97` & `198.23.243.226` |
| Render cloud endpoints (original assessment, 2026-12-02) | **CLOUD VERIFIED** | Verified on `https://tmview-live-data-bridge-e9rf.onrender.com` |
| AWS Lambda + API Gateway (post-assessment, 2026-12-08) | **CLOUD VERIFIED** | Deployed `claw-tmview-bridge` in `ap-southeast-2` (`https://m095jc12af.execute-api.ap-southeast-2.amazonaws.com`) |
