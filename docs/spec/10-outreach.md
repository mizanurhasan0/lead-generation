# 10. Outreach

Module: `backend/src/leadatlas/outreach/`. Phase 3. It codes against [01-contracts.md](01-contracts.md). Tables are owned by [05-storage.md](05-storage.md), the queue and periodic tasks by [06-jobs-reliability.md](06-jobs-reliability.md), the HTTP routers by [08-api.md](08-api.md), and the screens by [09-frontend.md](09-frontend.md) section 2.11 to 2.13.

File 08 did not exist when this file was written, and 05 and 06 appeared while it was being written. Everything this module needs from them is stated here and collected in section 13, including the known differences from 05 as it stands (13.2). If a name differs, 05 and 08 decide the spelling and this file decides the meaning.

## 1. Scope and stance

### 1.1 What the module does

- Sends individual business-to-business emails, one recipient per message, to business email addresses that the enrichment step found on the business's own website (`LeadView.website.contacts`).
- Manages one SMTP account, templates, campaigns, per-recipient state, a suppression list, unsubscribe links, and an append-only send log.

### 1.2 What it deliberately does not do

- No uploaded or purchased recipient lists. A recipient always comes from a lead in our database, so every address has a recorded source page.
- No open tracking, no click tracking, no link rewriting, no tracking pixels, no attachments.
- No mailbox reading in v1 (asynchronous bounces and replies are section 9.2).
- No other channels (SMS, WhatsApp, social messages).

### 1.3 Stance

1. **Compliant sending is the default and the only path.** Every rule in section 2 is enforced in code. No setting, role, or API flag switches a rule off. Where the operator may widen a default (section 2.2 rule R3), the widening is explicit, confirmed, and audited.
2. **The operator carries the legal responsibility.** LeadAtlas is a tool. Whether a particular message to a particular recipient is lawful depends on the recipient's country, the kind of address, the content, and the operator's relationship with the recipient. The software cannot decide that. The person who starts a campaign is responsible for it, and the start action records who that was (section 2.1 rule P9).
3. **When in doubt, do not send.** An unknown outcome is never retried (section 6.5). A failed check is never read as permission.

### 1.4 Regional notes (orientation only, not legal advice)

| Region | What the operator must look at |
|---|---|
| EU and UK | GDPR applies whenever an address identifies a person (`firstname.lastname@…` does; a generic `info@…` of a company often does not). It requires a lawful basis, transparency about the source of the address, and honouring objections. Separately, the ePrivacy rules (UK: PECR) govern unsolicited email and are implemented differently in each country. Some countries require prior consent even for business recipients; some treat sole traders like consumers. |
| United States | CAN-SPAM covers commercial email including B2B. It does not require prior consent, but it requires truthful headers and subject lines, identification of the message as an advertisement, a valid physical postal address, a working opt-out for at least 30 days after sending, and opt-outs honoured within 10 business days. |
| Bangladesh | Rules on unsolicited commercial email and on personal data differ from the above and are changing. We do not summarise them. The operator must check the current law and regulator guidance. |
| Elsewhere | Other countries have their own rules, some stricter (consent-based). The recipient's country matters, not only the sender's. |

The defaults (role addresses on the business's own domain, postal address, one-click unsubscribe, immediate suppression, cooldown, low volume) are chosen so that a careful operator starts from a defensible position. They do not make any campaign lawful by themselves. Mailbox providers also apply their own bulk-sender rules (SPF, DKIM, DMARC, one-click unsubscribe, complaint rate); the operator's SMTP provider must be set up for those.

## 2. Hard preconditions

### 2.1 Campaign-level rules

Checked by `preconditions.check(campaign, now) -> tuple[PreflightItem, ...]` on `start`, on `resume`, and every time a runner moves a campaign into `sending`. All rules are evaluated and all failures are returned together.

- On `start` and `resume` a failure gives HTTP 409 with `error.code = "campaign_not_startable"` and `error.details = {"failures": [{"code", "message"}]}`.
- When a scheduled campaign becomes due and a rule fails, the campaign goes to `paused` with `pause_reason = "precondition:<code>"`.

| # | Rule | Failure code |
|---|---|---|
| P1 | An SMTP account exists and `enabled` is true | `smtp_not_configured` |
| P2 | The account is verified: `verified_at` is set and `verified_fingerprint` equals the fingerprint of the current connection fields (section 3.1) | `smtp_not_verified` |
| P3 | Sender identity is complete: `from_name` (1..120), `from_email` (valid), `organisation` (2..120), `postal_address` (10..500 characters, at least one letter) | `sender_identity_incomplete` |
| P4 | The template passes validation (section 4.4) | `template_invalid` (details carry the template errors) |
| P5 | The template body references `unsubscribe_url` unconditionally, in the HTML body and in the text body when one is given | `template_missing_unsubscribe` |
| P6 | `public_base_url` is set, uses `https`, and the reachability check passes (section 7.5). Skipped when `test_mode` is true | `public_url_missing`, `public_url_unreachable` |
| P7 | `hourly_cap` and `daily_cap` are set on the account, each at least 1 and at most the hard ceilings | `caps_not_configured` |
| P8 | The audience yields at least one eligible recipient and at most `outreach_max_recipients_per_campaign`; the audience scan was not truncated | `no_eligible_recipients`, `audience_too_large` |
| P9 | The start request carries `acknowledge_compliance = true`. The user id and time are stored on the campaign and written to the audit log | `compliance_not_acknowledged` |
| P10 | If `audience_policy` is not `strict`: the request carries `confirm_widened_audience = true` and the caller is `ADMIN` | `audience_widening_not_confirmed` |
| P11 | In test mode, `test_recipient` is set on the account | `test_recipient_missing` |
| P12 | No other campaign on the same account is `sending`. A due scheduled campaign waits instead of failing | `sender_busy` |
| P13 | The caller may send: `ADMIN`, or any user when the campaign is in test mode, or any user when `outreach_member_can_send` is true | HTTP 403 `forbidden` |

Two further guarantees are not operator-configurable and therefore cannot fail as preconditions. They are built by `message.build` and asserted by `message.assert_compliant` before every send (section 6.4): the headers `List-Unsubscribe` and `List-Unsubscribe-Post` are present, and the body contains the unsubscribe URL and the postal address.

### 2.2 Recipient-level rules

Checked when recipients are selected (section 5) and again immediately before each send (section 6.3). A failing recipient is skipped; the campaign continues.

| # | Rule | When | Result |
|---|---|---|---|
| R1 | Address is not suppressed: no `address` entry equal to it, and no `domain` entry equal to its domain or a parent of its domain | selection and **every send** | `skipped_suppressed`, reason `address` or `domain` |
| R2 | Contact does not carry `MX_FAIL` or `DISPOSABLE` | selection and every send | `skipped_ineligible`, reason `mx_fail` or `disposable` |
| R3 | Contact is allowed by the audience policy. Default `strict`: `is_official`, or `ROLE` and `OWN_DOMAIN` both set. `own_domain` adds any address flagged `OWN_DOMAIN`. `any_found` adds every extracted address | selection | counted `policy` (no row) |
| R4 | One message per address per campaign: unique `(campaign_id, email)` | selection, database constraint | counted `duplicate_address` (no row) |
| R5 | Cooldown: neither this address nor this business was contacted by a non-test campaign in the last `outreach_cooldown_days` (default 30) | selection and every send | `skipped_ineligible`, reason `cooldown` |
| R6 | Address is syntactically valid and uses an ASCII local part (section 11.2) | selection | counted `invalid_address` (no row) |

"Contacted" in R5 means: a recipient row in a campaign with `test_mode = false` whose status is `sent`, `bounced` or `unsubscribed` with `sent_at` inside the window, or whose status is `failed` with `error_class = "indeterminate"` and `claimed_at` inside the window (it may have been delivered).

A contact with neither `MX_OK` nor `MX_FAIL` (the check did not run or did not conclude) is eligible. The preview reports how many such addresses there are (`mx_unverified`).

## 3. Data model semantics

Column names follow 05-storage. This section defines meaning, states and transitions. Section 13.2 lists the columns this module relies on.

### 3.1 `smtp_account`

Exactly one row in v1, edited through `/settings/smtp`. The schema allows more rows later.

| Field | Meaning |
|---|---|
| `host`, `port`, `security`, `username`, `password_enc` | Connection. `security` is `starttls` (default, port 587), `ssl` (implicit TLS, port 465) or `none` (section 6.2). `password_enc` is a `SecretBox` token |
| `from_name`, `from_email`, `reply_to` | Header identity. `reply_to` is optional |
| `organisation`, `postal_address` | Legal sender identity printed in every message |
| `test_recipient` | Where test-mode messages and the settings test message go |
| `hourly_cap`, `daily_cap` | Nullable. No implicit "unlimited": a campaign cannot start while either is null |
| `min_interval_s` | Minimum seconds between sends; default from `outreach_min_interval_s` |
| `warmup_enabled` | Default true. Turning it off is an `ADMIN` action written to the audit log |
| `enabled` | Master switch. When false no campaign starts and a running one pauses with `smtp_disabled` |
| `verified_at`, `verified_fingerprint` | Set by a successful `POST /settings/smtp/test`. Fingerprint = SHA-256 over `host, port, security, username, password_enc, from_email`. Any change to those fields clears `verified_at` |
| `last_error` | Short text of the last connection-level failure, shown in settings |

### 3.2 `template`

`name` (unique, 1..120), `subject` (template source), `body_format` (`html` or `text`), `body_html`, `body_text` (optional when the format is `html`; required when it is `text`), `version` (starts at 1, +1 on every update), `created_by`, timestamps. Deleting a template is refused with `template_in_use` while a `draft` or `scheduled` campaign references it. Started campaigns hold a snapshot, so later edits and deletes never change history.

### 3.3 `campaign`

| Field | Meaning |
|---|---|
| `name`, `created_by`, timestamps | |
| `status` | See the state table below |
| `test_mode`, `test_limit` | Fixed when the campaign is created. `test_limit` (default 5, max 20) is the number of test messages sent |
| `template_id` | Editable while `draft` |
| `template_snapshot` | Copy of subject, format, bodies and template version, taken when the campaign leaves `draft` |
| `audience` | `{"kind": "filter", "filter": LeadFilter}` or `{"kind": "leads", "business_ids": [...]}` (1..1000 ids, the limit of `LeadFilter.business_ids`) |
| `audience_policy` | `strict` (default), `own_domain`, `any_found` |
| `selection_counts` | The `RecipientPreview` counts stored when recipients were materialised |
| `legal_basis_note` | Free text by the operator (0..1000), kept with the campaign for later questions |
| `compliance_ack_by`, `compliance_ack_at` | Who acknowledged the compliance statement and when |
| `scheduled_at`, `started_at`, `finished_at` | |
| `pause_reason`, `error` | Reason code while `paused`; text when `failed` |
| `next_send_at` | Earliest time the next send is allowed; set by the runner when it yields |
| `runner_id`, `runner_lease_until` | Single-runner lease (section 6.1) |

Recipient counts per status are computed with a `GROUP BY` on demand. They are not stored, so they cannot drift.

**Campaign states**

| From | Event | To | Notes |
|---|---|---|---|
| `draft` | `start`, no `scheduled_at` or one in the past | `sending` | Preconditions pass; snapshot taken; recipients materialised in the same transaction; `run_campaign` enqueued |
| `draft` | `start` with a future `scheduled_at` | `scheduled` | Same checks, snapshot and materialisation now |
| `scheduled` | tick sees `scheduled_at <= now` and the sender is free | `sending` | Preconditions re-checked; a failure gives `paused` |
| `scheduled` | due for more than 24 h (the app was off) | `paused` | `pause_reason = "schedule_missed"`; the operator resumes explicitly |
| `sending` | operator `pause` | `paused` | `pause_reason = "operator"` |
| `sending` | automatic pause (section 6.6) | `paused` | Reason code set |
| `paused` | `resume` | `sending` | Preconditions re-checked |
| `sending` | no `pending` recipient remains | `completed` | |
| `scheduled`, `sending`, `paused` | `cancel` | `cancelled` | Every unclaimed `pending` recipient becomes `cancelled` in the same transaction |
| `sending` | broken invariant or unexpected exception in the runner | `failed` | `error` set; remaining `pending` recipients become `cancelled` |

`completed`, `cancelled` and `failed` are terminal. A `draft` can be edited and deleted; nothing else can. Any other transition raises `Conflict` (HTTP 409 `conflict`). To send again the operator duplicates the campaign, which creates a new draft.

### 3.4 `campaign_recipient`

| Field | Meaning |
|---|---|
| `campaign_id`, `position` | Send order: lead score descending, then `business_id` |
| `business_id`, `email`, `email_domain` | The normalised address chosen for that business |
| `source_url` | First page where the address was found (`Contact.sources[0]`), kept as proof of origin |
| `vars` | Snapshot of the business template variables (section 4.2) |
| `status`, `status_reason` | See below. `status_reason` is a short code |
| `attempt`, `next_attempt_at` | Attempts armed so far; earliest next attempt |
| `claimed_at`, `send_token` | Set when an attempt is armed (section 6.4). A row that is `pending` with `claimed_at` set has an attempt in flight or of unknown outcome |
| `message_id`, `sent_at` | Set on acceptance |
| `smtp_code`, `smtp_enhanced`, `smtp_response`, `error_class` | Last server reply (text cut to 500 characters) and our classification |
| `unsubscribed_at` | |

**Recipient states**

| From | Event | To |
|---|---|---|
| (created) | selected as eligible | `pending` |
| (created) | suppressed at selection | `skipped_suppressed` |
| (created) | in cooldown at selection | `skipped_ineligible` |
| `pending` | suppression hit at send time | `skipped_suppressed` |
| `pending` | cooldown or flag rule fails at send time | `skipped_ineligible` |
| `pending` | server accepted the message | `sent` |
| `pending` | permanent rejection of this recipient | `bounced` (address suppressed when the rejection is "hard", section 6.5) |
| `pending` | temporary failure, attempts left | `pending` (`claimed_at` cleared, `next_attempt_at` set) |
| `pending` | attempts exhausted, policy rejection, render error, or unknown outcome | `failed` (`error_class` says which) |
| `pending` | campaign cancelled or failed; or beyond `test_limit` in test mode | `cancelled` |
| `sent` | recipient used the unsubscribe link | `unsubscribed` |
| `sent` | asynchronous bounce (later, section 9.2) | `bounced` |

All states except `pending` and `sent` are final. No transition leads back to `pending` from another state.

### 3.5 `suppression`

`kind` (`address` or `domain`), `value` (normalised, unique together with `kind`), `reason`, `source` (`campaign:<id>`, `import:<batch id>`, or `user:<id>`), `note` (0..200), `created_by`, `created_at`. Semantics are in section 8.

### 3.6 `send_log`

Append-only. One row per event, never updated, never trimmed by count (section 10).

## 4. Templates

### 4.1 Engine

- Jinja2 `ImmutableSandboxedEnvironment`, `undefined=StrictUndefined`, no loader.
- Two environments: **HTML** with `autoescape=True` for `body_html`; **text** with `autoescape=False` for `subject` and `body_text`.
- `env.globals` is emptied. `env.filters` and `env.tests` are replaced by the allow-lists below.
- Templates are compiled once per campaign from the snapshot and reused for all recipients.

### 4.2 Variables

All variables are flat names and are always defined as `str`. An unknown value is passed as the empty string, so `{% if city %}` works and the text "None" can never appear in a message.

| Variable | Source | May be empty |
|---|---|---|
| `business_name` | `Place.name` | no |
| `city` | `Place.address.city` | yes |
| `category` | `Place.primary_category` | yes |
| `website` | `WebsiteProfile.domain` | yes |
| `website_url` | `WebsiteProfile.final_url`, else `start_url` | yes |
| `sender_name`, `sender_email`, `sender_company`, `sender_address` | `smtp_account` | no |
| `unsubscribe_url` | Section 7 | no |

Filters: `fallback(text)` (returns `text` when the value is empty), `upper`, `lower`, `title`, `capitalize`, `trim`, `truncate`, `urlencode`, `e`. There is no `safe` filter. Tests: `defined`, `none`. In the HTML environment `sender_address` renders with line breaks converted to `<br>` after escaping; this is done by passing it as pre-escaped markup built by our code, not by a filter the author can call.

### 4.3 Allowed constructs

Validation walks the parsed template and accepts only these node types: template data, output, name (load), constant (string up to 200 characters), filter (allow-listed), test (allow-listed), `if` / `elif` / `else`, comparison with `==` and `!=`, `and`, `or`, `not`, string concatenation `~`, and comments. Everything else is rejected with `template_forbidden_construct`: loops, `set`, macros, `include`, `import`, `extends`, calls, attribute and item access, arithmetic, and number literals. This removes the usual sandbox-escape and resource-exhaustion routes (attribute walking, `range`, string multiplication) instead of relying on the sandbox alone.

### 4.4 Validation

`templates.validate(subject, body_format, body_html, body_text) -> tuple[TemplateIssue, ...]`, where `TemplateIssue` is `{field, code, message, line}` with `field` one of `subject`, `body_html`, `body_text`. It runs on create, on update, on preview, and at campaign start.

1. Size: subject source at most 200 characters, each body at most 100 000 characters. Else `template_too_large`.
2. Parse each field. A syntax error gives `template_syntax_error` with the line.
3. Walk the nodes (4.3). Unknown filter or test gives `template_unknown_filter`.
4. Collect referenced names with `jinja2.meta.find_undeclared_variables`. A name outside 4.2 gives `template_unknown_variable`. This finds typos inside branches that a render would not reach.
5. `unsubscribe_url` must appear in an output node that is not inside any `if`, in `body_html` (when the format is `html`), in `body_text` (when given), and never in `subject`. Else `template_missing_unsubscribe`.
6. Render with two built-in samples: a **full** sample (every variable filled) and a **sparse** sample (every "may be empty" variable empty). A render exception gives `template_render_error`.
7. Apply the subject rules (4.5) to both rendered subjects.
8. Rendered size: each rendered body at most 200 000 characters. Else `template_too_large`.

A template with any issue is still saved (the author may be mid-edit) and is returned with its issues, but a campaign cannot start with it (P4).

### 4.5 Subject rules

The rendered subject has every run of whitespace, including line breaks, collapsed to one space and is then trimmed.

| Rule | Code |
|---|---|
| Not empty | `subject_empty` |
| At most 150 characters | `subject_too_long` |
| No control characters (Unicode category `Cc`) after collapsing | `subject_control_chars` |
| Does not start with `re:`, `fw:` or `fwd:` in any letter case (a first message must not pretend to be a reply) | `subject_deceptive_prefix` |

At send time the same rules run on the real rendered subject. A failure makes that recipient `failed` with `error_class = "render"`.

### 4.6 Bodies and the plain-text alternative

- `body_format = text`: one `text/plain; charset=utf-8` part rendered from `body_text`.
- `body_format = html`: `multipart/alternative` with the text part first and the HTML part second. The text part is rendered from `body_text` when the author supplied one. Otherwise it is generated from the **rendered** HTML by `plaintext.from_html`:
  1. Parse with the HTML parser already used by `enrich`. Drop `head`, `style`, `script`, and comments.
  2. `<a href="U">T</a>` becomes `T (U)`; just `U` when `T` is empty or equals `U`. Only `http`, `https` and `mailto` links keep their URL.
  3. `<br>` becomes a line break. `p`, `div`, `h1`..`h6`, `table`, `tr`, `ul`, `ol`, `blockquote` start and end with a blank line. `li` starts a line with `- `. `td` and `th` are separated by a tab.
  4. Decode entities. Collapse runs of spaces and tabs to one space per line, trim line ends, allow at most one blank line in a row, trim the whole text.
  5. If the unsubscribe URL is not in the result, append a blank line and `Unsubscribe: <url>`.
- **Compliance footer.** If the template does not reference `sender_address`, `message.build` appends a footer to both parts: a separator line, `sender_company`, and `sender_address`. If it does reference it, nothing is appended. Either way `assert_compliant` checks that the address text is present.
- The HTML body is sent as written by the author. Authors are authenticated team members; lead values are escaped by autoescape.

### 4.7 Preview

`templates.preview(fields, lead: LeadView | None) -> TemplatePreview` returns `{subject, html, text, issues}`. With a lead it uses that lead's values; without one it uses the full sample. `unsubscribe_url` in a preview is the fixed placeholder `https://example.invalid/unsubscribe/preview`, never a working token. The API returns the HTML as a string; the frontend shows it inside a sandboxed frame.

## 5. Recipient selection

One pure pipeline, `selection.select(leads, policy, suppression, contacted, limits) -> Selection`, serves both the preview (nothing stored) and materialisation at start (rows inserted). `leads` is `BusinessRepo.stream(filter)` or the explicit lead list.

1. **Scan.** Read leads until the stream ends or `outreach_max_audience_scan` leads were read (then `truncated = true`).
2. **Choose one contact per business** (`eligibility.choose`):
   1. Take `lead.website.contacts` with `kind == EMAIL`. None, or no website profile: count `no_email`.
   2. Give each a verdict, first match wins: `invalid_address` (R6), `mx_fail`, `disposable` (R2), `policy` (R3), else `ok`.
   3. If no contact is `ok`, count the business under the verdict of its highest-confidence contact.
   4. Order the `ok` contacts by, in turn: `is_official` first; `OWN_DOMAIN` first; `ROLE` first; `MX_OK` first; higher `confidence`; not `FREE_MAIL` first; `value` ascending. Take the first.
3. **Deduplicate by address across businesses.** When several businesses chose the same address (branches of one company), keep the business with the highest `score.total` (missing score counts as -1), then the earliest `first_seen_at`, then the smallest `business_id`. Count the others as `duplicate_address`.
4. **Suppression** (R1) for each kept address: count `suppressed`.
5. **Cooldown** (R5): count `already_contacted`.
6. The rest are **eligible**. Order them by score descending, then `business_id`.

```python
class RecipientPreview:
    businesses_matched: int
    eligible: int
    suppressed: int
    already_contacted: int
    ineligible: dict[str, int]      # keys: no_email, policy, mx_fail, disposable, invalid_address
    duplicate_address: int
    mx_unverified: int              # informational subset of eligible
    truncated: bool
    sample: tuple[RecipientSample, ...]   # first 20 eligible: business_id, business_name, email, flags
```

Invariant when `truncated` is false: `businesses_matched == eligible + suppressed + already_contacted + sum(ineligible.values()) + duplicate_address`.

**Materialisation** (inside the `start` transaction): insert one row per address from steps 4 to 6, with status `pending`, `skipped_suppressed`, or `skipped_ineligible` (`cooldown`), plus `position`, `source_url` and `vars`. Businesses counted in steps 2 and 3 get no row; their numbers live in `campaign.selection_counts`. In test mode, eligible rows beyond `test_limit` are inserted as `cancelled` with reason `test_limit`.

The recipient list is a snapshot taken at start. Leads that match the filter later are not added. Suppression, cooldown and flags are nevertheless re-checked at send time, because a campaign can run for days.

## 6. Sending engine

### 6.1 Tasks and single-runner guarantee

- `run_campaign` is a queue task with payload `{"campaign_id": str}`, enqueued with `dedup_key = "run_campaign:<campaign_id>"` (06 section A7.3).
- `campaign_tick` is a periodic task (every `outreach_tick_interval_s`, registered by `jobs`). It:
  1. starts due `scheduled` campaigns, oldest `scheduled_at` first, when the sender is free (P12);
  2. enqueues `run_campaign` for every `sending` campaign whose lease is free and whose `next_send_at` is null or past. This is also the crash-recovery path; no separate startup hook exists;
  3. sweeps orphans: a recipient that is `pending` with `claimed_at` older than `outreach_runner_lease_s`, in a campaign whose lease is free, becomes `failed` with `error_class = "indeterminate"`.
- A runner must hold the campaign lease: set `runner_id` and `runner_lease_until = now + outreach_runner_lease_s` in one conditional update that succeeds only if the lease is null or expired. It renews the lease at every loop step and at every sleep step. A runner that cannot take or renew the lease exits without sending.
- `outreach_runner_lease_s` must be at least twice `smtp_message_deadline_s`; otherwise startup fails with `ConfigError`.

### 6.2 Connection policy

| Topic | Rule |
|---|---|
| Library | `aiosmtplib` behind the module-internal `MailTransport` protocol (section 12) |
| `starttls` | Connect in clear, require the `STARTTLS` capability, upgrade, then authenticate. If the server does not offer `STARTTLS`, fail; never continue in clear |
| `ssl` | TLS from the first byte |
| `none` | Accepted only when `host` resolves solely to loopback or private addresses (a local relay or a development mail catcher). Otherwise saving the settings fails with `smtp_plaintext_not_allowed` |
| Certificates | Always verified against the system trust store, plus `smtp_ca_file` when set. There is no "skip verification" option |
| Credentials | Sent only after TLS is up (except `none`). Never logged |
| Timeouts | Connect `smtp_connect_timeout_s` 15; each command `smtp_command_timeout_s` 30; whole message `smtp_message_deadline_s` 150 |
| Reuse | One session per runner. Keep it open between sends when the wait is at most `smtp_idle_keep_s` (90); otherwise `QUIT` and reconnect before the next send. Also reconnect after `smtp_max_messages_per_connection` (100) messages or `smtp_connection_max_age_s` (600). Send `RSET` between messages. A new connection per message is never the normal path |
| Health | Before reusing an idle session send `NOOP`; on failure reconnect once |
| Reconnect backoff | After a connection failure wait 5, 15, 45, 120 seconds (via `Clock`) between tries; the fifth consecutive failure pauses the campaign |

### 6.3 Throttling

All counts come from `send_log` rows with `event = "attempt_started"` for the account, so they survive restarts. Test-mode sends and the settings test message count too: they are real traffic for the SMTP provider.

1. **Sending day.** `d` = number of distinct earlier UTC dates with at least one non-test `attempt_started` for the account, plus 1.
2. **Warm-up ramp** (`outreach_warmup_ramp`, applied when `warmup_enabled`):

   | Sending day `d` | Per hour | Per day |
   |---|---|---|
   | 1 to 3 | 5 | 20 |
   | 4 to 7 | 10 | 40 |
   | 8 to 14 | 20 | 80 |
   | 15 to 21 | 30 | 150 |
   | 22 to 30 | 50 | 250 |
   | 31 and later | no ramp limit | no ramp limit |

3. **Effective caps.** `hour_cap = min(account.hourly_cap, ramp.per_hour, outreach_hard_max_per_hour)`; `day_cap` likewise.
4. **Interval.** `base = max(account.min_interval_s, 3600 / hour_cap)`. If the log holds a `temp_failure` with `error_class = "rate_limited"` in the last 30 minutes, `base` is doubled. `interval = base * rng.uniform(0.75, 1.25)`.
5. **Next allowed time** (pure function `throttle.next_allowed`): the latest of
   - last `attempt_started` plus `interval`;
   - if the rolling 3600 s window holds `hour_cap` or more attempts: the moment the oldest excess attempt leaves the window;
   - the same for the rolling 86 400 s window and `day_cap`.

Windows are rolling, not calendar based, so there is no burst at midnight.

### 6.4 Runner loop

```
run_campaign(campaign_id):
  0. take lease, else exit. Recover: every recipient of this campaign that is pending
     with claimed_at set -> failed(indeterminate), logged. Never resent.
  loop:
  A. Control. Reload the campaign; if status != sending -> exit. Renew lease.
  B. Pick. Next recipient with status pending, claimed_at null, next_attempt_at <= now,
     lowest position. If none: no pending at all -> completed, exit;
     otherwise set next_send_at = earliest next_attempt_at and exit.
  C. Gate (no SMTP traffic). R1 suppression lookup, R5 cooldown, R2 current flags
     (reload the lead; applies only if the contact still exists). On a hit write the
     skipped status and a log row, then go to A.
  D. Throttle. t = next_allowed(...). If t - now > outreach_slice_max_wait_s:
     set next_send_at = t, close the session, release the lease, exit (the tick resumes it).
     Otherwise sleep until t in steps of at most 5 s, running step A at each step,
     then go to A (the gate runs again after any wait).
  E. Session. Ensure an open, authenticated session (6.2). Failure -> 6.6.
     Nothing has been armed yet, so the recipient is untouched.
  F. Render and build the message; assert_compliant. A render error -> failed(render).
  G. Arm, in one transaction: attempt += 1, claimed_at = now, send_token = token(recipient, attempt),
     log attempt_started. Commit. From here the message may leave the machine.
  H. Send: MAIL FROM, RCPT TO, DATA under the message deadline -> SendOutcome.
  I. Record, in one transaction: recipient fields per 6.5, log row, side effects
     (suppression on a hard bounce). Commit. Go to A.
```

- **Idempotency.** A message is sent only after step G committed, and step G happens at most once per attempt. If the process dies between G and I, the row stays `pending` with `claimed_at` set; step 0 or the tick sweep turns it into `failed(indeterminate)`. It is never sent again, and R5 treats it as contacted. This is at-most-once delivery by design.
- **Send token.** `token(recipient, attempt)` = first 32 hex characters of `HMAC-SHA256(k_send, recipient_id bytes + attempt as 2 bytes)`, with `k_send` derived as in section 7.2. It is deterministic, so tests need no randomness. `Message-ID` is `<token@domain-of-from_email>` and the header `X-LeadAtlas-Ref` carries the token, so the operator can find the message in the SMTP provider's log.
- **Responsiveness.** Pause and cancel are seen at step A, which runs at least every 5 seconds while waiting. At most one message, the one already armed, goes out after the operator's action; its real outcome is still recorded in step I.
- **Message** (`message.build`): `From` (built with `email.headerregistry.Address`), a single `To`, optional `Reply-To`, `Subject`, `Date` from `Clock`, `Message-ID`, `List-Unsubscribe: <unsubscribe_url>`, `List-Unsubscribe-Post: List-Unsubscribe=One-Click`, `X-LeadAtlas-Ref`. No `Cc`, no `Bcc`. The envelope sender is `from_email`.

### 6.5 Outcome classification

`smtp_errors.classify(stage, code, enhanced, got_reply) -> SendOutcomeKind`. The enhanced status code decides first, then the basic code, then the stage.

| Stage | Server reply | Outcome | Recipient | Campaign |
|---|---|---|---|---|
| `data` | 2xx after the message body | `accepted` | `sent`, `sent_at`, `message_id` | |
| `rcpt` | 550, 551, 553, or enhanced 5.1.x, 5.2.1 | `rejected_hard` | `bounced`; address suppressed with reason `bounce` | counts for the bounce window |
| `rcpt` | 552, other enhanced 5.2.x, 5.3.x, 5.4.x, any other 5xx | `rejected_soft` | `bounced`; not suppressed | counts for the bounce window |
| `rcpt`, `data` | enhanced 5.7.x; or any 5xx at `data` | `rejected_policy` | `failed`, `error_class = "policy"` | 3 in a row pause |
| `mail`, `rcpt`, `data` | 421, 452, enhanced 4.7.x | `rate_limited` | back to `pending` with a wait | interval doubles (6.3) |
| `mail`, `rcpt`, `data` | any other 4xx | `temporary` | back to `pending` with a wait | 5 in a row pause |
| `mail` | 5xx | `sender_rejected` | back to `pending`, attempt not counted | pause |
| `mail`, `rcpt` | connection lost or timeout before `DATA` was written | `connection_lost` | back to `pending`, attempt not counted, no wait | reconnect backoff (6.2) |
| `data` | no final reply after `DATA` was written (timeout, disconnect, cancellation) | `indeterminate` | `failed`, `error_class = "indeterminate"`, never retried | counts as a connection failure |

- Waits for temporary failures come from `outreach_temp_retry_waits_s` = 300, 1800, 7200. The attempt after the last wait that fails again gives `failed` with `error_class = "temp_exhausted"`. Every armed attempt uses a throttle slot.
- Most submission relays accept every recipient and report bad addresses later by a bounce email. Synchronous rejections are therefore the minority; see section 9.

### 6.6 Automatic pause

| Condition | `pause_reason` | Extra effect |
|---|---|---|
| Authentication refused (530, 534, 535, 538) | `smtp_auth_failed` | `verified_at` cleared, `last_error` set |
| TLS unavailable or certificate invalid | `smtp_tls_failed` | `last_error` set |
| `sender_rejected` | `sender_rejected` | `last_error` set |
| 5 connection failures or 5 temporary failures in a row | `smtp_unavailable` | |
| 3 `rejected_policy` in a row | `policy_rejections` | |
| At least 5 `bounced` among the last 20 final outcomes of the campaign | `high_bounce_rate` | |
| 3 render errors in a row, or `assert_compliant` failed | `internal_invariant` | logged at error level |
| Account disabled, or a precondition fails on entry | `smtp_disabled`, `precondition:<code>` | |

"In a row" counters live in the runner and reset on any `accepted` outcome. The bounce window is read from the database.

### 6.7 Test mode

- Every message goes to `account.test_recipient` instead of the lead's address.
- Marking: the subject is prefixed with `[TEST for <original address>] `; the header `X-LeadAtlas-Test: 1` is added; a banner line is placed at the top of both body parts.
- The unsubscribe link and both list headers are present and work, but using them suppresses nothing: the endpoint sees that the recipient belongs to a test campaign, shows the confirmation page marked as a test, and logs the event.
- The gate (suppression, cooldown) still runs against the **original** address, so test mode shows exactly who would be skipped.
- Test sends are never "contacted" for R5. They do use throttle slots.
- `test_mode` cannot be changed after creation. To go live the operator duplicates the campaign with test mode off.

## 7. Unsubscribe

### 7.1 Endpoints

Served by the API under `/api/v1/public/`, without login, without a session cookie, and exempt from the CSRF check.

| Request | Behaviour |
|---|---|
| `GET /public/unsubscribe/{token}` | Changes nothing (mail scanners follow links). Returns a small HTML page with the masked address (`j***@example.com`) and one form button that posts to the same URL with `confirm=1`. Invalid token: generic "this link is not valid" page, status 404 |
| `POST /public/unsubscribe/{token}` | Body `List-Unsubscribe=One-Click` (RFC 8058, `application/x-www-form-urlencoded` or `multipart/form-data`) or `confirm=1`. Performs the unsubscribe and returns 200 with a short confirmation page. Idempotent. Invalid token: 404. Body over 1 KiB: 413 |

Pages are rendered by the API from two static templates (English and Bangla, chosen by `Accept-Language`), with no script, no external asset, and no reflected input. Response headers: `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex`, `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; form-action 'self'`.

### 7.2 Token

- Layout: `0x01` (version) + `recipient_id` (16 bytes) + first 16 bytes of `HMAC-SHA256(k_unsub, version + recipient_id)`; 33 bytes, base64url without padding (44 characters).
- Keys: `k_unsub = HMAC-SHA256(secret_key, "leadatlas/unsubscribe/v1")` and `k_send = HMAC-SHA256(secret_key, "leadatlas/send-token/v1")`. The raw `secret_key` is never used directly.
- The URL is `{public_base_url}/api/v1/public/unsubscribe/{token}`. It contains no address and no name. The recipient id is a random UUID.
- Tokens do not expire: an opt-out link must keep working.
- Verification uses `hmac.compare_digest`. Keys in `secret_key_previous` are also accepted, so the secret can be rotated without breaking links already sent.

### 7.3 Processing a POST

1. Rate limit (7.4). Decode and verify the token. Any failure gives the same 404 page.
2. Load the recipient. Not found gives the same 404 page.
3. Test campaign: log `unsubscribed` with `is_test = true`, change nothing, return the test-marked page.
4. Otherwise, in one transaction: upsert suppression `(address, recipient.email, reason unsubscribe, source campaign:<id>)`; if the recipient is `sent`, set `unsubscribed` and `unsubscribed_at`; append a `send_log` row with the method (`one_click` or `confirm_page`). No IP address is stored.
5. Return 200.

The suppression is effective immediately: the next send-time gate of any campaign sees it.

### 7.4 Rate limit

In-process token buckets driven by `Clock`: `unsubscribe_rate_per_min_ip` (30) per client address and `unsubscribe_rate_per_min_global` (300). Over the limit: 429 with `Retry-After`. The client address is the socket peer unless the API's trusted-proxy setting says otherwise (08-api). The limit applies before token verification.

### 7.5 Public reachability

The app normally listens on `127.0.0.1`. An unsubscribe link that points there is useless to a recipient, so a real campaign needs a public HTTPS address that forwards to this API, for example a reverse proxy or a tunnel. Only the path prefix `/api/v1/public/` needs to be exposed; the rest of the API and the dashboard should stay private.

Check (P6), run at every non-test start and resume: fetch `{public_base_url}/api/v1/public/ping` through the `SafeFetcher` port with a 10 s timeout. `SafeFetcher` refuses loopback and private targets, which is exactly the property we need. The ping endpoint returns a tiny `text/html` page containing `instance_id` = first 16 hex characters of `HMAC-SHA256(secret_key, "leadatlas/instance/v1")`. The check passes only if the fetched page contains this instance's id.

## 8. Suppression

| Topic | Rule |
|---|---|
| Kinds | `address`: one normalised address. `domain`: a domain with at least two labels; it matches that domain and every subdomain (label-boundary suffix match, never substring) |
| Reasons | `unsubscribe` (link), `manual` (typed by a user), `bounce` (hard rejection), `complaint` (reported as spam, entered by a user in v1), `import` (file) |
| Upsert | `(kind, value)` is unique. Adding an existing entry keeps the original `created_at` and keeps the stronger reason: `complaint` > `unsubscribe` > `bounce` > `manual` > `import` |
| Removal | Never automatic. `ADMIN` may delete `manual`, `import` and `bounce` entries; the deletion is audited. `unsubscribe` and `complaint` entries cannot be deleted through the API (409 `suppression_protected`) |
| When checked | At selection **and** immediately before every send (step C). An entry added while a campaign runs stops the very next message to that address or domain |
| Lookup | `SuppressionRepo.match(email) -> SuppressionEntry \| None`: one query on the address and on every parent domain of its domain |

### 8.1 Import

`suppression.import_file(filename, data: bytes, user) -> ImportResult`

1. Size at most `suppression_import_max_bytes` (10 MiB), else 413 `file_too_large`.
2. Type by extension and content: `.csv` and `.txt` as text; `.xlsx` must start with the ZIP signature. Anything else: 415 `unsupported_file_type`. Legacy `.xls` is not supported.
3. Text files: decode by BOM when present (UTF-8, UTF-16); otherwise try strict UTF-8, then Windows-1252, then Latin-1. Split lines into cells on comma, semicolon and tab, and strip quotes.
4. XLSX: before opening, sum the uncompressed sizes in the ZIP directory and refuse above 100 MiB. Open with `openpyxl` in read-only, values-only mode inside `asyncio.to_thread`. Visit every sheet and every string cell.
5. Stop after `suppression_import_max_cells` (1 000 000) cells or `suppression_import_max_entries` (100 000) entries and set `truncated = true`.
6. Per cell (cells longer than 2 000 characters are cut first): a cell that is exactly `@domain.tld` yields a domain entry. Otherwise scan with the linear pattern `[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24}` and normalise each hit (11.2); hits that fail normalisation count as `invalid`.
7. Insert in batches of 1 000 with "on conflict do nothing", reason `import`, source `import:<batch id>`, note = sanitised file name.

```python
class ImportResult:
    cells_scanned: int
    found: int               # distinct candidates
    added: int
    already_present: int
    invalid: int
    domains_added: int       # subset of added
    truncated: bool
```

### 8.2 Export

`GET /suppressions/export` streams CSV (UTF-8 with BOM): `value, kind, reason, source, note, created_at`. Cells are guarded against spreadsheet formula injection with the same rule as [07-export-cli.md](07-export-cli.md). The export is audited.

## 9. Bounces

### 9.1 Version 1

Only synchronous SMTP rejections are handled (section 6.5): a hard rejection sets `bounced` and suppresses the address with reason `bounce`; a soft one sets `bounced` without suppression. The operator can add addresses from the provider's bounce report through the manual form or the file import. The campaign page states that later bounces are not detected automatically.

### 9.2 Later enhancement: asynchronous bounces (design sketch, not built in v1)

1. Use a dedicated envelope sender per message, `bounce+<send_token>@<bounce domain>`, so a returned message identifies its recipient without parsing.
2. A periodic task reads a bounce mailbox over IMAP with `SecretBox`-stored credentials.
3. Parse delivery status notifications (`multipart/report`, `message/delivery-status`): `Final-Recipient`, `Action`, `Status`. Fall back to `X-LeadAtlas-Ref` in the returned original.
4. Status 5.x.x: `sent` to `bounced`, suppress with `bounce`. Status 4.x.x: count; three soft bounces for one address suppress it.
5. Abuse reports (`message/feedback-report`): suppress with reason `complaint`.
6. Feed these into the `high_bounce_rate` rule and add a complaint-rate rule.

## 10. Audit

| Record | Where | Content |
|---|---|---|
| Every send attempt and outcome | `send_log` | `at`, `campaign_id`, `recipient_id`, `smtp_account_id`, `event`, `email`, `attempt`, `send_token`, `message_id`, `smtp_code`, `smtp_enhanced`, `smtp_response` (500 characters), `error_class`, `is_test` |
| Skips | `send_log` | `event` `skipped_suppressed` or `skipped_ineligible` with the reason and, for suppression, the matching entry id |
| Unsubscribes | `send_log` | `event = "unsubscribed"`, method, `is_test` |
| Settings test message | `send_log` | `event = "smtp_test"` |
| Campaign transitions | `audit_log` | actor (user id or `system`), `campaign.<event>`, from, to, reason |
| Compliance acknowledgement, audience widening | `audit_log` | actor, campaign, policy |
| SMTP settings changes and verification, warm-up switched off | `audit_log` | actor, changed field names; never the password |
| Template create, update, delete | `audit_log` | actor, template id, version |
| Suppression add, delete, import, export | `audit_log` | actor, counts or value |

`send_log.event` values: `attempt_started`, `sent`, `temp_failure`, `failed`, `bounced`, `skipped_suppressed`, `skipped_ineligible`, `unsubscribed`, `cancelled`, `smtp_test`.

**Retention.** History is never trimmed by row count. `outreach_log_retention_days` is `None` by default, which keeps everything. When set (minimum 365, else `ConfigError`), a daily task deletes `send_log` rows older than that for campaigns in a terminal state and writes an audit entry with the number deleted. `campaign_recipient` and `suppression` rows are never deleted automatically: cooldown, unsubscribe tokens and the do-not-contact list depend on them.

Message bodies are not stored per recipient. The template snapshot plus the recipient's `vars` reproduce any message.

Application logs (`structlog`) mask addresses as `j***@example.com` and never contain message bodies, SMTP credentials, or tokens.

## 11. Security

### 11.1 Secrets

- The SMTP password is stored only as a `SecretBox` token and held in memory as `SecretStr`.
- It is write-only through the API. `GET /settings/smtp` returns `password_set: bool`. In `PUT`, an absent or null `password` keeps the stored one; a non-empty string replaces it.
- It never appears in logs, audit entries, error messages, or exception text. Transport errors are rebuilt from the reply code and a fixed message before they leave `transport.py`.

### 11.2 Addresses and header injection

- `addresses.normalise(raw) -> str | None`: trim; strip `mailto:` and angle brackets; lower-case; exactly one `@`; local part 1..64 ASCII characters from the RFC 5322 dot-atom set, no leading, trailing or double dot; domain converted with IDNA to ASCII, at least two labels, each 1..63 of `[a-z0-9-]` without a leading or trailing hyphen; total at most 254. Anything else is `None`.
- Every value that reaches a header is checked for characters of Unicode category `Cc` (this includes CR, LF and NUL): the rendered subject, `from_name`, `from_email`, `reply_to`, the recipient, `test_recipient`. Settings with such characters are rejected on save; a rendered subject is whitespace-collapsed first (4.5) and then checked.
- Headers are set only through `email.message.EmailMessage` with `policy=email.policy.SMTP` and `email.headerregistry.Address`. No header is built by string concatenation.
- One message has exactly one recipient. The engine never accepts a list.

### 11.3 Template sandbox

Layers, each sufficient for the known attacks on its own: the node allow-list (4.3); no globals; filter and test allow-lists without `safe`; only `str` values in the context, so there is nothing to walk; `ImmutableSandboxedEnvironment`; size limits on source and output. Lead data (business names, cities) is untrusted web content and is always escaped in HTML.

### 11.4 Other

- The public unsubscribe endpoint is rate limited (7.4), accepts tiny bodies only, and reveals nothing about whether a recipient exists (same 404 for every failure).
- The SMTP host is operator configuration and may be private; it is not fetched through `SafeFetcher`. Only `ADMIN` can change it.
- The reachability check (7.5) goes through `SafeFetcher`.
- Import files are parsed with size, cell and decompression limits (8.1); regular expressions on file content are linear and length-guarded.

## 12. Layout, exports, tests

### 12.1 Files

```
outreach/
├── __init__.py         public exports (below)
├── README.md
├── addresses.py        normalise, domain_of, parent_domains, mask
├── eligibility.py      policy predicates, choose (pure)
├── selection.py        select -> Selection / RecipientPreview; materialise
├── templates.py        environments, validate, render, preview
├── plaintext.py        from_html
├── message.py          build, assert_compliant, test-mode marking
├── tokens.py           unsubscribe token, send token, instance id
├── preconditions.py    check -> PreflightItem[...]
├── throttle.py         sending day, effective caps, next_allowed (pure)
├── smtp_errors.py      classify (pure table)
├── transport.py        MailTransport protocol, SmtpTransport, MailSession
├── engine.py           run_campaign loop, campaign_tick
├── campaigns.py        CampaignService: create, update, delete, start, pause, resume, cancel, preview, preflight
├── smtp_settings.py    SmtpSettingsService: get, update, send test, fingerprint
├── suppression.py      SuppressionService: add, delete, list, match, export
├── importer.py         import_file
├── unsubscribe.py      UnsubscribeService: page model, process, rate limiter
└── pages/              two static HTML templates for the public pages
```

`MailTransport` is a protocol inside `outreach` because it is implemented and consumed only here:

```python
class MailTransport(Protocol):
    async def open(self, account: SmtpAccount, password: SecretStr) -> MailSession
class MailSession(Protocol):
    async def send(self, message: EmailMessage, *, envelope_from: str, rcpt: str) -> SendOutcome
    async def noop(self) -> bool
    async def close(self) -> None
class SendOutcome:  kind: SendOutcomeKind; stage: str; code: int | None; enhanced: str | None; response: str | None
```

### 12.2 Public exports

`CampaignService`, `TemplateService` (in `templates.py`), `SuppressionService`, `SmtpSettingsService`, `UnsubscribeService`, `SmtpTransport`, `run_campaign`, `campaign_tick`, and the task names `TASK_RUN_CAMPAIGN = "run_campaign"`, `TASK_CAMPAIGN_TICK = "campaign_tick"`. Services take their repositories, `Clock`, `Rng`, `SecretBox`, `TaskQueue`, `SafeFetcher`, `BusinessRepo` and settings through the constructor; `bootstrap.py` wires them.

### 12.3 Test plan

Unit tests use `FakeClock`, `FakeRng`, in-memory repositories and a `FakeMailTransport` with scripted outcomes. Transport tests run against a local SMTP server built on `aiosmtpd` (development dependency) with scripted replies, on a loopback port. No test uses the network.

| # | Test | Proves |
|---|---|---|
| 1 | Each rule P1 to P13 failing alone, and several failing together | Start is blocked with the right code; all failures are listed |
| 2 | Start with a valid setup in test mode on loopback | P6 is skipped only in test mode; snapshot and recipients are created in one transaction |
| 3 | Selection table tests for `choose`: official, role on own domain, free-mail, `MX_FAIL`, `DISPOSABLE`, each policy | R2, R3 and the ordering rules |
| 4 | Two businesses share one address | One recipient; the higher score wins; `duplicate_address` counted |
| 5 | Preview counts satisfy the invariant (property test over generated leads) | Section 5 arithmetic |
| 6 | Suppression entry (address, then domain, then parent domain) added **while** the campaign is sending | The next message to it is `skipped_suppressed`; nothing is sent to it |
| 7 | `notexample.com` against a domain entry `example.com` | Label-boundary match, not substring |
| 8 | Cooldown by address and by business, across two campaigns; test campaigns ignored | R5 |
| 9 | Crash after arm, before record (transport raises a cancellation) then a new runner | Recipient is `failed(indeterminate)`; the fake server saw at most one message; R5 treats it as contacted |
| 10 | Crash before arm | Recipient still `pending`; sent exactly once by the next runner |
| 11 | Two runners for one campaign | The second cannot take the lease and sends nothing |
| 12 | Caps with `FakeClock`: hourly, daily, rolling windows, interval jitter bounds, warm-up day 1, 4, 31 | Section 6.3; never more attempts than the cap in any window |
| 13 | Wait longer than the slice limit | Runner stores `next_send_at`, exits, and the tick resumes it |
| 14 | Pause and cancel during a wait | Runner stops within one 5 s step; cancel marks unclaimed rows `cancelled` |
| 15 | Classification table, one case per row of 6.5 | Outcome, recipient state, suppression side effect |
| 16 | Temporary failures through all waits | `temp_exhausted` after the last wait; each attempt logged |
| 17 | Automatic pause: auth failure, policy rejections, bounce window, connection failures | Section 6.6 and `verified_at` cleared on auth failure |
| 18 | Connection reuse: 5 back-to-back messages on the fake server | One connection; `RSET` between messages; reconnect after the idle limit |
| 19 | STARTTLS not offered; invalid certificate; `none` with a public host | Fails closed; settings rejected |
| 20 | Template validation: typo variable inside an untaken branch, unknown filter, loop, attribute access, `"a" * 10**9`, missing unsubscribe, unsubscribe only inside `if` | Each rejected with its code at validation time |
| 21 | HTML escaping: business name `<script>` and `"><img>` | Escaped in HTML, literal in text |
| 22 | Sparse lead (no city, no category) | No "None" in output; `fallback` works |
| 23 | Plain-text generation fixtures (links, lists, tables, entities) | Section 4.6 rules; unsubscribe URL always present |
| 24 | Header injection: CR/LF in business name used in the subject, in `from_name`, in a recipient | Subject collapsed and safe; settings rejected; no extra header on the wire |
| 25 | `assert_compliant` with a message missing each required element | Send refused, campaign paused `internal_invariant` |
| 26 | Unsubscribe token: valid, one flipped bit, truncated, wrong version, previous key | Only valid tokens resolve; previous key accepted |
| 27 | Unsubscribe GET changes nothing; POST one-click and POST confirm suppress; repeated POST | RFC 8058 behaviour and idempotency |
| 28 | Unsubscribe from a test campaign | Nothing suppressed; event logged as test |
| 29 | Rate limit on the public endpoint with `FakeClock` | 429 with `Retry-After` before any token work |
| 30 | Test mode message | Goes to the test recipient, carries the three marks, original address never used as `RCPT` |
| 31 | Import: UTF-8 BOM, Windows-1252, XLSX with several sheets, oversized file, decompression limit, `@domain` cells, duplicates | Counts in `ImportResult` |
| 32 | Password handling: API read, logs, exception text after an auth failure | The password never appears |
| 33 | Reachability check with a private address and with a wrong instance id | P6 fails |
| 34 | Log retention unset, then set to 365 | Nothing deleted by default; only old rows of terminal campaigns deleted |

### 12.4 Acceptance criteria

- [ ] A campaign cannot be started unless every rule P1 to P13 holds; each failure returns its code (test 1).
- [ ] Every message on the wire carries `List-Unsubscribe`, `List-Unsubscribe-Post`, an unsubscribe URL in the body, and the postal address (tests 23, 25).
- [ ] No message is ever sent to an address or domain on the suppression list, including entries added mid-campaign (tests 6, 7).
- [ ] No recipient receives two messages from one campaign, and none after a crash (tests 9, 10, 11).
- [ ] In any rolling hour and any rolling day the number of armed attempts never exceeds the effective cap (test 12).
- [ ] A full campaign runs in test mode on a machine without a public address, and every message goes to the test recipient (tests 2, 30).
- [ ] One-click unsubscribe works without login and takes effect for the next send (tests 27, 6).
- [ ] The SMTP password is encrypted at rest and never returned or logged (test 32).
- [ ] Template typos fail at validation time (test 20); lead values are escaped (test 21).
- [ ] History is complete: every attempt, outcome, skip and state change has a row, and nothing is trimmed by default (test 34).
- [ ] `make check` passes with coverage of at least 80% for `outreach`; import-linter shows no import of another feature module.

### 12.5 Pitfalls from research, and where they are closed

| Pitfall seen in a reference project | Closed by |
|---|---|
| No unsubscribe link or header, no opt-out capture | P5, `assert_compliant`, section 7 |
| Blacklist snapshotted when the send starts; later entries ignored | Send-time gate, step C; test 6 |
| Address-only blacklist | Domain entries with parent-domain match |
| Send history trimmed to 500 rows | Section 10: append-only, no count limit |
| Template values inserted by string replace without escaping | Autoescape, no `safe`, node allow-list |
| New SMTP connection for every message | Session reuse, section 6.2; test 18 |
| SMTP password stored in plain text | `SecretBox`, write-only API |
| No postal address or legal footer | P3 and the compliance footer |
| No caps, no warm-up | P7 and section 6.3 |
| No "already contacted" guard across campaigns | R5 |
| No plain-text alternative | Section 4.6 |
| No record of the basis for contacting someone | `source_url`, `legal_basis_note`, compliance acknowledgement |
| Cancel flips a flag while work continues | Control check every 5 s; cancel updates rows itself |

## 13. Contract change requests

Nothing in `domain/` or in other spec files was edited. These are requests to the owners.

### 13.1 Additions to 01-contracts (`domain/`)

**IDs.** `TemplateId`, `SmtpAccountId`, `RecipientId`, `SuppressionId` (UUID `NewType`s; `CampaignId` exists).

**Enums** (lower-case `StrEnum`, as in 01 section 2):

```python
class CampaignStatus:    DRAFT, SCHEDULED, SENDING, PAUSED, COMPLETED, CANCELLED, FAILED
class RecipientStatus:   PENDING, SENT, FAILED, SKIPPED_SUPPRESSED, SKIPPED_INELIGIBLE, BOUNCED, UNSUBSCRIBED, CANCELLED
class SuppressionKind:   ADDRESS, DOMAIN
class SuppressionReason: UNSUBSCRIBE, MANUAL, BOUNCE, COMPLAINT, IMPORT
class SmtpSecurity:      STARTTLS, SSL, NONE
class BodyFormat:        HTML, TEXT
class AudiencePolicy:    STRICT, OWN_DOMAIN, ANY_FOUND
class SendOutcomeKind:   ACCEPTED, REJECTED_HARD, REJECTED_SOFT, REJECTED_POLICY, RATE_LIMITED, TEMPORARY,
                         SENDER_REJECTED, CONNECTION_LOST, INDETERMINATE
```

**Models** (frozen, fields as described in sections 3 to 8): `SmtpAccount` (without the password), `Template`, `TemplateSnapshot`, `TemplateIssue`, `TemplatePreview`, `FilterAudience`, `LeadListAudience` (discriminated on `kind`), `Campaign`, `CampaignRecipient`, `RecipientPreview`, `RecipientSample`, `PreflightItem {code, ok, message}`, `SuppressionEntry`, `ImportResult`, `SendLogEntry`.

**Ports:**

```python
class SecretBox:                                      # implemented once, used for SMTP and proxy secrets
    def encrypt(self, plaintext: str) -> str          # versioned token, AES-256-GCM, key derived from secret_key
    def decrypt(self, token: str) -> SecretStr

class SmtpAccountRepo:
    async def get(self) -> tuple[SmtpAccount, str | None] | None       # account, password token
    async def save(self, account: SmtpAccount, password_token: str | None) -> SmtpAccount   # None keeps the stored token
    async def set_verified(self, verified_at: datetime | None, fingerprint: str | None, last_error: str | None) -> None

class TemplateRepo:      get, list, create, update (bumps version), delete, is_in_use

class CampaignRepo:
    async def create / get / list / update_draft / delete_draft
    async def transition(self, id: CampaignId, *, expect: frozenset[CampaignStatus], to: CampaignStatus, **fields) -> bool
    async def take_lease(self, id: CampaignId, runner_id: str, until: datetime) -> bool
    async def release_lease(self, id: CampaignId, runner_id: str) -> None
    async def insert_recipients(self, id: CampaignId, rows: Sequence[CampaignRecipient]) -> None
    async def next_pending(self, id: CampaignId, now: datetime) -> CampaignRecipient | None
    async def earliest_next_attempt(self, id: CampaignId) -> datetime | None
    async def arm(self, recipient_id: RecipientId, *, now: datetime, send_token: str) -> None
    async def record(self, recipient_id: RecipientId, *, status: RecipientStatus, **fields) -> None
    async def cancel_pending(self, id: CampaignId, reason: str) -> int
    async def fail_claimed(self, id: CampaignId | None, older_than: datetime | None) -> int      # indeterminate recovery
    async def counts(self, id: CampaignId) -> Mapping[RecipientStatus, int]
    async def list_recipients(self, id: CampaignId, status: RecipientStatus | None, page: PageRequest) -> Page[CampaignRecipient]
    async def get_recipient(self, recipient_id: RecipientId) -> CampaignRecipient | None
    async def contacted_since(self, emails: Sequence[str], business_ids: Sequence[BusinessId], since: datetime) -> tuple[frozenset[str], frozenset[BusinessId]]
    async def due_scheduled(self, now: datetime) -> Sequence[Campaign]
    async def resumable(self, now: datetime) -> Sequence[Campaign]
    async def last_outcomes(self, id: CampaignId, n: int) -> Sequence[RecipientStatus]

class SuppressionRepo:   match(email), match_many(emails), upsert(entry), add_many(entries) -> int, delete(id), list(query, page), stream()

class SendLogRepo:
    async def append(self, entry: SendLogEntry) -> None
    async def attempts_since(self, account: SmtpAccountId, since: datetime) -> Sequence[datetime]
    async def sending_days(self, account: SmtpAccountId, before: date) -> int
    async def recent_rate_limited(self, account: SmtpAccountId, since: datetime) -> bool
    async def purge(self, older_than: datetime) -> int
```

Fakes for all of these belong in `tests/fakes/` with the shared repository contract suite (11-quality section 4.1).

**Settings** (prefix `LEADATLAS_`, 01 section 7):

| Setting | Default | Reason |
|---|---|---|
| `public_base_url` | none | Base of unsubscribe links (P6) |
| `secret_key_previous` | empty list | Verify old unsubscribe tokens after a key rotation |
| `outreach_cooldown_days` | 30 (minimum 1) | R5 |
| `outreach_hard_max_per_hour`, `outreach_hard_max_per_day` | 200, 1000 | Ceilings for the per-account caps |
| `outreach_min_interval_s` | 30 | Default for `smtp_account.min_interval_s`; jitter ×0.75 to ×1.25 |
| `outreach_warmup_ramp` | table in 6.3 | Warm-up |
| `outreach_max_recipients_per_campaign` | 5000 | P8 |
| `outreach_max_audience_scan` | 20000 | Bound on selection work |
| `outreach_test_limit_default` | 5 (maximum 20) | Test mode |
| `outreach_temp_retry_waits_s` | 300, 1800, 7200 | Temporary failures |
| `outreach_slice_max_wait_s` | 120 | Longest in-task wait before yielding to the tick |
| `outreach_tick_interval_s` | 60 | Period of `campaign_tick` |
| `outreach_runner_lease_s` | 300 | Single-runner lease |
| `outreach_member_can_send` | false | P13 |
| `outreach_log_retention_days` | none (minimum 365 when set) | Section 10 |
| `smtp_connect_timeout_s`, `smtp_command_timeout_s`, `smtp_message_deadline_s` | 15, 30, 150 | 6.2 |
| `smtp_idle_keep_s`, `smtp_max_messages_per_connection`, `smtp_connection_max_age_s` | 90, 100, 600 | Connection reuse |
| `smtp_ca_file` | none | Extra trust anchor for a private relay |
| `unsubscribe_rate_per_min_ip`, `unsubscribe_rate_per_min_global` | 30, 300 | 7.4 |
| `suppression_import_max_bytes`, `suppression_import_max_cells`, `suppression_import_max_entries` | 10 485 760, 1 000 000, 100 000 | 8.1 |

### 13.2 Requests to 05-storage

1. Tables `smtp_account`, `template`, `campaign`, `campaign_recipient`, `suppression` with the fields named in section 3, and an append-only `send_log` with the fields in section 10 (PLAN.md already names `send_log`; 05 currently calls `campaign_recipient` "the send log", which is not enough because one recipient can have several attempts). Differences from 05 as it stands:
   - Spelling we adopt from 05: `smtp_account.encryption` (this file says `security`), `suppression.kind = "email"` (this file says `address`), `campaign_recipient.attempts`, `smtp_message_id`, `queued_at`, `template.archived_at` (delete = archive when a started campaign references the template).
   - `smtp_account` needs: `organisation`, `min_interval_s`, `warmup_enabled`, `verified_at`, `verified_fingerprint`, `last_error`; `hourly_cap` and `daily_cap` must be nullable (rule P7).
   - `template` needs: `body_format`, `version`; `body_html` and `body_text` nullable.
   - `campaign` needs: `audience` (replaces `filter`, so an explicit lead list fits), `audience_policy`, `test_limit`, `template_version_snapshot`, `body_format_snapshot`, `selection_counts`, `legal_basis_note`, `compliance_ack_by`, `compliance_ack_at`, `scheduled_at`, `pause_reason`, `error`, `next_send_at`, `runner_id`, `runner_lease_until`, `updated_at`; `template_id` nullable with `SET NULL`. The counters `total, sent, failed, skipped` are not used by this module (counts are computed).
   - `campaign_recipient` needs: `position`, `email_domain`, `source_url`, `vars` (jsonb), `status_reason`, `next_attempt_at`, `claimed_at`, `send_token`, `smtp_code`, `smtp_enhanced`, `smtp_response`, `error_class`, `unsubscribed_at`. `unsubscribe_token_hash` is not needed: the token is verified by HMAC and carries the recipient id (section 7.2).
   - `suppression` needs: `source` and `note` (`campaign_id` may stay as well).
2. Constraints: unique `(campaign_id, email)` on `campaign_recipient`; unique `(kind, value)` on `suppression`; unique `name` on `template`.
3. Indexes: `campaign_recipient (campaign_id, status, next_attempt_at, position)`, `campaign_recipient (email, sent_at)`, `campaign_recipient (business_id, sent_at)`, `send_log (smtp_account_id, event, at)`, `send_log (campaign_id, at)`.
4. `next_pending` uses `FOR UPDATE SKIP LOCKED`; `transition` and `take_lease` are single conditional `UPDATE` statements.
5. `LeadFilter` gains nothing for outreach; selection uses `BusinessRepo.stream` and `BusinessRepo.get` as they are.

### 13.3 Requests to 06-jobs-reliability

1. `run_campaign` is already registered (A7.3). Add a call to `outreach.campaign_tick` in the 60 s maintenance loop (period `outreach_tick_interval_s`). No change to the `TaskQueue` port is needed: long waits are handled by exiting and letting the tick re-enqueue. A normal exit of `run_campaign` while the campaign is still `sending` is success, not a failed attempt.
2. Optional daily periodic task `purge_send_log`, active only when `outreach_log_retention_days` is set.

### 13.4 Requests to 08-api (endpoints beyond 01 section 8)

| Endpoint | Shape | Reason |
|---|---|---|
| `GET /public/unsubscribe/{token}`, `POST /public/unsubscribe/{token}` | Section 7.1. No auth, no CSRF, rate limited | Unsubscribe |
| `GET /public/ping` | `text/html` containing the instance id | Reachability check (7.5) |
| `GET /templates/{id}` | `Template` with `issues` | Editor loads one template |
| `POST /templates/preview` | Body: template fields plus optional `lead_id`; returns `TemplatePreview` | Preview and validation without saving |
| `PUT /campaigns/{id}`, `DELETE /campaigns/{id}` | Draft only; else 409 | Edit and discard drafts |
| `POST /campaigns/{id}/preview` | Returns `RecipientPreview` | Counts by reason before start |
| `GET /campaigns/{id}/preflight` | Returns `PreflightItem[]` for P1 to P12 | Checklist in the UI before start |
| `POST /campaigns/{id}/pause`, `POST /campaigns/{id}/resume` | No body; 409 on a wrong state or failed preconditions | States `paused` and back |
| `GET /campaigns/{id}/recipients` | `status` filter, keyset page of `CampaignRecipient` | Progress table and audit |
| `GET /suppressions/export` | CSV stream | Section 8.2 |

Clarifications of endpoints already listed in 01 section 8:

- `POST /campaigns/{id}/start` body: `{"acknowledge_compliance": bool, "confirm_widened_audience": bool, "scheduled_at": datetime | null}`. Failure: 409 `campaign_not_startable` with `details.failures`.
- `GET /campaigns/{id}` returns the campaign plus `counts` (per recipient status), `effective_caps {per_hour, per_day, sending_day}` and `next_send_at`.
- `GET /settings/smtp` returns `SmtpAccount` plus `password_set`; `PUT` treats a null password as "keep". `POST /settings/smtp/test` sends one message to `test_recipient` and returns `{ok, verified_at, error}`.
- `DELETE /suppressions` identifies entries by id; 409 `suppression_protected` for protected reasons. `POST /suppressions/import` is `multipart/form-data` with one file and returns `ImportResult`.
- Error codes introduced here: the precondition codes of section 2.1, `campaign_not_startable`, `template_in_use`, `suppression_protected`, `smtp_plaintext_not_allowed`, `file_too_large`, `unsupported_file_type`, and the template issue codes of sections 4.4 and 4.5.
- Role rules: SMTP settings and suppression deletion are `ADMIN`; starting a live campaign follows P13; everything else in this area is open to `MEMBER`.
