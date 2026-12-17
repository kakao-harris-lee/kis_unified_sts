"""Hermetic tests for tos_runtime.marketfeed.journal (TOS 틱 원천 웨이브 §2 decision 4, lane C)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tos_runtime.marketfeed.journal import JournalError, JsonLinesObservationJournal
from tos_runtime.marketfeed.ports import RawObservation


def _write_lines(path: Path, lines: list[object]) -> None:
    """Write ``lines`` as JSON Lines — a ``str`` line is written verbatim (for malformed-input"""
    rendered = [line if isinstance(line, str) else json.dumps(line) for line in lines]
    path.write_text("\n".join(rendered) + "\n", encoding="utf-8")


def _observation(
    *,
    raw_event_id: str = "evt-1",
    instrument: str = "005930",
    as_of_ms: int = 1_700_000_000_000,
    fields: dict[str, object] | None = None,
    source_id: str = "kis-mock",
    received_ms: int | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "raw_event_id": raw_event_id,
        "instrument": instrument,
        "as_of_ms": as_of_ms,
        "fields": fields if fields is not None else {"close": 4512500},
        "source_id": source_id,
    }
    if received_ms is not None:
        payload["received_ms"] = received_ms
    return payload


def test_missing_file_is_a_typed_refusal_not_an_empty_poll(tmp_path: Path) -> None:
    journal = JsonLinesObservationJournal(path=tmp_path / "does-not-exist.jsonl")
    with pytest.raises(JournalError, match="does not exist"):
        journal.poll(instrument="005930", after_as_of_ms=None)


def test_after_as_of_ms_is_strictly_newer_not_gte(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(
        path,
        [
            _observation(raw_event_id="e-equal", as_of_ms=1000),
            _observation(raw_event_id="e-newer", as_of_ms=1001),
        ],
    )
    journal = JsonLinesObservationJournal(path=path)

    result = journal.poll(instrument="005930", after_as_of_ms=1000)

    assert [o.raw_event_id for o in result] == ["e-newer"]


def test_after_as_of_ms_none_returns_everything(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(
        path,
        [
            _observation(raw_event_id="e-1", as_of_ms=1000),
            _observation(raw_event_id="e-2", as_of_ms=2000),
        ],
    )
    journal = JsonLinesObservationJournal(path=path)

    result = journal.poll(instrument="005930", after_as_of_ms=None)

    assert [o.raw_event_id for o in result] == ["e-1", "e-2"]


def test_no_new_observations_is_an_empty_sequence_not_a_refusal(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(path, [_observation(raw_event_id="e-1", as_of_ms=1000)])
    journal = JsonLinesObservationJournal(path=path)

    result = journal.poll(instrument="005930", after_as_of_ms=1000)

    assert result == ()


def test_instrument_filter_excludes_other_instruments(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(
        path,
        [
            _observation(raw_event_id="e-samsung", instrument="005930", as_of_ms=1000),
            _observation(raw_event_id="e-sk", instrument="000660", as_of_ms=1000),
        ],
    )
    journal = JsonLinesObservationJournal(path=path)

    result = journal.poll(instrument="005930", after_as_of_ms=None)

    assert [o.raw_event_id for o in result] == ["e-samsung"]


def test_result_is_ordered_oldest_first_regardless_of_file_order(
    tmp_path: Path,
) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(
        path,
        [
            _observation(raw_event_id="e-late", as_of_ms=3000),
            _observation(raw_event_id="e-early", as_of_ms=1000),
            _observation(raw_event_id="e-mid", as_of_ms=2000),
        ],
    )
    journal = JsonLinesObservationJournal(path=path)

    result = journal.poll(instrument="005930", after_as_of_ms=None)

    assert [o.raw_event_id for o in result] == ["e-early", "e-mid", "e-late"]


def test_invalid_json_line_refuses_the_whole_poll(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(path, [_observation(raw_event_id="e-1"), "{not valid json"])
    journal = JsonLinesObservationJournal(path=path)

    with pytest.raises(JournalError, match=r"journal\.jsonl:2.*not valid JSON"):
        journal.poll(instrument="005930", after_as_of_ms=None)


def test_missing_required_key_refuses_the_whole_poll(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    bad = _observation()
    del bad["source_id"]
    _write_lines(path, [bad])
    journal = JsonLinesObservationJournal(path=path)

    with pytest.raises(JournalError, match="missing required key"):
        journal.poll(instrument="005930", after_as_of_ms=None)


def test_non_scalar_field_value_refuses_the_whole_poll(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(path, [_observation(fields={"close": {"nested": "object"}})])
    journal = JsonLinesObservationJournal(path=path)

    with pytest.raises(JournalError, match="unsupported value type"):
        journal.poll(instrument="005930", after_as_of_ms=None)


def test_null_field_value_refuses_the_whole_poll(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(path, [_observation(fields={"close": None})])
    journal = JsonLinesObservationJournal(path=path)

    with pytest.raises(JournalError, match="unsupported value type"):
        journal.poll(instrument="005930", after_as_of_ms=None)


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        # Covers the ``not isinstance(payload, dict)`` refusal (``journal.py``'s
        pytest.param(
            [_observation(raw_event_id="e-1"), [1, 2, 3]],
            r"journal\.jsonl:2.*not a JSON object",
            id="line_is_a_json_array_not_an_object",
        ),
        # A journal is one shared fault domain — a malformed line for an instrument NOT being
        pytest.param(
            [
                _observation(raw_event_id="e-1", instrument="005930"),
                "{not valid json for 000660",
            ],
            "not valid JSON",
            id="malformed_line_for_a_different_instrument",
        ),
        # Pins the module docstring's explicit decision: a malformed LAST line (the shape a
        pytest.param(
            [
                _observation(raw_event_id="e-1"),
                _observation(raw_event_id="e-2"),
                '{"raw_event_id": "e-3", "instrument": "005930", "as_of_ms": 3000,'
                ' "fields": {',
            ],
            r"journal\.jsonl:3.*not valid JSON",
            id="malformed_trailing_line_is_not_treated_specially",
        ),
    ],
)
def test_a_malformed_line_refuses_the_whole_poll(
    tmp_path: Path, lines: list[object], message: str
) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(path, lines)
    journal = JsonLinesObservationJournal(path=path)

    with pytest.raises(JournalError, match=message):
        journal.poll(instrument="005930", after_as_of_ms=None)


@pytest.mark.parametrize(
    ("field", "bad_value", "message"),
    [
        # Covers ``_require_nonblank_str``'s refusal for each of its three call sites.
        pytest.param(
            "raw_event_id",
            "  ",
            "'raw_event_id' must be a non-blank string",
            id="blank_raw_event_id",
        ),
        pytest.param(
            "instrument",
            "  ",
            "'instrument' must be a non-blank string",
            id="blank_instrument",
        ),
        pytest.param(
            "source_id",
            "  ",
            "'source_id' must be a non-blank string",
            id="blank_source_id",
        ),
        # The same ``_require_nonblank_str`` refusal, triggered by the wrong TYPE rather than a
        pytest.param(
            "instrument",
            5930,
            "'instrument' must be a non-blank string",
            id="non_string_required_field",
        ),
        # Covers ``_require_int``'s refusal via the required ``as_of_ms`` call site.
        pytest.param(
            "as_of_ms",
            "1700000000000",
            "'as_of_ms' must be an int",
            id="non_int_as_of_ms",
        ),
        # The same ``_require_int`` refusal via the OPTIONAL ``received_ms`` call site — proves
        pytest.param(
            "received_ms",
            12.5,
            "'received_ms' must be an int",
            id="non_int_received_ms",
        ),
        # Covers ``_require_fields``'s "not a JSON object" refusal — ``fields`` present but a
        pytest.param(
            "fields",
            [1, 2, 3],
            "'fields' must be a JSON object",
            id="fields_value_is_not_a_json_object",
        ),
    ],
)
def test_an_unusable_field_refuses_the_whole_poll(
    tmp_path: Path, field: str, bad_value: object, message: str
) -> None:
    path = tmp_path / "journal.jsonl"
    bad = _observation(raw_event_id="e-2")
    bad[field] = bad_value
    _write_lines(path, [_observation(raw_event_id="e-1"), bad])
    journal = JsonLinesObservationJournal(path=path)

    with pytest.raises(JournalError, match=rf"journal\.jsonl:2.*{message}"):
        journal.poll(instrument="005930", after_as_of_ms=None)


def test_blank_field_key_refuses_the_whole_poll(tmp_path: Path) -> None:
    """Covers ``_require_fields``'s per-key refusal — JSON permits an empty-string object key"""
    path = tmp_path / "journal.jsonl"
    bad = _observation(raw_event_id="e-2", fields={"": 5})
    _write_lines(path, [_observation(raw_event_id="e-1"), bad])
    journal = JsonLinesObservationJournal(path=path)

    with pytest.raises(
        JournalError, match=r"journal\.jsonl:2.*'fields' key must be a non-blank string"
    ):
        journal.poll(instrument="005930", after_as_of_ms=None)


def test_blank_lines_are_skipped_not_treated_as_malformed(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    path.write_text(
        json.dumps(_observation(raw_event_id="e-1", as_of_ms=1000))
        + "\n\n   \n"
        + json.dumps(_observation(raw_event_id="e-2", as_of_ms=2000))
        + "\n",
        encoding="utf-8",
    )
    journal = JsonLinesObservationJournal(path=path)

    result = journal.poll(instrument="005930", after_as_of_ms=None)

    assert [o.raw_event_id for o in result] == ["e-1", "e-2"]


def test_fields_are_carried_as_key_value_pairs(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(
        path,
        [
            _observation(
                raw_event_id="e-1",
                fields={"close": 4512500, "volume": 123, "flag": True, "label": "x"},
            )
        ],
    )
    journal = JsonLinesObservationJournal(path=path)

    result = journal.poll(instrument="005930", after_as_of_ms=None)

    assert len(result) == 1
    observation = result[0]
    assert isinstance(observation, RawObservation)
    assert dict(observation.fields) == {
        "close": 4512500,
        "volume": 123,
        "flag": True,
        "label": "x",
    }


def test_received_ms_defaults_to_none_when_absent(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(path, [_observation(raw_event_id="e-1")])
    journal = JsonLinesObservationJournal(path=path)

    result = journal.poll(instrument="005930", after_as_of_ms=None)

    assert result[0].received_ms is None


def test_received_ms_is_carried_when_present(tmp_path: Path) -> None:
    path = tmp_path / "journal.jsonl"
    _write_lines(
        path, [_observation(raw_event_id="e-1", received_ms=1_700_000_000_120)]
    )
    journal = JsonLinesObservationJournal(path=path)

    result = journal.poll(instrument="005930", after_as_of_ms=None)

    assert result[0].received_ms == 1_700_000_000_120
