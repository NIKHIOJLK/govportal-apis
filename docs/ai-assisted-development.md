# Working with AI coding tools

An AI coding assistant drafted parts of this repo: parsers from sample responses, test
scaffolding, and the SAM template. AI output is treated like a pull request from a fast
but overconfident colleague. It is useful, and it must be reviewed.

## Review checklist

1. **Every endpoint and field must trace back to a capture or a source.** Models invent
   plausible URLs and parameter names. If you can't point at the DevTools request that
   proves it, delete it.
2. **Check the error paths, not just the happy path.** Government portals report
   failures inside HTTP 200 responses, as empty bodies, or as HTML pages. Ask what the
   draft does with each of those.
3. **Find what must not be retried.** Generated code tends to retry everything. A
   captcha submission is single-use.
4. **Look for silent fallbacks.** `except: return []` turns a broken portal into
   "no results". Make it raise.
5. **Keep secrets out of logs.** Cookies, tokens and session keys must never be logged
   or returned in error bodies.
6. **Tests must fail when the code is wrong.** Break the parser on purpose and confirm
   a test goes red. Generated tests often assert only what the code already does.
7. **Let the tooling check what review misses.** Run `ruff`, `mypy --strict` and the
   coverage report in CI, and read the diff line by line before committing.

## Issues review and tooling caught while building this repo

| Where | What the draft did | Fix |
|---|---|---|
| `har/analyze.py` | Treated the AJAX call `?p=casestatus/getCaptcha` as a captcha image because its name contains "captcha" | A captcha endpoint must also return an `image/*` response |
| `har/analyze.py` | Checked for rotating tokens one endpoint at a time. eCourts sends `app_token` to a *different* endpoint each call, so the pattern was missed | Merge field values across endpoints before checking for rotation |
| `har/report.py` | Printed the request chain as a Markdown ordered list, which renumbers items: request #4 showed as "2" | Use explicit `#n` labels |
| `ecourts/parser.py` | Reused one variable name for a `str` and for an `Any` from JSON | Flagged by `mypy --strict`; renamed |
| `ecourts/parser.py` | Left a dead, confusing tuple-unpacking line in the party splitter | Removed in review; the splitter is covered by a test with broken `</br>` markup |
| `nclat/models.py` | Imported inside a property | Moved to the module top |

When you review a generated change, add a row here.
