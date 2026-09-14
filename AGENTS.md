# Repository Guidelines

## Project Structure & Module Organization

This is an independent Resend inbound-email monitor; it must not depend on or
share configuration with other applications. `app.py` contains the FastAPI
receiver, Svix signature verification, Resend Receiving API client, and SQLite
storage/read endpoints. `Dockerfile` packages the service, while
`docker-compose.yml` runs it locally on `127.0.0.1:8089` with a named data
volume. Keep deployment instructions in `README.md`, reverse-proxy examples in
`resend-inbound.nginx`, and non-secret configuration keys in `.env.example`.

## Build, Test, and Development Commands

- `docker build -t resend-inbound-monitor:test .` builds the production-like
  image and catches dependency/import errors.
- `cp .env.example .env && chmod 600 .env` creates local configuration; replace
  every placeholder with real values, but never commit this file.
- `docker compose up -d --build` starts only this service. Check it locally with
  `curl http://127.0.0.1:8089/healthz`.
- `docker compose logs -f resend-inbound` follows receiver logs. Avoid logging
  message bodies, API keys, webhook secrets, or monitor tokens.

## Coding Style & Naming Conventions

Use Python 3.12, four-space indentation, type annotations for public helpers,
and standard-library modules where practical. Use `snake_case` for functions
and variables, `UPPER_SNAKE_CASE` for environment-derived settings, and clear
HTTP endpoint names such as `/webhooks/resend` and `/api/emails/{email_id}`.
Keep webhook validation and authorization fail-closed. Preserve idempotency:
webhook event IDs and Resend email IDs must remain unique in SQLite.

## Testing Guidelines

There is no committed test suite yet. Add focused `pytest` tests under `tests/`
as functionality grows, naming files `test_<feature>.py`. Mock the Receiving
API; tests must not require real Resend credentials or internet access. Cover
valid and invalid signatures, replay/duplicate events, storage, and rejected
unauthorized read requests. Run the Docker build before handing off changes.

## Commit & Pull Request Guidelines

This repository has no commit history yet. Use concise Conventional Commit-style
subjects, for example `feat: store inbound attachments` or `fix: reject stale
Svix signatures`. Keep each commit scoped. PRs should state the operational
impact, test evidence, configuration changes, and any required nginx or Resend
Dashboard action. Never include `.env`, SQLite data, or received email content.

## Security & Operations

The public proxy should expose only the webhook route over TLS. The read API
requires `RESEND_MONITOR_API_TOKEN`. Back up the Docker volume deliberately:
it holds received email content.
