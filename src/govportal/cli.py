"""Command-line interface.

govportal har analyze capture.har            map a portal's API from a DevTools capture
govportal ecourts states|districts|complexes cascade lookups (no captcha)
govportal ecourts cnr MHAU019999992015       full case record (you type the captcha)
govportal gst validate|goods|hsn|lookup      GST taxpayer search
govportal nclat judgments --location delhi --from 2026-11-01 --to 2026-11-30
govportal keygen                             key for sealing Lambda sessions
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
import webbrowser
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from govportal.ecourts import ECourtsClient
from govportal.errors import PortalError
from govportal.gst import GSTClient, decode_gstin
from govportal.har import analyze, load_har, to_json, to_markdown
from govportal.nclat import NCLATClient
from govportal.sealing import CaptchaChallenge, SessionSealer


def _print(data: Any) -> None:
    def default(value: Any) -> Any:
        if isinstance(value, BaseModel):
            return value.model_dump(mode="json")
        if isinstance(value, date):
            return value.isoformat()
        raise TypeError(f"cannot serialise {type(value).__name__}")

    print(json.dumps(data, indent=2, ensure_ascii=False, default=default))


def _ask_captcha(challenge: CaptchaChallenge, open_image: bool) -> str:
    suffix = "." + challenge.media_type.split("/")[-1]
    with tempfile.NamedTemporaryFile(prefix="captcha-", suffix=suffix, delete=False) as fh:
        fh.write(challenge.image)
        path = Path(fh.name)
    print(f"Captcha image saved to {path}", file=sys.stderr)
    if open_image:
        webbrowser.open(path.as_uri())
    return input("Type the captcha text: ").strip()


# --- commands ---------------------------------------------------------------


def cmd_har(args: argparse.Namespace) -> None:
    api = analyze(load_har(args.file))
    if args.format == "json":
        output = json.dumps(to_json(api, show_values=args.show_values), indent=2)
    else:
        output = to_markdown(api, title=Path(args.file).name, show_values=args.show_values)
    if args.output:
        Path(args.output).write_text(output, encoding="utf-8")
        print(f"wrote {args.output}", file=sys.stderr)
    else:
        print(output)


def cmd_ecourts(args: argparse.Namespace) -> None:
    with ECourtsClient() as court:
        if args.action == "states":
            _print(court.list_states())
        elif args.action == "districts":
            _print(court.list_districts(args.state))
        elif args.action == "complexes":
            _print(court.list_complexes(args.state, args.district))
        elif args.action == "cnr":
            text = _ask_captcha(court.fetch_captcha(), not args.no_open)
            _print(court.case_by_cnr(args.cnr, text))


def cmd_gst(args: argparse.Namespace) -> None:
    if args.action == "validate":
        _print(decode_gstin(args.gstin))
        return
    with GSTClient() as gst:
        if args.action == "goods":
            _print(gst.goods_and_services(args.gstin))
        elif args.action == "hsn":
            _print(gst.search_hsn(args.text, by=args.by, goods=not args.services))
        elif args.action == "lookup":
            text = _ask_captcha(gst.fetch_captcha(), not args.no_open)
            _print(gst.taxpayer(args.gstin, text))


def cmd_nclat(args: argparse.Namespace) -> None:
    with NCLATClient() as nclat:
        cases = list(nclat.iter_judgments(args.location, args.from_date, args.to_date))
        _print(cases)


def cmd_keygen(_: argparse.Namespace) -> None:
    print(SessionSealer.generate_key())


# --- parser -----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="govportal", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="log every request")
    sub = parser.add_subparsers(dest="command", required=True)

    har = sub.add_parser("har", help="map an API from a DevTools HAR capture")
    har_sub = har.add_subparsers(dest="har_action", required=True)
    analyze_p = har_sub.add_parser("analyze", help="report endpoints, tokens, captchas, chain")
    analyze_p.add_argument("file")
    analyze_p.add_argument("--format", choices=["md", "json"], default="md")
    analyze_p.add_argument("-o", "--output", help="write to a file instead of stdout")
    analyze_p.add_argument(
        "--show-values",
        action="store_true",
        help="print tokens and cookies unmasked (do not share the output)",
    )
    analyze_p.set_defaults(func=cmd_har)

    ec = sub.add_parser("ecourts", help="district courts (services.ecourts.gov.in)")
    ec_sub = ec.add_subparsers(dest="action", required=True)
    ec_sub.add_parser("states")
    d = ec_sub.add_parser("districts")
    d.add_argument("--state", required=True)
    c = ec_sub.add_parser("complexes")
    c.add_argument("--state", required=True)
    c.add_argument("--district", required=True)
    cnr = ec_sub.add_parser("cnr", help="case record by CNR (you solve the captcha)")
    cnr.add_argument("cnr")
    cnr.add_argument("--no-open", action="store_true", help="do not open the captcha image")
    ec.set_defaults(func=cmd_ecourts)

    gst = sub.add_parser("gst", help="GST taxpayer search (services.gst.gov.in)")
    gst_sub = gst.add_subparsers(dest="action", required=True)
    gst_sub.add_parser("validate", help="check digit + decode, offline").add_argument("gstin")
    gst_sub.add_parser("goods", help="HSN/SAC codes a taxpayer deals in").add_argument("gstin")
    hsn = gst_sub.add_parser("hsn", help="search the HSN/SAC code directory")
    hsn.add_argument("text")
    hsn.add_argument("--by", choices=["code", "description"], default="code")
    hsn.add_argument("--services", action="store_true", help="description search in SAC codes")
    lookup = gst_sub.add_parser("lookup", help="taxpayer details (you solve the captcha)")
    lookup.add_argument("gstin")
    lookup.add_argument("--no-open", action="store_true")
    gst.set_defaults(func=cmd_gst)

    nclat = sub.add_parser("nclat", help="NCLAT judgments (nclat.nic.in)")
    nclat_sub = nclat.add_subparsers(dest="action", required=True)
    judg = nclat_sub.add_parser("judgments")
    judg.add_argument("--location", choices=["delhi", "chennai"], required=True)
    judg.add_argument("--from", dest="from_date", type=date.fromisoformat, required=True)
    judg.add_argument("--to", dest="to_date", type=date.fromisoformat, required=True)
    nclat.set_defaults(func=cmd_nclat)

    sub.add_parser("keygen", help="print a new SESSION_KEY").set_defaults(func=cmd_keygen)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    func: Callable[[argparse.Namespace], None] = args.func
    try:
        func(args)
    except PortalError as exc:
        print(f"error ({exc.code}): {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
