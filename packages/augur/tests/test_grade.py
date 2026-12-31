"""augur grade — stored answers against expected records."""

import json
import typing as t
from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

import augur.cli as cli
from arsenal_core.errors import FatalError
from augur.grade import Answer, ExtractSpec, agreement, compare, grade, load_answers, load_spec

EXAMPLE = Path(__file__).resolve().parents[1] / "eval" / "extract"
runner = CliRunner()


def _spec(*expected: dict[str, t.Any], optional: tuple[str, ...] = ("channel",)) -> ExtractSpec:
    return ExtractSpec.model_validate(
        {
            "match_on": ["store"],
            "required": ["store", "percent"],
            "optional": optional,
            "cases": [{"id": "c", "expected": list(expected)}],
        }
    )


A5 = {"store": "a", "percent": 5}
A7 = {"store": "a", "percent": 7}
B5 = {"store": "b", "percent": 5}


@pytest.mark.parametrize(
    ("expected", "given", "mode"),
    [
        ([A5], None, "NO_ANSWER"),
        ([], None, "NO_ANSWER"),
        ([A5], [], "MISSED"),
        ([], [A5], "INVENTED"),
        ([], [], "CORRECT"),
        ([A5], [A5, B5], "WRONG_COUNT"),
        ([A5], [B5], "WRONG_TARGET"),
        ([A5, A7], [A5, B5], "WRONG_TARGET"),
        ([A5], [A7], "WRONG_VALUE"),
        ([A5, B5], [B5, A5], "CORRECT"),
        ([A5, A7], [A7, A5], "CORRECT"),  # same store twice, other order
        ([A5], [{"store": "a"}], "WRONG_VALUE"),  # a missing field is null
    ],
)
def test_modes(
    expected: list[dict[str, t.Any]], given: list[dict[str, t.Any]] | None, mode: str
) -> None:
    assert compare(_spec(*expected), expected, given)[0] == mode


@pytest.mark.parametrize(
    ("left", "right", "same"),
    [
        (5, 5.0, True),
        (0.1 + 0.2, 0.3, True),
        (1, True, False),
        (None, "", False),
        (0, None, False),
        ("5", 5, False),
        (["x", "y"], ["y", "x"], True),
        (["x", "x"], ["x"], False),
        ({"state": "none", "won": None}, {"won": None, "state": "none"}, True),
        ({"state": "none"}, {"state": "unknown"}, False),
        ("a  b\n", "a b", True),
        ("\u1112\u1161\u11ab", "\ud55c", True),  # decomposed and composed Hangul
    ],
)
def test_values(left: object, right: object, same: bool) -> None:
    mode, wrong, _, _ = compare(
        _spec(), [{"store": "a", "percent": left}], [{"store": "a", "percent": right}]
    )
    assert (mode, wrong) == (("CORRECT", []) if same else ("WRONG_VALUE", ["percent"]))


def test_optional_fields_are_counted_but_do_not_fail_a_case() -> None:
    expected = [{**A5, "channel": "offline"}]
    assert compare(_spec(*expected), expected, [A5]) == ("CORRECT", [], ["channel"], 1)


def test_a_case_without_a_line_is_no_answer() -> None:
    spec = load_spec(EXAMPLE / "cases.yaml")
    grades = grade(spec, [Answer(case_id="notice", reader="m", records=())])
    assert [g.mode for g in grades] == ["NO_ANSWER"] * 3 + ["CORRECT"]


def test_agreement_needs_two_readers_and_ignores_failures() -> None:
    spec = load_spec(EXAMPLE / "cases.yaml")
    answers = load_answers([EXAMPLE / "answers.jsonl"], spec)
    assert agreement(spec, [a for a in answers if a.reader == "model-a"]) is None
    found = agreement(spec, answers)
    # cafe: same and right. no-cap: same and wrong. notice: one reader failed.
    assert found is not None
    assert (found.cases, found.same, found.correct) == (4, 2, 1)


BAD_CASES: list[tuple[dict[str, t.Any], str]] = [
    ({"match_on": ["shop"]}, "match_on fields must be in required: shop"),
    ({"optional": ["percent"]}, "in both required and optional: percent"),
    ({"required": []}, "required"),
    ({"cases": []}, "cases"),
    ({"cases": [{"id": "c", "expected": []}] * 2}, "duplicate case ids: c"),
    ({"cases": [{"id": "c", "expected": [{"store": "a"}]}]}, "expected lacks percent"),
    ({"cases": [{"id": "c", "expected": [{**A5, "typo": 1}]}]}, "typo not in required"),
]


@pytest.mark.parametrize(("change", "message"), BAD_CASES)
def test_bad_cases_file(tmp_path: Path, change: dict[str, t.Any], message: str) -> None:
    good: dict[str, t.Any] = {
        "match_on": ["store"],
        "required": ["store", "percent"],
        "cases": [{"id": "c", "expected": []}],
    }
    path = tmp_path / "cases.yaml"
    path.write_text(json.dumps({**good, **change}), encoding="utf-8")
    with pytest.raises(FatalError, match=message):
        load_spec(path)


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        (["{"], ":1: "),
        ([], "no answers"),
        (['{"case_id": "x", "reader": "m", "records": []}'], "not in the cases file: x"),
        (['{"case_id": "cafe", "reader": "m", "records": []}'] * 2, "more than one answer"),
        (['{"case_id": "cafe", "reader": "m"}'], "records"),
    ],
)
def test_bad_answers_file(tmp_path: Path, lines: list[str], message: str) -> None:
    path = tmp_path / "answers.jsonl"
    path.write_text("\n".join(lines), encoding="utf-8")
    with pytest.raises(FatalError, match=message):
        load_answers([path], load_spec(EXAMPLE / "cases.yaml"))


def _run(tmp_path: Path, *extra: str) -> t.Any:
    files = [str(EXAMPLE / "cases.yaml"), str(EXAMPLE / "answers.jsonl")]
    return runner.invoke(
        cli.app, ["grade", *files, "--out", str(tmp_path), "--run-id", "r", *extra]
    )


def test_cli_prints_and_saves(tmp_path: Path) -> None:
    result = _run(tmp_path)
    assert result.exit_code == 0, result.output
    assert "model-a: 3 of 4 correct (75.0%)" in result.output
    assert "model-b: 1 of 4 correct (25.0%)" in result.output
    assert "wrong fields (of 4 records compared): monthly_cap 1" in result.output
    assert "optional, not scored (of 2 records compared): channel 1" in result.output
    assert "cost: $0.0003, $0.00030 per correct case (cost known for 3 cases)" in result.output
    assert "all readers agree on 2 of 4; 1 of those are correct (50.0%)" in result.output
    with duckdb.connect() as con:
        rows = con.execute(
            f"SELECT mode, wrong_fields FROM '{tmp_path}/r.parquet' "
            "WHERE reader = 'model-a' AND case_id = 'no-cap'"
        ).fetchall()
    assert rows == [("WRONG_VALUE", "monthly_cap")]


def test_cli_exit_codes(tmp_path: Path) -> None:
    assert _run(tmp_path, "--min-accuracy", "0.25").exit_code == 0
    low = _run(tmp_path, "--min-accuracy", "0.5")
    assert low.exit_code == 1
    assert "model-b: 25.0% is below" in low.output
    missing = runner.invoke(cli.app, ["grade", "nope.yaml", "nope.jsonl"])
    assert missing.exit_code == 2
