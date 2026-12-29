"""`sts tos status` — TOS 한 장 상태판, 녹화 픽스처로만(실 상태 디렉터리 읽지 않음)."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shutil
import sqlite3
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest
import test_cp3_day_report as journal
import yaml
from click.testing import CliRunner

from tools.tos_cp3 import day_report as dr
from tools.tos_cp3 import session_day as sd
from tools.tos_cp3 import status_board as sb

LEAVES = {
    "long-A05611": "cp3-setup-d-long-data/A05611",
    "short-A05611": "cp3-setup-d-short-data/A05611",
}
D1015, D1022, D1023 = (
    dt.date(2026, 10, 15),
    dt.date(2026, 10, 22),
    dt.date(2026, 10, 23),
)


PAPER_LEAF = "paper-data/A05611"


def _fake_proc(tmp_path: Path, state: Path, *, alive: bool = True) -> Path:
    proc = tmp_path / "proc"
    proc.mkdir()
    if not alive:
        return proc
    for name in ("long-20261023", "short-20261023"):
        runner = sb.parse_runner_log(
            (state / "cp3-sessions" / name / "session.log").read_text()
        )
        for pid in (runner.run_pid, runner.producer_pid):
            (proc / str(pid)).mkdir()
            (proc / str(pid) / "cmdline").write_bytes(
                b"timeout\x0026036s\x00python\x00--config-dir\x00"
                + str(state / "cp3-sessions" / name / "config").encode()
            )
    for pid, cmd in (
        (424201, b"python\x00-c\x00from tos_runtime.compose.cli import main"),
        (424202, b"python\x00/x/tos_paper_session.py"),
    ):
        (proc / str(pid)).mkdir()
        (proc / str(pid) / "cmdline").write_bytes(cmd)
    return proc


@pytest.fixture
def state(tmp_path: Path, status_state_materializer) -> Path:
    return status_state_materializer(tmp_path, paper=True)


@pytest.fixture
def cfg(state: Path) -> sb.BoardConfig:
    return replace(sb.load_config(), state_dir=state)


def _board(
    cfg: sb.BoardConfig,
    day: dt.date,
    *,
    today: dt.date | None = None,
    proc: Path | None = None,
):
    return sb.build_board(
        cfg,
        day=day,
        today=today or dt.date(2026, 12, 31),
        proc_root=proc or Path("/nonexistent"),
    )


def _session(board: dict, name: str) -> dict:
    return next(s for s in board["tenant_sessions"] if s["name"] == name)


def _issues(board: dict, level: str | None = None) -> list[str]:
    return [
        f"{i['where']}: {i['text']}"
        for i in board["issues"]
        if level is None or i["level"] == level
    ]


def _halt_issues_on(board: dict, where: str) -> list[tuple[str, str]]:
    """그 세션에 붙은 래치 정지 이슈 — where + 모듈이 낸 (등급, 문구) 로 고른다(부분 문자열 금지)."""
    produced = set(
        sb._new_risk_halt_issues(_session(board, where)["store"]["new_risk_halt"])
    )
    return [
        (i["level"], i["text"])
        for i in board["issues"]
        if i["where"] == where and (i["level"], i["text"]) in produced
    ]


def test_committed_config_loads_with_the_operator_threshold():
    cfg = sb.load_config()
    assert cfg.stale_refusal_ratio_max == 0.005
    assert cfg.latency_percentiles == (50, 90)
    assert cfg.tenant_sessions_subdir == "cp3-sessions"
    assert (cfg.paper_runtime_cmdline_needle, cfg.paper_driver_cmdline_needle) == (
        "tos_runtime",
        "tos_paper_session",
    )


def test_paper_liveness_needles_come_from_config(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    proc = _fake_proc(tmp_path, state)
    other = replace(cfg, paper_runtime_cmdline_needle="not-in-any-cmdline")
    paper = _board(other, D1023, today=D1023, proc=proc)["paper"]
    assert paper["runtime_alive"] is False and paper["driver_alive"] is True


def test_config_missing_key_is_refused(tmp_path: Path):
    path = tmp_path / "c.yaml"
    path.write_text("state_dir: /x\n")
    with pytest.raises(ValueError, match="키가 없다"):
        sb.load_config(path)


@pytest.mark.parametrize(
    "key", ["paper_runtime_cmdline_needle", "paper_driver_cmdline_needle"]
)
@pytest.mark.parametrize("value", ['""', "'  '", "null"])
def test_config_blank_cmdline_needle_is_refused(tmp_path: Path, key: str, value: str):
    committed = sb.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
    lines = [
        f"{key}: {value}" if line.startswith(f"{key}:") else line
        for line in committed.splitlines()
    ]
    path = tmp_path / "c.yaml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="빈 값은 허용하지 않는다"):
        sb.load_config(path)


def test_percentile_is_nearest_rank():
    assert sb.percentile([], 50) is None
    assert sb.percentile([5, 1, 3, 2, 4], 50) == 3
    assert sb.percentile(list(range(1, 11)), 90) == 9
    assert sb.percentile([7], 90) == 7


def test_bar_close_is_bar_start_plus_one_minute_in_kst():
    close = sb.bar_close_ms("A05611:1m:20261022T084500+0900")
    assert close == int(
        dt.datetime(2026, 10, 22, 8, 46, tzinfo=sb.KST).timestamp() * 1000
    )
    assert sb.bar_close_ms("garbage") is None


def test_pid_alive_requires_the_needle_in_cmdline(tmp_path: Path):
    (tmp_path / "7").mkdir()
    (tmp_path / "7" / "cmdline").write_bytes(b"python\x00/a/session-x")
    assert sb.pid_alive(7, "/a/session-x", proc_root=tmp_path)
    assert not sb.pid_alive(7, "/a/session-y", proc_root=tmp_path)
    assert not sb.pid_alive(8, "/a/session-x", proc_root=tmp_path)
    assert not sb.pid_alive(None, "x", proc_root=tmp_path)


def test_runner_log_of_a_clean_full_day(state: Path):
    r = sb.parse_runner_log(
        (state / "cp3-sessions/long-20261022/session.log").read_text()
    )
    assert (r.boot_at, r.stop_at, r.end_at) == (
        "2026-10-22 08:46:18",
        "2026-10-22 15:50:00",
        "2026-10-22 15:50:01",
    )
    assert (r.run_rc, r.producer_rc, r.aborts) == (0, 0, [])
    assert r.tree_id == "cp3-setup-d-long" and r.direction == "LONG"
    assert r.activation == "ACTIVATED 5 (re-derived in a fresh process)"
    assert (
        r.repo_commit == r.source_revision == "b15069fd1737962d92766e73648b0c2128957d32"
    )
    assert r.band_declared is True and r.band_line_ok
    assert r.data_leaf == str(state / LEAVES["long-A05611"])


def test_runner_log_abort_and_band_off(state: Path):
    abort = sb.parse_runner_log(
        (state / "cp3-sessions/long-20261015/session.log").read_text()
    )
    assert (
        len(abort.aborts) == 1
        and "producer stopped before the session did" in abort.aborts[0]
    )
    short = sb.parse_runner_log(
        (state / "cp3-sessions/short-20261023/session.log").read_text()
    )
    assert short.band_declared is False
    assert short.end_at is None and short.run_pid is not None


def test_ended_day_reads_the_scoped_store(cfg: sb.BoardConfig):
    board = _board(cfg, D1022)
    s = _session(board, "long-20261022")
    assert s["status"] == "ENDED"
    st = s["store"]
    assert st["ticks"] == 6
    assert st["outcomes"] == {"NO_ACTION": 1, "NO_OUTCOME": 2, "PROPOSAL": 3}
    assert st["withheld_by_reason"] == {"DECISION_WITHHELD/TIME_NOT_ADMITTED": 2}
    assert st["flow_halts"] == {"STAGE_DENIED": 3}
    assert st["post_boot_consumed_ids"] == 5
    assert st["m5_present_value_refused_as_unknown"] == 1
    assert st["stale_withheld_post_boot"] == 1
    assert st["other_withheld_post_boot"] == []
    assert st["code_digests"] == [s["expected_code_digest"]]
    assert st["band_observed"] == []
    p = s["producer"]
    assert p["journal_rows"] == 20
    assert p["latency_ms"]["n"] == 20
    assert p["counters"]["published"] == 410


def test_stale_ratio_over_the_limit_blocks_an_ended_session(cfg: sb.BoardConfig):
    board = _board(cfg, D1022)
    blocks = _issues(board, sb.BLOCK)
    assert blocks == ["long-20261022: stale 거절(M5 ①) 1/5 = 20.000% > 0.5%"]
    warns = _issues(board, sb.WARN)
    assert any("VENUE_BAND_OBSERVED 행 없음" in w for w in warns)


def test_stale_ratio_within_the_limit_is_quiet(cfg: sb.BoardConfig):
    board = _board(replace(cfg, stale_refusal_ratio_max=0.5), D1022)
    assert _issues(board, sb.BLOCK) == []


def test_running_day_with_live_processes(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    proc = _fake_proc(tmp_path, state)
    board = _board(cfg, D1023, today=D1023, proc=proc)
    long, short = _session(board, "long-20261023"), _session(board, "short-20261023")
    assert long["status"] == short["status"] == "RUNNING"
    assert long["run_alive"] and long["producer_alive"]
    assert [b["outcome"] for b in long["store"]["band_observed"]] == ["OBSERVED"]
    assert long["store"]["band_observed"][0]["trading_date"] == "20261023"
    assert short["store"]["band_observed"] == []
    issues = _issues(board)
    assert not any("VENUE_BAND_OBSERVED" in i for i in issues)
    assert all(i["level"] == sb.WARN for i in board["issues"])
    assert any("진행 중 — 판정은 종료 뒤" in i for i in issues)
    paper = board["paper"]
    assert paper["session"] == "2026-10-23-084506-LONG"
    assert paper["runtime_alive"] and paper["driver_alive"] and paper["report"] is None
    assert paper["issues"] == []
    assert [(h["day"], h["label"]) for h in board["history"]] == [
        ("20261015", "long"),
        ("20261022", "long"),
        ("20261023", "long"),
        ("20261023", "short"),
    ]


def test_running_day_whose_processes_are_gone_is_blocked(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    proc = _fake_proc(tmp_path, state, alive=False)
    board = _board(cfg, D1023, today=D1023, proc=proc)
    assert _session(board, "long-20261023")["status"] == "LOST"
    blocks = _issues(board, sb.BLOCK)
    assert any("END 기록 없이 사라졌다" in b for b in blocks)
    assert "paper: report.json 없이 상주 런타임/드라이버가 멈춰 있다" in blocks


def test_past_day_does_not_look_at_pids(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    proc = _fake_proc(tmp_path, state)
    board = _board(cfg, D1023, today=dt.date(2026, 10, 24), proc=proc)
    assert _session(board, "long-20261023")["status"] == "LOST"
    assert board["paper"]["live_check"] is False
    assert (
        "paper: 지난 날짜인데 report.json 이 없다(세션이 정상 종료되지 않음)"
        in _issues(board, sb.BLOCK)
    )


def test_abort_day(cfg: sb.BoardConfig):
    board = _board(cfg, D1015)
    s = _session(board, "long-20261015")
    assert s["status"] == "ABORT"
    assert any("ABORT: the producer stopped" in b for b in _issues(board, sb.BLOCK))
    assert board["paper"]["session"] is None
    assert "paper: 2026-10-15 상주 paper 세션 디렉터리 없음" in _issues(board, sb.WARN)


def test_code_digest_mismatch_blocks(state: Path, cfg: sb.BoardConfig):
    (state / "cp3-sessions/long-20261022/config/release.yaml").write_text(
        'expected_code_digest: "' + "ab" * 32 + '"\n'
    )
    blocks = _issues(_board(cfg, D1022), sb.BLOCK)
    assert any("≠ release.yaml abababababab" in b for b in blocks)


def _append_field_refused(
    state: Path, reasons: dict[str, list[str]], age_ms: int
) -> None:
    """런타임 ``scheduler._record_field_refusals`` 의 행 모양 그대로(#931)."""
    db = state / LEAVES["long-A05611"] / "evidence.sqlite3"
    conn = sqlite3.connect(db)
    seq = conn.execute("SELECT max(seq) FROM entries").fetchone()[0] + 1
    payload = {
        "instrument": "A05611",
        "raw_event_id": "A05611:1m:20261022T151200+0900",
        "as_of_ms": 1,
        "evaluated_at_ms": 1 + age_ms,
        "age_ms": age_ms,
        "stale_max_age_ms": [800],
        "fields_declared": 15,
        "fields_refused": 15,
        "refused_by_reason": reasons,
    }
    conn.execute(
        "INSERT INTO entries (seq, segment_id, kind, record_class, runtime_identity_json, payload_json,"
        " entry_digest, chain_digest, key_generation, appended_at_monotonic_ns)"
        " VALUES (?, NULL, ?, ?, NULL, ?, 'x', 'x', 0, 0)",
        (
            seq,
            sb.FIELD_REFUSED_KIND,
            sb.FIELD_REFUSED_KIND,
            json.dumps({"masked_keys": [], "payload": payload}),
        ),
    )
    conn.commit()
    conn.close()


def test_field_refused_stale_rows_are_counted_not_blocked(
    state: Path, cfg: sb.BoardConfig
):
    _append_field_refused(state, {"stale": ["close_x100", "vwap_x100"]}, 922)
    board = _board(replace(cfg, stale_refusal_ratio_max=0.5), D1022)
    st = _session(board, "long-20261022")["store"]
    assert (
        st["field_refused_rows"],
        st["field_refused_by_reason"],
        st["field_refused_max_age_ms"],
    ) == (
        1,
        {"stale": 1},
        922,
    )
    assert _issues(board, sb.BLOCK) == []


def test_field_refused_for_a_non_stale_reason_blocks(state: Path, cfg: sb.BoardConfig):
    _append_field_refused(state, {"absent_from_payload": ["close_x100"]}, 100)
    blocks = _issues(_board(replace(cfg, stale_refusal_ratio_max=0.5), D1022), sb.BLOCK)
    assert blocks == [
        "long-20261022: stale 이 아닌 필드 거절: A05611:1m:20261022T151200+0900 absent_from_payload"
    ]


def test_a_store_of_another_shape_is_reported_not_crashed(
    state: Path, cfg: sb.BoardConfig
):
    conn = sqlite3.connect(state / LEAVES["long-A05611"] / "evidence.sqlite3")
    conn.execute("PRAGMA user_version=99")
    conn.close()
    board = _board(cfg, D1022)
    assert "error" in _session(board, "long-20261022")["store"]
    assert any(
        "런타임 저장소 상태 모름" in b and "user_version=99" in b
        for b in _issues(board, sb.BLOCK)
    )
    assert "저장소: 상태 모름" in sb.render_text(board)


def test_no_tenant_session_on_the_day_is_flagged(cfg: sb.BoardConfig):
    board = _board(cfg, dt.date(2026, 10, 21))
    assert board["tenant_sessions"] == []
    assert "tenant: 2026-10-21 CP-3 tenant 세션 디렉터리 없음" in _issues(
        board, sb.WARN
    )


def _tree_digest(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_the_board_writes_nothing(tmp_path: Path, state: Path, cfg: sb.BoardConfig):
    proc = _fake_proc(tmp_path, state)
    before = _tree_digest(state)
    for day in (D1015, D1022, D1023):
        sb.render_text(_board(cfg, day, today=D1023, proc=proc))
    assert _tree_digest(state) == before


def test_text_rendering_carries_every_section(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    proc = _fake_proc(tmp_path, state)
    text = sb.render_text(_board(cfg, D1023, today=D1023, proc=proc))
    for needle in (
        "■ CP-3 tenant 세션",
        "long-20261023  LONG A05611  [RUNNING]",
        "code_digest 1552b215f1ed = release.yaml",
        "VENUE_BAND_OBSERVED OBSERVED 20261023",
        "VENUE_BAND_OBSERVED 0행 (이 트리는 band 를 끔)",
        "지연(as_of−분마감) p50",
        "■ 상주 paper",
        "■ 최근 세션(날짜별)",
        "■ 막힌 것 / 확인할 것",
    ):
        assert needle in text, needle
    assert "0000000000" not in text


def test_sts_tos_status_exit_code_and_json(state: Path):
    from cli.main import cli

    runner = CliRunner()
    blocked = runner.invoke(
        cli, ["tos", "status", "--state-dir", str(state), "--date", "2026-10-15"]
    )
    assert blocked.exit_code == 1, blocked.output
    assert "판정: 막힘 있음" in blocked.output
    as_json = runner.invoke(
        cli,
        ["tos", "status", "--state-dir", str(state), "--date", "2026-10-15", "--json"],
    )
    doc = json.loads(as_json.output)
    assert doc["date"] == "2026-10-15"
    assert doc["tenant_sessions"][0]["name"] == "long-20261015"


def _append_band_refused(state: Path, reason: str) -> int:
    """런타임 ``band_journal._refuse`` 의 행 모양 그대로 — trading_date 가 없다."""
    db = state / LEAVES["long-A05611"] / "evidence.sqlite3"
    conn = sqlite3.connect(db)
    seq = conn.execute("SELECT max(seq) FROM entries").fetchone()[0] + 1
    payload = {
        "outcome": "REFUSED",
        "instrument": "A05611",
        "reason": reason,
        "detail": "x",
    }
    conn.execute(
        "INSERT INTO entries (seq, segment_id, kind, record_class, runtime_identity_json,"
        " payload_json, entry_digest, chain_digest, key_generation, appended_at_monotonic_ns)"
        " VALUES (?, NULL, ?, ?, NULL, ?, 'x', 'x', 0, 0)",
        (
            seq,
            sb.BAND_OBSERVED_KIND,
            sb.BAND_OBSERVED_KIND,
            json.dumps({"masked_keys": [], "payload": payload}),
        ),
    )
    conn.commit()
    conn.close()
    return seq


def test_b1_band_refused_later_in_the_session_blocks(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    seq = _append_band_refused(state, "journal_empty")
    proc = _fake_proc(tmp_path, state)
    board = _board(cfg, D1023, today=D1023, proc=proc)
    bands = _session(board, "long-20261023")["store"]["band_observed"]
    assert [(b["outcome"], b["reason"]) for b in bands] == [
        ("OBSERVED", None),
        ("REFUSED", "journal_empty"),
    ]
    assert (
        f"long-20261023: VENUE_BAND_OBSERVED REFUSED seq {seq} reason=journal_empty detail=x"
        in _issues(board, sb.BLOCK)
    )
    assert "VENUE_BAND_OBSERVED REFUSED reason=journal_empty" in sb.render_text(board)
    assert _session(_board(cfg, D1022), "long-20261022")["store"]["band_observed"] == []


def test_b1_band_row_missing_from_the_boot_segment_warns(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    conn = sqlite3.connect(state / LEAVES["long-A05611"] / "evidence.sqlite3")
    for (name,) in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger'"
    ).fetchall():
        conn.execute(f'DROP TRIGGER "{name}"')
    conn.execute("DELETE FROM entries WHERE kind = ?", (sb.BAND_OBSERVED_KIND,))
    conn.commit()
    conn.close()
    board = _board(cfg, D1023, today=D1023, proc=_fake_proc(tmp_path, state))
    assert "long-20261023: band 를 선언한 트리인데 이 부팅 구간에 VENUE_BAND_OBSERVED 행 없음" in _issues(
        board, sb.WARN
    )


def test_b2_booted_session_without_a_data_leaf_line_is_unknown_not_pre_boot(
    state: Path, cfg: sb.BoardConfig
):
    log = state / "cp3-sessions/long-20261022/session.log"
    log.write_text(
        "\n".join(
            ln for ln in log.read_text().splitlines() if " · data leaf " not in ln
        )
        + "\n"
    )
    board = _board(cfg, D1022)
    blocks = _issues(board, sb.BLOCK)
    assert any(
        b.startswith("long-20261022: 런타임 저장소 상태 모름 — session.log 에")
        for b in blocks
    )
    text = sb.render_text(board)
    assert "부팅 전이라 읽지 않음" not in text
    assert "저장소: 상태 모름" in text


def test_n1_missing_boot_snapshot_is_raised(state: Path, cfg: sb.BoardConfig):
    (state / "cp3-sessions/long-20261022/producer/boot-journal-snapshot.json").unlink()
    warns = _issues(_board(cfg, D1022), sb.WARN)
    assert any(
        "부팅 스냅샷을 읽지 못해 pre-boot 봉을 빼지 않고 셌다" in w for w in warns
    )


def test_n2_an_unreadable_bar_id_is_refused_not_dropped(
    state: Path, cfg: sb.BoardConfig
):
    conn = sqlite3.connect(state / LEAVES["long-A05611"] / "marketfeed.sqlite3")
    snap = conn.execute(
        "SELECT snapshot_id FROM preimages WHERE raw_event_id LIKE '%20261022T1512%'"
    ).fetchone()[0]
    conn.execute(
        "UPDATE preimages SET raw_event_id = 'A05611:1m:garbage' WHERE snapshot_id = ?",
        (snap,),
    )
    conn.commit()
    conn.close()
    blocks = _issues(_board(cfg, D1022), sb.BLOCK)
    assert any("세션 범위 거부" in b and "A05611:1m:garbage" in b for b in blocks)


def test_n3_missing_expected_code_digest_after_boot_warns(
    state: Path, cfg: sb.BoardConfig
):
    (state / "cp3-sessions/long-20261022/config/release.yaml").unlink()
    assert (
        "long-20261022: release.yaml 의 expected_code_digest 를 찾지 못해 code_digest 를"
        " 대조하지 않았다" in _issues(_board(cfg, D1022), sb.WARN)
    )


def test_n5_history_days_one_is_only_the_day(cfg: sb.BoardConfig):
    board = _board(replace(cfg, history_days=1), D1023)
    assert [(h["day"], h["label"]) for h in board["history"]] == [
        ("20261023", "long"),
        ("20261023", "short"),
    ]
    two = _board(replace(cfg, history_days=2), D1023)
    assert [h["day"] for h in two["history"]] == ["20261022", "20261023", "20261023"]


SCHEDULER_SRC = (
    Path(__file__).resolve().parents[2]
    / "tos/runtime/src/tos_runtime/marketfeed/scheduler.py"
)


def _overrun_payload(pass_ms: int, tick_ms: int) -> dict:
    """런타임 ``TickScheduler._record_pass_overrun`` 의 행 모양 그대로(#949)."""
    return {
        "instrument": "A05611",
        "budget_ms": 500,
        "pass_ms": pass_ms,
        "tick_ms": tick_ms,
        "after_pass_ms": pass_ms - tick_ms,
        "poll_interval_ms": 400,
        "pass_allowance_ms": 100,
    }


def _insert(db: Path, rows: list[tuple[int, str, dict]]) -> None:
    conn = sqlite3.connect(db)
    for seq, kind, payload in rows:
        conn.execute(
            "INSERT INTO entries (seq, segment_id, kind, record_class, runtime_identity_json,"
            " payload_json, entry_digest, chain_digest, key_generation, appended_at_monotonic_ns)"
            " VALUES (?, NULL, ?, ?, NULL, ?, 'x', 'x', 0, 0)",
            (seq, kind, kind, json.dumps({"masked_keys": [], "payload": payload})),
        )
    conn.commit()
    conn.close()


def _append_overrun(state: Path, leaf: str, seq: int, pass_ms: int, tick_ms: int = 50):
    _insert(
        state / LEAVES[leaf] / "evidence.sqlite3",
        [(seq, sb.PASS_OVERRUN_KIND, _overrun_payload(pass_ms, tick_ms))],
    )


def test_overrun_kind_mirrors_the_runtime_constant():
    assert (
        f'_MARKETFEED_PASS_OVERRUN_KIND = "{sb.PASS_OVERRUN_KIND}"'
        in SCHEDULER_SRC.read_text(encoding="utf-8")
    )


def test_overrun_zero_rows_shows_zero_and_raises_nothing(cfg: sb.BoardConfig):
    board = _board(cfg, D1022)
    st = _session(board, "long-20261022")["store"]
    assert st["pass_overrun"] == {"rows": 0, "worst": None}
    assert not [i for i in _issues(board) if sb.PASS_OVERRUN_KIND in i]
    assert f"    {sb.PASS_OVERRUN_KIND} 0행" in sb.render_text(board)


def test_overrun_rows_are_counted_per_tree(state: Path, cfg: sb.BoardConfig):
    _append_overrun(state, "long-A05611", 120001, 640, tick_ms=120)
    _append_overrun(state, "long-A05611", 120002, 910, tick_ms=150)
    _append_overrun(state, "short-A05611", 17000, 700, tick_ms=90)
    board = _board(cfg, D1023)
    long_ = _session(board, "long-20261023")["store"]["pass_overrun"]
    short = _session(board, "short-20261023")["store"]["pass_overrun"]
    assert long_ == {
        "rows": 2,
        "worst": {
            "seq": 120002,
            "pass_ms": 910,
            "budget_ms": 500,
            "tick_ms": 150,
            "after_pass_ms": 760,
        },
    }
    assert (short["rows"], short["worst"]["pass_ms"]) == (1, 700)
    warns = [i for i in _issues(board, sb.WARN) if sb.PASS_OVERRUN_KIND in i]
    assert warns == [
        f"long-20261023: {sb.PASS_OVERRUN_KIND} 2행 — 최악 pass 910ms > 창 500ms"
        " (tick 150ms + post-pass 760ms, seq 120002)",
        f"short-20261023: {sb.PASS_OVERRUN_KIND} 1행 — 최악 pass 700ms > 창 500ms"
        " (tick 90ms + post-pass 610ms, seq 17000)",
    ]
    assert not [i for i in _issues(board, sb.BLOCK) if sb.PASS_OVERRUN_KIND in i]
    text = sb.render_text(board)
    assert f"    {sb.PASS_OVERRUN_KIND} 2행 · 최악 pass 910ms > 창 500ms" in text
    history = {(h["day"], h["label"]): h["overrun"] for h in board["history"]}
    assert (history[("20261023", "long")], history[("20261023", "short")]) == (2, 1)


def test_overrun_rows_of_another_day_are_excluded_at_the_boot_boundary(
    state: Path, cfg: sb.BoardConfig
):
    _append_overrun(state, "long-A05611", 113575, 600)
    _append_overrun(state, "long-A05611", 113577, 800)
    on_1022 = _session(_board(cfg, D1022), "long-20261022")["store"]["pass_overrun"]
    on_1023 = _session(_board(cfg, D1023), "long-20261023")["store"]["pass_overrun"]
    assert (on_1022["rows"], on_1022["worst"]["seq"]) == (1, 113575)
    assert (on_1023["rows"], on_1023["worst"]["seq"]) == (1, 113577)
    assert _session(_board(cfg, D1023), "short-20261023")["store"]["pass_overrun"] == {
        "rows": 0,
        "worst": None,
    }


def test_paper_overrun_is_scoped_to_its_session(state: Path, cfg: sb.BoardConfig):
    boot = {"x": 1}
    _insert(
        state / PAPER_LEAF / "evidence.sqlite3",
        [
            (
                479100,
                sb.PASS_OVERRUN_KIND,
                _overrun_payload(999, 10),
            ),
            (479140, sb.BOOT_KIND, boot),
            (479150, sb.PASS_OVERRUN_KIND, _overrun_payload(620, 10)),
            (479160, sb.PASS_OVERRUN_KIND, _overrun_payload(880, 10)),
            (540130, sb.BOOT_KIND, boot),
            (540200, sb.PASS_OVERRUN_KIND, _overrun_payload(530, 10)),
            (600000, sb.BOOT_KIND, boot),
            (600100, sb.PASS_OVERRUN_KIND, _overrun_payload(990, 10)),
        ],
    )
    p1022 = _board(cfg, D1022)["paper"]["pass_overrun"]
    p1023 = _board(cfg, D1023)["paper"]["pass_overrun"]
    assert (p1022["rows"], p1022["worst"]["pass_ms"]) == (2, 880)
    assert (p1023["rows"], p1023["worst"]["pass_ms"]) == (1, 530)
    board = _board(cfg, D1023)
    assert f"paper: {sb.PASS_OVERRUN_KIND} 1행 — 최악 pass 530ms" in "\n".join(
        _issues(board, sb.WARN)
    )
    assert f"    {sb.PASS_OVERRUN_KIND} 1행 · 최악 pass 530ms" in sb.render_text(board)


def test_paper_without_a_leaf_is_unknown_not_zero(state: Path, cfg: sb.BoardConfig):
    shutil.rmtree(state / PAPER_LEAF)
    board = _board(cfg, D1023)
    po = board["paper"]["pass_overrun"]
    assert "error" in po
    assert f"    {sb.PASS_OVERRUN_KIND}: 읽지 못함" in sb.render_text(board)
    assert any(
        i.startswith(f"paper: {sb.PASS_OVERRUN_KIND}·권한 행을 읽지 못했다")
        for i in _issues(board, sb.WARN)
    )


def test_paper_empty_leaf_is_zero(cfg: sb.BoardConfig):
    assert _board(cfg, D1023)["paper"]["pass_overrun"] == {"rows": 0, "worst": None}


def test_paper_without_a_boot_proof_is_not_given_the_next_sessions_rows(
    state: Path, cfg: sb.BoardConfig
):
    proof = state / "paper-sessions" / "2026-10-22-084508-LONG" / "bootproof.txt"
    lines = proof.read_text(encoding="utf-8").splitlines()
    lines[0] = "boot proof: MISSING · genesis=False · rev 0cc899617f5b · A05611"
    proof.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _insert(
        state / PAPER_LEAF / "evidence.sqlite3",
        [
            (540130, sb.BOOT_KIND, {"x": 1}),
            (540200, sb.PASS_OVERRUN_KIND, _overrun_payload(530, 10)),
            (600000, sb.BOOT_KIND, {"x": 1}),
        ],
    )
    board = _board(cfg, D1022)
    assert board["paper"]["pass_overrun"] is None
    assert (
        f"    {sb.PASS_OVERRUN_KIND}: 잎·기준 seq 를 몰라 보지 못함"
        in sb.render_text(board)
    )
    assert _board(cfg, D1023)["paper"]["pass_overrun"]["rows"] == 1


def test_tenant_overrun_without_a_boot_segment_is_unseen_not_zero(
    state: Path, cfg: sb.BoardConfig
):
    conn = sqlite3.connect(state / LEAVES["short-A05611"] / "evidence.sqlite3")
    conn.execute("DROP TRIGGER entries_no_delete")
    conn.execute("DELETE FROM entries WHERE kind = ?", (sb.BOOT_KIND,))
    conn.commit()
    conn.close()
    _append_overrun(state, "short-A05611", 17000, 700)
    board = _board(cfg, D1023)
    assert _session(board, "short-20261023")["store"]["pass_overrun"] is None
    assert (
        f"    {sb.PASS_OVERRUN_KIND}: 부팅 구간을 정할 수 없어 보지 못함"
        in sb.render_text(board)
    )
    history = {(h["day"], h["label"]): h["overrun"] for h in board["history"]}
    assert history[("20261023", "short")] is None


HEARTBEAT_SRC = (
    Path(__file__).resolve().parents[2]
    / "tos/runtime/src/tos_runtime/compose/_authority_heartbeat.py"
)
STANDING_SRC = (
    Path(__file__).resolve().parents[2]
    / "tos/runtime/src/tos_runtime/authority/standing.py"
)
ZERO_AUTHORITY = {
    "witness_lost": 0,
    "witness_lost_mid_session": 0,
    "witness_lost_mid_session_seqs": [],
    "witness_lost_before_first_tick": 0,
    "witness_lost_before_first_tick_seqs": [],
    "standing": {"bound": 0, "consumed": 0, "refused": 0, "not_covered": 0},
    "standing_consumed_by_action": {},
    "standing_refused_by_reason": {},
    "standing_not_covered_by_reason": {},
}


def _lost():
    return (
        sb.AUTHORITY_WITNESS_LOST_KIND,
        {"witness_source": "rcl", "within_containment_bound": False},
    )


def _standing(key: str, **payload):
    return (sb.STANDING_APPROVAL_KINDS[key], payload)


def _append_rows(state: Path, leaf: str, rows: list[tuple[int, tuple[str, dict]]]):
    _insert(
        state / LEAVES[leaf] / "evidence.sqlite3",
        [(seq, kind, payload) for seq, (kind, payload) in rows],
    )


def test_authority_kinds_mirror_the_runtime_constants():
    heartbeat = HEARTBEAT_SRC.read_text(encoding="utf-8")
    assert (
        f'AUTHORITY_WITNESS_LOST_KIND = "{sb.AUTHORITY_WITNESS_LOST_KIND}"' in heartbeat
    )
    standing = STANDING_SRC.read_text(encoding="utf-8")
    for key, kind in sb.STANDING_APPROVAL_KINDS.items():
        assert f'_EVIDENCE_{key.upper()} = "{kind}"' in standing


def test_authority_zero_rows_shows_zero_and_raises_nothing(cfg: sb.BoardConfig):
    board = _board(cfg, D1022)
    assert _session(board, "long-20261022")["store"]["authority"] == ZERO_AUTHORITY
    assert board["paper"]["authority"] == ZERO_AUTHORITY
    assert not [i for i in _issues(board) if "AUTHORITY" in i or "APPROVAL" in i]
    assert (
        f"    {sb.AUTHORITY_WITNESS_LOST_KIND} 0행 (장중 0) · standing 승인 BOUND 0 · CONSUMED 0"
        " · REFUSED 0 · NOT_COVERED 0"
    ) in sb.render_text(board)


def test_authority_rows_are_counted_per_tree_and_mid_session_loss_blocks(
    state: Path, cfg: sb.BoardConfig
):
    _append_rows(
        state,
        "long-A05611",
        [
            (120010, _standing("bound", artifact_digest="d")),
            (120011, _standing("consumed", action="ENTER", slot="s1")),
            (120012, _standing("consumed", action="ENTER", slot="s2")),
            (120013, _standing("consumed", action="EXIT", slot="s1")),
            (
                120014,
                _standing("refused", reason="digest_changed_since_bound", detail="x"),
            ),
            (120015, _standing("not_covered", reason="uses_exhausted:ENTER")),
            (120016, _lost()),
        ],
    )
    _append_rows(state, "short-A05611", [(17010, _lost()), (17011, _lost())])
    board = _board(cfg, D1023)
    long_ = _session(board, "long-20261023")["store"]["authority"]
    short = _session(board, "short-20261023")["store"]["authority"]
    assert long_ == {
        "witness_lost": 1,
        "witness_lost_mid_session": 1,
        "witness_lost_mid_session_seqs": [120016],
        "witness_lost_before_first_tick": 0,
        "witness_lost_before_first_tick_seqs": [],
        "standing": {"bound": 1, "consumed": 3, "refused": 1, "not_covered": 1},
        "standing_consumed_by_action": {"ENTER": 2, "EXIT": 1},
        "standing_refused_by_reason": {"digest_changed_since_bound": 1},
        "standing_not_covered_by_reason": {"uses_exhausted:ENTER": 1},
    }
    assert short == ZERO_AUTHORITY | {
        "witness_lost": 2,
        "witness_lost_mid_session": 2,
        "witness_lost_mid_session_seqs": [17010, 17011],
    }
    warns = [i for i in _issues(board, sb.WARN) if "AUTHORITY" in i or "APPROVAL" in i]
    assert warns == [
        "long-20261023: APPROVAL_STANDING_REFUSED 1행 (digest_changed_since_bound 1)",
        "long-20261023: APPROVAL_STANDING_NOT_COVERED 1행 (uses_exhausted:ENTER 1)",
    ]
    tail = (
        "; 첫 틱 뒤 또는 송신 봉인 뒤)"
        " — 이후 송신은 재부팅 전까지 거절된다(fail-closed)"
    )
    assert [i for i in _issues(board, sb.BLOCK) if "AUTHORITY" in i] == [
        f"long-20261023: {sb.AUTHORITY_WITNESS_LOST_KIND} 장중 1행 (seq 120016{tail}",
        f"short-20261023: {sb.AUTHORITY_WITNESS_LOST_KIND} 장중 2행 (seq 17010,17011{tail}",
    ]
    text = sb.render_text(board)
    assert (
        f"    {sb.AUTHORITY_WITNESS_LOST_KIND} 1행 (장중 1) · standing 승인 BOUND 1"
        " · CONSUMED 3 (ENTER 2 · EXIT 1) · REFUSED 1 (digest_changed_since_bound 1)"
        " · NOT_COVERED 1 (uses_exhausted:ENTER 1)"
    ) in text
    history = {(h["day"], h["label"]): h["witness_lost"] for h in board["history"]}
    assert (history[("20261023", "long")], history[("20261023", "short")]) == (1, 2)


def test_authority_rows_of_another_day_are_excluded_at_the_boot_boundary(
    state: Path, cfg: sb.BoardConfig
):
    _append_rows(
        state,
        "long-A05611",
        [(113575, _lost()), (113577, _standing("consumed", action="ENTER"))],
    )
    on_1022 = _session(_board(cfg, D1022), "long-20261022")["store"]["authority"]
    on_1023 = _session(_board(cfg, D1023), "long-20261023")["store"]["authority"]
    assert (on_1022["witness_lost"], on_1022["standing"]["consumed"]) == (1, 0)
    assert (on_1023["witness_lost"], on_1023["standing"]["consumed"]) == (0, 1)


def test_tenant_authority_without_a_boot_segment_is_unseen_not_zero(
    state: Path, cfg: sb.BoardConfig
):
    conn = sqlite3.connect(state / LEAVES["short-A05611"] / "evidence.sqlite3")
    conn.execute("DROP TRIGGER entries_no_delete")
    conn.execute("DELETE FROM entries WHERE kind = ?", (sb.BOOT_KIND,))
    conn.commit()
    conn.close()
    _append_rows(state, "short-A05611", [(17010, _lost())])
    board = _board(cfg, D1023)
    assert _session(board, "short-20261023")["store"]["authority"] is None
    assert "    권한 행: 부팅 구간을 정할 수 없어 보지 못함" in sb.render_text(board)
    history = {(h["day"], h["label"]): h["witness_lost"] for h in board["history"]}
    assert history[("20261023", "short")] is None


def test_paper_authority_is_scoped_to_its_session(state: Path, cfg: sb.BoardConfig):
    boot = {"x": 1}
    kind_lost, p_lost = _lost()
    _insert(
        state / PAPER_LEAF / "evidence.sqlite3",
        [
            (479100, kind_lost, p_lost),
            (479140, sb.BOOT_KIND, boot),
            (479150, kind_lost, p_lost),
            (540130, sb.BOOT_KIND, boot),
            (540140, *_standing("not_covered", reason="unbounded")),
            (600000, sb.BOOT_KIND, boot),
            (600100, kind_lost, p_lost),
        ],
    )
    p1022 = _board(cfg, D1022)["paper"]["authority"]
    board = _board(cfg, D1023)
    p1023 = board["paper"]["authority"]
    assert (p1022["witness_lost"], p1022["standing"]["not_covered"]) == (1, 0)
    assert (p1023["witness_lost"], p1023["standing"]["not_covered"]) == (0, 1)
    assert "paper: APPROVAL_STANDING_NOT_COVERED 1행 (unbounded 1)" in _issues(
        board, sb.WARN
    )


def test_paper_authority_without_a_boot_proof_is_unseen(
    state: Path, cfg: sb.BoardConfig
):
    proof = state / "paper-sessions" / "2026-10-22-084508-LONG" / "bootproof.txt"
    lines = proof.read_text(encoding="utf-8").splitlines()
    lines[0] = "boot proof: MISSING · genesis=False · rev 0cc899617f5b · A05611"
    proof.write_text("\n".join(lines) + "\n", encoding="utf-8")
    board = _board(cfg, D1022)
    assert board["paper"]["authority"] is None
    assert "    권한 행: 잎·기준 seq 를 몰라 보지 못함" in sb.render_text(board)


def test_a_pre_open_loss_before_the_first_tick_does_not_block(
    state: Path, cfg: sb.BoardConfig
):
    _append_rows(state, "long-A05611", [(113580, _lost())])
    board = _board(cfg, D1023)
    auth = _session(board, "long-20261023")["store"]["authority"]
    assert (auth["witness_lost"], auth["witness_lost_mid_session"]) == (1, 0)
    assert not [i for i in _issues(board) if sb.AUTHORITY_WITNESS_LOST_KIND in i]
    assert f"    {sb.AUTHORITY_WITNESS_LOST_KIND} 1행 (장중 0)" in sb.render_text(board)
    history = {(h["day"], h["label"]): h for h in board["history"]}
    assert (
        history[("20261023", "long")]["witness_lost"],
        history[("20261023", "long")]["witness_lost_mid_session"],
    ) == (1, 0)


def test_stock_mock_loss_at_1030_after_ticks_is_mid_session():
    auth = sb.authority_summary(
        [(50000, sb.AUTHORITY_WITNESS_LOST_KIND, {})],
        first_tick_seq=1000,
        first_send_seq=None,
    )
    assert (
        auth["witness_lost_mid_session"],
        auth["witness_lost_mid_session_seqs"],
    ) == (
        1,
        [50000],
    )
    assert [lv for lv, _ in sb._authority_issues(auth)] == [sb.BLOCK]


def test_a_loss_after_a_send_sealed_blocks_even_before_the_first_tick(
    state: Path, cfg: sb.BoardConfig
):
    _append_rows(
        state,
        "long-A05611",
        [(113578, (sb.SEND_SEALED_KIND, {"x": 1})), (113580, _lost())],
    )
    board = _board(cfg, D1023)
    auth = _session(board, "long-20261023")["store"]["authority"]
    assert auth["witness_lost_mid_session_seqs"] == [113580]
    assert any(
        i.startswith(f"long-20261023: {sb.AUTHORITY_WITNESS_LOST_KIND} 장중 1행")
        for i in _issues(board, sb.BLOCK)
    )


def test_a_loss_before_any_tick_warns_but_does_not_block(state: Path):
    _insert(
        state / PAPER_LEAF / "evidence.sqlite3",
        [(540130, sb.BOOT_KIND, {"x": 1}), (540140, *_lost())],
    )
    cfg = replace(sb.load_config(), state_dir=state)
    board = _board(cfg, D1023)
    auth = board["paper"]["authority"]
    assert (
        auth["witness_lost_mid_session"],
        auth["witness_lost_before_first_tick_seqs"],
    ) == (0, [540140])
    assert not [
        i for i in _issues(board, sb.BLOCK) if sb.AUTHORITY_WITNESS_LOST_KIND in i
    ]
    assert (
        f"paper: {sb.AUTHORITY_WITNESS_LOST_KIND} 첫 틱 전 상실 1행 (seq 540140)"
        in "\n".join(_issues(board, sb.WARN))
    )
    assert (
        f"    {sb.AUTHORITY_WITNESS_LOST_KIND} 1행 (장중 0 · 첫 틱 전 1)"
        in sb.render_text(board)
    )
    no_tick = sb.authority_summary(
        [(5, sb.AUTHORITY_WITNESS_LOST_KIND, {})],
        first_tick_seq=None,
        first_send_seq=None,
    )
    assert (
        no_tick["witness_lost_mid_session"],
        no_tick["witness_lost_before_first_tick"],
    ) == (0, 1)
    assert [lv for lv, _ in sb._authority_issues(no_tick)] == [sb.WARN]


def test_a_loss_after_a_send_sealed_blocks_even_with_no_tick_yet():
    auth = sb.authority_summary(
        [(10, sb.AUTHORITY_WITNESS_LOST_KIND, {})],
        first_tick_seq=None,
        first_send_seq=7,
    )
    assert (
        auth["witness_lost_mid_session"],
        auth["witness_lost_before_first_tick"],
    ) == (1, 0)
    assert [lv for lv, _ in sb._authority_issues(auth)] == [sb.BLOCK]


def test_paper_pre_open_loss_before_its_first_handled_tick_is_quiet(
    state: Path, cfg: sb.BoardConfig
):
    _insert(
        state / PAPER_LEAF / "evidence.sqlite3",
        [
            (540130, sb.BOOT_KIND, {"x": 1}),
            (540140, *_lost()),
            (540150, sb.HANDLING_STARTED_KIND, {"x": 1}),
        ],
    )
    board = _board(cfg, D1023)
    auth = board["paper"]["authority"]
    assert (auth["witness_lost"], auth["witness_lost_mid_session"]) == (1, 0)
    assert not [i for i in _issues(board) if sb.AUTHORITY_WITNESS_LOST_KIND in i]


def test_send_and_handling_kinds_mirror_the_runtime_constants():
    src = (
        Path(__file__).resolve().parents[2]
        / "tos/runtime/src/tos_runtime/riskstate/flow_observation.py"
    ).read_text(encoding="utf-8")
    assert f'_SEND_SEALED_KIND = "{sb.SEND_SEALED_KIND}"' in src
    assert f'_HANDLING_STARTED_KIND = "{sb.HANDLING_STARTED_KIND}"' in src


def _halted_consumed(event_id: str) -> dict:
    """래치에 거부된 결정 틱의 영수증 — 런타임 ``EngineDriver._record_consumed`` 의 모양."""
    return {
        "event_id": event_id,
        "payload_digest": "d",
        "outcome_digest": None,
        "halt_reason": sb.NEW_RISK_HALT_REASON,
        "flow_fingerprint": None,
    }


def _coupling_violation(seq: int, violation: str = "CPL-5") -> tuple[int, str, dict]:
    return (
        seq,
        sb.NEW_RISK_LATCH_KINDS[0],
        {"attempt_id": "attempt-x", "violations": [violation], "composite": {}},
    )


def _halt_cleared(seq: int, latched_seq: int) -> tuple[int, str, dict]:
    """운영자 재무장의 영수증 — 런타임 ``_cli_ops.rearm_and_clear`` 가 쓰는 모양."""
    return (
        seq,
        sb.NEW_RISK_HALT_CLEARED_KIND,
        {
            "latched_evidence_seq": latched_seq,
            "latched_reason": sb.NEW_RISK_HALT_REASON,
            "latched_event_id": "e-latch",
            "operator_attestation_sha256": "0" * 64,
        },
    )


@pytest.mark.parametrize("latch_seq", [131430, 113000], ids=["same-day", "earlier-day"])
def test_a_latched_new_risk_halt_blocks_and_names_the_latching_row(
    state: Path, cfg: sb.BoardConfig, latch_seq: int
):
    """래치는 재부팅을 넘어 살아남으므로 앞날(113000 — 10-22 구간)에 걸린 잎도 막힘이다."""
    _insert(
        state / LEAVES["long-A05611"] / "evidence.sqlite3",
        [
            _coupling_violation(latch_seq),
            (131440, sb.EVENT_CONSUMED_KIND, _halted_consumed("e1")),
            (131441, sb.EVENT_CONSUMED_KIND, _halted_consumed("e2")),
        ],
    )
    board = _board(cfg, D1023)
    assert _session(board, "long-20261023")["store"]["new_risk_halt"] == {
        "halted_ticks": 2,
        "latched_kind": sb.NEW_RISK_LATCH_KINDS[0],
        "latched_seq": latch_seq,
        "violations": ["CPL-5"],
    }
    assert [lv for lv, _ in _halt_issues_on(board, "long-20261023")] == [sb.BLOCK]


def test_a_violation_row_without_a_halted_tick_is_not_a_block(
    state: Path, cfg: sb.BoardConfig
):
    """세는 것은 거부된 틱이다 — 운영자가 재무장한 뒤에도 위반 행은 잎에 남아 있다."""
    _insert(
        state / LEAVES["long-A05611"] / "evidence.sqlite3",
        [_coupling_violation(131430)],
    )
    board = _board(cfg, D1023)
    assert _session(board, "long-20261023")["store"]["new_risk_halt"] is None
    assert _halt_issues_on(board, "long-20261023") == []


def test_a_rearm_in_the_same_boot_stops_counting_the_ticks_it_cleared(
    state: Path, cfg: sb.BoardConfig
):
    """재무장 영수증 뒤에 거부된 틱이 없으면 그 부팅은 더 이상 막힘이 아니다."""
    _insert(
        state / LEAVES["long-A05611"] / "evidence.sqlite3",
        [
            _coupling_violation(131430),
            (131440, sb.EVENT_CONSUMED_KIND, _halted_consumed("e1")),
            (131441, sb.EVENT_CONSUMED_KIND, _halted_consumed("e2")),
            _halt_cleared(131450, 131430),
        ],
    )
    board = _board(cfg, D1023)
    assert _session(board, "long-20261023")["store"]["new_risk_halt"] is None
    assert _halt_issues_on(board, "long-20261023") == []


def test_a_second_violation_under_a_live_latch_still_names_the_first_row(
    state: Path, cfg: sb.BoardConfig
):
    """래치가 걸린 채 난 위반 행은 래치를 바꾸지 못한다 — `record_new_risk_halt` 가 INSERT OR IGNORE 다."""
    _insert(
        state / LEAVES["long-A05611"] / "evidence.sqlite3",
        [
            _coupling_violation(131430, "CPL-5"),
            (131440, sb.EVENT_CONSUMED_KIND, _halted_consumed("e1")),
            _coupling_violation(131460, "CPL-9"),
            (131470, sb.EVENT_CONSUMED_KIND, _halted_consumed("e2")),
        ],
    )
    board = _board(cfg, D1023)
    assert _session(board, "long-20261023")["store"]["new_risk_halt"] == {
        "halted_ticks": 2,
        "latched_kind": sb.NEW_RISK_LATCH_KINDS[0],
        "latched_seq": 131430,
        "violations": ["CPL-5"],
    }
    assert [lv for lv, _ in _halt_issues_on(board, "long-20261023")] == [sb.BLOCK]


def test_a_relatched_halt_names_the_latch_nearest_the_last_refused_tick(
    state: Path, cfg: sb.BoardConfig
):
    """풀렸다가 다시 걸리면 센 틱도 고른 래치 행도 해제 뒤의 것이다."""
    _insert(
        state / LEAVES["long-A05611"] / "evidence.sqlite3",
        [
            _coupling_violation(131430, "CPL-5"),
            (131440, sb.EVENT_CONSUMED_KIND, _halted_consumed("e1")),
            _halt_cleared(131450, 131430),
            _coupling_violation(131460, "CPL-9"),
            (131470, sb.EVENT_CONSUMED_KIND, _halted_consumed("e2")),
        ],
    )
    board = _board(cfg, D1023)
    assert _session(board, "long-20261023")["store"]["new_risk_halt"] == {
        "halted_ticks": 1,
        "latched_kind": sb.NEW_RISK_LATCH_KINDS[0],
        "latched_seq": 131460,
        "violations": ["CPL-9"],
    }
    assert [lv for lv, _ in _halt_issues_on(board, "long-20261023")] == [sb.BLOCK]


def test_history_label_column_fits_a_two_digit_stock_run():
    row = {
        "day": "20261026",
        "label": "stock-r10",
        "status": "ENDED",
        "run_rc": 0,
        "ticks": 1,
        "stale": 0,
        "other_withheld": 0,
        "band": 0,
        "overrun": 0,
        "witness_lost": 0,
        "witness_lost_mid_session": 0,
        "store_error": None,
        "blocks": 0,
    }
    short = row | {"label": "long"}
    board = {
        "date": "2026-10-26",
        "state_dir": "/x",
        "generated_kst": "t",
        "issues": [],
        "tenant_sessions": [],
        "cron": {},
        "paper": {"live_check": False, "session": None},
        "history": [row, short],
    }
    lines = [
        ln for ln in sb.render_text(board).splitlines() if ln.startswith("  20261026")
    ]
    assert lines[0].index("ENDED") == lines[1].index("ENDED")


def test_history_label_column_fits_a_per_symbol_stock_label():
    """종목별 주식 tenant(운영자 지시 2026-11-19)의 라벨은 고정 10칸을 넘는다."""
    base = {
        "day": "20261124",
        "status": "ENDED",
        "run_rc": 0,
        "ticks": 1,
        "stale": 0,
        "other_withheld": 0,
        "band": 0,
        "overrun": 0,
        "witness_lost": 0,
        "witness_lost_mid_session": 0,
        "store_error": None,
        "blocks": 0,
    }
    rows = [
        base | {"label": label}
        for label in ("long", "stock-r1", "stock-000660-r1", "stock-005380-r10")
    ]
    board = {
        "date": "2026-11-24",
        "state_dir": "/x",
        "generated_kst": "t",
        "issues": [],
        "tenant_sessions": [],
        "cron": {},
        "paper": {"live_check": False, "session": None},
        "history": rows,
    }
    text = sb.render_text(board)
    lines = [ln for ln in text.splitlines() if ln.startswith("  20261124")]
    assert len(lines) == len(rows)
    columns = {ln.index("ENDED") for ln in lines}
    assert len(columns) == 1, lines

    def header_of(labels: tuple[str, ...]) -> str:
        rendered = sb.render_text(
            board | {"history": [base | {"label": label} for label in labels]}
        )
        return next(ln for ln in rendered.splitlines() if "stale 기타" in ln)

    assert header_of(("long",)).index("상태") < header_of(("stock-005380-r10",)).index(
        "상태"
    )


def test_a_mid_session_loss_turns_the_exit_code_to_1(tmp_path: Path, state: Path):
    config = tmp_path / "board.yaml"
    config.write_text(
        sb.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8").replace(
            "stale_refusal_ratio_max: 0.005", "stale_refusal_ratio_max: 0.5"
        ),
        encoding="utf-8",
    )

    def rc() -> int:
        return sb.run(config_path=config, state_dir=str(state), date="2026-10-22")[1]

    assert rc() == 0
    _append_rows(state, "long-A05611", [(60000, _lost())])
    assert rc() == 1


STEP4_HALT_SEQ = 500
GENERIC_STEP4_DETAIL = (
    "no independent approval decision is available for this proposal — UNKNOWN is "
    "restrictive, never an assumed grant"
)


def _append_step4_unknown(
    state: Path, seq: int = STEP4_HALT_SEQ, *, standing: str | None = None
) -> None:
    """런타임 ``engine.sequencer._halt`` 가 4단계에서 쓰는 행 모양 그대로."""
    detail = GENERIC_STEP4_DETAIL
    if standing is not None:
        detail = f"{detail} · {sb.STANDING_DETAIL_MARKER}{standing}"
    _append_rows(
        state,
        "long-A05611",
        [
            (
                seq,
                (
                    "FLOW_HALTED",
                    {
                        "kind": "FLOW_HALTED",
                        "step": sb.INDEPENDENT_APPROVAL_STEP,
                        "halt_reason": sb.STAGE_UNKNOWN_HALT_REASON,
                        "detail": detail,
                        "instrument_key": {
                            "account": "8765432101",
                            "instrument": "A05611",
                        },
                    },
                ),
            )
        ],
    )


def _set_market(state: Path, name: str, market: str) -> None:
    """러너 step 5b 의 market 줄을 세션 로그에 넣는다."""
    path = state / "cp3-sessions" / name / "session.log"
    lines = path.read_text(encoding="utf-8").splitlines()
    ts = lines[0][:19]
    transport = "synthetic" if market == "futures" else "kis-mock"
    at = next(i for i, line in enumerate(lines) if " instrument=" in line)
    lines.insert(
        at, f"{ts} market={market} (tree and producer agree) · transport={transport}"
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_the_market_line_of_a_tenant_session_is_read(state: Path):
    """러너 step 5b 의 ``market=`` 줄 — 트리의 범위를 말하는 유일한 로그 줄이다."""
    _set_market(state, "long-20261015", "futures")
    runner = sb.parse_runner_log(
        (state / "cp3-sessions/long-20261015/session.log").read_text(encoding="utf-8")
    )
    assert runner.market == "futures"
    mid_line_only = sb.parse_runner_log(
        "2026-10-15 15:50:03 === END session-dir=/x instrument=A05611 market=stock"
    )
    assert mid_line_only.market is None


def test_futures_tree_step4_unknown_is_labelled_expected(
    state: Path, cfg: sb.BoardConfig
):
    """선물 트리의 4단계 UNKNOWN 은 떼어 이름을 붙이고, 다른 단계는 그대로 둔다."""
    _append_step4_unknown(state)
    _set_market(state, "long-20261015", "futures")
    board = _board(cfg, D1015)
    s = _session(board, "long-20261015")
    assert s["market"] == "futures"
    st = s["store"]
    assert st["flow_halts"] == {"STAGE_DENIED": 1, "STAGE_UNKNOWN": 3}
    assert st["flow_halts_independent_approval_unknown"] == 1
    assert (
        "흐름 정지: STAGE_DENIED 1 · STAGE_UNKNOWN 2"
        f" · {sb.STEP4_UNKNOWN_EXPECTED_LABEL} 1" in sb.render_text(board)
    )
    assert not any(sb.STEP4_UNKNOWN_EXPECTED_LABEL in i for i in _issues(board))


def test_stock_tree_step4_unknown_is_not_labelled_expected(
    state: Path, cfg: sb.BoardConfig
):
    """주식 트리에서는 떼지 않는다 — standing 승인이 덮어야 하는 것이라 예상이 아니다."""
    _append_step4_unknown(state)
    _set_market(state, "long-20261015", "stock")
    board = _board(cfg, D1015)
    s = _session(board, "long-20261015")
    assert s["market"] == "stock"
    assert s["store"]["flow_halts_independent_approval_unknown"] == 1
    text = sb.render_text(board)
    assert "흐름 정지: STAGE_DENIED 1 · STAGE_UNKNOWN 3" in text
    assert sb.STEP4_UNKNOWN_EXPECTED_LABEL not in text


def test_a_session_log_without_a_market_line_is_not_labelled_expected(
    state: Path, cfg: sb.BoardConfig
):
    """market 줄이 없는 옛 세션(~10-23) — 시장을 모르면 「예상」이라 말하지 않는다."""
    _append_step4_unknown(state)
    board = _board(cfg, D1015)
    assert _session(board, "long-20261015")["market"] is None
    text = sb.render_text(board)
    assert "흐름 정지: STAGE_DENIED 1 · STAGE_UNKNOWN 3" in text
    assert sb.STEP4_UNKNOWN_EXPECTED_LABEL not in text


def test_without_a_step4_halt_a_futures_line_is_unchanged(
    state: Path, cfg: sb.BoardConfig
):
    """4단계 정지가 0 이면 선물 트리에서도 이름을 붙이지 않는다(빈 꼬리 금지)."""
    _set_market(state, "long-20261015", "futures")
    board = _board(cfg, D1015)
    st = _session(board, "long-20261015")["store"]
    assert st["flow_halts_independent_approval_unknown"] == 0
    text = sb.render_text(board)
    assert "흐름 정지: STAGE_DENIED 1 · STAGE_UNKNOWN 2" in text
    assert sb.STEP4_UNKNOWN_EXPECTED_LABEL not in text


def _step4_standing_text(
    state: Path, cfg: sb.BoardConfig, *, market: str, standing: str
) -> tuple[dict, str]:
    _append_step4_unknown(state, standing=standing)
    _set_market(state, "long-20261015", market)
    board = _board(cfg, D1015)
    return _session(board, "long-20261015")["store"], sb.render_text(board)


def test_a_stock_step4_unknown_is_broken_down_by_the_standing_reason(
    state: Path, cfg: sb.BoardConfig
):
    """주식 트리의 4단계 UNKNOWN 은 standing 이 낸 거절 사유 그대로 떼어 센다."""
    reason = "open_over_outstanding_reservation"
    st, text = _step4_standing_text(state, cfg, market="stock", standing=reason)
    assert st["flow_halts_independent_approval_standing"] == {reason: 1}
    label = sb.STEP4_UNKNOWN_STANDING_LABEL.format(reason=reason)
    assert f"흐름 정지: STAGE_DENIED 1 · STAGE_UNKNOWN 2 · {label} 1" in text
    assert sb.STEP4_UNKNOWN_EXPECTED_LABEL not in text


def test_another_standing_reason_is_shown_verbatim(state: Path, cfg: sb.BoardConfig):
    """사유 문자열은 그대로 보여 준다 — 하나로 굳은 이름이 아니다."""
    reason = "uses_exhausted:OPEN-LONG-02"
    st, text = _step4_standing_text(state, cfg, market="stock", standing=reason)
    assert st["flow_halts_independent_approval_standing"] == {reason: 1}
    assert f"4단계 승인 없음(standing: {reason}) 1" in text


def test_a_futures_step4_unknown_keeps_its_expected_label(
    state: Path, cfg: sb.BoardConfig
):
    """선물은 그대로다 — detail 이 standing 사유를 실어도 결정 전용 이름을 쓴다."""
    reason = "open_over_outstanding_reservation"
    _, text = _step4_standing_text(state, cfg, market="futures", standing=reason)
    assert (
        "흐름 정지: STAGE_DENIED 1 · STAGE_UNKNOWN 2"
        f" · {sb.STEP4_UNKNOWN_EXPECTED_LABEL} 1" in text
    )
    assert f"standing: {reason})" not in text


D1012 = dt.date(2026, 10, 12)
STREAK_CLEAN_DAYS = (
    dt.date(2026, 10, 12),
    dt.date(2026, 10, 8),
    dt.date(2026, 10, 7),
    dt.date(2026, 10, 6),
    dt.date(2026, 10, 2),
)


STREAK_TREE_ID = "cp3-setup-d-long"
STREAK_INSTRUMENT = "A00001"


def _streak_leaf(
    state: Path,
    days: Sequence[dt.date],
    *,
    name: str = STREAK_INSTRUMENT,
    bars: Sequence[journal.Bar] = (),
) -> Path:
    """그 트리의 잎 하나 — 날마다 결정 봉 한 개, 그리고 덧붙일 봉들."""
    return journal.write_leaf(
        state / f"{STREAK_TREE_ID}-data" / name,
        name,
        [journal.Bar(f"{day:%Y%m%d}", "0900") for day in days] + list(bars),
    )


def _mk_session(
    state: Path,
    label: str,
    day: dt.date,
    *,
    run_rc: int | None = 0,
    booted: bool = True,
    leaf: Path | None = None,
) -> Path:
    """세션 디렉터리 하나 — 러너 로그 중 판정이 읽는 줄만."""
    path = state / "cp3-sessions" / f"{label}-{day:%Y%m%d}"
    path.mkdir(parents=True)
    lines = [f"{day} 08:38:01 checkout ok: … repo_commit=deadbeef"]
    if leaf is not None:
        lines.append(
            f"{day} 08:44:00 instrument={STREAK_INSTRUMENT} · data leaf {leaf}"
        )
    lines.append(
        f"{day} 08:44:30 === RENDER tree={STREAK_TREE_ID} direction=LONG out=/synthetic"
    )
    if booted:
        lines.append(f"{day} 08:45:00 === BOOT runtime")
    if run_rc is not None:
        lines += [
            f"{day} 15:50:01 === END run rc={run_rc}",
            f"{day} 15:50:01 === END producer rc=0",
        ]
    (path / "session.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def streak_state(tmp_path: Path) -> Path:
    """깨끗한 다섯 거래일(휴장·주말을 두 번 건너뛴다)만 있는 상태 루트."""
    state = tmp_path / "streak"
    (state / "cp3-sessions").mkdir(parents=True)
    leaf = _streak_leaf(state, STREAK_CLEAN_DAYS)
    for day in STREAK_CLEAN_DAYS:
        _mk_session(state, "long", day, leaf=leaf)
    return state


@pytest.fixture
def streak_cfg(streak_state: Path) -> sb.BoardConfig:
    return replace(sb.load_config(), state_dir=streak_state)


def _streak(board: dict, label: str) -> dict:
    return next(t for t in board["clean_streak"] if t["label"] == label)


def test_committed_clean_day_config_is_the_relaxed_target():
    """2026-11-11 완화: 목표 5 · 창 40 · LONG 만 센다(SHORT 는 운영자가 켠 추가 트리)."""
    scfg = sb.load_config().clean_streak
    assert scfg.target_days == 5
    assert scfg.window_days == 40
    assert scfg.clean_run_rcs == frozenset({0})
    assert [t.label for t in scfg.trees] == ["long"]
    shipped = yaml.safe_load(sb.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    assert "calendar_covered_years" not in shipped["clean_streak"]
    assert not hasattr(scfg, "calendar_covered_years")
    for tree in scfg.trees:
        assert tree.calendar_yaml.exists(), tree.calendar_yaml
        holidays = sb.load_tree_calendar(tree.calendar_yaml).holidays
        for closed in (dt.date(2026, 12, 25), dt.date(2026, 12, 31)):
            assert closed in holidays
            assert sd.is_trading_day(closed, holidays) is False


@pytest.mark.parametrize(
    "mutate, needle",
    [
        ({"window_days": 3}, "window_days=3"),
        ({"trees": []}, "trees 가 비었다"),
        ({"clean_run_rcs": []}, "clean_run_rcs 가 비었다"),
        ({"target_days": 0}, "target_days=0"),
        (
            {"trees": [{"label": "long"}]},
            "trees[0] 에 calendar_yaml 이 없다",
        ),
        (
            {
                "trees": [
                    {"label": "long", "calendar_yaml": "a.yaml"},
                    {"label": "long", "calendar_yaml": "b.yaml"},
                ]
            },
            "label 이 겹친다",
        ),
    ],
)
def test_streak_config_bad_shapes_are_refused(
    mutate: dict, needle: str, tmp_path: Path
):
    raw = {
        "target_days": 5,
        "window_days": 40,
        "clean_run_rcs": [0],
        "trees": [{"label": "long", "calendar_yaml": "a.yaml"}],
    }
    raw.update(mutate)
    with pytest.raises(ValueError, match=re.escape(needle)):
        sb.load_streak_config(raw, path=tmp_path / "c.yaml")


def test_clean_days_cross_a_weekend_and_a_holiday(streak_cfg: sb.BoardConfig):
    """비거래일은 세지도 깨지도 않는다 — 실제 KRX 캘린더로."""
    board = _board(streak_cfg, D1012)
    long = _streak(board, "long")
    assert (long["days"], long["start"], long["met"]) == (5, "2026-10-02", True)
    assert (long["broke_on"], long["broke_reason"]) == (None, None)
    assert long["pending"] is None and long["error"] is None
    assert long["window_start"] == "2026-10-02"
    assert [t["label"] for t in board["clean_streak"]] == ["long"]
    assert "✔ 목표 충족" in sb.render_text(board)


def test_the_clean_days_span_christmas(tmp_path: Path):
    """12-25 휴장도 세지 않고 깨뜨리지도 않는다."""
    state = tmp_path / "december"
    (state / "cp3-sessions").mkdir(parents=True)
    december = (
        dt.date(2026, 12, 30),
        dt.date(2026, 12, 29),
        dt.date(2026, 12, 28),
        dt.date(2026, 12, 24),
        dt.date(2026, 12, 23),
    )
    leaf = _streak_leaf(state, december)
    for day in december:
        _mk_session(state, "long", day, leaf=leaf)
    cfg = replace(sb.load_config(), state_dir=state)
    long = _streak(_board(cfg, dt.date(2026, 12, 30)), "long")
    assert (long["days"], long["start"], long["met"]) == (5, "2026-12-23", True)
    assert (long["broke_on"], long["broke_reason"]) == (None, None)


def test_a_clean_day_a_lost_day_and_a_clean_day_count_two(tmp_path: Path):
    """**완화의 핵심.** 깨진 하루가 앞의 기록을 지우지 않는다."""
    state = tmp_path / "cumulative"
    (state / "cp3-sessions").mkdir(parents=True)
    days = (dt.date(2026, 10, 12), dt.date(2026, 10, 8), dt.date(2026, 10, 7))
    leaf = _streak_leaf(state, days)
    _mk_session(state, "long", days[0], leaf=leaf)
    _mk_session(state, "long", days[1], run_rc=None, leaf=leaf)
    _mk_session(state, "long", days[2], leaf=leaf)
    cfg = replace(sb.load_config(), state_dir=state)
    long = _streak(_board(cfg, D1012), "long")
    assert (long["days"], long["met"], long["start"]) == (2, False, "2026-10-07")
    assert (long["broke_on"], long["broke_reason"]) == ("2026-10-08", "세션 상태 LOST")


def test_a_trading_day_without_a_session_is_skipped_not_a_reset(
    streak_state: Path, streak_cfg: sb.BoardConfig
):
    """중간의 거래일 하나가 비면 그 하루만 빠진다 — 5 가 4 가 되고 0 이 되지 않는다."""
    shutil.rmtree(streak_state / "cp3-sessions" / "long-20261007")
    board = _board(streak_cfg, D1012)
    long = _streak(board, "long")
    assert (long["days"], long["met"], long["start"]) == (4, False, "2026-10-02")
    assert (long["broke_on"], long["broke_reason"]) == (
        "2026-10-07",
        "세션이 돌지 않았다",
    )
    assert (
        "마지막 깨진 거래일 2026-10-07 — 세션이 돌지 않았다 (누적을 지우지 않는다)"
        in sb.render_text(board)
    )


def test_the_most_recent_broken_day_is_the_one_reported(
    streak_state: Path, streak_cfg: sb.BoardConfig
):
    """깨진 날이 둘이면 **가장 최근** 것을 보고한다(거꾸로 걸어 처음 만나는 날)."""
    for day in ("long-20261008", "long-20261006"):
        shutil.rmtree(streak_state / "cp3-sessions" / day)
    long = _streak(_board(streak_cfg, D1012), "long")
    assert (long["days"], long["broke_on"]) == (3, "2026-10-08")


@pytest.mark.parametrize(
    "run_rc, booted, reason",
    [
        (1, True, "세션 상태 FAILED"),
        (143, True, "런타임 종료 rc=143 (깨끗은 [0])"),
        (None, False, "부팅 전에 끝났다 — 세션 상태 NOT-BOOTED"),
    ],
)
def test_a_session_that_did_not_end_with_a_clean_rc_is_not_counted(
    streak_state: Path,
    streak_cfg: sb.BoardConfig,
    run_rc: int | None,
    booted: bool,
    reason: str,
):
    leaf = streak_state / f"{STREAK_TREE_ID}-data" / STREAK_INSTRUMENT
    shutil.rmtree(streak_state / "cp3-sessions" / "long-20261008")
    _mk_session(
        streak_state,
        "long",
        dt.date(2026, 10, 8),
        run_rc=run_rc,
        booted=booted,
        leaf=leaf,
    )
    long = _streak(_board(streak_cfg, D1012), "long")
    assert (long["days"], long["broke_on"], long["broke_reason"]) == (
        4,
        "2026-10-08",
        reason,
    )


def test_reaching_the_target_stops_the_walk(
    streak_state: Path, streak_cfg: sb.BoardConfig
):
    """목표에 닿으면 더 걷지 않는다 — 그 앞의 깨진 날은 판정하지 않는다."""
    _mk_session(streak_state, "long", dt.date(2026, 10, 1), run_rc=None)
    long = _streak(_board(streak_cfg, D1012), "long")
    assert (long["days"], long["met"], long["broke_on"]) == (5, True, None)
    assert long["window_start"] == "2026-10-02"


def test_the_board_date_is_pending_until_it_settles(
    streak_state: Path, streak_cfg: sb.BoardConfig
):
    """진행 중인 오늘은 깨끗도 아니고 깨짐도 아니다 — 아니면 장중에는 늘 오늘이 깨진 날이 된다."""
    shutil.rmtree(streak_state / "cp3-sessions" / "long-20261012")
    _mk_session(streak_state, "long", D1012, run_rc=None, booted=False)
    long = _streak(_board(streak_cfg, D1012, today=D1012), "long")
    assert (long["days"], long["start"]) == (4, "2026-10-02")
    assert long["pending"] == "세션 NOT-BOOTED"
    assert long["broke_on"] == "2026-10-01"


def test_only_the_days_inside_the_window_are_counted(
    streak_state: Path, tmp_path: Path
):
    """창 밖의 깨끗한 날은 세지 않는다 — 누적은 «최근 N 달력일» 안의 수다."""
    _mk_session(streak_state, "long", dt.date(2026, 10, 1))
    config = tmp_path / "board.yaml"
    config.write_text(
        sb.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
        .replace("window_days: 40", "window_days: 11")
        .replace("target_days: 5", "target_days: 6"),
        encoding="utf-8",
    )
    cfg = replace(sb.load_config(config), state_dir=streak_state)
    board = _board(cfg, D1012)
    long = _streak(board, "long")
    assert (long["days"], long["met"], long["window_start"]) == (5, False, "2026-10-02")
    assert (long["broke_on"], long["error"]) == (None, None)
    assert "센 창 2026-10-02 ~ 2026-10-12" in sb.render_text(board)


def test_a_calendar_that_cannot_be_read_is_a_warning_not_a_guess(
    streak_state: Path, tmp_path: Path
):
    """거래일을 모르면 세지 않고 그 사실을 올린다 — 「주말 빼고 다 거래일」로 추측하지 않는다."""
    config = tmp_path / "board.yaml"
    config.write_text(
        sb.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8").replace(
            "config/tos_runtime/cp3-setup-d-long/calendar.yaml",
            str(tmp_path / "gone.yaml"),
        ),
        encoding="utf-8",
    )
    cfg = replace(sb.load_config(config), state_dir=streak_state)
    board = _board(cfg, D1012)
    long = _streak(board, "long")
    assert (long["days"], long["broke_on"]) == (0, None)
    assert "FileNotFoundError" in long["error"]
    assert any(
        "streak/long: 깨끗한 거래일을 셀 수 없다" in i for i in _issues(board, sb.WARN)
    )


def test_a_board_date_in_a_year_without_listed_holidays_still_counts(tmp_path: Path):
    """2027 절벽 제거 (운영자 지시 2026-11-20 — 「캘린더 관리가 리스크가 안 되어도 돼」)."""
    state = tmp_path / "newyear"
    (state / "cp3-sessions").mkdir(parents=True)
    newyear = (
        dt.date(2027, 1, 5),
        dt.date(2027, 1, 4),
        dt.date(2026, 12, 30),
        dt.date(2026, 12, 29),
        dt.date(2026, 12, 28),
    )
    leaf = _streak_leaf(state, newyear)
    for day in newyear:
        _mk_session(state, "long", day, leaf=leaf)
    cfg = replace(sb.load_config(), state_dir=state)
    long = _streak(_board(cfg, dt.date(2027, 1, 5), today=dt.date(2027, 1, 11)), "long")
    assert long["error"] is None
    assert (long["days"], long["start"], long["met"]) == (5, "2026-12-28", True)
    assert (long["broke_on"], long["broke_reason"]) == (None, None)


def test_the_clean_day_section_is_rendered_with_its_window(streak_cfg: sb.BoardConfig):
    text = sb.render_text(_board(streak_cfg, D1012))
    for needle in (
        "■ 깨끗한 거래일 누적 (창 40일 · 목표 5 거래일 · 끝난 거래일만 · 연속 아님",
        "long       5/5 ✔ 목표 충족 · 가장 오래된 깨끗한 날 2026-10-02",
        "센 창 2026-10-02 ~ 2026-10-12",
        "cp3-setup-d-long/calendar.yaml (krx-2026.11)",
    ):
        assert needle in text, needle


def test_the_clean_day_count_does_not_change_the_board_verdict(
    streak_state: Path, streak_cfg: sb.BoardConfig
):
    """목표를 채우는 동안 수가 작은 것은 소견이 아니다 — 종료 코드를 건드리지 않는다."""
    shutil.rmtree(streak_state / "cp3-sessions" / "long-20261007")
    board = _board(streak_cfg, D1012)
    assert _streak(board, "long")["met"] is False
    assert not any(i["where"].startswith("streak/") for i in board["issues"]), board[
        "issues"
    ]


def test_a_datetime_holiday_in_the_tenant_calendar_is_not_counted_as_a_trading_day(
    streak_state: Path, tmp_path: Path
):
    """review-1003 MEDIUM, 상태판 쪽. 거래일을 모르면 세지 않고 «확인» 을 올린다."""
    calendar = tmp_path / "calendar.yaml"
    calendar.write_text(
        (sb.REPO_ROOT / "config/tos_runtime/cp3-setup-d-long/calendar.yaml")
        .read_text(encoding="utf-8")
        .replace('  - "2026-10-09"', "  - 2026-10-09 00:00:00"),
        encoding="utf-8",
    )
    config = tmp_path / "board.yaml"
    config.write_text(
        sb.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8").replace(
            "config/tos_runtime/cp3-setup-d-long/calendar.yaml", str(calendar)
        ),
        encoding="utf-8",
    )
    cfg = replace(sb.load_config(config), state_dir=streak_state)
    board = _board(cfg, D1012)
    long = _streak(board, "long")
    assert (long["days"], long["broke_on"]) == (0, None)
    assert "2026-10-09 00:00:00" in long["error"]
    assert any(
        "streak/long: 깨끗한 거래일을 셀 수 없다" in i for i in _issues(board, sb.WARN)
    )


def _world(
    state: Path, days: Sequence[dt.date], *, bars: Sequence[journal.Bar] = ()
) -> sb.BoardConfig:
    """깨끗한 다섯 날 모양의 세계 하나 — 잎에 덧붙일 봉은 ``bars`` 로 준다."""
    (state / "cp3-sessions").mkdir(parents=True)
    leaf = _streak_leaf(state, days, bars=bars)
    for day in days:
        _mk_session(state, "long", day, leaf=leaf)
    return replace(sb.load_config(), state_dir=state)


def test_an_unresolved_order_takes_its_day_out_even_when_the_rc_is_clean(
    tmp_path: Path,
):
    """세션은 rc=0 으로 끝났는데 그 날 주문이 미해결이다 — 옛 규칙은 세고 일지는 뺀다."""
    cfg = _world(
        tmp_path / "unresolved",
        STREAK_CLEAN_DAYS,
        bars=[
            journal.Bar(
                "20261012",
                "1000",
                journal.PROPOSAL_OUTCOME,
                send=("u-1", "BUY", 100_000),
            )
        ],
    )
    session = next((cfg.state_dir / "cp3-sessions").glob("long-20261012"))
    runner = sb.parse_runner_log((session / "session.log").read_text(encoding="utf-8"))
    assert (runner.run_rc, sb._session_status(runner, False, False)) == (0, "ENDED")
    long = _streak(_board(cfg, D1012), "long")
    assert (long["days"], long["met"], long["start"]) == (4, False, "2026-10-02")
    assert long["broke_on"] == "2026-10-12"
    assert long["broke_reason"] == "미해결 주문 1건"


def test_a_refused_flat_release_takes_its_day_out(tmp_path: Path):
    """원장이 거부로 끝낸 해제가 있는 날은 일지가 빼고, 판의 누적도 그 날을 세지 않는다."""
    cfg = _world(
        tmp_path / "refused",
        STREAK_CLEAN_DAYS,
        bars=[
            journal.Bar(
                "20261012", "1100", flat_release="p1", flat_release_refused=True
            )
        ],
    )
    long = _streak(_board(cfg, D1012), "long")
    assert (long["days"], long["broke_on"]) == (4, "2026-10-12")
    assert long["broke_reason"].startswith("원장이 거부한 잔고 평탄 해제 1건 — ")
    assert dr.FLAT_RELEASE_REFUSED_NOTE in long["broke_reason"]


def test_a_refused_flat_release_raises_a_check_and_leaves_the_exit_code_alone(
    tmp_path: Path,
):
    """거부로 끝난 해제는 판에 «확인» 한 줄을 세운다(D2) — 막힘이 아니다."""
    state = tmp_path / "refused"
    cfg = _world(
        state,
        STREAK_CLEAN_DAYS,
        bars=[
            journal.Bar(
                "20261012", "1100", flat_release="p1", flat_release_refused=True
            )
        ],
    )
    board = _board(cfg, D1012)
    (line,) = [i for i in _issues(board, sb.WARN) if sb.FLAT_RELEASE_REFUSED_ISSUE in i]
    assert line == (
        f"long-20261012: {sb.FLAT_RELEASE_REFUSED_ISSUE} 1건"
        "(«disk I/O error» 1건) — 그 예약은 이 날 풀리지 않았고"
        " 일지는 이 날을 깨끗한 날로 세지 않는다"
    )
    assert not _issues(board, sb.BLOCK)
    text, code = sb.run(
        config_path=sb.DEFAULT_CONFIG_PATH,
        state_dir=str(state),
        date=D1012.isoformat(),
        proc_root=Path("/nonexistent"),
    )
    assert code == 0
    assert sb.FLAT_RELEASE_REFUSED_ISSUE in text


def test_a_release_refused_then_retried_the_same_day_raises_no_check(tmp_path: Path):
    """거부 뒤 같은 날 다시 시도해 풀렸으면 거부로 끝난 시도가 아니다 — 줄도 없고 날도 깨끗하다."""
    cfg = _world(
        tmp_path / "retried",
        STREAK_CLEAN_DAYS,
        bars=[
            journal.Bar(
                "20261012", "1100", flat_release="p1", flat_release_refused=True
            ),
            journal.Bar("20261012", "1101", flat_release="p1"),
        ],
    )
    board = _board(cfg, D1012)
    assert _streak(board, "long")["days"] == 5
    assert not [i for i in _issues(board) if sb.FLAT_RELEASE_REFUSED_ISSUE in i]


def test_days_before_a_re_opened_leaf_are_judged_from_their_own_generation(
    tmp_path: Path,
):
    """잎을 새로 열면 그 전 날들의 기록은 보관 세대에 있다."""
    state = tmp_path / "regenesis"
    (state / "cp3-sessions").mkdir(parents=True)
    newer, older = STREAK_CLEAN_DAYS[:3], STREAK_CLEAN_DAYS[3:]
    archived = journal.write_leaf(
        state / f"{STREAK_TREE_ID}-data" / "archive" / f"{STREAK_INSTRUMENT}.gen1",
        STREAK_INSTRUMENT,
        [journal.Bar(f"{day:%Y%m%d}", "0900") for day in older],
    )
    live = _streak_leaf(state, newer)
    for day, leaf in [(d, archived) for d in older] + [(d, live) for d in newer]:
        _mk_session(state, "long", day, leaf=leaf)
    cfg = replace(sb.load_config(), state_dir=state)
    long = _streak(_board(cfg, D1012), "long")
    assert (long["days"], long["met"], long["start"]) == (5, True, "2026-10-02")
    assert (long["broke_on"], long["error"]) == (None, None)


def test_a_tree_whose_journal_cannot_be_read_is_an_error_not_a_count(
    streak_state: Path, tmp_path: Path
):
    """일지를 읽지 못하면 수 대신 오류다 — 옛 규칙으로 되돌아가 더 큰 수를 말하지 않는다."""
    tree = tmp_path / "tree-without-a-manifest"
    tree.mkdir()
    (tree / "calendar.yaml").write_text(
        (sb.REPO_ROOT / "config/tos_runtime/cp3-setup-d-long/calendar.yaml").read_text(
            encoding="utf-8"
        ),
        encoding="utf-8",
    )
    config = tmp_path / "board.yaml"
    config.write_text(
        sb.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8").replace(
            "config/tos_runtime/cp3-setup-d-long/calendar.yaml",
            str(tree / "calendar.yaml"),
        ),
        encoding="utf-8",
    )
    cfg = replace(sb.load_config(config), state_dir=streak_state)
    board = _board(cfg, D1012)
    long = _streak(board, "long")
    assert (long["days"], long["met"], long["broke_on"]) == (0, False, None)
    assert long["error"].startswith("일지를 읽지 못했다 — ExportRefusal")
    assert any(
        "streak/long: 깨끗한 거래일을 셀 수 없다" in i for i in _issues(board, sb.WARN)
    )


def test_the_board_count_is_the_journals_own_clean_rows(tmp_path: Path):
    """같은 트리·같은 창을 두 길로 센다 — 상태판과 ``sts tos day`` 가 한 수를 말한다."""
    state = tmp_path / "consistency"
    cfg = _world(
        state,
        STREAK_CLEAN_DAYS,
        bars=[
            journal.Bar(
                "20261008",
                "1000",
                journal.PROPOSAL_OUTCOME,
                send=("u-1", "BUY", 100_000),
            )
        ],
    )
    _mk_session(
        state,
        "long",
        dt.date(2026, 10, 1),
        run_rc=1,
        leaf=state / f"{STREAK_TREE_ID}-data" / STREAK_INSTRUMENT,
    )
    long = _streak(_board(cfg, D1012), "long")
    document, _ = dr.build_document(
        cfg=cfg,
        start=dt.date.fromisoformat(long["window_start"]),
        end=D1012,
        today=dt.date(2026, 12, 31),
        config_dir=sb.REPO_ROOT / "config" / "tos_runtime",
        bars_dir=None,
        env={},
        proc_root=Path("/nonexistent"),
    )
    (tenant,) = [t for t in document["tenants"] if t["tenant"] == STREAK_TREE_ID]
    clean_rows = [day["date"] for day in tenant["days"] if day["clean"] is True]
    assert clean_rows == ["2026-10-02", "2026-10-06", "2026-10-07"]
    assert (long["days"], long["start"]) == (len(clean_rows), min(clean_rows))


def _append_position_absent(
    state: Path, leaf: str, seq: int, reason: str, refusal: str | None = None
) -> None:
    """런타임 ``TickScheduler._record_position_reason`` 의 행 모양 그대로."""
    _insert(
        state / LEAVES[leaf] / "evidence.sqlite3",
        [
            (
                seq,
                sb.POSITION_CONTEXT_ABSENT_KIND,
                {
                    "instrument": "A05611",
                    "reason": reason,
                    "bound_refusal": refusal,
                    "as_of_ms": 1_793_000_000_000,
                },
            )
        ],
    )


def test_position_absent_kind_mirrors_the_runtime_constant():
    assert (
        f'POSITION_CONTEXT_ABSENT_KIND = "{sb.POSITION_CONTEXT_ABSENT_KIND}"'
        in SCHEDULER_SRC.read_text(encoding="utf-8")
    )


def test_a_tree_that_enables_no_position_shows_nothing(cfg: sb.BoardConfig):
    """행이 없는 트리는 셀도 경고도 없다 — 기능을 켜지 않은 트리가 그렇다."""
    board = _board(cfg, D1022)
    assert _session(board, "long-20261022")["store"]["position_context"] is None
    assert not [i for i in _issues(board) if sb.POSITION_CONTEXT_ABSENT_KIND in i]


def test_the_latest_absence_reason_is_shown_for_that_tenant(
    state: Path, cfg: sb.BoardConfig
):
    """「체결 대기」와 「손절이 결손으로 꺼짐」을 가르는 한 줄 — 사유와 거부가 함께 나온다."""
    _append_position_absent(state, "long-A05611", 120101, "QUANTITY_UNSETTLED")
    _append_position_absent(
        state, "long-A05611", 120102, "BOUND_REFUSED", refusal="WITNESS_UNAVAILABLE"
    )
    board = _board(cfg, D1023)
    cell = _session(board, "long-20261023")["store"]["position_context"]
    assert cell == {
        "seq": 120102,
        "reason": "BOUND_REFUSED",
        "bound_refusal": "WITNESS_UNAVAILABLE",
        "as_of_ms": 1_793_000_000_000,
    }
    warns = [i for i in _issues(board, sb.WARN) if sb.POSITION_CONTEXT_ABSENT_KIND in i]
    assert warns == [
        f"long-20261023: {sb.POSITION_CONTEXT_ABSENT_KIND} BOUND_REFUSED"
        " (WITNESS_UNAVAILABLE) seq 120102 — 이 사유가 서 있는 동안 포지션을 읽는 규칙은"
        " 전부 거짓이다(선언한 손절이 발화하지 않는다)"
    ]
    assert not [
        i for i in _issues(board, sb.BLOCK) if sb.POSITION_CONTEXT_ABSENT_KIND in i
    ]


def test_a_present_row_clears_the_cell(state: Path, cfg: sb.BoardConfig):
    """사유는 **변할 때만** 기록된다 — 마지막이 PRESENT 면 그 뒤는 전부 포지션을 실었다."""
    _append_position_absent(state, "long-A05611", 120101, "QUANTITY_UNSETTLED")
    _append_position_absent(state, "long-A05611", 120102, sb.POSITION_PRESENT_REASON)
    board = _board(cfg, D1023)
    assert _session(board, "long-20261023")["store"]["position_context"] is None
    assert not [i for i in _issues(board) if sb.POSITION_CONTEXT_ABSENT_KIND in i]


RISKSTATE_SRC = (
    Path(__file__).resolve().parents[2]
    / "tos/runtime/src/tos_runtime/riskstate/service.py"
)
CLOSE_EFFECT_SRC = (
    Path(__file__).resolve().parents[2]
    / "tos/runtime/src/tos_runtime/riskstate/close_effect.py"
)
VOCABULARY_SRC = (
    Path(__file__).resolve().parents[2] / "tos/src/tos/engine/vocabulary.py"
)

D1015_BAR_SEQS = (19, 46, 936, 1685, 49474)

SECOND_BOOT_SEQ = 30


def _append_boot(state: Path, leaf: str, seq: int) -> None:
    """같은 잎에서 같은 날 두 번째로 뜬 프로세스의 부팅 행(장중 재시작)."""
    _insert(state / LEAVES[leaf] / "evidence.sqlite3", [(seq, sb.BOOT_KIND, {})])


def test_risk_state_kinds_and_keys_mirror_the_runtime_constants():
    """이 모듈은 런타임을 import 하지 못한다(방화벽) — 글자가 어긋나면 값이 빈다."""
    service = RISKSTATE_SRC.read_text(encoding="utf-8")
    assert f'_OBSERVED_KIND = "{sb.RISK_STATE_OBSERVED_KIND}"' in service
    assert f'"{sb.CLOSE_EFFECT_KEY}"' in service
    close_effect = CLOSE_EFFECT_SRC.read_text(encoding="utf-8")
    assert f'"{sb.PROOF_STATUS_KEY}": status' in close_effect
    vocabulary = VOCABULARY_SRC.read_text(encoding="utf-8")
    assert f'{sb.AGGREGATE_RISK_STEP} = "{sb.AGGREGATE_RISK_STEP}"' in vocabulary


def test_the_scheduler_starts_each_process_at_present():
    """부팅 경계의 PRESENT 초기화는 런타임 사실이다 — 바뀌면 이 집계가 거짓이 된다."""
    source = SCHEDULER_SRC.read_text(encoding="utf-8")
    assert (
        "self._last_position_reason: tuple[PositionContextReason, str | None] = ("
        in source
    )
    assert f"        PositionContextReason.{sb.POSITION_PRESENT_REASON},\n" in source
    assert (
        "if (reason, refusal) == self._last_position_reason:\n            return"
        in source
    )


def test_a_day_with_no_reason_row_at_all_reports_null_not_zero(cfg: sb.BoardConfig):
    """사유 행 0 줄은 «이름공간 끔» 과 «내내 PRESENT» 둘 다 — 가를 수 없으니 내지 않는다."""
    board = _board(cfg, D1015)
    st = _session(board, "long-20261015")["store"]
    assert st["exit_evaluability"] is None
    assert st["risk_stage_proof"] is None
    assert sb.EXIT_EVAL_LABEL not in sb.render_text(board)


def test_a_bar_without_a_position_value_reads_as_not_evaluable(
    state: Path, cfg: sb.BoardConfig
):
    """포지션 값 부재 봉은 사유 코드와 «평가 불가» 가 함께 나온다 — «관망» 이 아니다."""
    _append_position_absent(state, "long-A05611", 10, "PRICE_FIELD_UNUSABLE")
    _append_position_absent(state, "long-A05611", 30, sb.POSITION_PRESENT_REASON)
    _append_position_absent(
        state, "long-A05611", 900, "BOUND_REFUSED", refusal="WITNESS_UNAVAILABLE"
    )
    board = _board(cfg, D1015)
    st = _session(board, "long-20261015")["store"]
    assert st["ticks"] == len(D1015_BAR_SEQS)
    assert st["exit_evaluability"] == {
        "bars": 5,
        "possible": 1,
        "impossible": 4,
        "impossible_by_reason": {"BOUND_REFUSED": 3, "PRICE_FIELD_UNUSABLE": 1},
        "unrecorded": 0,
    }
    assert (
        f"    {sb.EXIT_EVAL_LABEL}(5봉): 가능 1 · 포지션 값 없음 4"
        "(BOUND_REFUSED 3 · PRICE_FIELD_UNUSABLE 1) → 손절 · 목표 평가 불가"
    ) in sb.render_text(board)


def test_bars_before_a_boots_first_reason_row_are_present_not_unknown(
    state: Path, cfg: sb.BoardConfig
):
    """부팅은 PRESENT 에서 시작한다 — 첫 사유 행 앞의 봉은 «모름» 이 아니라 평가된 봉이다."""
    _append_position_absent(
        state, "long-A05611", 900, "BOUND_REFUSED", refusal="WITNESS_UNAVAILABLE"
    )
    board = _board(cfg, D1015)
    st = _session(board, "long-20261015")["store"]
    assert st["exit_evaluability"] == {
        "bars": 5,
        "possible": 2,
        "impossible": 3,
        "impossible_by_reason": {"BOUND_REFUSED": 3},
        "unrecorded": 0,
    }
    assert (
        f"    {sb.EXIT_EVAL_LABEL}(5봉): 가능 2 · 포지션 값 없음 3(BOUND_REFUSED 3)"
        " → 손절 · 목표 평가 불가"
    ) in sb.render_text(board)


def test_a_second_boot_on_the_same_day_does_not_carry_the_earlier_absence(
    state: Path, cfg: sb.BoardConfig
):
    """재현 1 — 재시작 뒤 포지션이 보이는 봉에는 행이 없다. 앞 부팅의 사유를 이어 쓰면 거짓이다."""
    _append_position_absent(state, "long-A05611", 5, "STORE_READ_FAILED")
    _append_boot(state, "long-A05611", SECOND_BOOT_SEQ)
    board = _board(cfg, D1015)
    st = _session(board, "long-20261015")["store"]
    assert st["seq_range"] == [0, SECOND_BOOT_SEQ]
    assert st["position_context"] is None
    assert st["exit_evaluability"] == {
        "bars": 5,
        "possible": 4,
        "impossible": 1,
        "impossible_by_reason": {"STORE_READ_FAILED": 1},
        "unrecorded": 0,
    }


def test_a_second_boots_absence_is_not_lost_behind_an_earlier_present(
    state: Path, cfg: sb.BoardConfig
):
    """재현 2(위험한 쪽) — 둘째 부팅의 부재 행이 잘리면 평가 불가 봉이 «가능» 으로 나온다."""
    _append_position_absent(state, "long-A05611", 5, "STORE_READ_FAILED")
    _append_position_absent(state, "long-A05611", 15, sb.POSITION_PRESENT_REASON)
    _append_boot(state, "long-A05611", SECOND_BOOT_SEQ)
    _append_position_absent(
        state, "long-A05611", 40, "BOUND_REFUSED", refusal="WITNESS_UNAVAILABLE"
    )
    board = _board(cfg, D1015)
    st = _session(board, "long-20261015")["store"]
    assert st["exit_evaluability"] == {
        "bars": 5,
        "possible": 1,
        "impossible": 4,
        "impossible_by_reason": {"BOUND_REFUSED": 4},
        "unrecorded": 0,
    }
    assert st["position_context"] == {
        "seq": 40,
        "reason": "BOUND_REFUSED",
        "bound_refusal": "WITNESS_UNAVAILABLE",
        "as_of_ms": 1_793_000_000_000,
    }
    assert any(
        "POSITION_CONTEXT_ABSENT BOUND_REFUSED (WITNESS_UNAVAILABLE) seq 40" in issue
        for issue in _issues(board, sb.WARN)
    )


def _risk_observed(proof_status: str | None) -> tuple[str, dict]:
    """런타임 ``RiskStateService._record_observation`` 의 행 모양 그대로."""
    payload: dict = {"attempt_id": "att-1", "absent_fields": []}
    if proof_status is not None:
        payload[sb.CLOSE_EFFECT_KEY] = {
            "direction": "LONG",
            sb.PROOF_STATUS_KEY: proof_status,
            "held_quantity": None,
            "entry_bound_refusal": None,
        }
    return sb.RISK_STATE_OBSERVED_KIND, payload


def _aggregate_risk_halt() -> tuple[str, dict]:
    """``engine.sequencer._halt`` 가 위험 단계에서 쓰는 행 모양 그대로."""
    return "FLOW_HALTED", {
        "kind": "FLOW_HALTED",
        "step": sb.AGGREGATE_RISK_STEP,
        "halt_reason": sb.STAGE_UNKNOWN_HALT_REASON,
        "detail": "aggregate risk decision: UNKNOWN",
    }


def _boundary_leaf(bars, boots, extra_rows):
    records = []
    snapshots = []
    for minute, (seq, day) in enumerate(bars):
        raw_id = f"TEST:1m:{day}T10{minute:02d}00+0900"
        snap = sb.si.Snapshot(str(seq), "TEST", seq * 1000, raw_id)
        snapshots.append(snap)
        records.append(
            {
                "snapshot_id": snap.snapshot_id,
                "raw_event_id": raw_id,
                "evidence_seq": seq,
                "outcome_kind": "FLAT",
                "flow_halt_reason": (
                    sb.STAGE_UNKNOWN_HALT_REASON if seq == 110 else None
                ),
                "flow_halt_step": sb.AGGREGATE_RISK_STEP if seq == 110 else None,
            }
        )
    return sb.LeafFacts(
        records=records,
        snapshots=tuple(snapshots),
        boot_seqs=boots,
        extra_rows=extra_rows,
    )


@pytest.mark.parametrize(
    ("next_bar", "boots"),
    [((800, "20260106"), [100]), ((1000, "20260105"), [100, 200])],
)
def test_proof_window_closes_at_next_day_or_intervening_boot(next_bar, boots):
    leaf = _boundary_leaf(
        [(110, "20260105"), next_bar],
        boots,
        [
            (115, *_risk_observed("PROOF_UNAVAILABLE")),
            (900, *_risk_observed("PROOF_ACCEPTED")),
        ],
    )
    st = sb.store_facts(leaf, "20260105", frozenset())
    assert st["risk_stage_proof"]["by_proof_status"] == {"PROOF_UNAVAILABLE": 1}


def test_proof_window_stays_open_without_evidence_of_a_boundary():
    leaf = _boundary_leaf(
        [(110, "20260105")],
        [100],
        [
            (115, *_risk_observed("PROOF_UNAVAILABLE")),
            (900, *_risk_observed("PROOF_ACCEPTED")),
        ],
    )
    st = sb.store_facts(leaf, "20260105", frozenset())
    assert st["risk_stage_proof"]["by_proof_status"] == {"PROOF_ACCEPTED": 1}


@pytest.mark.parametrize("earlier_bars", [[], [(140, "20260105")]])
def test_queued_bar_uses_position_reason_at_enqueue_before_restart(earlier_bars):
    leaf = _boundary_leaf(
        earlier_bars + [(300, "20260105"), (400, "20260105")],
        [100, 200],
        [
            (120, sb.POSITION_CONTEXT_ABSENT_KIND, {"reason": "BOUND_REFUSED"}),
            (
                130,
                sb.QUEUED_UNTIL_RECOVERY_KIND,
                {"instrument": "TEST", "as_of_ms": 300_000},
            ),
        ],
    )
    st = sb.store_facts(leaf, "20260105", frozenset())
    assert st["exit_evaluability"] == {
        "bars": 2 + len(earlier_bars),
        "possible": 1,
        "impossible": 1 + len(earlier_bars),
        "impossible_by_reason": {"BOUND_REFUSED": 1 + len(earlier_bars)},
        "unrecorded": 0,
    }
    assert st["position_context"] is None


def test_the_risk_stage_halt_carries_that_bars_held_proof_status(
    state: Path, cfg: sb.BoardConfig
):
    """STAGE_UNKNOWN 옆에 보유 증명 상태를 싣는다 — 그것만으론 왜 멎었는지 모른다."""
    _append_rows(
        state,
        "long-A05611",
        [(499, _risk_observed("PROOF_UNAVAILABLE")), (500, _aggregate_risk_halt())],
    )
    board = _board(cfg, D1015)
    st = _session(board, "long-20261015")["store"]
    assert st["flow_halts"] == {"STAGE_DENIED": 1, "STAGE_UNKNOWN": 3}
    assert st["risk_stage_proof"] == {
        "bars": 1,
        "by_proof_status": {"PROOF_UNAVAILABLE": 1},
        "without_close_effect": 0,
    }
    assert (
        f"    위험 단계 {sb.STAGE_UNKNOWN_HALT_REASON} 1봉"
        " · 보유 증명 PROOF_UNAVAILABLE 1"
    ) in sb.render_text(board)


def test_a_risk_stage_halt_on_an_entry_bar_is_not_a_missing_close_proof(
    state: Path, cfg: sb.BoardConfig
):
    """``close_effect`` 는 CLOSE 일 때만 붙는다 — 진입 봉의 정지를 청산 결손으로 세지 않는다."""
    _append_rows(
        state,
        "long-A05611",
        [(498, _risk_observed(None)), (500, _aggregate_risk_halt())],
    )
    board = _board(cfg, D1015)
    st = _session(board, "long-20261015")["store"]
    assert st["risk_stage_proof"] == {
        "bars": 1,
        "by_proof_status": {},
        "without_close_effect": 1,
    }
    assert (
        f"    위험 단계 {sb.STAGE_UNKNOWN_HALT_REASON} 1봉"
        f" · 청산 아님({sb.CLOSE_EFFECT_KEY} 없음) 1"
    ) in sb.render_text(board)
    assert sb.NOT_IN_EVIDENCE not in sb.render_text(board)


def test_a_risk_stage_halt_with_no_risk_row_at_all_says_not_in_evidence(
    state: Path, cfg: sb.BoardConfig
):
    """창 안에 ``RISK_STATE_OBSERVED`` 행 자체가 없을 때만 «증거에 없음» 이다."""
    _append_rows(state, "long-A05611", [(500, _aggregate_risk_halt())])
    board = _board(cfg, D1015)
    st = _session(board, "long-20261015")["store"]
    assert st["risk_stage_proof"] == {
        "bars": 1,
        "by_proof_status": {sb.NOT_IN_EVIDENCE: 1},
        "without_close_effect": 0,
    }
    assert (
        f"    위험 단계 {sb.STAGE_UNKNOWN_HALT_REASON} 1봉"
        f" · 보유 증명 {sb.NOT_IN_EVIDENCE} 1"
    ) in sb.render_text(board)


def test_a_proof_row_of_the_next_bar_is_not_attributed_to_this_one(
    state: Path, cfg: sb.BoardConfig
):
    """증명 행은 다음 봉의 결정 행 앞까지만 그 봉의 것이다 — 넘으면 남의 봉 값이다."""
    _append_rows(
        state,
        "long-A05611",
        [(500, _aggregate_risk_halt()), (1000, _risk_observed("PROOF_ACCEPTED"))],
    )
    board = _board(cfg, D1015)
    st = _session(board, "long-20261015")["store"]
    assert st["risk_stage_proof"] == {
        "bars": 1,
        "by_proof_status": {sb.NOT_IN_EVIDENCE: 1},
        "without_close_effect": 0,
    }


def test_every_halted_bar_lands_in_exactly_one_bucket(state: Path, cfg: sb.BoardConfig):
    """범주의 합이 봉 수다 — 어긋나면 어떤 봉이 조용히 사라졌거나 두 번 세어졌다."""
    _append_rows(
        state,
        "long-A05611",
        [
            (25, _aggregate_risk_halt()),
            (30, _risk_observed("PROOF_ACCEPTED")),
            (498, _risk_observed(None)),
            (500, _aggregate_risk_halt()),
        ],
    )
    board = _board(cfg, D1015)
    block = _session(board, "long-20261015")["store"]["risk_stage_proof"]
    assert block["bars"] == 2
    assert (
        sum(block["by_proof_status"].values()) + block["without_close_effect"]
        == block["bars"]
    )
    assert block["by_proof_status"] == {"PROOF_ACCEPTED": 1}
    assert block["without_close_effect"] == 1
    assert (
        f"    위험 단계 {sb.STAGE_UNKNOWN_HALT_REASON} 2봉 · 보유 증명 PROOF_ACCEPTED 1"
        f" · 청산 아님({sb.CLOSE_EFFECT_KEY} 없음) 1"
    ) in sb.render_text(board)


def test_a_second_boots_risk_row_is_not_cut_off(state: Path, cfg: sb.BoardConfig):
    """같은 뿌리 — 둘째 부팅 뒤 정지의 증명 행이 잘리면 «증거에 없음» 이 거짓으로 나온다."""
    _append_boot(state, "long-A05611", SECOND_BOOT_SEQ)
    _append_rows(
        state,
        "long-A05611",
        [(499, _risk_observed("PROOF_UNAVAILABLE")), (500, _aggregate_risk_halt())],
    )
    board = _board(cfg, D1015)
    st = _session(board, "long-20261015")["store"]
    assert st["seq_range"] == [0, SECOND_BOOT_SEQ]
    assert st["risk_stage_proof"] == {
        "bars": 1,
        "by_proof_status": {"PROOF_UNAVAILABLE": 1},
        "without_close_effect": 0,
    }


def test_the_two_blocks_are_byte_identical_on_a_second_build(
    state: Path, cfg: sb.BoardConfig
):
    """같은 잎을 두 번 읽은 JSON 이 바이트 동일하다(정렬 · 시각 의존 없음)."""
    _append_position_absent(state, "long-A05611", 10, "PRICE_FIELD_UNUSABLE")
    _append_rows(
        state,
        "long-A05611",
        [(499, _risk_observed("PROOF_UNAVAILABLE")), (500, _aggregate_risk_halt())],
    )
    blocks = [
        json.dumps(
            {
                key: _session(_board(cfg, D1015), "long-20261015")["store"][key]
                for key in ("exit_evaluability", "risk_stage_proof")
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        for _ in range(2)
    ]
    assert blocks[0] == blocks[1]


def test_a_leaf_already_read_is_not_read_again_while_nothing_was_appended(
    tmp_path: Path,
):
    """판과 일지가 같은 잎을 두 번 읽지 않는다 — 잎은 거래일마다 길어진다."""
    leaf = _streak_leaf(tmp_path, STREAK_CLEAN_DAYS)
    leaves: dict[str, sb.LeafFacts] = {}

    first = sb.read_leaf_cached(leaf, leaves)

    assert sb.read_leaf_cached(leaf, leaves) is first


def test_the_journal_path_receives_the_leaf_the_board_already_read(
    streak_state: Path, streak_cfg: sb.BoardConfig, monkeypatch: pytest.MonkeyPatch
):
    """누적이 부르는 일지 경로가 판의 ``leaves`` 를 그대로 받는다."""
    reads: list[str] = []
    real = sb.read_leaf

    def counted(data_dir: Path) -> sb.LeafFacts:
        reads.append(str(data_dir))
        return real(data_dir)

    monkeypatch.setattr(sb, "read_leaf", counted)

    long = _streak(_board(streak_cfg, D1012), "long")

    assert (long["days"], long["met"]) == (5, True)
    assert reads == [str(streak_state / f"{STREAK_TREE_ID}-data" / STREAK_INSTRUMENT)]


def test_a_leaf_that_grew_since_it_was_read_is_read_again(tmp_path: Path):
    """읽어 둔 뒤에 행이 붙었으면 그 사본을 쓰지 않는다 — 라이브 잎은 읽는 동안에도 자란다."""
    leaf = _streak_leaf(tmp_path, STREAK_CLEAN_DAYS)
    leaves: dict[str, sb.LeafFacts] = {}
    first = sb.read_leaf_cached(leaf, leaves)
    assert first.records is not None
    journal.append_decision(
        leaf,
        STREAK_INSTRUMENT,
        journal.Bar(f"{STREAK_CLEAN_DAYS[0]:%Y%m%d}", "0901"),
        index=len(STREAK_CLEAN_DAYS) + 1,
    )

    again = sb.read_leaf_cached(leaf, leaves)

    assert again.records is not None
    assert len(again.records) == len(first.records) + 1


FLAT_ACCOUNT = "50123456"
FLAT_RESERVATION = f"resv-{FLAT_ACCOUNT}-A05611-p1"
FLAT_MASKED_RESERVATION = f"resv-{sb.flat_release.ACCOUNT_IN_ID_PLACEHOLDER}-A05611-p1"


def _flat_release_row(
    *, trading_date: str = "20261015", reservation: str = FLAT_RESERVATION
) -> tuple[str, dict]:
    """런타임 ``posttrade/broker_flat_release.py::_release`` 가 적는 해제 **시도** 행 그대로."""
    return (
        sb.flat_release.BROKER_FLAT_RELEASE_KIND,
        {
            "reservation_id": reservation,
            "account": FLAT_ACCOUNT,
            "instrument": "A05611",
            "reason": sb.flat_release.BROKER_FLAT_RELEASE_KIND,
            "command_id": f"broker-flat-release-{reservation}",
            "trading_date": trading_date,
            "rcl_writer_epoch": 7,
            "rcl_last_seq": 42,
            "first_balance_read_started_ms": 1_000,
            "confirmation_balance_read_started_ms": 1_600,
        },
    )


def _flat_refused_row(
    *, detail: str, reservation: str = FLAT_RESERVATION
) -> tuple[str, dict]:
    """원장이 그 시도를 받지 않은 판정 행. ``trading_date`` 칸이 **없다** — 앞 해제 행이 날을 말한다."""
    return (
        sb.flat_release.BROKER_FLAT_RELEASE_HELD_KIND,
        {
            "account": FLAT_ACCOUNT,
            "instrument": "A05611",
            "verdict": sb.flat_release.RCL_REFUSED_VERDICT,
            "reservation_id": reservation,
            "command_id": f"broker-flat-release-{reservation}",
            "detail": detail,
        },
    )


def _flat(cfg: sb.BoardConfig) -> tuple[dict | None, str]:
    """D1015 long 세션의 해제 블록과 그 상태판 본문."""
    board = _board(cfg, D1015)
    return _session(board, "long-20261015")["store"]["broker_flat_release"], (
        sb.render_text(board)
    )


FLAT_RELEASE_SRC = (
    Path(__file__).resolve().parents[2]
    / "tos/runtime/src/tos_runtime/posttrade/broker_flat_release.py"
)


def test_the_flat_release_kinds_mirror_the_runtime_constants():
    source = FLAT_RELEASE_SRC.read_text(encoding="utf-8")
    assert (
        f'BROKER_FLAT_RELEASE_KIND = "{sb.flat_release.BROKER_FLAT_RELEASE_KIND}"'
        in source
    )
    assert (
        f'BROKER_FLAT_RELEASE_HELD_KIND = "{sb.flat_release.BROKER_FLAT_RELEASE_HELD_KIND}"'
        in source
    )
    assert f'RCL_REFUSED = "{sb.flat_release.RCL_REFUSED_VERDICT}"' in source


def test_a_day_without_a_flat_release_row_says_nothing(cfg: sb.BoardConfig):
    """해제도 거부도 없는 날은 줄을 늘리지 않는다 — «0 건» 은 묻지도 않은 질문의 답이다."""
    block, text = _flat(cfg)
    assert block is None
    assert sb.FLAT_RELEASE_LABEL not in text


def test_a_released_reservation_is_counted_for_the_session_day(
    state: Path, cfg: sb.BoardConfig
):
    """해제 한 건과, 그것이 체결 증명이 아니라는 말이 한 줄에 함께 난다."""
    _append_rows(state, "long-A05611", [(600, _flat_release_row())])
    block, text = _flat(cfg)
    assert block == {"released": 1, "refused": 0, "refused_by_reason": {}}
    assert (
        f"    {sb.FLAT_RELEASE_LABEL}: 해제 1건"
        f" — {sb.flat_release.FLAT_RELEASE_NOTE}"
    ) in text
    assert "FINAL_QUANTITY_PROOF" in text


def test_a_refusal_retried_and_released_the_same_day_is_one_release(
    state: Path, cfg: sb.BoardConfig
):
    """거부 뒤 같은 날 다시 시도해 풀렸으면 해제 한 건이다 — 거부 줄은 남지 않는다."""
    _append_rows(
        state,
        "long-A05611",
        [
            (600, _flat_release_row()),
            (601, _flat_refused_row(detail="disk I/O error")),
            (602, _flat_release_row()),
        ],
    )
    block, text = _flat(cfg)
    assert block == {"released": 1, "refused": 0, "refused_by_reason": {}}
    assert "원장 거부로 아직 안 풀림" not in text


def test_a_refused_attempt_shows_its_count_and_reason_without_the_account(
    state: Path, cfg: sb.BoardConfig
):
    """거부 사유는 예약 식별자를 그대로 인용한다 — 그 안의 계좌가 화면에 남으면 안 된다."""
    detail = f"reservation '{FLAT_RESERVATION}' is actually held at seq 42"
    _append_rows(
        state,
        "long-A05611",
        [(600, _flat_release_row()), (601, _flat_refused_row(detail=detail))],
    )
    board = _board(cfg, D1015)
    block = _session(board, "long-20261015")["store"]["broker_flat_release"]
    masked = f"reservation '{FLAT_MASKED_RESERVATION}' is actually held at seq 42"
    assert block == {
        "released": 0,
        "refused": 1,
        "refused_by_reason": {masked: 1},
    }
    text = sb.render_text(board)
    assert (
        f"    {sb.FLAT_RELEASE_LABEL}: 해제 0건"
        f" · 원장 거부로 아직 안 풀림 1건(«{masked}» 1건)"
        f" — {sb.flat_release.FLAT_RELEASE_NOTE}"
    ) in text
    assert FLAT_ACCOUNT not in text
    assert FLAT_ACCOUNT not in json.dumps(board, ensure_ascii=False, default=str)


def test_the_refused_release_check_quotes_the_masked_reason(
    state: Path, cfg: sb.BoardConfig
):
    """«확인» 줄도 같은 사유를 인용한다 — 그 문장 안의 계좌가 줄에 남으면 안 된다(D2)."""
    detail = f"reservation '{FLAT_RESERVATION}' is actually held at seq 42"
    _append_rows(
        state,
        "long-A05611",
        [(600, _flat_release_row()), (601, _flat_refused_row(detail=detail))],
    )
    board = _board(cfg, D1015)
    masked = f"reservation '{FLAT_MASKED_RESERVATION}' is actually held at seq 42"
    (line,) = [i for i in _issues(board, sb.WARN) if sb.FLAT_RELEASE_REFUSED_ISSUE in i]
    assert f"long-20261015: {sb.FLAT_RELEASE_REFUSED_ISSUE} 1건(«{masked}» 1건)" in line
    assert FLAT_ACCOUNT not in line


def test_a_refusal_without_a_detail_is_counted_as_an_unknown_reason(
    state: Path, cfg: sb.BoardConfig
):
    """사유 칸이 없는 거부도 세어야 한다 — 사유가 없다고 거부가 없던 것이 아니다."""
    _append_rows(
        state,
        "long-A05611",
        [
            (600, _flat_release_row()),
            (
                601,
                (
                    sb.flat_release.BROKER_FLAT_RELEASE_HELD_KIND,
                    {
                        "account": FLAT_ACCOUNT,
                        "instrument": "A05611",
                        "verdict": sb.flat_release.RCL_REFUSED_VERDICT,
                        "command_id": f"broker-flat-release-{FLAT_RESERVATION}",
                    },
                ),
            ),
        ],
    )
    block, text = _flat(cfg)
    assert block == {
        "released": 0,
        "refused": 1,
        "refused_by_reason": {sb.FLAT_RELEASE_NO_DETAIL: 1},
    }
    assert f"원장 거부로 아직 안 풀림 1건(«{sb.FLAT_RELEASE_NO_DETAIL}» 1건)" in text


def test_a_release_of_an_earlier_trading_day_is_not_counted_today(
    state: Path, cfg: sb.BoardConfig
):
    """잎은 세션을 누적한다 — 어제 풀린 예약을 오늘 줄에 세우면 운영자가 오늘을 잘못 읽는다."""
    earlier = f"resv-{FLAT_ACCOUNT}-A05611-p0"
    _append_rows(
        state,
        "long-A05611",
        [(600, _flat_release_row(trading_date="20261014", reservation=earlier))],
    )
    block, text = _flat(cfg)
    assert block is None
    assert sb.FLAT_RELEASE_LABEL not in text
    _append_rows(state, "long-A05611", [(601, _flat_release_row())])
    assert _flat(cfg)[0] == {"released": 1, "refused": 0, "refused_by_reason": {}}


def test_a_refusal_of_an_earlier_trading_day_is_not_counted_today(
    state: Path, cfg: sb.BoardConfig
):
    """거부 행에는 거래일 칸이 없다 — 날은 같은 명령의 앞 해제 행이 말한다."""
    earlier = f"resv-{FLAT_ACCOUNT}-A05611-p0"
    _append_rows(
        state,
        "long-A05611",
        [
            (600, _flat_release_row(trading_date="20261014", reservation=earlier)),
            (601, _flat_refused_row(detail="disk I/O error", reservation=earlier)),
        ],
    )
    block, text = _flat(cfg)
    assert block is None
    assert sb.FLAT_RELEASE_LABEL not in text


SESSIONS = "cp3-sessions"


def _config_with(tmp_path: Path, **changes: object) -> Path:
    """커밋된 설정에서 최상위 키 몇 개만 바꾼 사본."""
    raw = yaml.safe_load(sb.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    raw.update(changes)
    path = tmp_path / "board.yaml"
    path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    return path


def _shift_journal(session: Path, extra_ms: int, *, keep: int | None = None) -> None:
    """그 세션 journal 의 ``as_of_ms`` 를 밀어 «봉이 그만큼 늦게 도착한 날» 로 만든다."""
    rows = [
        json.loads(line)
        for line in (session / "journal.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    rows = rows if keep is None else rows[:keep]
    for row in rows:
        row["as_of_ms"] += extra_ms
    (session / "journal.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def _set_counters(session: Path, **counters: int) -> None:
    """그 세션 생산자 요약의 카운터를 바꾼다(요약이 없으면 만든다)."""
    path = session / "producer" / "producer-summary.json"
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    doc.setdefault("counters", {}).update(counters)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _clock_file(session: Path, **changes: object) -> None:
    """래퍼가 적는 시계 점검 파일(계약 ``tos-cp3-clock-check/1``)의 합성 사본."""
    doc: dict[str, object] = {
        "schema": sb.CLOCK_CHECK_SCHEMA,
        "tenant": "FUTURES:A05611",
        "trading_date": "2026-10-23",
        "checked_at": "2026-10-23T08:40:05+09:00",
        "outcome": sb.CLOCK_OK,
        "offset_ms": 12,
        "warn_abs_offset_ms": 1000,
        "servers_asked": 3,
        "servers_answered": 3,
        "reason": None,
    }
    doc.update(changes)
    (session / sb.CLOCK_CHECK_FILE).write_text(
        json.dumps(doc, ensure_ascii=False), encoding="utf-8"
    )


def test_committed_producer_thresholds_sit_between_the_measured_days():
    """#1341 실측 — 정상 날 p50 2.3~2.8 s · 버린 봉 1~4, 사고 날 7.1~10.3 s · 54 와 174."""
    cfg = sb.load_config()
    assert cfg.producer == sb.ProducerConfig(
        delay_p50_warn_ms=5000,
        delay_min_samples=5,
        late_completed_warn_count=10,
    )
    assert 50 in cfg.latency_percentiles


def test_a_config_without_the_producer_block_is_refused(tmp_path: Path):
    raw = yaml.safe_load(sb.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    del raw["producer"]
    path = tmp_path / "board.yaml"
    path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValueError, match=r"키가 없다 \['producer'\]"):
        sb.load_config(path)


@pytest.mark.parametrize(
    ("block", "match"),
    [
        ({"delay_p50_warn_ms": 5000}, "producer 에 키가 없다"),
        (
            {
                "delay_p50_warn_ms": 0,
                "delay_min_samples": 5,
                "late_completed_warn_count": 10,
            },
            "producer 의 값은 1 이상이어야 한다",
        ),
        (
            {
                "delay_p50_warn_ms": 5000,
                "delay_min_samples": 0,
                "late_completed_warn_count": 0,
            },
            "producer 의 값은 1 이상이어야 한다",
        ),
        ([], "producer 가 매핑이 아니다"),
    ],
)
def test_a_bad_producer_block_is_refused(tmp_path: Path, block: object, match: str):
    with pytest.raises(ValueError, match=match):
        sb.load_config(_config_with(tmp_path, producer=block))


def test_a_display_list_without_p50_still_judges_the_delay(tmp_path: Path, state: Path):
    """보여 줄 백분위를 고치는 것으로 판정이 꺼지지 않는다 — 판은 자기 중앙값을 본다."""
    config = _config_with(tmp_path, latency_percentiles=[90])
    cfg = replace(sb.load_config(config), state_dir=state)
    assert cfg.latency_percentiles == (90,)
    proc = _fake_proc(tmp_path, state)
    _shift_journal(state / SESSIONS / "long-20261023", 7_100)
    board = _board(cfg, D1023, today=D1023, proc=proc)
    lat = _session(board, "long-20261023")["producer"]["latency_ms"]
    assert "p50" not in lat and lat["median"] == 9277
    (line,) = [i for i in _issues(board, sb.WARN) if sb.PRODUCER_DELAY_ISSUE in i]
    assert f"{sb.PRODUCER_DELAY_ISSUE} 9277ms > 5000ms" in line


def test_a_producer_delay_over_the_bound_warns_while_the_session_runs(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    """#1341 의 모양 — 지연은 journal 로 재므로 세션이 돌고 있는 그 날에 보인다."""
    proc = _fake_proc(tmp_path, state)
    before = _issues(_board(cfg, D1023, today=D1023, proc=proc), sb.BLOCK)
    _shift_journal(state / SESSIONS / "long-20261023", 7_100)
    board = _board(cfg, D1023, today=D1023, proc=proc)
    assert _session(board, "long-20261023")["status"] == "RUNNING"
    (line,) = [i for i in _issues(board, sb.WARN) if sb.PRODUCER_DELAY_ISSUE in i]
    assert line == (
        f"long-20261023: {sb.PRODUCER_DELAY_ISSUE} 9277ms > 5000ms (journal 20봉)"
        " — 지연이 생산자의 기다림 한도를 넘긴 봉은 프레임에만 들어가고"
        " 발행되지 않는다"
    )
    assert _issues(board, sb.BLOCK) == before


def test_a_producer_delay_within_the_bound_is_quiet(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    """정상 날의 실측(중앙값 2,177ms)에는 줄이 없다."""
    proc = _fake_proc(tmp_path, state)
    board = _board(cfg, D1023, today=D1023, proc=proc)
    lat = _session(board, "long-20261023")["producer"]["latency_ms"]
    assert lat["median"] == lat["p50"] == 2177
    assert not [i for i in _issues(board) if sb.PRODUCER_DELAY_ISSUE in i]


def test_fewer_journal_bars_than_the_minimum_are_not_judged(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    """부팅 직후 첫 봉 몇 개의 지연으로 올리지 않는다 — 표본 하한."""
    proc = _fake_proc(tmp_path, state)
    session = state / SESSIONS / "long-20261023"
    _shift_journal(session, 7_100, keep=cfg.producer.delay_min_samples - 1)
    board = _board(cfg, D1023, today=D1023, proc=proc)
    lat = _session(board, "long-20261023")["producer"]["latency_ms"]
    assert lat["n"] == 4 and lat["median"] > cfg.producer.delay_p50_warn_ms
    assert not [i for i in _issues(board) if sb.PRODUCER_DELAY_ISSUE in i]


@pytest.mark.parametrize(("late", "warned"), [(174, True), (10, True), (9, False)])
def test_late_completed_warns_from_the_bound_up(
    state: Path, cfg: sb.BoardConfig, late: int, warned: bool
):
    """버린 봉은 한도에 **닿으면** 올라온다(사고 날 54 · 174, 정상 날 1~4)."""
    _set_counters(
        state / SESSIONS / "long-20261022", late_completed=late, published=203
    )
    board = _board(cfg, D1022)
    lines = [i for i in _issues(board, sb.WARN) if sb.PRODUCER_LATE_ISSUE in i]
    assert bool(lines) is warned
    if warned:
        assert lines == [
            f"long-20261022: {sb.PRODUCER_LATE_ISSUE} {late}개 ≥ 10개 (발행 203개)"
            " — 그 분에는 tenant 가 틱을 받지 못했다"
        ]


def test_the_committed_days_late_completed_is_below_the_bound(cfg: sb.BoardConfig):
    """녹화된 날은 정상 날의 수(1개)다 — 문턱이 평소를 때리지 않는다."""
    board = _board(cfg, D1022)
    assert (
        _session(board, "long-20261022")["producer"]["counters"]["late_completed"] == 1
    )
    assert not [i for i in _issues(board) if sb.PRODUCER_LATE_ISSUE in i]


def test_without_a_producer_summary_the_dropped_bars_are_not_judged(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    """요약은 세션이 끝난 뒤에 생긴다 — 그 전에는 «0개» 가 아니라 판정하지 않는다."""
    proc = _fake_proc(tmp_path, state)
    session = state / SESSIONS / "long-20261023"
    assert not (session / "producer" / "producer-summary.json").exists()
    board = _board(cfg, D1023, today=D1023, proc=proc)
    assert _session(board, "long-20261023")["producer"]["counters"] is None
    assert not [i for i in _issues(board) if sb.PRODUCER_LATE_ISSUE in i]


@pytest.mark.parametrize(("offset", "signed"), [(9102, "+9102ms"), (-9102, "-9102ms")])
def test_a_skewed_clock_check_warns_with_the_signed_offset(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig, offset: int, signed: str
):
    """#1341 의 원인 — 래퍼의 판정(skewed)과 그 파일의 한도를 그대로 옮긴다."""
    proc = _fake_proc(tmp_path, state)
    before = _issues(_board(cfg, D1023, today=D1023, proc=proc), sb.BLOCK)
    _clock_file(
        state / SESSIONS / "long-20261023", outcome=sb.CLOCK_SKEWED, offset_ms=offset
    )
    board = _board(cfg, D1023, today=D1023, proc=proc)
    (line,) = [i for i in _issues(board, sb.WARN) if sb.CLOCK_SKEWED_ISSUE in i]
    assert line == (
        f"long-20261023: {sb.CLOCK_SKEWED_ISSUE} — 로컬−서버 {signed} (한도 ±1000ms)"
        " — 시계가 앞선 만큼 봉 도착 지연이 커지고, 기다림 한도를 넘긴 봉은"
        " 발행되지 않는다"
    )
    assert _issues(board, sb.BLOCK) == before
    assert (
        f"{sb.CLOCK_LABEL}: skewed · 로컬−서버 {signed} (한도 ±1000ms) · 서버 3/3"
        in sb.render_text(board)
    )


def test_an_ok_clock_check_is_a_line_and_not_an_issue(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    proc = _fake_proc(tmp_path, state)
    _clock_file(state / SESSIONS / "long-20261023")
    board = _board(cfg, D1023, today=D1023, proc=proc)
    assert not [i for i in _issues(board) if sb.CLOCK_LABEL in i]
    assert f"{sb.CLOCK_LABEL}: ok · 로컬−서버 +12ms (한도 ±1000ms) · 서버 3/3" in (
        sb.render_text(board)
    )


def test_an_unmeasured_clock_check_says_so_without_an_issue(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    """못 쟀다는 것은 시계가 틀렸다는 뜻이 아니다 — 빈 오프셋을 0 으로 그리지도 않는다."""
    proc = _fake_proc(tmp_path, state)
    _clock_file(
        state / SESSIONS / "long-20261023",
        outcome=sb.CLOCK_UNMEASURED,
        offset_ms=None,
        servers_answered=0,
        reason="no SNTP answer",
    )
    board = _board(cfg, D1023, today=D1023, proc=proc)
    assert not [i for i in _issues(board) if sb.CLOCK_LABEL in i]
    assert (
        f"{sb.CLOCK_LABEL}: unmeasured · 로컬−서버 {sb.CLOCK_OFFSET_NOT_MEASURED}"
        " (한도 ±1000ms) · 서버 0/3 · no SNTP answer" in sb.render_text(board)
    )


def test_a_session_without_a_clock_check_file_shows_nothing(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    """옛 세션과 상주 paper 세션엔 이 파일이 없다 — 없는 사실을 만들지 않는다."""
    proc = _fake_proc(tmp_path, state)
    assert not (state / SESSIONS / "long-20261023" / sb.CLOCK_CHECK_FILE).exists()
    board = _board(cfg, D1023, today=D1023, proc=proc)
    assert _session(board, "long-20261023")["producer"]["clock_check"] is None
    assert not [i for i in _issues(board) if sb.CLOCK_LABEL in i]
    assert sb.CLOCK_LABEL not in sb.render_text(board)


@pytest.mark.parametrize(
    "payload",
    [
        "{",
        '{"schema": "tos-cp3-clock-check/2", "outcome": "skewed", "offset_ms": 9102}',
        '{"schema": "tos-cp3-clock-check/1", "outcome": "SKEWED"}',
        '{"schema": "tos-cp3-clock-check/1"}',
        '["tos-cp3-clock-check/1"]',
    ],
)
def test_a_clock_check_of_another_shape_shows_nothing(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig, payload: str
):
    """모르는 모양을 읽어 «어긋났다» 고 말하지 않는다 — 읽지 못한 것은 보이지 않는다."""
    proc = _fake_proc(tmp_path, state)
    session = state / SESSIONS / "long-20261023"
    (session / sb.CLOCK_CHECK_FILE).write_text(payload, encoding="utf-8")
    board = _board(cfg, D1023, today=D1023, proc=proc)
    assert _session(board, "long-20261023")["producer"]["clock_check"] is None
    assert not [i for i in _issues(board) if sb.CLOCK_LABEL in i]
    assert sb.CLOCK_LABEL not in sb.render_text(board)


def test_a_clock_check_that_is_not_utf8_shows_nothing(
    tmp_path: Path, state: Path, cfg: sb.BoardConfig
):
    """UTF-8 이 아닌 바이트는 «없는 파일» 이다 — 그 파일 하나에 판 전체가 멈추지 않는다."""
    proc = _fake_proc(tmp_path, state)
    session = state / SESSIONS / "long-20261023"
    (session / sb.CLOCK_CHECK_FILE).write_bytes(b'{"schema": "\xff\xfe"}')
    board = _board(cfg, D1023, today=D1023, proc=proc)
    assert _session(board, "long-20261023")["producer"]["clock_check"] is None
    assert not [i for i in _issues(board) if sb.CLOCK_LABEL in i]
    assert sb.CLOCK_LABEL not in sb.render_text(board)


def _end_check_file(session: Path, **changes: object) -> None:
    """래퍼가 적는 종료 점검 파일(계약 ``tos-cp3-session-end-check/1``)의 합성 사본."""
    doc: dict[str, object] = {
        "schema": dr.END_CHECK_SCHEMA,
        "tenant": "cp3-setup-d-long",
        "symbol": "A05611",
        "trading_date": "2026-10-23",
        "checked_at": "2026-10-23T15:50:04+09:00",
        "outcome": dr.END_CHECK_FLAT,
        "rc": 0,
        "holding_qty": 0,
        "open_order_count": 0,
        "reason": None,
    }
    doc.update(changes)
    (session / dr.END_CHECK_FILE).write_text(
        json.dumps(doc, ensure_ascii=False), encoding="utf-8"
    )


def _tenant_session(state: Path, name: str, cfg: sb.BoardConfig) -> sb.TenantSession:
    return sb.read_tenant_session(
        state / SESSIONS / name, leaves={}, cfg=cfg, proc_root=None, with_store=False
    )


@pytest.mark.parametrize(
    ("record", "levels"),
    [
        pytest.param({}, [], id="flat"),
        pytest.param(
            {"outcome": dr.END_CHECK_NOT_FLAT, "rc": 3, "holding_qty": 1},
            [sb.WARN],
            id="not-flat",
        ),
        pytest.param(
            {
                "outcome": dr.END_CHECK_UNKNOWN,
                "rc": 2,
                "holding_qty": None,
                "open_order_count": None,
            },
            [sb.WARN],
            id="unknown",
        ),
        pytest.param(None, [], id="no-record"),
        pytest.param("{", [sb.WARN], id="unreadable"),
    ],
)
def test_the_evenings_own_end_check_decides_the_check_line(
    state: Path, cfg: sb.BoardConfig, record: object, levels: list[str]
):
    """평탄이 **증명된** 저녁에만 줄이 없다 — 모름도 읽지 못한 기록도 «확인» 이다.

    기록이 없는 세션(선물 tenant 는 물어볼 브로커가 없다)은 아무 줄도 내지 않는다.
    """
    session_dir = state / SESSIONS / "long-20261023"
    if isinstance(record, str):
        (session_dir / dr.END_CHECK_FILE).write_text(record, encoding="utf-8")
    elif record is not None:
        _end_check_file(session_dir, **record)
    issues = sb.end_check_issues(_tenant_session(state, "long-20261023", cfg))
    assert [level for level, _ in issues] == levels


def _copy_run(state: Path, src: str, dst: str, *, started: str) -> Path:
    """같은 트리의 다른 실행 하나 — 로그 첫 시각만 옮겨 «마지막 실행» 순서를 만든다."""
    target = state / SESSIONS / dst
    shutil.copytree(state / SESSIONS / src, target)
    log = target / "session.log"
    lines = log.read_text(encoding="utf-8").splitlines()
    lines[0] = re.sub(r"^(\S+ )\S+", rf"\g<1>{started}", lines[0])
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def _carried_lines(board: dict) -> list[str]:
    return [i for i in _issues(board, sb.BLOCK) if sb.END_CHECK_CARRIED_ISSUE in i]


@pytest.mark.parametrize(
    ("previous", "levels"),
    [
        pytest.param(
            (("long-20261022", dr.END_CHECK_UNKNOWN),),
            [sb.WARN],
            id="previous-unknown",
        ),
        pytest.param(
            (
                ("long-20261022", dr.END_CHECK_UNKNOWN),
                ("long-20261015", dr.END_CHECK_NOT_FLAT),
            ),
            [sb.WARN, sb.BLOCK],
            id="not-flat-then-unknown",
        ),
        pytest.param(
            (
                ("long-20261022", dr.END_CHECK_UNKNOWN),
                ("long-20261015", dr.END_CHECK_FLAT),
            ),
            [sb.WARN],
            id="flat-then-unknown",
        ),
        pytest.param(
            (
                ("long-20261022", dr.END_CHECK_UNKNOWN),
                ("long-20261015", dr.END_CHECK_UNKNOWN),
            ),
            [sb.WARN],
            id="unknown-twice",
        ),
    ],
)
def test_an_unknown_previous_end_check_warns_the_receiving_session(
    state: Path,
    cfg: sb.BoardConfig,
    previous: tuple[tuple[str, str], ...],
    levels: list[str],
):
    for name, outcome in previous:
        day = name[-8:]
        unknown = outcome == dr.END_CHECK_UNKNOWN
        _end_check_file(
            state / SESSIONS / name,
            trading_date=f"{day[:4]}-{day[4:6]}-{day[6:]}",
            outcome=outcome,
            rc=2 if unknown else 3,
            holding_qty=None if unknown else 1,
            open_order_count=None if unknown else 0,
        )
    _end_check_file(state / SESSIONS / "long-20261023")
    issues = sb.end_check_issues(
        _tenant_session(state, "long-20261023", cfg),
        earlier=[_tenant_session(state, name, cfg) for name, _ in previous],
    )
    assert [level for level, _ in issues] == levels


@pytest.mark.parametrize(
    ("previous", "qty", "orders", "tail"),
    [
        pytest.param("long-20261022", 1, None, "미체결 모름", id="previous-day"),
        pytest.param("long-20261015", 2, 1, "미체결 1건", id="skips-a-recordless-day"),
    ],
)
def test_a_leftover_that_came_into_the_next_session_blocks_that_day(
    state: Path,
    cfg: sb.BoardConfig,
    previous: str,
    qty: int,
    orders: int | None,
    tail: str,
):
    """#1446 — 앞 거래일에 남은 것이 다음 세션으로 넘어온 거래일은 «막힘» 이다.

    기록이 없는 날은 건너뛴다 — 점검받지 않은 하루가 그 뒤의 이월을 가리지 않는다.
    """
    day = previous[-8:]
    _end_check_file(
        state / SESSIONS / previous,
        trading_date=f"{day[:4]}-{day[4:6]}-{day[6:]}",
        outcome=dr.END_CHECK_NOT_FLAT,
        rc=3,
        holding_qty=qty,
        open_order_count=orders,
    )
    _end_check_file(state / SESSIONS / "long-20261023")
    board = _board(cfg, D1023)
    (line,) = _carried_lines(board)
    assert line == (
        f"long-20261023: {sb.END_CHECK_CARRIED_ISSUE} · {day} 의 마지막 실행"
        f" {previous}: 평탄하지 않다 · 보유 {qty}주 · {tail}"
    )
    assert not [i for i in _issues(board) if sb.END_CHECK_LEFT_ISSUE in i]


def test_the_days_last_run_decides_what_carried_over(state: Path, cfg: sb.BoardConfig):
    """장중에 멎은 실행이 `flat` 이어도 이어 뜬 실행이 남긴 것은 다음 날로 넘어간다.

    주식 세션 이름에는 실행 번호가 들어 있어 이름으로 묶으면 이 «막힘» 이 통째로 빠진다
    — 묶는 열쇠는 `tree_id` 다(12-21 `stock-r1` · `stock-r2` 가 그 꼴이었다).
    """
    _end_check_file(state / SESSIONS / "long-20261022", trading_date="2026-10-22")
    _end_check_file(
        _copy_run(state, "long-20261022", "long-r2-20261022", started="12:00:00"),
        trading_date="2026-10-22",
        outcome=dr.END_CHECK_NOT_FLAT,
        rc=3,
        holding_qty=1,
        open_order_count=0,
    )
    board = _board(cfg, D1023)
    (line,) = _carried_lines(board)
    assert line == (
        f"long-20261023: {sb.END_CHECK_CARRIED_ISSUE} · 20261022 의 마지막 실행"
        " long-r2-20261022: 평탄하지 않다 · 보유 1주 · 미체결 0건"
    )


def test_an_older_run_of_the_same_number_is_not_the_previous_day(
    state: Path, cfg: sb.BoardConfig
):
    """다시 뜬 실행 번호가 제 옛 저녁을 앞 거래일로 삼지 않는다 — 앞 거래일은 날짜가 정한다."""
    _end_check_file(
        _copy_run(state, "long-20261015", "long-r2-20261015", started="12:00:00"),
        trading_date="2026-10-15",
        outcome=dr.END_CHECK_NOT_FLAT,
        rc=3,
        holding_qty=1,
        open_order_count=0,
    )
    _end_check_file(state / SESSIONS / "long-20261022", trading_date="2026-10-22")
    _copy_run(state, "long-20261023", "long-r2-20261023", started="12:00:00")
    board = _board(cfg, D1023)
    assert not _carried_lines(board)
