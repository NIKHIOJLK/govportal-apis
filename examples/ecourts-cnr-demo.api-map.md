# API map: ecourts-cnr-demo.har

10 requests captured · 4 data endpoints · hosts: `services.ecourts.gov.in` (9), `www.googletagmanager.com` (1)

## Endpoints

| # | Endpoint | Kind | Calls | Status | Captcha |
|---|---|---|---|---|---|
| 1 | `POST /ecourtindia_v6/?p=casestatus/getCaptcha` | api | 1 | 200 |  |
| 2 | `POST /ecourtindia_v6/?p=casestatus/fillDistrict` | api | 1 | 200 |  |
| 3 | `GET /ecourtindia_v6/vendor/securimage/securimage_show.php` | captcha | 2 | 200 | image |
| 4 | `POST /ecourtindia_v6/?p=cnr_status/searchByCNR` | api | 2 | 200 | yes |

## Findings

- Custom header `delimeter` takes its value from JavaScript `GET /ecourtindia_v6/js/components.js` (text before it: `ajaxCall(jsonobj) { var delimeter="`). Probably anti-bot: scrape it from that script at session start, and re-scrape if requests start failing, because it may rotate.
- Custom header `Xgy786trbsd7y` takes its value from JavaScript `GET /ecourtindia_v6/js/components.js` (text before it: `ajaxCall(jsonobj) { var delimeter="`). Probably anti-bot: scrape it from that script at session start, and re-scrape if requests start failing, because it may rotate.
- `app_token` (form) is a **rotating token**: every call sends the value the previous response returned (`$.app_token`). A client must read it from each response and send it with the next request.
- `GET /ecourtindia_v6/vendor/securimage/securimage_show.php` carries a random cache-buster in its query string; any random number works.
- `POST /ecourtindia_v6/?p=cnr_status/searchByCNR` is **captcha-gated** (`fcaptcha_code`). The captcha is bound to the session cookies, so fetch the image and submit the answer on the same session.
- Session cookie `SERVICES_SESSID` is set by `GET /ecourtindia_v6/ (page)` and sent with 8 request(s). Start every session by loading that URL.

## Request chain

The order a client has to repeat (#n is the request number in the capture),
and what each step hands to later ones.

- **#1** `GET /ecourtindia_v6/ (page)`
  - provides: cookie `SERVICES_SESSID`
- **#4** `GET /ecourtindia_v6/js/components.js`
  - provides: `delimeter`, `Xgy786trbsd7y`
- **#5** `POST /ecourtindia_v6/?p=casestatus/getCaptcha`
  - provides: `app_token` ($.app_token)
  - uses: header `delimeter` <- #4, header `Xgy786trbsd7y` <- #4
- **#6** `POST /ecourtindia_v6/?p=casestatus/fillDistrict`
  - provides: `app_token` ($.app_token)
  - uses: form `app_token` <- #5, header `delimeter` <- #4, header `Xgy786trbsd7y` <- #4
- **#7** `GET /ecourtindia_v6/vendor/securimage/securimage_show.php`
  - provides: captcha image for a person to read
- **#8** `POST /ecourtindia_v6/?p=cnr_status/searchByCNR`
  - uses: form `fcaptcha_code` (captcha answer), form `app_token` <- #6, header `delimeter` <- #4, header `Xgy786trbsd7y` <- #4

## Cookies

| Cookie | Set by | Sent with |
|---|---|---|
| `SERVICES_SESSID` | #1 | 8 requests |

## Endpoint details

### POST /ecourtindia_v6/?p=casestatus/getCaptcha

- Host: `services.ecourts.gov.in` · calls: 1 (#5)
- Responses: HTTP 200 x1 · `application/json`
- JSON keys: `status`, `div_captcha`, `app_token`

**Form body**

| Name | Example | Changes? | Role | Comes from |
|---|---|---|---|---|
| `ajax_req` | `true` | no | constant or user input | - |
| `app_token` | `(empty)` | no | rotating token | - |

**Custom headers**

| Name | Example | Changes? | Role | Comes from |
|---|---|---|---|---|
| `delimeter` | `q8Zx… (12 chars)` | no | server-issued value | #4 `GET /ecourtindia_v6/js/components.js` after `ajaxCall(jsonobj) { var delimeter="` |
| `Xgy786trbsd7y` | `q8Zx… (12 chars)` | no | server-issued value | #4 `GET /ecourtindia_v6/js/components.js` after `ajaxCall(jsonobj) { var delimeter="` |

### POST /ecourtindia_v6/?p=casestatus/fillDistrict

- Host: `services.ecourts.gov.in` · calls: 1 (#6)
- Responses: HTTP 200 x1 · `application/json`
- JSON keys: `status`, `dist_list`, `app_token`

**Form body**

| Name | Example | Changes? | Role | Comes from |
|---|---|---|---|---|
| `state_code` | `1` | no | constant or user input | - |
| `ajax_req` | `true` | no | constant or user input | - |
| `app_token` | `a1f9… (16 chars)` | no | rotating token | #5 `POST /ecourtindia_v6/?p=casestatus/getCaptcha` → `$.app_token` |

**Custom headers**

| Name | Example | Changes? | Role | Comes from |
|---|---|---|---|---|
| `delimeter` | `q8Zx… (12 chars)` | no | server-issued value | #4 `GET /ecourtindia_v6/js/components.js` after `ajaxCall(jsonobj) { var delimeter="` |
| `Xgy786trbsd7y` | `q8Zx… (12 chars)` | no | server-issued value | #4 `GET /ecourtindia_v6/js/components.js` after `ajaxCall(jsonobj) { var delimeter="` |

### GET /ecourtindia_v6/vendor/securimage/securimage_show.php

- Host: `services.ecourts.gov.in` · calls: 2 (#7, #9)
- Responses: HTTP 200 x2 · `image/png`

### POST /ecourtindia_v6/?p=cnr_status/searchByCNR

- Host: `services.ecourts.gov.in` · calls: 2 (#8, #10)
- Responses: HTTP 200 x2 · `application/json`
- JSON keys: `status`, `errormsg`, `app_token`, `casetype_list`

**Form body**

| Name | Example | Changes? | Role | Comes from |
|---|---|---|---|---|
| `cino` | `MHPU… (16 chars)` | no | constant or user input | - |
| `fcaptcha_code` | `m4q8z` | yes | captcha answer (typed by a person) | - |
| `ajax_req` | `true` | no | constant or user input | - |
| `app_token` | `c3d0… (16 chars)` | yes | rotating token | #8 `POST /ecourtindia_v6/?p=cnr_status/searchByCNR` → `$.app_token` |

**Custom headers**

| Name | Example | Changes? | Role | Comes from |
|---|---|---|---|---|
| `delimeter` | `q8Zx… (12 chars)` | no | server-issued value | #4 `GET /ecourtindia_v6/js/components.js` after `ajaxCall(jsonobj) { var delimeter="` |
| `Xgy786trbsd7y` | `q8Zx… (12 chars)` | no | server-issued value | #4 `GET /ecourtindia_v6/js/components.js` after `ajaxCall(jsonobj) { var delimeter="` |
