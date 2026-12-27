# Setting up a client on WhatsApp

## 1. Once, on the server

Add to `.env`, then restart:

| Variable | Value |
|---|---|
| `WHATSAPP_VERIFY_TOKEN` | Any random string you choose |
| `WHATSAPP_APP_SECRET` | Meta app → App settings → Basic → App secret |
| `WHATSAPP_ACCESS_TOKEN` | A permanent system-user token with `whatsapp_business_messaging`. The token on Meta's getting-started page expires within a day, so use it only to try things out |
| `ADMIN_REGISTRATION_TOKEN` | A random string. Without it anyone can register and spend your Gemini quota |
| `APP_BASE_URL` | The server's own `https://` address, needed to send images |

To use a free AI allowance first, also set `LLM_FREE_PROVIDER=groq` and
`GROQ_API_KEY`, and keep `LLM_PROVIDER=gemini` with a key from a **paid** Google
project. Replies move to Gemini when Groq's limit is reached and return to Groq
when it resets. Searching documents always uses the Gemini key. Put a monthly
spending cap on the Google project.

A client can also be put on the free AI alone (`"aiMode": "free"`, or "Free" in
the dashboard), which suits a trial. Groq writes every reply and search runs on
keywords, so no customer message goes to Gemini. When Groq's limit is reached the
customer is told the team will reply. Uploaded documents still go to Gemini once
to be indexed, so keep confidential ones for a paid key. "Client has paid" moves
the client to the standard AI.

Set `MAX_API_KEYS_LIMIT` before registering: it is the number of clients one
admin account can have, and the default is 5.

nginx must pass `/webhooks/` and `/portal/` to the app. `terraform/deploy.sh` does this on a new
server. On an existing one, add these beside the other `location` lines **in the
443 server block**, then run `sudo nginx -t && sudo systemctl reload nginx`:

```nginx
location ^~ /webhooks/ { include snippets/rag-proxy.conf; }
location ^~ /portal/ { include snippets/rag-proxy.conf; }
location = /portal { return 301 /portal/; }
```

In the Meta app, open WhatsApp → Configuration. Set the callback URL to
`https://<server>/webhooks/whatsapp`, enter the verify token, and subscribe to
the **messages** field.

## 2. For each client

The easy way is the dashboard at `https://<server>/admin/dashboard`. Sign in with
the admin `apiKey` from registering (first command below). There you can add
clients, upload documents, try questions, connect WhatsApp, start trials, pause
replies, and see chats and questions waiting for staff. It also keeps your leads,
payments and notes.

To let a client look after their own assistant, open them in the dashboard, go to
Account, and create a login. Send them the one-time link it gives you. They choose
a password and then sign in at `https://<server>/portal/`. They see only their own
business, and never your notes, prices or AI settings.

The same things from the command line:

```bash
BASE=https://<server>

# Register yourself once and keep the apiKey it returns.
curl -X POST $BASE/admin/register -H "X-Registration-Token: $REG" -H "Content-Type: application/json" \
  -d '{"companyName":"PageReply","companyPersona":"Assistant provider"}'

# Create the client's project: 3-day trial, 1,000 replies a month.
# Keep the projectId and x-apikey it returns.
curl -X POST $BASE/admin/project -H "apikey: $ADMIN_KEY" -H "Content-Type: application/json" -d '{
  "projectName": "Sri Durga Pumps",
  "projectInstruction": "You are the WhatsApp assistant of Sri Durga Pumps, a pump shop in Secunderabad.",
  "projectGuardrails": "Never offer discounts. Never promise a delivery date.",
  "buttons": [],
  "trialDays": 3,
  "replyLimit": 1000,
  "whatsapp": {"phoneNumberId": "<from the Meta app>"},
  "staffAlert": {"phone": "919876543210"}
}'

# Upload the document. The same file name again replaces the old version.
curl -X POST $BASE/upload/document -H "x-apikey: $PROJECT_KEY" -F "file=@price-list.pdf"
```

The trial starts when the project is created. To start it later, leave
`trialDays` out and set it on day 1:

```bash
curl -X PATCH $BASE/admin/project/$PROJECT -H "apikey: $ADMIN_KEY" \
  -H "Content-Type: application/json" -d '{"trialDays": 3}'
```

| To do this | PATCH the project with |
|---|---|
| Continue after the trial | `{"trialDays": null}` |
| Change the monthly limit | `{"replyLimit": 3000}` |
| Stop all replies | `{"projectStatus": "inactive"}` |

`GET /admin/project/<id>` shows the settings and replies used this month.
`GET /admin/project/<id>/handoffs` lists questions waiting for staff.
`GET /upload/documents` lists documents, and `DELETE /upload/documents/<id>` removes one.

## 3. Staff alerts

WhatsApp only delivers an ordinary message to someone who has messaged that
number in the last 24 hours. So either:

- staff send the business number any message each morning, or
- get a **utility** template approved with three body variables (customer,
  question, reason) and set
  `"staffAlert": {"phone": "...", "templateName": "staff_alert"}`.

An alert that could not be delivered stays in the handoffs list, marked `failed`.

## 4. Before real customers

1. Copy `eval/answers_shop.json`, put in the client's text and the 10-20
   questions they gave you, and run `python eval/run_answers.py eval/client.json`.
2. Message the number yourself: one English question, one Hinglish question,
   one that is not in the document (staff should get the alert) and a voice note.
