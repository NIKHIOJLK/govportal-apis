from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

from govportal.cli import main

ROOT = Path(__file__).parents[1]


def test_har_analyze_writes_markdown(tmp_path: Path) -> None:
    out = tmp_path / "map.md"
    assert (
        main(["har", "analyze", str(ROOT / "examples" / "ecourts-cnr-demo.har"), "-o", str(out)])
        == 0
    )
    assert out.read_text().startswith("# API map: ecourts-cnr-demo.har")


def test_har_analyze_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        main(
            ["har", "analyze", str(ROOT / "examples" / "ecourts-cnr-demo.har"), "--format", "json"]
        )
        == 0
    )
    assert len(json.loads(capsys.readouterr().out)["endpoints"]) == 4


def test_gst_validate(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["gst", "validate", "27AAACR5055K1Z7"]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "Maharashtra"


def test_errors_exit_non_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["gst", "validate", "27AAPFU0939F1Z5"]) == 1
    assert "invalid_input" in capsys.readouterr().err


def test_keygen(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["keygen"]) == 0
    assert len(capsys.readouterr().out.strip()) == 44


def _names(requirements: list[str]) -> set[str]:
    return {
        re.split(r"[<>=!~\[ ]", r.strip(), maxsplit=1)[0].lower() for r in requirements if r.strip()
    }


def test_lambda_requirements_match_pyproject() -> None:
    """sam build installs src/requirements.txt; it must not drift from pyproject."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    lines = [
        line for line in (ROOT / "src" / "requirements.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]  # fmt: skip
    assert sorted(lines) == sorted(project)
    assert _names(lines) == _names(project)


def test_template_points_at_a_real_handler() -> None:
    template = (ROOT / "template.yaml").read_text()
    handler = re.search(r"Handler:\s*(\S+)", template)
    assert handler is not None
    module, _, function = handler.group(1).rpartition(".")
    path = ROOT / "src" / Path(*module.split(".")).with_suffix(".py")
    assert path.exists()
    assert f"def {function}(" in path.read_text()
