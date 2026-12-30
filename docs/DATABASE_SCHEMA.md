# Database

PostgreSQL 16. The models are in `apps/api/app/models/models.py`, the Alembic migrations in
`apps/api/alembic/versions` (`0001` to `0011`). Create or update the tables with
`alembic upgrade head`.

Every table has a UUID primary key. Except for `ai_calls` and `audit_logs`, every table has
`created_at` and `updated_at`.

```mermaid
erDiagram
    users ||--o{ workspaces : owns
    users ||--o{ workspace_members : is
    workspaces ||--o{ workspace_members : has
    workspaces ||--o{ reel_projects : has
    workspaces ||--o{ media_assets : has
    workspaces ||--o{ social_accounts : has
    workspaces ||--o| workspace_subscriptions : has
    workspaces ||--o{ usage_counters : has
    workspaces ||--o{ usage_events : has
    reel_projects ||--o{ reel_versions : has
    reel_projects ||--o{ generation_jobs : has
    reel_projects ||--o{ render_jobs : has
    reel_projects ||--o{ publish_jobs : has
    reel_projects ||--o{ ai_calls : has
    generation_jobs ||--o{ ai_calls : made
    social_accounts ||--o{ publish_jobs : receives
```

| Table | One row is | Worth knowing |
| --- | --- | --- |
| `users` | a person | Unique email, bcrypt password hash |
| `workspaces` | a team | Every reel, file and quota belongs to a workspace |
| `workspace_members` | a person in a workspace | Has a role |
| `social_accounts` | a connected Instagram account | The access token is stored encrypted |
| `media_assets` | a file | Type, size and path below the media folder |
| `reel_projects` | a reel | Prompt, settings, status, newest version |
| `reel_versions` | one generated or edited version | Script, scenes, subtitles and flags are JSONB |
| `generation_jobs` | one generation | Status, provider, error code |
| `ai_calls` | one call to an AI provider | Model, tokens, cost in US dollars, milliseconds |
| `render_jobs` | one FFmpeg render | Status and the FFmpeg log |
| `publish_jobs` | one publish to Instagram | Container ID, media ID, planned time, attempts |
| `workspace_subscriptions` | the plan of a workspace | One per workspace, with the Stripe IDs |
| `stripe_webhook_events` | one Stripe event | Unique event ID, so a repeated event does nothing |
| `usage_counters` | the quota used in one period | Unique per workspace and period |
| `usage_events` | one use of the quota | Unique per workspace, type and job, so a retry counts once |
| `audit_logs` | one important action | Reels, renders, publishing, new users and workspaces |

## `ai_calls`

| Column | Type | Empty when |
| --- | --- | --- |
| `project_id`, `job_id` | UUID | never |
| `operation` | text | never. `image_analysis`, `creative_plan` or `voiceover` |
| `provider`, `model` | text | never |
| `started_at`, `duration_ms` | time, integer | never |
| `input_tokens`, `cached_input_tokens`, `output_tokens` | integer | the provider reports no tokens |
| `cost_usd` | numeric(12, 8) | the price or the tokens are unknown |
| `succeeded` | boolean | never |
| `error_type` | text | the call succeeded |

The total cost of a reel:

```sql
SELECT project_id,
       count(*) AS calls,
       sum(cost_usd) AS cost_usd,
       count(*) FILTER (WHERE cost_usd IS NULL) AS calls_without_cost
FROM ai_calls
GROUP BY project_id;
```
