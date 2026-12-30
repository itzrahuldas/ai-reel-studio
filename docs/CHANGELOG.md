# Changelog

The project has no releases yet, so the entries are grouped by date.

## 30 December 2026

### Added
- Every AI call is recorded with its model, tokens, cost and time. The reel page and
  `GET /reel-projects/{id}/ai-usage` show the calls and totals of a reel.

### Changed
- The default text and image model is `gpt-6-luna`, because OpenAI stops `gpt-4.1-mini` on
  14 January 2027.
- The OpenAI voice uses `gpt-realtime-2.1-mini` over the Realtime API, because OpenAI stops its speech
  endpoint on 6 January 2027. Voice calls now have tokens and a cost, and the reel shows a warning
  when the spoken words differ from the script. Change `TTS_MODEL` if your `.env` names an old model.
- Next.js is 15.5.31. Version 15.3.0 is affected by CVE-2025-66478.
- The documentation is down to six files that describe what the code does.

### Fixed
- The pages have their styles again: the Tailwind and PostCSS config was missing.
- `docker compose up` starts the app with the values from `.env.example`. Before, the API stopped at
  startup and the web container couldn't find its server.
- OpenAI mode works in Docker. The prompts were outside the folder that the images contain.
- The reel page shows the uploaded picture, and the landing page has its icons back.
- Publishing a reel and cancelling a planned post no longer answer with an error after they worked.
- A publishing worker can publish more than one reel. Before, the second job crashed and stayed queued.
- A new reel can only use a picture from the user's own workspaces.
- 17 linter errors that made CI fail.

## 11 May 2026 and earlier

### Added
- Users, workspaces and sign-in.
- Reels: prompt and picture in; script, scenes, subtitles, caption and hashtags out.
- An editor with versions.
- Rendering with FFmpeg, and drawn scene cards when no picture is uploaded.
- Instagram sign-in, publishing and scheduled publishing.
- Plans with monthly quotas, and Stripe Checkout, Customer Portal and webhooks.
- OpenAI and mock providers for planning, image analysis and voice.
- Health checks, a staging setup with Docker Compose, and a smoke test script.

### Fixed
- Celery tasks open their own database engine. Before, asyncpg connections were shared between
  event loops and failed with "attached to a different loop".
- A failed render returns a result with the error and no longer raises.
- A repeated job uses the quota only once.
