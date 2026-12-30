# Architecture

## Services

| Service | Code | Job |
| --- | --- | --- |
| `web` | `apps/web` | Next.js pages. Talks only to the API. |
| `api` | `apps/api` | FastAPI. Sign-in, reels, uploads, quotas, billing. Puts long work on a queue. |
| `worker-generation` | `apps/worker` | Celery. Image analysis, creative plan, voiceover. |
| `worker-rendering` | `apps/worker` | Celery. Builds the MP4 with FFmpeg. |
| `worker-publishing` | `apps/worker` | Celery. Sends the reel to Instagram. Also runs the schedule scan. |
| `celery-beat` | `apps/worker` | Starts the schedule scan every 60 seconds. |
| `postgres` | | All records. |
| `redis` | | Celery queue and results. |

The workers import the services in `apps/api/app`, so the business rules exist once.

```mermaid
graph LR
    Browser --> web[Next.js]
    Browser --> api[FastAPI]
    api --> pg[(PostgreSQL)]
    api -->|tasks| redis[(Redis)]
    beat[Celery Beat] -->|every minute| redis
    redis --> gen[worker-generation]
    redis --> ren[worker-rendering]
    redis --> pub[worker-publishing]
    gen --> ai[OpenAI or mock]
    ren --> ffmpeg[FFmpeg]
    pub --> ig[Instagram Graph API or mock]
    gen --> pg
    ren --> pg
    pub --> pg
    gen --> disk[(Media folder)]
    ren --> disk
    api --> disk
```

## From prompt to reel

1. `POST /media-assets/upload` saves the picture (optional).
2. `POST /reel-projects/` checks the plan quota, creates a project, a version and a job, and
   queues `generate_reel_task`.
3. The generation worker analyses the picture, asks for a creative plan (hook, script, scenes,
   voiceover text, subtitles, caption, hashtags) and creates the voiceover. The project becomes
   `ready_for_review`.
4. The user can edit the text, or generate a new version.
5. `POST /reel-projects/{id}/render` queues `render_reel_task`. FFmpeg makes a 1080 x 1920 MP4
   with the voiceover and burned-in subtitles.
6. `POST /reel-projects/{id}/publish` or `/schedule` queues `publish_reel_task`.

`GENERATION_MODE`, `RENDER_MODE` and `PUBLISH_MODE` choose `async` (Celery) or `sync` (inside the
API request, used by the tests).

## AI providers

`app/services/ai/base.py` defines one interface each for image analysis, planning and voice.
`provider_factory.py` picks the mock or the OpenAI class from the environment. The
pipeline only uses these interfaces. Answers are checked against Pydantic models, so a badly shaped
answer fails the job and never reaches the renderer.

### Cost of each AI call

`usage_service.py` counts how many generations, renders and publishes a plan has used. It knows
nothing about tokens or money. `app/services/ai/call_log.py` does that part:

- `track_ai_call()` wraps every provider call and records model, tokens, cost and time. A retry
  is part of the same call.
- The pipeline saves the records as rows in `ai_calls`, also when the generation fails, because a
  failed call can still cost money. If a worker is killed in the middle of a job, the calls of that
  job are lost.
- The cost comes from `MODEL_PRICES`, and for the voice from `REALTIME_PRICES`. Both name their
  source and date. A model that isn't in the lists gets an empty cost, never zero.
- `GET /reel-projects/{id}/ai-usage` returns the calls and totals of a reel. The reel page shows
  them.

## Decisions

| Decision | Reason |
| --- | --- |
| Celery instead of FastAPI background tasks | Rendering takes long and must survive an API restart. Each queue can be scaled alone. |
| A new database engine inside each Celery task | `asyncio.run()` starts a new event loop per task, and asyncpg connections can't move between loops. |
| The voice comes from the Realtime API | OpenAI stops its speech endpoint on 6 January 2027. The new model reports its tokens, but it may change words, so the app checks the transcript. |
| Mock providers by default | Anyone can run the whole flow without keys, and CI never calls a paid API. |
| The job ID as key for the quota | Celery can run a task twice. The same job is counted once. |
| Official Instagram Graph API only | Password automation breaks Instagram's rules. |

## Not built

- An AI video model. The video is made by FFmpeg from the uploaded picture or from drawn scene cards.
- Object storage. `STORAGE_PROVIDER=s3` is accepted, but files are always written to a local folder.
- Rate limits, content moderation and an approval step.
