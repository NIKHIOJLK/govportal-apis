# Field notes: NCLAT display board

Portal: <https://nclat.nic.in/display-board/judge> · Code: `src/govportal/nclat/`

The NCLAT display board is a Laravel app, so the flow is the standard Laravel one.

| # | Request | Notes |
|---|---|---|
| 1 | `GET /display-board/judge` | session cookies; CSRF token in `<input name="_token">` (also in `<meta name="csrf-token">`) |
| 2 | `POST /display-board/judgement_details` | form: `_token`, `search_by=order_date_wise`, `location=delhi\|chennai`, `from_date`/`to_date` as `dd-mm-yyyy`, plus the form's empty fields; returns an HTML table |
| 3 | `POST /display-board/view_order` | form: `_token`, `search_type=view_order`, `bench_name`, `filing_no`, `order_date`, `order_type`; returns the PDF |

## Things that will bite you

- **HTTP 419 means the CSRF token or session has expired** (Laravel's "Page Expired").
  The client reloads the search page for a fresh token and retries once.
- **Send every field, even the empty ones.** The server validates the full form. A
  validation failure comes back as JSON `{"status": false, "errors": …}` rather than
  HTML.
- **The keys for downloading an order live in hidden inputs** next to each row:
  `filing_no`, `order_date`, `order_type`. `order_date` must be echoed back exactly as
  sent, so `OrderRef` keeps it as a string.
- **`order_type` `J` / `JC` marks a judgment.** Other types are daily orders.
  `iter_judgments()` keeps only judgments.
- **Keep date ranges small.** The client caps one query at 31 days and walks longer
  ranges window by window.

## Verification log

| Date | What | Result |
|---|---|---|
| 2026-12 | Flow cross-checked against the open-source `worldwidelaw/legal-sources` NCLAT scraper | matches the implementation |
| _pending_ | `pytest -m live` from an Indian network | _record the date and result here_ |
