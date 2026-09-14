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
