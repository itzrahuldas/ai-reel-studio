# Deployment

The repo contains a Docker Compose setup for a staging server. There is no public instance.

| File | Use |
| --- | --- |
| `docker-compose.yml` | Local development, see the [README](../README.md) |
| `docker-compose.staging.yml` | One server, no public database or Redis port |
| `docker-compose.public-staging.yml` | Added on top: Caddy with HTTPS on ports 80 and 443 |
| `scripts/deploy_staging.sh` | Builds, migrates, starts and checks the staging setup |
| `scripts/staging_smoke_test.py` | Checks a running instance from outside |

## Staging

```bash
cp .env.staging.example .env.staging      # fill in the values on the server
python scripts/generate_keys.py           # prints SECRET_KEY and TOKEN_ENCRYPTION_KEY
bash scripts/deploy_staging.sh .env.staging
```

## Staging with HTTPS

Point two DNS names at the server, for example `app-staging` and `api-staging`, and put them in
`deploy/Caddyfile.public-staging`.

```bash
cp .env.public-staging.example .env.public-staging      # fill in every <...>
alias dc='docker compose -f docker-compose.staging.yml -f docker-compose.public-staging.yml --env-file .env.public-staging'
dc build
dc run --rm api alembic upgrade head
dc up -d
```

## Check it

```bash
curl -f https://<api>/health
curl -f https://<api>/api/v1/health/readiness

SMOKE_API_BASE_URL=https://<api> SMOKE_FRONTEND_BASE_URL=https://<app> \
SMOKE_TEST_EMAIL=<email> SMOKE_TEST_PASSWORD=<password> \
SMOKE_CREATE_REEL=true python scripts/staging_smoke_test.py
```

`readiness` checks the database, Redis, the media folder and the settings of every active service. It
answers 200 even when a check fails, so look for `"status":"ready"` in the body.
The manual GitHub workflow `Staging Smoke` runs the same script.

## Media files

The API and the workers write to `LOCAL_STORAGE_PATH`, so they must share that folder. The Compose
files use one volume for it. `STORAGE_PROVIDER=s3` is not built yet.

Instagram downloads the video itself. Live publishing therefore needs `STORAGE_PUBLIC_BASE_URL` to
be a public HTTPS address.

## Turn on the real services

| Service | Settings | Also needed |
| --- | --- | --- |
| OpenAI text and images | `AI_PROVIDER=openai`, `IMAGE_ANALYSIS_PROVIDER=openai`, `AI_API_KEY` | A spending limit in the OpenAI account |
| OpenAI voice | `TTS_PROVIDER=openai`, `AI_API_KEY` | `TTS_MODEL=gpt-realtime-2.1-mini`. Models of the speech endpoint, such as `gpt-4o-mini-tts`, and the voices `fable`, `nova` and `onyx` don't work any more |
| Instagram | `INSTAGRAM_INTEGRATION_MODE=live`, `META_APP_ID`, `META_APP_SECRET`, `META_REDIRECT_URI` | A Meta app with approved `instagram_basic`, `instagram_content_publish` and `pages_show_list`, and an Instagram Business or Creator account |
| Stripe | `STRIPE_MODE=live`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_CREATOR_PRICE_ID`, `STRIPE_PRO_PRICE_ID` | A webhook to `/api/v1/billing/webhooks/stripe` for `checkout.session.completed`, `customer.subscription.created`, `.updated` and `.deleted` |

Read the open points in [SECURITY.md](./SECURITY.md) before you let real users in.

## Update and roll back

1. Back up the database.
2. Build the new images, run `alembic upgrade head` once, then start the new containers.
3. To go back, start the old images. Run `alembic downgrade` only if the old code can't work with
   the new tables.

## Problems

| What you see | Usual cause |
| --- | --- |
| Generation stays at "queued" | `worker-generation` or Redis isn't running |
| Scheduled reels don't go out | `celery-beat` or `worker-publishing` isn't running |
| "OpenAI provider is selected but AI_API_KEY is not configured" | The key is missing, or the containers weren't restarted |
| Stripe webhook returns 400 | `STRIPE_WEBHOOK_SECRET` belongs to another endpoint |
| Instagram publishing fails at once | `STORAGE_PUBLIC_BASE_URL` isn't public HTTPS |
| The browser shows a CORS error | `ALLOWED_ORIGINS` doesn't contain the address of the frontend |
