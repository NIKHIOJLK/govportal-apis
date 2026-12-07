# Field notes: eCourts district courts

Portal: <https://services.ecourts.gov.in/ecourtindia_v6/> · Code: `src/govportal/ecourts/`

## Request chain for a CNR lookup

| # | Request | Sends | Gets back |
|---|---|---|---|
| 1 | `GET /ecourtindia_v6/` | | `SERVICES_SESSID` cookie; HTML that links `js/components.js?v=<epoch>`; the state dropdown `#sess_state_code` |
| 2 | `GET /ecourtindia_v6/js/components.js?v=<epoch>` | cookie | JavaScript whose `ajaxCall()` defines the anti-bot headers |
| 3 | `POST /ecourtindia_v6/?p=casestatus/getCaptcha` | `ajax_req=true&app_token=` + anti-bot headers | JSON with the first `app_token` |
| 4 | `GET /ecourtindia_v6/vendor/securimage/securimage_show.php?<random>` | cookie | captcha PNG bound to the session |
| 5 | `POST /ecourtindia_v6/?p=cnr_status/searchByCNR` | `cino`, `fcaptcha_code`, `ajax_req`, `app_token` + anti-bot headers | JSON; `casetype_list` holds the case page HTML |

Captcha-free cascade calls follow the same AJAX pattern: `casestatus/fillDistrict`
(`state_code`) returns `dist_list`, and `casestatus/fillcomplex` (`state_code`,
`dist_code`) returns `complex_list`.

## Things that will bite you

- **`app_token` rotates.** Every JSON answer returns the token the *next* request
  must send. Send a stale one and the request fails. `ECourtsClient._ajax()` updates the
  token after every response.
- **Anti-bot headers.** Every AJAX POST must carry headers defined in `ajaxCall()`:

  ```js
  var delimeter="b64ttds7eew4";
  headers: { "delimeter": delimeter, "Xgy786trbsd7y": delimeter }
  ```

  The **value rotates roughly hourly**, and the **header names have changed** before
  (a fixed decoy header was swapped for a second copy of the secret). Without the
  headers, every endpoint answers with a generic *"Oops! Invalid Request"* page.
  `endpoints.parse_antibot_headers()` therefore reads the `headers: {…}` block and
  resolves its variables instead of pinning names. On `InvalidRequest` the client
  re-scrapes the JS, and if the headers changed it replays the request **once**.
- **Error shapes.** Errors come back as an `errormsg` field, as plain text of the form
  `message#####…`, or as `status: 0` after a captcha submission. A wrong captcha says
  *"Invalid Captcha"*. `parser.parse_envelope()` turns each shape into a typed error.
- **Empty bodies are not "no results".** They are a transient failure, so the client
  raises `UnexpectedResponse` rather than return `[]`.
- **Court-complex values look like `1260008@5,6,7@N`.** The portal's own JS sends only
  the part before the first `@`. The middle part lists the establishment codes.
- **State codes are internal to the portal and have changed before.** Read them from
  the live `#sess_state_code` dropdown; don't hard-code them.
- **The case page has broken markup.** `</br>` tags make party entries run together
  (`...SAMPLE4) FOURTH RESPONDENT`). The party splitter uses a look-behind so that bar
  numbers such as `(3802)` don't split a name.
- **History and orders tables have fewer columns on district pages than on High Court
  pages.** The parser reads the *last* N cells, so one parser handles both layouts.
- **Foreign IPs are often refused.** Run from India, or deploy the Lambda in
  `ap-south-1`.

## Verification log

| Date | What | Result |
|---|---|---|
| 2026-12 | Request chain and quirks cross-checked against the open-source `bharat-courts` client (live-verified by its authors in Aug 2026) | matches the implementation |
| 2026-12 | Unit tests against synthetic fixtures shaped like live responses | passing |
| _pending_ | `pytest -m live` from an Indian network, plus your own DevTools capture run through `govportal har analyze` | _record the date and result here_ |
