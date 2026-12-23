# Resend inbound monitor

This is a standalone service. It has no Mailmerge imports, database access, or
configuration dependency. It verifies Resend's Svix webhook signature, fetches
each `email.received` message from the Resend Receiving API, and stores it in
the Docker volume `resend-inbound-data` as SQLite.

## Deploy on this VM

1. Copy `.env.example` to `.env`, set the three values, and restrict it:
   `cp .env.example .env && chmod 600 .env`. Never commit it.
2. Start only this service:
   `docker compose up -d --build`
3. Add the `location` from `resend-inbound.nginx` to an existing public TLS
   virtual host, then reload nginx.
4. In Resend, configure a webhook for `email.received` at
   `https://mailmerge.plus.bi/webhooks/resend` and paste the matching signing
   secret into `RESEND_WEBHOOK_SECRET`.

The container listens only on `127.0.0.1:8089`; nginx is responsible for the
public TLS endpoint. Health is available locally at `/healthz`.

## Read stored mail

The read API requires `Authorization: Bearer $RESEND_MONITOR_API_TOKEN`:

```bash
curl -H "Authorization: Bearer $RESEND_MONITOR_API_TOKEN" http://127.0.0.1:8089/api/emails
curl -H "Authorization: Bearer $RESEND_MONITOR_API_TOKEN" http://127.0.0.1:8089/api/emails/EMAIL_ID
curl -X POST -H "Authorization: Bearer $RESEND_MONITOR_API_TOKEN" http://127.0.0.1:8089/api/emails/EMAIL_ID/import
```

Open `https://mailmerge.plus.bi/inbox` to use the small browser inbox. Enter
`RESEND_MONITOR_API_TOKEN` there; it is kept in that browser tab's session
storage only and is never included in the URL. Email HTML is not rendered.

Only `email.received` triggers a Receiving API fetch. Other signed Resend
events are retained as webhook audit rows but do not create email records.
Resend retries non-2xx responses, so a temporary Receiving API failure is not
silently acknowledged. The Svix event ID and inbound email ID make delivery
idempotent.

## Classify recent inbox mail for follow-up

`llm_client.py` reads messages from the local inbox database and sends batches
to an Azure OpenAI chat deployment. It uses the plain text body (or extracts
text from HTML when needed), plus sender, subject, and received time. It does
not send replies. Each completed classification is saved in the
`email_classifications` SQLite table, keyed by Resend email ID, so later runs
skip it. The output always sets `human_review_required` to `true`.
The old `automatic_replies_classified.json` is not used to seed this table: its
records do not contain Resend email IDs. On the first run, all stored inbox
messages in the selected scope are therefore unclassified; use `--since-days`
or `--limit` to narrow that initial pass if needed.

The current message labels are `automatic_reply`, `vacation`, `course`, `sick`,
`not_in_office`, `alternate_contact`, `irrelevant`, `suppress`, `human_reply`,
and `needs_review`. The LLM can add a concise label when a message does not fit.
Use `suppress` for explicit opt-outs, retired or invalid addresses, and
indefinite absences; use `irrelevant` for unrelated commercial or transactional
mail.
Follow-up routing is separate and uses the keys in `responses.json`: `holiday`,
`course`, `sickness`, and `others`. Unrelated commercial or transactional mail
gets no response category. Unknown or ambiguous messages are held for review.

Set these variables in the shell using your usual credential source; do not
add them to the receiver's `.env`:

```bash
export AZURE_OPENAI_API_KEY
export AZURE_OPENAI_ENDPOINT
export AZURE_OPENAI_DEPLOYMENT
```

`AZURE_OPENAI_DEPLOYMENT` is the name of your deployed model. The API version
defaults to `2024-10-21`; set `AZURE_OPENAI_API_VERSION` if your Azure resource
requires another version. Build the image, then manually run the one-off
classifier. By default it considers every unclassified email, oldest first;
`--since-days 7` optionally limits the scan to the last week.

```bash
docker compose build inbox-classifier
docker compose run --rm -T \
  -e AZURE_OPENAI_API_KEY -e AZURE_OPENAI_ENDPOINT -e AZURE_OPENAI_DEPLOYMENT \
  -e AZURE_OPENAI_API_VERSION \
  -v "$PWD/responses.json:/run/responses.json:ro" \
  inbox-classifier \
  --responses /run/responses.json --dry-run
docker compose run --rm -T \
  -e AZURE_OPENAI_API_KEY -e AZURE_OPENAI_ENDPOINT -e AZURE_OPENAI_DEPLOYMENT \
  -e AZURE_OPENAI_API_VERSION \
  -v "$PWD/responses.json:/run/responses.json:ro" \
  inbox-classifier \
  --responses /run/responses.json
```

The default JSON output contains only emails classified in that run and is
written to `/data/classified_inbox.json` in the Docker data volume. The output
file is restricted to owner read/write. Use `--export-all` to include earlier
classifications from SQLite, `--batch-size` to tune request size, or
`--output -` to write JSON to stdout. To copy the stored artifact into the
current directory, run:

```bash
docker compose cp resend-inbound:/data/classified_inbox.json ./classified_inbox.json
```

The classifier service is in the opt-in `tools` profile and does not start with
the receiver. It receives no Resend credentials and a one-off run does not
restart the receiver. Rebuild its image after changing `llm_client.py`;
`responses.json` is read at each run, so adding a response key does not require
a code change. The classification table is created automatically the first
time the script runs.
