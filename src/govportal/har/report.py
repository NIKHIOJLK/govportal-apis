"""Render an :class:`ApiMap` as Markdown (for people) or JSON (for tools).

Captures contain live session cookies and tokens, so values are masked by
default (``abcd… (32 chars)``). Pass ``show_values=True`` only for captures
you are not going to share.
"""

from __future__ import annotations

from typing import Any

from govportal.har.analyze import ApiMap, Endpoint, FieldUse


def mask(value: str, show: bool = False) -> str:
    if show or len(value) <= 6:
        return value
    return f"{value[:4]}… ({len(value)} chars)"


def _md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _source_text(use: FieldUse, api: ApiMap) -> str:
    found = [s for s in use.sources if s is not None]
    if not found:
        return "-"
    src = found[-1]
    label = next(
        (e.label for e in api.endpoints if src.exchange in e.calls),
        f"{api.exchanges[src.exchange].method} {api.exchanges[src.exchange].path}",
    )
    if src.kind == "set-cookie":
        return f"#{src.exchange} `{label}` Set-Cookie `{src.where}`"
    if src.kind == "json":
        return f"#{src.exchange} `{label}` → `{src.where}`"
    return f"#{src.exchange} `{label}` after `{_md(src.where)}`"


def _field_table(fields: list[FieldUse], api: ApiMap, show: bool) -> list[str]:
    lines = ["| Name | Example | Changes? | Role | Comes from |", "|---|---|---|---|---|"]
    for use in fields:
        example = mask(use.values[-1], show) if use.values and use.values[-1] else "(empty)"
        lines.append(
            f"| `{_md(use.name)}` | `{_md(example)}` | {'yes' if use.varies else 'no'} "
            f"| {use.role()} | {_source_text(use, api)} |"
        )
    return lines


def _endpoint_section(ep: Endpoint, api: ApiMap, show: bool) -> list[str]:
    lines = [f"### {ep.label}", ""]
    lines.append(
        f"- Host: `{ep.host}` · calls: {len(ep.calls)} (#{', #'.join(map(str, ep.calls))})"
    )
    statuses = ", ".join(f"{s} x{n}" for s, n in sorted(ep.statuses.items()))
    types = ", ".join(sorted(ep.response_types)) or "-"
    lines.append(f"- Responses: HTTP {statuses} · `{types}`")
    if ep.response_keys:
        lines.append(f"- JSON keys: {', '.join(f'`{k}`' for k in ep.response_keys)}")
    for location, title in (("query", "Query"), ("form", "Form body"), ("json", "JSON body"),
                            ("header", "Custom headers")):  # fmt: skip
        fields = ep.field_list(location)  # type: ignore[arg-type]
        if fields:
            lines += ["", f"**{title}**", "", *_field_table(fields, api, show)]
    lines.append("")
    return lines


def to_markdown(api: ApiMap, *, title: str = "capture", show_values: bool = False) -> str:
    hosts = ", ".join(f"`{h}` ({n})" for h, n in api.hosts.most_common(5))
    lines = [
        f"# API map: {title}",
        "",
        f"{api.total} requests captured · {len(api.endpoints)} data endpoints · hosts: {hosts}",
        "",
        "## Endpoints",
        "",
        "| # | Endpoint | Kind | Calls | Status | Captcha |",
        "|---|---|---|---|---|---|",
    ]
    for n, ep in enumerate(api.endpoints, 1):
        status = ", ".join(str(s) for s in sorted(ep.statuses))
        gate = "yes" if ep.captcha_fields else ("image" if ep.kind == "captcha" else "")
        lines.append(f"| {n} | `{ep.label}` | {ep.kind} | {len(ep.calls)} | {status} | {gate} |")

    lines += ["", "## Findings", ""]
    lines += [f"- {f}" for f in api.findings] or [
        "- Nothing unusual: no tokens, captchas or custom headers."
    ]

    lines += [
        "",
        "## Request chain",
        "",
        "The order a client has to repeat (#n is the request number in the capture),",
        "and what each step hands to later ones.",
        "",
    ]
    for step in api.chain:
        lines.append(f"- **#{step.exchange}** `{step.label}`")
        if step.provides:
            lines.append(f"  - provides: {', '.join(step.provides)}")
        if step.uses:
            lines.append(f"  - uses: {', '.join(step.uses)}")

    if api.cookies:
        lines += ["", "## Cookies", "", "| Cookie | Set by | Sent with |", "|---|---|---|"]
        for c in api.cookies:
            set_by = ", ".join(f"#{i}" for i in c.set_by) or "(before capture)"
            lines.append(f"| `{c.name}` | {set_by} | {c.sent_with} requests |")

    lines += ["", "## Endpoint details", ""]
    for ep in api.endpoints:
        lines += _endpoint_section(ep, api, show_values)
    return "\n".join(lines).rstrip() + "\n"


def to_json(api: ApiMap, *, show_values: bool = False) -> dict[str, Any]:
    def field_json(use: FieldUse) -> dict[str, Any]:
        return {
            "location": use.location,
            "name": use.name,
            "role": use.role(),
            "changes": use.varies,
            "examples": [mask(v, show_values) for v in dict.fromkeys(use.values)][:3],
            "sources": [
                {"exchange": s.exchange, "kind": s.kind, "where": s.where}
                for s in dict.fromkeys(s for s in use.sources if s is not None)
            ],
        }

    return {
        "requests": api.total,
        "hosts": dict(api.hosts),
        "endpoints": [
            {
                "label": ep.label,
                "method": ep.method,
                "host": ep.host,
                "path": ep.path,
                "route": ep.route,
                "kind": ep.kind,
                "calls": ep.calls,
                "statuses": {str(k): v for k, v in ep.statuses.items()},
                "response_types": list(ep.response_types),
                "response_keys": ep.response_keys,
                "fields": [field_json(f) for f in ep.fields.values()],
            }
            for ep in api.endpoints
        ],
        "cookies": [
            {"name": c.name, "set_by": c.set_by, "sent_with": c.sent_with} for c in api.cookies
        ],
        "chain": [
            {"exchange": s.exchange, "label": s.label, "provides": s.provides, "uses": s.uses}
            for s in api.chain
        ],
        "findings": api.findings,
    }
