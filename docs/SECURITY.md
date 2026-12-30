# Security

This page lists what the code does today, and what it doesn't do yet. To report a problem, see
[`SECURITY.md`](../SECURITY.md) in the root of the repo.

## In place

| Topic | How it works | Code |
| --- | --- | --- |
| Passwords | bcrypt hashes | `app/core/security.py` |
| Sign-in | Signed JWT access token, valid for 60 minutes by default | `app/core/security.py` |
| Access to data | A user reaches only the reels, files and plans of their own workspaces, and a new reel can only use a picture from them. Anything else returns 404 | `app/services/` |
| Instagram sign-in | OAuth with a signed `state` that expires after 10 minutes | `app/integrations/instagram/oauth.py` |
| Instagram tokens | Encrypted with Fernet before they are saved, never returned by the API | `app/core/security.py` |
| Stripe webhook | The signature is checked in live mode. A repeated event does nothing | `app/services/stripe_service.py` |
| Card data | Stripe Checkout and the Customer Portal handle it. The app never sees a card | `app/services/stripe_service.py` |
| Uploads | Only JPEG, PNG and WebP content types, at most 20 MB. Files get a random name | `app/api/v1/routers/media_assets.py` |
| Logs | Fields with names such as `token`, `secret` or `password` are replaced by `[REDACTED]`. AI token counts stay readable only when the value is a number | `app/core/logging.py` |
| AI errors | Users and job records get a fixed sentence, never the provider's text | `app/services/ai/openai_provider.py` |
| Development routes | `/billing/dev/*` and the mock Instagram and Stripe routes answer only when `APP_ENV=development` | `app/api/v1/routers/` |
| API docs | `/docs` is off when `APP_ENV=production` | `app/main.py` |

Secrets come from environment variables. `.env` is in `.gitignore`. The keys in `.env.example` are
placeholders: run `python scripts/generate_keys.py` for real ones before you deploy.

## Not in place

Fix these before real users get access:

- **Rate limits.** `RateLimitMiddleware` is an empty class, and nothing reads the `RATE_LIMIT_*`
  settings. Only the monthly plan quota limits use.
- **Private media.** Everything in the media folder is served under `/static` without sign-in. The
  random file name is the only protection.
- **A check of the file content.** The upload trusts the content type that the browser sends.
- **Content moderation.** The model returns moderation flags with its plan, and the app saves them,
  but nothing stops a flagged reel.
- **Lockout after failed logins**, and a way to end a session before its token expires.
