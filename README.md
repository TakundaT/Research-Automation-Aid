# Research Automation Aid

A RAG tool for empirical economics papers. Upload a PDF and it extracts:

- **Research question**: the outcome, the treatment or variable of interest, and the setting
- **Identification strategy**: the design (IV, DiD, RD, RCT, structural), the source of variation, and the data
- **Key assumptions**: what identification relies on and how the paper defends it

Every claim comes with a verbatim quote and the **page it came from**. The page isn't taken on trust from the model: each quote is checked against the extracted page text. If the model cited the wrong page, the page is corrected. If the quote can't be found anywhere in the paper, the claim is flagged in the UI.

## Architecture

```mermaid
flowchart LR
  U[React app<br/>S3 + CloudFront] -->|x-access-code| API[API Gateway<br/>HTTP API]
  API --> AF[Lambda: api]
  AF -->|presigned POST| S3[(S3: papers)]
  U -->|upload PDF| S3
  S3 -->|ObjectCreated| IQ[[SQS: ingest]]
  IQ --> IF[Lambda: ingest<br/>parse, chunk, embed]
  IF -->|Titan embeddings| BR[Amazon Bedrock]
  IF --> DB[(Aurora Serverless v2<br/>Postgres + pgvector<br/>via RDS Data API)]
  IF --> EQ[[SQS: extract]]
  EQ --> EF[Lambda: extract<br/>retrieve, Claude, verify]
  EF --> BR
  EF --> DB
  AF --> DB
  IQ -.3 failures.-> IDLQ[[DLQ]]
  EQ -.3 failures.-> EDLQ[[DLQ]]
  IDLQ & EDLQ & IF & EF & AF --> CW[CloudWatch alarms<br/>+ dashboard] --> SNS[SNS email]
  CAN[Synthetics canary<br/>every 10 min] --> API
```

**Pipeline**

1. `POST /papers` creates a row and returns a presigned S3 POST. The browser uploads the PDF straight to S3.
2. S3 sends an event to the **ingest** queue. The ingest Lambda extracts text page by page with `pypdf`, splits it into overlapping chunks that remember their page range, embeds them with Titan Text Embeddings v2, and stores them in pgvector.
3. The **extract** Lambda runs one similarity search per field, merges the top chunks, and asks Claude on Bedrock for JSON in which every claim carries a quote and a page. `citations.py` then checks each quote against the real page text: exact match, a match on a different page (the page gets corrected), a near-exact trigram match, or not found.
4. The React app polls for status and shows each claim with a `p. N` link that opens the PDF at that page.

**Reliability**

- Two layers of retries. Inside each call, exponential backoff with jitter handles Bedrock throttling and Aurora resuming from auto-pause (`retry.py`). Across calls, SQS redelivers failed messages up to 3 times using partial batch responses, then moves them to a dead-letter queue.
- CloudWatch alarms fire on Lambda errors and throttles, any message in a DLQ, API 5xx, extract duration near its timeout, and two consecutive failed health checks. All alarms go to an SNS topic, with optional email.
- A CloudWatch Synthetics canary calls `/health` every 10 minutes. Its success percentage is the uptime figure on the `ResearchAutomationAid` dashboard.

**Why the RDS Data API?** Lambdas talk to Aurora over HTTPS, so they don't need to sit in the VPC. That means no NAT gateway to reach Bedrock and no connection pool to manage. With `minAcu = 0`, the database auto-pauses when idle.

## Repo layout

```
backend/   Python 3.12 Lambda code (src/raa) + pytest suite
infra/     AWS CDK app (Python) + one-time GitHub OIDC role template
frontend/  React + TypeScript (Vite)
scripts/   build_backend.sh packages Lambda code + deps for arm64
.github/   CI (lint, tests, build, cdk synth) and Deploy (OIDC -> cdk deploy -> smoke test)
```

## Deploying

### One-time setup

1. **Turn on Bedrock model access** in the AWS console (Bedrock, then Model access) for *Titan Text Embeddings V2* and the Claude model you want. The default is `us.anthropic.claude-sonnet-4-20250514-v1:0`. Override it with the repo variable `LLM_MODEL_ID` or `-c llmModelId=...` if your region lists a different ID.
2. **Bootstrap CDK** in your account and region:
   ```bash
   npx cdk bootstrap aws://<ACCOUNT_ID>/us-east-1
   ```
3. **Create the GitHub deploy role** (OIDC, so no AWS keys are stored in GitHub):
   ```bash
   aws cloudformation deploy --template-file infra/bootstrap/github-oidc-role.yaml \
     --stack-name raa-github-oidc --capabilities CAPABILITY_NAMED_IAM
   ```
4. In GitHub, under **Settings, Secrets and variables, Actions, Variables**, add:
   - `AWS_DEPLOY_ROLE_ARN`: the `DeployRoleArn` output from step 3
   - `AWS_REGION`: e.g. `us-east-1`
   - `ALARM_EMAIL` (optional): where alarm emails go. Confirm the SNS subscription email when it arrives.
5. Create a GitHub environment named `production`. You can optionally require approval for deploys there.

After that, every push to `main` runs CI, and if CI passes, it deploys and smoke-tests `/health`.

### Deploying from your laptop instead

```bash
./scripts/build_backend.sh
(cd frontend && npm ci && npm run build)
cd infra && pip install -r requirements.txt
npx cdk deploy -c alarmEmail=you@example.com
```

### After deploying

The stack outputs the site URL and a command that prints the access code:

```bash
aws secretsmanager get-secret-value --secret-id <arn from AccessCodeCommand output> \
  --query SecretString --output text
```

Share that code with the people you want using the tool.

## Local development

```bash
cd backend && pip install -r requirements-dev.txt && pytest -q && ruff check src tests
cd frontend && npm ci && VITE_API_URL=<ApiUrl output> npm run dev
```

## Measuring real usage

Your numbers should come from the running system, not from estimates:

- **Uptime**: the 30-day canary success % on the CloudWatch dashboard.
- **Papers processed**: run this in the RDS query editor:
  `SELECT status, count(*) FROM papers GROUP BY status;`
- **Citation accuracy**: `SELECT avg((extraction->'citation_stats'->>'verified')::float / nullif((extraction->'citation_stats'->>'claims')::float, 0)) FROM papers WHERE status = 'complete';`
- **Users**: everyone you've shared the access code with. For per-user numbers, swap the shared code for Cognito.

## Cost notes

Mostly pay-per-use: Lambda, SQS, API Gateway and Bedrock tokens. The fixed costs are Aurora storage (the instance pauses at 0 ACU when idle, but the first request after a pause takes about 15 seconds while it resumes), the canary (about $5 a month at 10-minute intervals; turn it off with `-c enableCanary=false`), and Secrets Manager (about $0.80 a month).

## Limitations / next steps

- Scanned PDFs need OCR (Amazon Textract) before ingest.
- Access is one shared code. Cognito would give per-user accounts and usage stats.
- Retrieval is pure vector search. Adding hybrid BM25 + vector search and a reranker would help with very long papers.
