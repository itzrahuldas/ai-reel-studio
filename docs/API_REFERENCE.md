# API reference

Base URL: `http://localhost:8000/api/v1`. The running API shows every field at
`http://localhost:8000/docs`.

Send `Authorization: Bearer <access_token>` with every request except register, login, the plan
list, the health checks, the Instagram callback and the Stripe webhook. A token lasts 60 minutes.

## Endpoints

| Method and path | What it does |
| --- | --- |
| **Sign-in** | |
| `POST /auth/register` | Create a user and a workspace |
| `POST /auth/login` | Get an access token |
| `GET /auth/me` | The signed-in user |
| `POST /auth/logout` | Does nothing on the server; the client drops the token |
| **Workspaces** | |
| `GET /workspaces/`, `POST /workspaces/` | List or create |
| `GET /workspaces/{id}`, `GET /workspaces/{id}/members` | One workspace, its members |
| **Media** | |
| `POST /media-assets/upload` | Upload a JPEG, PNG or WebP, at most 20 MB |
| `GET /media-assets/{id}`, `GET /media-assets/{id}/view` | Details, or the file |
| **Reels** | |
| `GET /reel-projects/`, `POST /reel-projects/` | List, or create one and start the generation |
| `GET /reel-projects/{id}` | A reel with its newest version |
| `POST /reel-projects/{id}/regenerate` | Generate a new version |
| `GET /reel-projects/{id}/jobs` | Generation jobs |
| `GET /reel-projects/{id}/ai-usage` | AI calls with tokens, cost and time, and the totals |
| `GET /reel-projects/ai/provider-status` | Which AI providers are active |
| `GET /reel-projects/{id}/editor` | Data for the editor |
| `PUT /reel-projects/{id}/versions/{version_id}` | Save edits |
| `POST /reel-projects/{id}/versions/{version_id}/clone` | Copy a version |
| `POST /reel-projects/{id}/render`, `GET .../render-jobs` | Render the video, list renders |
| **Publishing** | |
| `POST /reel-projects/{id}/publish` | Publish now |
| `POST /reel-projects/{id}/schedule` | Publish later: 2 minutes to 90 days ahead |
| `GET /reel-projects/{id}/publish-jobs` | List publish jobs |
| `POST /reel-projects/publish-jobs/{job_id}/retry` | Try a failed job again |
| `DELETE /reel-projects/publish-jobs/{job_id}/schedule` | Cancel a scheduled job |
| **Instagram** | |
| `POST /integrations/instagram/connect`, `/reconnect` | Start the Meta sign-in |
| `GET /integrations/instagram/callback` | Meta sends the user back here |
| `GET /integrations/instagram/status`, `/accounts` | Connected accounts |
| `DELETE /integrations/instagram/accounts/{id}` | Disconnect |
| `POST /integrations/instagram/mock-connect` | Add a made-up account (development only) |
| **Billing** | |
| `GET /billing/plans`, `GET /billing/usage` | Plans, and the quota used this month |
| `POST /billing/checkout`, `POST /billing/portal` | Stripe Checkout and Customer Portal links |
| `POST /billing/webhooks/stripe` | Stripe events |
| `POST /billing/dev/*` | Change the plan or usage by hand (development only) |
| **Health** | |
| `GET /health` (no `/api/v1`) | The process is up |
| `GET /health/readiness`, `GET /health/config` | Database, Redis and storage checks; active modes |

## Example: AI usage of a reel

`GET /reel-projects/{id}/ai-usage`, shortened to one call. The numbers come from the fake client in
`apps/api/tests/test_ai_call_log.py`, not from a real run.

```json
{
  "calls": [
    {
      "operation": "creative_plan",
      "provider": "openai",
      "model": "gpt-6-luna",
      "started_at": "2026-12-30T05:05:22.947797Z",
      "duration_ms": 43,
      "input_tokens": 3000,
      "cached_input_tokens": 1000,
      "output_tokens": 800,
      "cost_usd": 0.00061,
      "succeeded": true,
      "error_type": null
    }
  ],
  "input_tokens": 3000,
  "output_tokens": 800,
  "cost_usd": 0.00061,
  "calls_without_cost": 0,
  "duration_ms": 43
}
```

`cost_usd` leaves out the calls that `calls_without_cost` counts.

## Errors

| Status | Meaning |
| --- | --- |
| 400 | The request can't be done, for example an unsupported file type |
| 401 | Missing, wrong or expired token |
| 402 | The plan's quota is used up. `detail.code` is `USAGE_LIMIT_EXCEEDED` |
| 403, 404 | Not a member of the workspace, or not found |
| 409 | A published version can't be edited; clone it first |
| 413 | The upload is too large |
| 422 | A field is missing or has the wrong type |
| 503 | OpenAI or Stripe is selected but not set up |

Errors use FastAPI's shape, `{"detail": ...}`. An unexpected error returns 500 with
`{"error": {"code", "message", "request_id"}}`. The same request ID is in the logs. All other
responses carry it in the `X-Request-ID` header.

`GET /health/readiness` always answers 200. Read `status` in the body: `ready`,
`degraded` or `not_ready`.
