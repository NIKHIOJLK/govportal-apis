# govportal-apis

[![CI](https://github.com/NIKHIOJLK/govportal-apis/actions/workflows/ci.yml/badge.svg)](https://github.com/NIKHIOJLK/govportal-apis/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue)
![AWS Lambda](https://img.shields.io/badge/deploy-AWS%20Lambda%20(SAM)-orange)

Python clients for the **private APIs behind three Indian government portals**: eCourts
district courts, the GST taxpayer search and the NCLAT display board. The repo also has a
tool that **maps any portal's API from a browser DevTools capture**. Everything is served
from **one AWS Lambda** behind API Gateway.

None of these portals publishes an API. Their pages call internal endpoints that hand
out rotating tokens, check anti-bot headers, gate searches behind captchas and report
errors inside HTTP 200 responses. This repo documents those endpoints and wraps them
in typed, tested Python.

| Portal | What you get | Captcha | What makes it hard |
|---|---|---|---|
| **eCourts** `services.ecourts.gov.in` | states → districts → court complexes; full case record by CNR (parties, advocates, acts, hearings, orders) | CNR search | `app_token` **rotates on every response**; anti-bot **headers scraped from `components.js`**, whose secret rotates about hourly (re-scraped and the request replayed once); case page is HTML inside JSON |
| **GST** `services.gst.gov.in` | offline GSTIN check-digit validation; HSN/SAC code search; a taxpayer's goods and services; taxpayer details | taxpayer details | errors arrive as **HTTP 200 with `errorCode`**; client fingerprinting by `Referer`/`Origin`; single-use captcha bound to cookies |
| **NCLAT** `nclat.nic.in` | judgments by order date (walked in month windows); order PDF download | none | Laravel **CSRF token**, refreshed on HTTP 419; hidden-input forms carry the PDF keys |
| **HAR mapper** (any portal) | endpoints, custom headers, **where every token came from**, captcha gates, the minimal request chain | | |

## Architecture

```mermaid
flowchart LR
    C[Caller<br/>e.g. a legal-tech app] -->|HTTPS| G[API Gateway HTTP API<br/>throttled 5 rps]
    G --> L[Lambda · python3.12 · ap-south-1<br/>govportal.api.handler]
    L -. session key, API key .-> S[(SSM Parameter Store)]
    L --> E[ECourtsClient] --> P1[(eCourts)]
    L --> T[GSTClient] --> P2[(GST portal)]
    L --> N[NCLATClient] --> P3[(NCLAT)]
    subgraph PortalSession [shared HTTP layer]
      E
      T
      N
    end
```

Every client sits on `PortalSession` (`src/govportal/http.py`). It sends browser-like
headers, retries timeouts and 5xx responses with exponential backoff and jitter, waits
between requests, and raises `PortalBlocked` when a firewall page comes back instead of
data.

### A captcha lookup on a stateless Lambda

A captcha is tied to the portal's session cookies, but Lambda keeps nothing between
calls. The portal session (cookies, `app_token`, anti-bot headers) is encrypted with
**Fernet** (AES + HMAC) and handed to the caller as an opaque `session_token`. It
expires after 5 minutes, it cannot be tampered with, and no database is needed.

```mermaid
sequenceDiagram
    participant U as Caller
    participant L as Lambda
    participant P as eCourts
    U->>L: POST /ecourts/cnr/captcha
    L->>P: GET home page (cookie) · GET components.js (anti-bot headers)
    L->>P: POST ?p=casestatus/getCaptcha (first app_token)
    L->>P: GET securimage_show.php (captcha image)
    L-->>U: captcha_image + session_token (encrypted session)
    Note over U: a person reads the captcha
    U->>L: POST /ecourts/cnr {cnr, captcha, session_token}
    L->>P: POST ?p=cnr_status/searchByCNR (same cookies, token, headers)
    L-->>U: case record as JSON
```

## Quick start

```bash
git clone https://github.com/NIKHIOJLK/govportal-apis && cd govportal-apis
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
make check                     # ruff + mypy --strict + 109 unit tests (no network needed)
```

```bash
# Offline
govportal har analyze examples/ecourts-cnr-demo.har     # map an API from a capture
govportal gst validate 27AAACR5055K1Z7                  # check digit + state + PAN

# Live portals (run from an Indian network: they tend to refuse foreign IPs)
govportal ecourts states
govportal ecourts districts --state 1
govportal ecourts cnr <16-char CNR>          # opens the captcha image, you type it
govportal gst hsn 8471
govportal gst lookup <GSTIN>                 # captcha again
govportal nclat judgments --location delhi --from 2026-11-01 --to 2026-11-30
```

As a library:

```python
from govportal.ecourts import ECourtsClient

with ECourtsClient() as court:
    pune = court.list_districts("1")             # no captcha
    challenge = court.fetch_captcha()            # challenge.image is a PNG
    case = court.case_by_cnr("MHPU010012342024", input("captcha: "))
    print(case.next_hearing_date, [p.name for p in case.petitioners])
```

## Mapping a portal's private API

The same five steps were used for each portal. The field notes record the results:
[eCourts](docs/field-notes/ecourts.md), [GST](docs/field-notes/gst.md),
[NCLAT](docs/field-notes/nclat.md).

1. **Capture.** DevTools → Network → tick *Preserve log*, filter *Fetch/XHR*, then do the
   task once by hand. *Save all as HAR with content*.
2. **Read each call.** Look at the method, URL, form or JSON body, response and
   **Initiator** (the JavaScript function that sent it).
3. **Trace every value you didn't type.** Find the earlier response it came from. It can
   be a `Set-Cookie`, a JSON field, a hidden input, or a line of JavaScript
   (Sources → Ctrl+Shift+F).
4. **Minimise.** *Copy as cURL*, replay it, and delete headers and fields one at a
   time. Whatever breaks the request when removed is required.
5. **Freeze and test.** Turn real responses into anonymised fixtures, write the parser
   against them, and keep a live smoke test to catch drift.

Steps 2 and 3 are what `govportal har analyze` does for you:

```text
$ govportal har analyze examples/ecourts-cnr-demo.har
## Findings
- Custom header `delimeter` takes its value from JavaScript `GET /ecourtindia_v6/js/components.js`
  (text before it: `var delimeter="`). Probably anti-bot: scrape it from that script ...
- `app_token` (form) is a **rotating token**: every call sends the value the previous
  response returned (`$.app_token`) ...
- `POST /ecourtindia_v6/?p=cnr_status/searchByCNR` is **captcha-gated** (`fcaptcha_code`) ...
## Request chain
- #1 GET /ecourtindia_v6/ (page)            provides: cookie SERVICES_SESSID
- #4 GET /ecourtindia_v6/js/components.js   provides: delimeter, Xgy786trbsd7y
- #5 POST ?p=casestatus/getCaptcha          provides: app_token ($.app_token)
...
```

Full output: [examples/ecourts-cnr-demo.api-map.md](examples/ecourts-cnr-demo.api-map.md).
The bundled capture is **synthetic**: it has the real request shape, but every token,
cookie and name is made up. Tokens and cookies are masked in the report unless you pass
`--show-values`. `.gitignore` blocks real `*.har` files because they contain live
session cookies.

## HTTP API (Lambda)

| Method | Path | Body / query | Notes |
|---|---|---|---|
| GET | `/health` | | |
| GET | `/ecourts/states` | | |
| GET | `/ecourts/districts` | `state_code` | |
| GET | `/ecourts/complexes` | `state_code`, `dist_code` | |
| POST | `/ecourts/cnr/captcha` | | → `captcha_image` (data URI), `session_token`, `expires_in` |
| POST | `/ecourts/cnr` | `{cnr, captcha, session_token}` | → case record |
| GET | `/gst/validate` | `gstin` | offline, never calls the portal |
| GET | `/gst/goods-services` | `gstin` | |
| GET | `/gst/hsn` | `q`, `by=code\|description`, `kind=goods\|services` | |
| POST | `/gst/taxpayer/captcha` | | same shape as the eCourts captcha call |
| POST | `/gst/taxpayer` | `{gstin, captcha, session_token}` | |
| GET | `/nclat/judgments` | `location=delhi\|chennai`, `from`, `to` (ISO dates) | |

Errors are typed. Each `PortalError` subclass maps to an HTTP status and returns
`{"error", "message", "portal_code"}`:

| Error | Status |
|---|---|
| `InputError` | 400 |
| `SessionExpired` | 401 |
| `NotFound` | 404 |
| `CaptchaRejected` | 422 |
| `UnexpectedResponse` | 502 (the portal changed shape) |
| `PortalBlocked` | 503 |
| `PortalUnavailable` | 504 |

Unexpected exceptions return a request id and nothing else.

## Deploy

The stack runs in **`ap-south-1` (Mumbai)**, because Indian government portals often
block foreign IP ranges.

```bash
# 1. Key that encrypts captcha sessions (one-time)
aws ssm put-parameter --region ap-south-1 --name /govportal/session-key \
    --type SecureString --value "$(govportal keygen)"

# 2. Build and deploy (samconfig.toml holds the defaults)
sam build && sam deploy

# 3. Optional: require an x-api-key header
aws ssm put-parameter --region ap-south-1 --name /govportal/api-key --type SecureString --value "<key>"
sam deploy --parameter-overrides ApiKeyParam=/govportal/api-key
```

**CI/CD** (`.github/workflows/`):

- `ci.yml` runs on every push. It runs ruff, `mypy --strict` and the tests on Python
  3.11–3.13. It also runs `sam validate --lint` and `sam build`, then imports and calls
  the **built bundle** offline.
- `deploy.yml` is triggered by hand. It assumes an IAM role through **GitHub OIDC**, so
  no AWS keys are stored in GitHub, deploys, then smoke-tests the live URL. Setup: create
  a role trusted for `token.actions.githubusercontent.com` (subject
  `repo:<owner>/govportal-apis:environment:production`), then save its ARN as the
  repository secret `AWS_DEPLOY_ROLE_ARN`.

The Lambda role can read only `/govportal/*` parameters. Logs are one JSON line per
request (`request_id`, `path`, `status`, `ms`), which CloudWatch Logs Insights can
query, and are kept for 14 days.

## Design decisions

- **Scrape secrets, never hard-code them.** eCourts has renamed its anti-bot headers
  before, as well as rotating their value. The parser finds the `headers: {...}`
  block in `ajaxCall()` and resolves whatever variables it references, so a rename does
  not break it.
- **A person solves the captcha.** The API returns the image to the end user. Automated
  captcha solving is deliberately out of scope. For unattended, high-volume GST access,
  the supported route is the official GST API through a licensed GSP.
- **Never retry a single-use request.** A captcha submission is sent exactly once
  (`NO_RETRY`). Read-only calls are retried with backoff.
- **Fail loudly on drift.** An empty or non-JSON body raises `UnexpectedResponse`. It is
  never quietly turned into "0 results".
- **Keep unknown fields.** For example, `Taxpayer.extra` holds portal keys that the model
  doesn't map yet.
- **Be polite.** Each session sends at most one request per second (0.3 s in Lambda),
  API Gateway throttles callers, and NCLAT ranges are walked one month at a time.

## Testing

```bash
pytest --cov         # 109 tests, ~90% branch coverage, portals mocked with respx
pytest -m live -v    # smoke tests against the real portals (captcha-free endpoints only)
```

Unit tests run against **synthetic fixtures** that have the shape of real responses (see
`tests/fixtures/`). They cover anti-bot rotation and replay, `app_token` rotation, a
captcha lookup split across two Lambda invocations, HTTP-200 errors, CSRF expiry, block
pages, retries and throttling, and expired or forged session tokens. GitHub's runners
are outside India, so live tests run locally.

## Working with AI coding tools

Parts of this repo were drafted with an AI coding assistant, and every draft was
reviewed before merge. The checklist and the issues review caught are in
[docs/ai-assisted-development.md](docs/ai-assisted-development.md).

## Project layout

```text
src/govportal/
  http.py            PortalSession: retries, backoff, throttling, block detection, cookie export
  sealing.py         Fernet-sealed sessions for the two-step captcha flow
  errors.py          typed errors → HTTP status
  ecourts/           endpoints.py (wire format, anti-bot parsing) · parser.py · client.py · models.py
  gst/               gstin.py (check digit) · client.py · models.py
  nclat/             client.py · parser.py · models.py
  har/               model.py (HAR loader) · analyze.py (provenance, rotation, chain) · report.py
  api/handler.py     Lambda router
  cli.py             `govportal` command
tests/               unit tests + fixtures; tests/live/ for real-portal smoke tests
docs/field-notes/    how each portal's API works, and its quirks
template.yaml        AWS SAM: HTTP API + Lambda + IAM + log retention
```

## Responsible use

These portals serve public court and tax records. This project keeps request rates low,
does not get around captchas, and stores nothing: sessions live only inside the caller's
encrypted token. Check each portal's terms before running anything at scale.

## Acknowledgements

The field notes were cross-checked against open-source projects that document the same
portals: [bharat-courts](https://github.com/iamshouvikmitra/bharat-courts) (MIT),
[gst-validator](https://github.com/rahulgurujala/gst-validator) and
[worldwidelaw/legal-sources](https://github.com/worldwidelaw/legal-sources).

## License

MIT
