# Field notes: GST taxpayer search

Portal: <https://services.gst.gov.in/services/searchtp> · Code: `src/govportal/gst/`

## Request chain for taxpayer details

| # | Request | Notes |
|---|---|---|
| 1 | `GET /services/searchtp` | sets the session cookies the captcha is bound to |
| 2 | `GET /services/captcha` | captcha image; needs `Referer: …/searchtp` |
| 3 | `POST /services/api/search/taxpayerDetails` | JSON `{"gstin", "captcha"}`; needs `Referer`, `Origin`, `X-Requested-With` |

## Captcha-free endpoints

| Request | Returns |
|---|---|
| `GET /services/api/search/goodservice?gstin=` | `bzsdtls` (services, `saccd`/`sdes`) and `bzgddtls` (goods, `hsncd`/`gdes`), sometimes wrapped as `{"status":1,"data":…}` |
| `GET /commonservices/hsn/search/qsearch?inputText=&selectedType=byCode\|byDesc&category=` | `{"data":[{"c": code, "n": description}]}` |

## Things that will bite you

- **Errors come back as HTTP 200.** The body carries an `errorCode`, either at the top
  level or nested under `error`. `SWEB_9000` means the captcha was wrong or expired.
  A body with no `gstin` is a failed lookup.
- **The captcha is single-use** and bound to the session that fetched it. The client
  never retries a submission.
- **The portal fingerprints clients by page.** Without a browser `User-Agent` and the
  `Referer`/`Origin` the search page would send, the captcha session is reset.
- **A description search in the HSN directory needs a category** (`P` for goods, `S` for
  services). Without one the portal answers an empty list instead of an error, which
  looks like "no matches".
- **"Empty" has several spellings:** `"NA"`, `""` and `null` all mean absent. Dates use
  `dd/mm/yyyy`, and booleans are `"Yes"`/`"No"`. `parsing.py` normalises all of these.
- **Status values aren't a tidy enum.** Examples are `Active`, `Inactive` and
  `Cancelled suo-moto`. That is why `Taxpayer.is_active` compares against `active`
  exactly.
- **Guessing endpoint names doesn't work.** A WAF rejects unknown paths with an HTML
  *"Request Rejected"* page rather than a 404. Endpoints can only be found by watching
  the portal's own pages. `http.looks_blocked()` raises `PortalBlocked` when that page
  comes back.

## GSTIN check digit

The 15th character is a mod-36 checksum over the first 14 characters: multiply each
character's value by 1 or 2 alternately, fold each product back into base 36, sum the
results, and take the complement. `gstin.check_character()` implements it, so a
mistyped GSTIN is rejected **before** a captcha is spent on it. One sign that the
implementation is right: `27AAPFU0939F1Z5`, the example copied around many tutorials,
fails its own check digit.

## Verification log

| Date | What | Result |
|---|---|---|
| 2026-12 | Endpoints and quirks cross-checked against the open-source `gst-validator` portal reference | matches the implementation |
| 2026-12 | Check digit validated against real GSTIN layouts (ordinary, TDS, TCS, OIDAR, UIN) | passing (unit tests) |
| _pending_ | `pytest -m live` from an Indian network | _record the date and result here_ |
