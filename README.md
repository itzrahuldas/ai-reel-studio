# AI Reel Studio

[![CI](https://github.com/itzrahuldas/ai-reel-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/itzrahuldas/ai-reel-studio/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)

A web app that turns a text prompt and a picture into a short vertical video for Instagram. A
language model writes the hook, script, scenes, caption and hashtags. A voice model reads the
script. FFmpeg renders the video. You can edit the text, make new versions, and publish the reel
now or later.

The backend is FastAPI with Celery workers, PostgreSQL and Redis. The frontend is Next.js.

## What is real and what is mocked

Every paid or outside service has a mock, and the mocks are on by default. So you can run the whole
flow without any keys.

| Part | Default | Real mode |
| --- | --- | --- |
| AI text and image analysis | **Mock**: a fixed plan built from your prompt | OpenAI, with `AI_PROVIDER=openai` and `IMAGE_ANALYSIS_PROVIDER=openai` |
| Voice | **Mock**: a silent audio file | OpenAI, with `TTS_PROVIDER=openai` |
| Instagram | **Mock**: a made-up account and post ID, nothing is sent | Meta Graph API, with `INSTAGRAM_INTEGRATION_MODE=live` |
| Stripe | **Mock**: the plan changes without a payment | Stripe Checkout and webhooks, with `STRIPE_MODE=live` |
| Video | **Real**: FFmpeg makes a 1080 x 1920 MP4 | The same |
| Sign-in, quotas, queues, scheduling, database | **Real** | The same |

The tests cover the OpenAI and Stripe code with fake clients. This repo has no record of a run
against the real OpenAI, Instagram or Stripe services yet.

The text and image modes use `gpt-6-luna`. The voice uses `gpt-realtime-2.1-mini` over OpenAI's
Realtime API, because OpenAI [stops](https://developers.openai.com/api/docs/deprecations) all models
of its speech endpoint on 6 January 2027. This model can change words while it reads. The app
compares its transcript with the script and shows a warning when they differ.

## What each reel costs

The app records each AI call with its model, tokens, cost in US dollars and time, also when the
call fails or its answer can't be used. The reel page shows the calls and the totals, and
`GET /api/v1/reel-projects/{id}/ai-usage` returns them.

- The cost comes from the price list in
  [`call_log.py`](./apps/api/app/services/ai/call_log.py), which names its source and date.
- A model without a known price gets an empty cost, never zero.

There is no measured cost here yet, because no paid run has been made.

## Run it

You need Docker with Compose v2.

```bash
git clone https://github.com/itzrahuldas/ai-reel-studio.git
cd ai-reel-studio
cp .env.example .env
docker compose up --build -d
docker compose exec api alembic upgrade head
```

| Page | Address |
| --- | --- |
| App | http://localhost:3000 |
| API docs | http://localhost:8000/docs |

Register with any email address, open **Create Reel**, write a prompt and start. If port 5432 or
6379 is already in use on your computer, change `POSTGRES_HOST_PORT` or `REDIS_HOST_PORT` in `.env`.

`docker compose down` stops everything. Add `-v` to delete the data too.

To use OpenAI, put your key in `.env` as `AI_API_KEY`, set the provider variables from the table
above to `openai`, and run `docker compose up -d` again. Set a spending limit in your OpenAI account
first.

## How it works

```mermaid
graph LR
    Browser --> web[Next.js]
    web --> api[FastAPI]
    api --> redis[(Redis)]
    api --> pg[(PostgreSQL)]
    redis --> gen[Generation worker]
    redis --> ren[Rendering worker]
    redis --> pub[Publishing worker]
    gen --> ai[OpenAI or mock]
    ren --> ffmpeg[FFmpeg]
    pub --> ig[Instagram or mock]
```

- Each step is a Celery task on its own queue, so a slow render doesn't block a generation.
- A retried job uses the plan's quota once, because the job ID is the key.
- Scheduled reels are found by a scan that runs every minute.
- Instagram tokens are encrypted before they are saved.

| Folder | Content |
| --- | --- |
| `apps/api` | FastAPI app, database models, migrations, AI providers, renderer, tests |
| `apps/worker` | Celery tasks and the schedule |
| `apps/web` | Next.js frontend |
| `docs` | [Architecture](./docs/ARCHITECTURE.md), [API](./docs/API_REFERENCE.md), [database](./docs/DATABASE_SCHEMA.md), [deployment](./docs/DEPLOYMENT.md), [security](./docs/SECURITY.md), [changelog](./docs/CHANGELOG.md) |

## Tests

Results from 30 December 2026:

| Command | Result |
| --- | --- |
| `cd apps/api && pytest` | 178 passed, 65% of the lines covered |
| `cd apps/api && ruff check .` | All checks passed |
| `cd apps/web && npm run lint && npm run typecheck && npm run build` | No warnings or errors |

The tests need PostgreSQL and the environment values in
[`ci.yml`](./.github/workflows/ci.yml). They never call a paid service.

## Known limits

- No rate limits, no content moderation and no private media links. The full list is in
  [`docs/SECURITY.md`](./docs/SECURITY.md).
- Files are stored in a local folder. `STORAGE_PROVIDER=s3` isn't built.
- The video is made from your picture or from drawn scene cards, not by an AI video model.

## License

MIT, see [`LICENSE`](./LICENSE). To contribute, see [`CONTRIBUTING.md`](./CONTRIBUTING.md).
