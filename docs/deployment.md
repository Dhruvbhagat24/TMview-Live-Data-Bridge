# AWS Deployment Guide (`claw-tmview-bridge`)

**Stack Name:** `claw-tmview-bridge`  
**Target Region:** `ap-south-1`  
**Deployment Status:** `PENDING` (awaiting AWS account service activation / IAM setup & explicit deploy approval)

---

## 1. Architecture & Resources Created

| Resource | Logical ID | Configuration |
|---|---|---|
| AWS Secrets Manager Secret | `claw-tmview/proxies` | Stores `{"PROXY_URLS": "..."}` encrypted at rest (created before SAM deploy; never stored in repo or CLI args) |
| API Gateway HTTP API v2.0 | `TMviewHttpApi` | `$default` stage, `GET /search`, `GET /health`, throttling `rate=5 req/s`, `burst=10` |
| AWS Lambda Function | `TMviewBridgeFunction` | Python 3.12 (`x86_64`), 256 MB, 30s timeout, `Handler: src.handler.lambda_handler`, `CodeUri: dist/tmview-bridge.zip`, `ReservedConcurrentExecutions` omitted by default (`EnableReservedConcurrency: "false"`) or set >= 1 when account quota permits |
| CloudWatch LogGroup | `TMviewBridgeLogGroup` | `/aws/lambda/claw-tmview-bridge-bridge`, 14-day retention |
| IAM Execution Role | *(SAM managed)* | Least-privilege: `logs:CreateLogStream` + `logs:PutLogEvents` on the LogGroup ARN, plus `secretsmanager:GetSecretValue` scoped strictly to `ProxySecretArn` |
| SAM Artifact Bucket | *(via `--resolve-s3`)* | S3 bucket managed by SAM CLI to stage `dist/tmview-bridge.zip` |

---

## 2. Timeout & Reliability Budget

- **API Gateway HTTP API Integration Limit:** 30s hard maximum.
- **Lambda Function Timeout:** 30s.
- **AWS HTTP Client Budget (Combined Worst-Case across TMview + IP-Echo):** `HTTP_CONNECT_TIMEOUT=2.0`, `HTTP_READ_TIMEOUT=5.0`, `HTTP_MAX_RETRIES=1`, `TMVIEW_REQUEST_DELAY_SECONDS=0.2` (`7.0s` max per HTTP attempt).
  - TMview up to 2 attempts (`7.0 + 0.2 + 7.0 = 14.2s`) + inter-request delay (`0.2s`) + IP-echo up to 2 attempts (`7.0 + 0.2 + 7.0 = 14.2s`) = **`28.6s` combined worst case (< 30.0s)**.

---

## 3. Recommended IAM Deployment Identity

Do **not** use the AWS root account (`arn:aws:iam::383698854497:root`) for ongoing deployments. Create a dedicated IAM deployment user/role with permissions scoped to CloudFormation (`cloudformation:*` on `claw-tmview-bridge`), SAM S3 staging bucket, Lambda, API Gateway v2, IAM role creation (`CAPABILITY_IAM`), CloudWatch Logs, and Secrets Manager (`claw-tmview/*`).

---

## 4. Exact Packaging & Deployment Commands

```powershell
# 1. Build clean Linux Python 3.12 ZIP (excludes .env, tests, fixtures, docs, scripts, PDFs)
.\.venv\Scripts\python.exe scripts/package_lambda.py

# 2. Validate SAM template
sam validate --lint --region ap-south-1

# 3. Create Secrets Manager secret privately from .env (zero CLI secret exposure)
#    (Run after replacing any rotated proxy passwords in .env)

# 4. Deploy stack without needing local Python 3.12 or Docker
sam deploy --profile claw --stack-name claw-tmview-bridge --region ap-south-1 --resolve-s3 --capabilities CAPABILITY_IAM --parameter-overrides "ProxySecretArn=<SECRET_ARN>"
```

---

## 5. Maintaining 5-Day Availability & Cleanup

- **5-Day Availability:** Lambda + HTTP API v2.0 stay active indefinitely with zero idle compute cost; keep the Webshare proxy subscription active and avoid deleting the `claw-tmview/proxies` secret during the evaluation window.
- **Estimated AWS Cost (low evaluation traffic, e.g. < 1,000 requests over 5 days):**
  - AWS Lambda (256 MB): Free Tier covers 1M requests & 400,000 GB-seconds/month (`$0.00`).
  - API Gateway HTTP API: Free Tier covers 1M calls/month for 12 months (`$0.00`, or `$1.00/million` after Free Tier).
  - CloudWatch Logs (14-day retention, small logs): Free Tier covers 5 GB ingestion/storage (`$0.00`).
  - AWS Secrets Manager: `$0.40/secret/month` (~`$0.07` for 5 days; or `$0.00` if inside 30-day Secrets Manager trial).
  - SAM Staging S3 Bucket (~1.3 MB): `< $0.01/month` (covered by Free Tier).
- **Post-Evaluation Cleanup:**

```powershell
sam delete --profile claw --stack-name claw-tmview-bridge --region ap-south-1
aws secretsmanager delete-secret --profile claw --secret-id claw-tmview/proxies --force-delete-without-recovery --region ap-south-1
```
