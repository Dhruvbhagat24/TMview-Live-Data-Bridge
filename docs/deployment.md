# AWS Deployment Guide & Verification Record (`claw-tmview-bridge`)

> **Important Context:** The original four-hour assessment submission used **Render** (`https://tmview-live-data-bridge-e9rf.onrender.com`, deployed 2026-12-02). This **AWS Lambda + API Gateway** deployment is an **additional post-assessment deployment** completed on **2026-12-08** after resolving AWS account activation with a new account (`262784809868`).

---

## 1. Deployed Stack & Resource Summary

- **Stack Name:** `claw-tmview-bridge` (`CREATE_COMPLETE`)
- **AWS Profile / Identity:** `claw-new` (`Account: 262784809868`, `arn:aws:sts::262784809868:assumed-role/AccountFullAccessRole/...`)
- **Region:** `ap-southeast-2` (Sydney)
- **Public API Base URL:** `https://m095jc12af.execute-api.ap-southeast-2.amazonaws.com`
- **Public `/health` URL:** `https://m095jc12af.execute-api.ap-southeast-2.amazonaws.com/health`
- **Public `/search` Example URL:** `https://m095jc12af.execute-api.ap-southeast-2.amazonaws.com/search?q=nike`

| Resource | Physical / Configured Name | Configuration |
|---|---|---|
| AWS Secrets Manager Secret | `arn:aws:secretsmanager:ap-southeast-2:262784809868:secret:claw-tmview/proxies-I0VPmG` | Stores `{"PROXY_URLS": "..."}` encrypted; created privately from `.env` |
| API Gateway HTTP API v2.0 | `TMviewHttpApi` (`m095jc12af`) | `$default` stage, `GET /search`, `GET /health`, throttling `rate=1 req/s`, `burst=2` |
| AWS Lambda Function | `claw-tmview-bridge-bridge` | Python 3.12 (`x86_64`), 256 MB, 30s timeout, `src.handler.lambda_handler`, `dist/tmview-bridge.zip`, `EnableReservedConcurrency: "false"` (`ReservedConcurrentExecutions` omitted) |
| CloudWatch LogGroup | `/aws/lambda/claw-tmview-bridge-bridge` | 14-day retention |
| IAM Execution Role | `claw-tmview-bridge-TMviewBridgeFunctionRole-*` | `logs:CreateLogStream` + `logs:PutLogEvents` on LogGroup ARN, plus `secretsmanager:GetSecretValue` on `ProxySecretArn` only |
| SAM Staging S3 Bucket | `aws-sam-cli-managed-default-samclisourcebucket-oy3g6qe3pctc` | Holds `dist/tmview-bridge.zip` (`1,284,929` bytes, 219 files) |

---

## 2. Combined Timeout & Reliability Budget

- **API Gateway HTTP API Integration Limit:** 30.0s hard maximum; **Lambda Timeout:** 30s.
- **Secrets Manager Client:** `botocore.config.Config(connect_timeout=1.5, read_timeout=1.5, retries={"total_max_attempts": 1, "mode": "standard"})` cached in memory after cold start.
- **Deadline-Aware HTTP Client:** `HTTP_TOTAL_BUDGET_SECONDS=24.0` (further capped by `context.get_remaining_time_in_millis() - 2.0s` when available), `HTTP_CONNECT_TIMEOUT=2.0`, `HTTP_READ_TIMEOUT=4.5`, `HTTP_MAX_RETRIES=1`, `TMVIEW_REQUEST_DELAY_SECONDS=0.2`. Retries are skipped automatically if insufficient deadline budget remains.

---

## 3. Live Verification Evidence (2026-12-08 UTC)

- **Lambda Status:** `State: Active`, `LastUpdateStatus: Successful`, `Runtime: python3.12`, `MemorySize: 256`, `Timeout: 30`.
- **`GET /health` (2 spaced calls):**
  - Call 1: `200 {"status": "ok", "egress_ip": "45.38.107.97"}` (cold start: `Init Duration: 315.14 ms`, `Duration: 3599.33 ms`, `Max Memory Used: 92 MB`)
  - Call 2: `200 {"status": "ok", "egress_ip": "198.23.243.226"}` (`Duration: 1134.01 ms`)
- **`GET /search?q=nike&page=1`:** `200`, `total_results=16008`, `count=30`, `egress_ip="45.38.107.97"`, `fetched_live_at="2026-12-08T06:53:02.113555+00:00"`, ST13 `CR500002002000163` .. `AU500000000503360` (`Duration: 3581.75 ms`).
- **`GET /search?q=nike&page=2`:** `200`, `total_results=16008`, `count=30`, `egress_ip="198.23.243.226"`, `fetched_live_at="2026-12-08T06:53:08.472802+00:00"`, ST13 `AR500000001905325` .. `NZ500000000277855` (`0` overlapping ST13 records; `Duration: 3073.91 ms`).
- **Error Handling & Validation:**
  - `GET /search` (missing `q`): `400 {"error": {"code": "invalid_request", "message": "Query parameter 'q' is required."}}` (`Duration: 1.97 ms`)
  - `GET /search?q=nike&page=0`: `400 {"error": {"code": "invalid_request", "message": "Query parameter 'page' must be at least 1."}}` (`Duration: 1.78 ms`)
  - `GET /unknown`: `404 {"message":"Not Found"}`
- **CloudWatch Logs Audit:** Verified logs contain only `request_id`, `route`, `status`, `result_count`/`error_code`, and `duration_ms` — zero proxy credentials, raw queries, or trademark applicant data.

---

## 4. Account Plan, Costs & Limitations

- **Account Plan (`aws freetier get-account-plan-state`):** `accountPlanType: "FREE"`, `accountPlanStatus: "ACTIVE"`, `accountPlanRemainingCredits: 100.0 USD` (expires `2027-06-08`). Current `Cost Explorer` spend: `$0.00 USD`.
- **Expected Ongoing Costs:** Covered by the `$100.00 USD` Free Plan credits / Free Tier allowances for low evaluation traffic; Secrets Manager accrues `$0.40/secret/month` (`~$0.07` per 5 days) against credits/billing until deleted.
- **Process-Local Proxy Rotation Limitation:** `ProxyManager` round-robin state (`_PROXY_MANAGER_CACHE`) is process-local per warm Lambda execution environment; cold starts reset the index and concurrent Lambda instances do not coordinate rotation or rate limits globally.
- **Account Concurrency Quota (`10`):** `ReservedConcurrentExecutions` is omitted because AWS requires `UnreservedConcurrentExecutions >= 10`.

---

## 5. Cleanup Commands (After Evaluation)

```powershell
sam delete --profile claw-new --stack-name claw-tmview-bridge --region ap-southeast-2 --no-prompts
aws secretsmanager delete-secret --profile claw-new --secret-id claw-tmview/proxies --force-delete-without-recovery --region ap-southeast-2
```
