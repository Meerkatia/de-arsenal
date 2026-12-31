"""augur grade — score values that a model read out of text, from stored answers.

No model is called here. The program that reads the text writes its answers to a JSONL file, and
this module compares them with the expected records and says why each wrong case is wrong. That
keeps grading free and repeatable, and works for any reader (an LLM, a parser, a person).

Modes are decided in stage order, because an early failure explains the later ones:
  NO_ANSWER     the reader gave no usable answer (records is null, or the case has no line)
  MISSED        there was something to read and the reader said there was nothing
  INVENTED      there was nothing to read and the reader gave records
  WRONG_COUNT   a different number of records
  WRONG_TARGET  same number, but the `match_on` fields name different things
  WRONG_VALUE   the right things with a wrong value in a required field
  CORRECT
"""

import json
import typing as t
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass
from itertools import groupby
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from arsenal_core.errors import FatalError

MODES = (
    "NO_ANSWER",
    "MISSED",
    "INVENTED",
    "WRONG_COUNT",
    "WRONG_TARGET",
    "WRONG_VALUE",
    "CORRECT",
)
Record = dict[str, t.Any]


class ExtractCase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str
    expected: tuple[Record, ...]  # empty: there is nothing to read in this text
    notes: str = ""


class ExtractSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    match_on: tuple[str, ...] = ()  # fields that say which record is which
    required: tuple[str, ...] = Field(min_length=1)  # a case is correct when all of these are
    optional: tuple[str, ...] = ()  # compared and counted, but do not fail a case
    cases: tuple[ExtractCase, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _names(self) -> "ExtractSpec":
        if outside := [f for f in self.match_on if f not in self.required]:
            raise ValueError(f"match_on fields must be in required: {', '.join(outside)}")
        if both := sorted(set(self.required) & set(self.optional)):
            raise ValueError(f"in both required and optional: {', '.join(both)}")
        if twice := _repeated(c.id for c in self.cases):
            raise ValueError(f"duplicate case ids: {', '.join(twice)}")
        known = {*self.required, *self.optional}
        for case in self.cases:
            for record in case.expected:
                if absent := [f for f in self.required if f not in record]:
                    raise ValueError(f"case {case.id}: expected lacks {', '.join(absent)}")
                if unknown := sorted(set(record) - known):
                    raise ValueError(
                        f"case {case.id}: {', '.join(unknown)} not in required or optional"
                    )
        return self


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    case_id: str
    reader: str
    records: tuple[Record, ...] | None
    cost_usd: float | None = Field(default=None, ge=0)


@dataclass(frozen=True)
class Grade:
    reader: str
    case_id: str
    mode: str
    wrong_fields: tuple[str, ...]  # required fields that differ, one entry per record
    wrong_optional: tuple[str, ...]
    pairs: int  # records that were compared field by field
    expected: str
    answer: str
    cost_usd: float | None
    notes: str


@dataclass(frozen=True)
class Agreement:
    cases: int
    same: int  # every reader gave the same required values
    correct: int  # and those values are the expected ones


def _repeated(values: t.Iterable[str]) -> list[str]:
    return sorted(v for v, n in Counter(values).items() if n > 1)


def _reason(e: ValidationError) -> str:
    first = e.errors()[0]
    where = ".".join(str(p) for p in first["loc"])
    return f"{where}: {first['msg']}" if where else str(first["msg"])


def load_spec(path: Path) -> ExtractSpec:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise FatalError(f"cannot read cases file {path}: {e}") from e
    try:
        return ExtractSpec.model_validate(data)
    except ValidationError as e:
        raise FatalError(f"{path}: {_reason(e)}") from e


def load_answers(paths: t.Sequence[Path], spec: ExtractSpec) -> tuple[Answer, ...]:
    answers: list[Answer] = []
    for path in paths:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as e:
            raise FatalError(f"cannot read answers file {path}: {e}") from e
        for number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                answers.append(Answer.model_validate_json(line))
            except ValidationError as e:
                raise FatalError(f"{path}:{number}: {_reason(e)}") from e
    if not answers:
        raise FatalError("no answers to grade")
    if unknown := sorted({a.case_id for a in answers} - {c.id for c in spec.cases}):
        raise FatalError(f"answers for cases that are not in the cases file: {_few(unknown)}")
    if twice := _repeated(f"{a.reader} {a.case_id}" for a in answers):
        raise FatalError(f"more than one answer for: {_few(twice)}")
    return tuple(answers)


def _few(values: list[str], shown: int = 5) -> str:
    rest = f" and {len(values) - shown} more" if len(values) > shown else ""
    return ", ".join(values[:shown]) + rest


def _key(value: t.Any) -> str:
    """One text per value, equal when the values mean the same: 5 and 5.0, lists in any order,
    text that differs only in spacing or Unicode form. true is not 1 and null is not ""."""
    if isinstance(value, bool) or value is None:
        return json.dumps(value)
    if isinstance(value, int | float):
        return repr(round(float(value), 6))
    if isinstance(value, str):
        text = " ".join(unicodedata.normalize("NFC", value).split())
        return json.dumps(text, ensure_ascii=False)
    if isinstance(value, dict):
        items = t.cast(dict[str, t.Any], value).items()
        return "{" + ",".join(sorted(f"{_key(str(k))}:{_key(v)}" for k, v in items)) + "}"
    if isinstance(value, list | tuple):
        return "[" + ",".join(sorted(_key(v) for v in t.cast(list[t.Any], value))) + "]"
    return json.dumps(str(value), ensure_ascii=False)


def _wrong(left: Record, right: Record, fields: t.Iterable[str]) -> list[str]:
    return [f for f in fields if _key(left.get(f)) != _key(right.get(f))]


def _pairs(
    spec: ExtractSpec, expected: t.Sequence[Record], given: t.Sequence[Record]
) -> list[tuple[Record, Record]] | None:
    """Pair the records, or None when `match_on` names different things.

    Records with the same `match_on` values are paired with the closest one left. Equality is
    transitive, so taking the closest first never breaks a pairing that would be all correct.
    """

    def target(record: Record) -> tuple[str, ...]:
        return tuple(_key(record.get(f)) for f in spec.match_on)

    if Counter(map(target, expected)) != Counter(map(target, given)):
        return None
    pairs: list[tuple[Record, Record]] = []
    for name, group in groupby(sorted(expected, key=target), key=target):
        left = [r for r in given if target(r) == name]
        todo = list(group)
        while todo:
            _, _, i, j = min(
                (len(_wrong(a, b, spec.required)), len(_wrong(a, b, spec.optional)), i, j)
                for i, a in enumerate(todo)
                for j, b in enumerate(left)
            )
            pairs.append((todo.pop(i), left.pop(j)))
    return pairs


def compare(
    spec: ExtractSpec, expected: t.Sequence[Record], given: t.Sequence[Record] | None
) -> tuple[str, list[str], list[str], int]:
    """(mode, wrong required fields, wrong optional fields, records compared)."""
    if given is None:
        return "NO_ANSWER", [], [], 0
    if not expected or not given:
        mode = "MISSED" if expected else "INVENTED" if given else "CORRECT"
        return mode, [], [], 0
    if len(expected) != len(given):
        return "WRONG_COUNT", [], [], 0
    pairs = _pairs(spec, expected, given)
    if pairs is None:
        return "WRONG_TARGET", [], [], 0
    required = [f for a, b in pairs for f in _wrong(a, b, spec.required)]
    optional = [f for a, b in pairs for f in _wrong(a, b, spec.optional)]
    return "WRONG_VALUE" if required else "CORRECT", required, optional, len(pairs)


def _by_case(answers: t.Iterable[Answer]) -> dict[str, dict[str, Answer]]:
    found: dict[str, dict[str, Answer]] = {}
    for a in answers:
        found.setdefault(a.reader, {})[a.case_id] = a
    return found


def grade(spec: ExtractSpec, answers: t.Iterable[Answer]) -> list[Grade]:
    """Every reader against every case. A case without a line counts as NO_ANSWER, so leaving
    out the hard ones does not raise a score."""
    grades: list[Grade] = []
    for reader, given in _by_case(answers).items():
        for case in spec.cases:
            answer = given.get(case.id)
            records = answer.records if answer else None
            mode, required, optional, pairs = compare(spec, case.expected, records)
            grades.append(
                Grade(
                    reader,
                    case.id,
                    mode,
                    tuple(required),
                    tuple(optional),
                    pairs,
                    json.dumps(case.expected, ensure_ascii=False, default=str),
                    json.dumps(records, ensure_ascii=False),
                    answer.cost_usd if answer else None,
                    case.notes,
                )
            )
    return grades


def agreement(spec: ExtractSpec, answers: t.Iterable[Answer]) -> Agreement | None:
    """How often all readers say the same, and how often they are right when they do. This is
    the number to look at before letting agreement stand in for a human check."""
    readers = list(_by_case(answers).values())
    if len(readers) < 2:
        return None
    same = correct = 0
    for case in spec.cases:
        given = [r[case.id].records if case.id in r else None for r in readers]
        first = given[0]
        if first is None or any(compare(spec, first, g)[0] != "CORRECT" for g in given[1:]):
            continue
        same += 1
        correct += compare(spec, case.expected, first)[0] == "CORRECT"
    return Agreement(len(spec.cases), same, correct)


def accuracy(grades: t.Iterable[Grade]) -> dict[str, float]:
    counts: dict[str, list[bool]] = {}
    for g in grades:
        counts.setdefault(g.reader, []).append(g.mode == "CORRECT")
    return {reader: sum(right) / len(right) for reader, right in counts.items()}


def render(spec: ExtractSpec, grades: list[Grade], agreed: Agreement | None) -> str:
    lines: list[str] = []
    for reader in dict.fromkeys(g.reader for g in grades):
        mine = [g for g in grades if g.reader == reader]
        right = sum(g.mode == "CORRECT" for g in mine)
        lines.append(f"{reader}: {right} of {len(mine)} correct ({right / len(mine):.1%})")
        modes = Counter(g.mode for g in mine)
        lines += [f"  {m:<14} {modes[m]:>4}" for m in MODES if modes[m] and m != "CORRECT"]
        pairs = sum(g.pairs for g in mine)
        for title, wrong in (
            ("wrong fields", Counter(f for g in mine for f in g.wrong_fields)),
            ("optional, not scored", Counter(f for g in mine for f in g.wrong_optional)),
        ):
            if wrong:
                counts = ", ".join(f"{f} {n}" for f, n in wrong.most_common())
                lines.append(f"  {title} (of {pairs} records compared): {counts}")
        costs = [g.cost_usd for g in mine if g.cost_usd is not None]
        if costs:
            each = f", ${sum(costs) / right:.5f} per correct case" if right else ""
            known = "" if len(costs) == len(mine) else f" (cost known for {len(costs)} cases)"
            lines.append(f"  cost: ${sum(costs):.4f}{each}{known}")
    if agreed is not None:
        rate = f" ({agreed.correct / agreed.same:.1%})" if agreed.same else ""
        lines.append(
            f"all readers agree on {agreed.same} of {agreed.cases}; "
            f"{agreed.correct} of those are correct{rate}"
        )
    return "\n".join(lines)


def write(grades: list[Grade], run_id: str, out_dir: Path) -> Path:
    """One row per reader and case. The file holds the expected and given values as they are."""
    path = out_dir / f"{run_id}.parquet"
    rows = [
        {
            "run_id": run_id,
            **asdict(g),
            "wrong_fields": ",".join(g.wrong_fields),
            "wrong_optional": ",".join(g.wrong_optional),
        }
        for g in grades
    ]
    schema = pa.schema(
        [
            (
                name,
                pa.int64()
                if name == "pairs"
                else pa.float64()
                if name == "cost_usd"
                else pa.string(),
            )
            for name in rows[0]
        ]
    )
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        pq.write_table(  # pyright: ignore[reportUnknownMemberType]
            pa.Table.from_pylist(rows, schema=schema), path, compression="zstd"
        )
    except OSError as e:
        raise FatalError(f"cannot write {path}: {e}") from e
    return path
