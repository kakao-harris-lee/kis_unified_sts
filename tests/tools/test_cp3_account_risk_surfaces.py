"""A5 — 계좌 위험이 **보이는** 자리: 상태판 · 내보내기 · 라우트 모델.

[#1330](https://github.com/kakao-harris-lee/kis_unified_sts/issues/1330) 5 번.
한 합성 세계에서 같은 판정이 세 표면을 지나며 바뀌지 않는 것이 이 파일의 일이다 —
운영자가 CLI 와 화면에서 **다른 수치**를 보는 순간 둘 다 못 믿게 된다.

합성 호스트(잎 · 세션 · 봉 문서 · 트리 · 설정)는
:mod:`tests.tools.test_cp3_account_risk_facts` 의 builder 를 그대로 쓴다. 상태판에는
네 경로를 모두 못 박으므로 출하 설정 · 실 상태 디렉터리 · 실제 시세는 읽지 않는다.

재현: ``PYTHONPATH=.:tos/src:tos/runtime/src python -m pytest
tests/tools/test_cp3_account_risk_surfaces.py -q``
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import tests.tools.test_cp3_account_risk_facts as leaves
from tools.tos_cp3 import account_risk as ar
from tools.tos_cp3 import account_risk_records as arr
from tools.tos_cp3 import export_bars
from tools.tos_cp3 import export_status as ex
from tools.tos_cp3 import status_board as sb

ALIAS = leaves.ALIAS
TENANT = leaves.TENANT
EVALUATED = leaves.EVALUATED

world = leaves.world


@pytest.fixture(autouse=True)
def _no_projection_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """봉 뿌리는 세계의 것만 본다 — 호스트의 환경 변수가 새어 들면 측정이 달라진다."""
    monkeypatch.delenv(export_bars.PROJECTION_DIR_ENV, raising=False)


def cfg_of(world: leaves.World) -> sb.BoardConfig:
    return replace(sb.load_config(), state_dir=world.state)


def paths_of(world: leaves.World, **overrides: Any) -> sb.AccountRiskPaths:
    base: dict[str, Any] = {
        "config_path": world.config,
        "config_dir": world.trees,
        "bars_dir": world.bars_dir,
        "execution_config": world.execution,
    }
    base.update(overrides)
    return sb.AccountRiskPaths(**base)


def block_of(world: leaves.World, **overrides: Any) -> dict[str, Any]:
    """상태판이 내는 계좌 위험 블록 하나 — 판정 시각은 합성 세계의 것으로 못 박는다."""
    return sb.account_risk_block(
        cfg_of(world),
        paths=paths_of(world, **overrides),
        now=EVALUATED.replace(tzinfo=sb.KST),
        tenants=[TENANT],
    )


def _without_paths(block: dict[str, Any]) -> dict[str, Any]:
    """라우트가 떨구는 유일한 것 — 기록 파일의 경로(이미 지워진 자리 글자)."""
    accounts = []
    for row in block["accounts"]:
        records = {k: v for k, v in row["records"].items() if k != "path"}
        records["faults"] = [
            {k: v for k, v in fault.items() if k != "path"}
            for fault in row["records"]["faults"]
        ]
        accounts.append({**row, "records": records})
    return {**block, "accounts": accounts}


def board_of(world: leaves.World, **overrides: Any) -> dict[str, Any]:
    """같은 세계의 상태판 전체 — 블록은 ``build_board`` 안에서 측정된다.

    ``now`` 를 못 박는다 — 합성 세계의 거래일(12-08 · 12-09)은 실제 오늘과 무관하고,
    판정은 늘 **지금**을 재므로 실제 시계로는 아무 것도 세지 않는다.
    """
    return sb.build_board(
        cfg_of(world),
        day=leaves.DAY9,
        today=leaves.DAY9,
        proc_root=Path("/nonexistent"),
        account_risk=paths_of(world, **overrides),
        now=EVALUATED.replace(tzinfo=sb.KST),
    )


# --- 상태판 -----------------------------------------------------------------


def test_the_board_names_every_configured_account_with_its_verdict(
    world: leaves.World,
) -> None:
    """블록은 설정의 계좌마다 한 줄이고, 그 줄이 ``verdict`` 문서 전체다."""
    leaves.round_trip_world(world)

    block = block_of(world)

    assert block["error"] is None
    assert [row["account_alias"] for row in block["accounts"]] == [ALIAS]
    row = block["accounts"][0]
    assert row["schema"] == arr.VERDICT_SCHEMA
    assert row["state"] == ar.OPEN_ALLOWED
    assert row["exit_allowed"] is True
    # 판정의 시각은 **지금**이다 — 상태판이 그리는 날짜(``date``)가 아니다.
    assert (row["evaluated_day"], row["evaluated_at"]) == ("2026-12-09", "14:00")
    # 같은 세계를 A4 의 명령 경로로 재면 글자 그대로 같은 문서다.
    facts, verdict, found = arr.evaluate(
        ALIAS,
        evaluated_at=EVALUATED,
        state_dir=world.state,
        config_dir=world.trees,
        bars_dir=world.bars_dir,
        config_path=world.config,
        execution_config=world.execution,
    )
    assert row == arr.verdict_document(verdict, facts, found)


def test_a_denied_account_puts_the_reason_measured_and_limit_on_the_board(
    world: leaves.World,
) -> None:
    """손실 왕복 하나로 한도에 닿은 계좌 — 사유마다 「측정 X 한도 Y」 가 한 줄에 있다."""
    leaves.round_trip_world(
        world, exit_krw=leaves.ENTRY_KRW - 2_000, base_capital_krw=10_000
    )

    text = sb.render_text(board_of(world))

    assert sb.ACCOUNT_RISK_LABEL in text
    assert sb.ACCOUNT_RISK_STAGE_NOTE in text
    assert f"{ALIAS}  [{ar.NEW_RISK_DENIED}]" in text
    assert f"한도 {ar.DAILY_LOSS_LIMIT} 측정 2000.0 한도 1000" in text
    assert f"한도 {ar.MAX_DRAWDOWN_LIMIT} 측정 2000.0 한도 1000" in text
    assert "일 손실 2000.0 · 낙폭 2000.0 · 고점 0 · 연속 손실 1" in text
    # 열린 lot 이 없는 것은 «0 거래일» 이 아니다.
    assert "가장 오래된 lot 없음 ·" in text
    # 사유 전문을 어디서 보는지 — 상태판은 앞 둘만 적는다.
    assert "sts tos account-risk verdict --account" in text


def test_the_board_lists_only_the_first_reasons_and_counts_the_rest(
    world: leaves.World,
) -> None:
    """사유가 많아도 줄은 한 줄이다 — 나머지는 수로 센다(전문은 명령에 있다)."""
    reasons = [
        {"code": f"R{index}", "measured": index, "limit": 0, "detail": ""}
        for index in range(5)
    ]
    line = sb._fmt_account_risk(
        {
            "account_alias": ALIAS,
            "state": ar.UNKNOWN,
            "evaluated_day": "2026-12-09",
            "evaluated_at": "14:00",
            "pnl_basis": None,
            "limit_reasons": [],
            "incompleteness_reasons": reasons,
            "numbers": {},
            "measurement_gaps": [],
            "records": {"path": "", "count": 0, "faults": []},
        }
    )

    assert "R0 측정 0 한도 0" in line and "R1 측정 1 한도 0" in line
    assert "R2" not in line
    assert f"그 밖 {len(reasons) - sb.ACCOUNT_RISK_REASON_HEAD}건" in line


def test_a_config_that_cannot_be_read_is_every_account_unknown_and_no_alias(
    world: leaves.World,
) -> None:
    """설정이 곧 계좌 목록이다 — 읽지 못하면 이름을 댈 수 없고, «계좌 없음» 이 아니다."""
    leaves.round_trip_world(world)

    block = block_of(world, config_path=world.state / "absent.yaml")

    assert block["accounts"] == []
    assert block["unconfigured_tenants"] == []
    assert "absent.yaml" in (block["error"] or "")
    text = sb.render_text(board_of(world, config_path=world.state / "absent.yaml"))
    assert "설정을 읽지 못해 모든 계좌가 UNKNOWN" in text


def test_a_tenant_no_account_claims_is_named_not_silently_dropped(
    world: leaves.World,
) -> None:
    """계좌 항목을 지우는 것은 «끄기» 다 — 그 끄기가 화면에 보인다(설계 §4.1)."""
    leaves.round_trip_world(world)

    block = sb.account_risk_block(
        cfg_of(world),
        paths=paths_of(world),
        now=EVALUATED.replace(tzinfo=sb.KST),
        tenants=[TENANT, "cp3-setup-d-long", None],
    )

    assert block["unconfigured_tenants"] == ["cp3-setup-d-long"]
    # 그 블록이 상태판에 그려지면 그 tenant 의 이름이 거기 있다.
    text = sb.render_text({**board_of(world), "account_risk": block})
    assert f"{sb.ACCOUNT_RISK_NOT_CONFIGURED} — cp3-setup-d-long" in text


def test_one_accounts_failure_is_a_verdict_not_a_dead_status_board(
    world: leaves.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """예외가 올라가면 상태판과 내보내기가 통째로 멎는다 — 그 침묵은 «한도 안» 과 같다."""
    leaves.round_trip_world(world)
    monkeypatch.setattr(
        arr,
        "evaluate",
        lambda *a, **k: (_ for _ in ()).throw(OSError("leaf is a directory")),
    )

    row = block_of(world)["accounts"][0]

    assert row["account_alias"] == ALIAS
    assert row["state"] == ar.UNKNOWN
    assert [reason["code"] for reason in row["incompleteness_reasons"]] == [
        ar.COLLECT_FAILED
    ]
    assert "OSError: leaf is a directory" in row["incompleteness_reasons"][0]["detail"]
    assert row["exit_allowed"] is True


def _failing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        arr,
        "evaluate",
        lambda *a, **k: (_ for _ in ()).throw(OSError("leaf is a directory")),
    )


def test_a_row_that_measured_nothing_carries_no_zero(
    world: leaves.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """재지 못한 수는 ``null`` 이다 — 0 은 «재 보니 그만큼이다» 라는 뜻이다.

    문서 모양은 그대로 둔다(키는 다 있다). 고점 0 · 연속 손실 0 · 기록 0줄이 실리면
    화면에서 측정한 값과 구별되지 않고, 그 줄은 «한도 안» 으로 읽힌다.
    """
    leaves.round_trip_world(world)
    _failing(monkeypatch)

    row = block_of(world)["accounts"][0]

    assert set(row["numbers"]) == {
        "daily_loss_path_max_krw",
        "drawdown_path_max_krw",
        "peak_krw",
        "consecutive_losses",
        "oldest_open_lot_holding_days",
        "mdd_release_count",
        "peak_reseed_drift_krw",
        "acknowledged_past_days",
    }
    assert all(value is None for value in row["numbers"].values())
    assert row["measurement_gaps"] is None
    assert row["records"]["count"] is None and row["records"]["faults"] is None


def test_the_board_prints_an_unmeasured_row_as_unknown_not_zero(
    world: leaves.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """같은 구별이 글자에도 선다 — «알 수 없음» · «없음» · 0 은 서로 다른 사실이다."""
    leaves.round_trip_world(world)
    _failing(monkeypatch)

    text = sb.render_text(board_of(world))

    unknown = sb.ACCOUNT_RISK_NOT_MEASURED
    assert f"고점 {unknown} · 연속 손실 {unknown}" in text
    assert f"가장 오래된 lot {unknown} · MDD 해제 {unknown}" in text
    assert f"측정 공백 {unknown} · 기록 {unknown}" in text
    line = next(line for line in text.splitlines() if ALIAS in line)
    assert "0회" not in line and "0줄" not in line and "읽지 못한 줄" not in line
    # 재서 없는 값은 그대로 «없음» 이다(열린 lot 이 없는 판정된 줄) —
    # test_a_denied_account_puts_the_reason_measured_and_limit_on_the_board 가 본다.


def test_a_board_for_a_past_day_says_its_verdicts_are_from_now(
    world: leaves.World,
) -> None:
    """지난 날짜를 그리는 판에서 판정은 **지금**의 것이다 — 그 날의 «허용» 이 아니다."""
    leaves.round_trip_world(world)

    past = sb.build_board(
        cfg_of(world),
        day=leaves.DAY8,
        today=leaves.DAY9,
        proc_root=Path("/nonexistent"),
        account_risk=paths_of(world),
        now=EVALUATED.replace(tzinfo=sb.KST),
    )

    text = sb.render_text(past)
    assert "아래 판정은 지금 2026-12-09 의 것이다 — 이 판이 그리는 2026-12-08" in text
    # 오늘을 그리는 판에는 그 줄이 없다 — 판정의 날과 판의 날이 같다.
    assert "아래 판정은 지금" not in sb.render_text(board_of(world))


def test_account_risk_never_moves_the_boards_exit_code(world: leaves.World) -> None:
    """1단계는 표시 전용이다 — 거부가 세션을 못 믿게 만드는 BLOCK 이 되면 안 된다.

    상태판의 종료 코드는 ``BLOCK`` 사유의 수에서 나온다(:func:`sb.run`). 계좌 거부로
    그 코드를 1 로 만들면 cron 과 운영자가 「세션을 돌릴 수 없다」 로 읽는다 — 그것은
    2단계가 열린 뒤의 뜻이고, 지금의 뜻이 아니다. 계좌마다의 rc 는
    ``sts tos account-risk verdict`` 가 낸다.
    """
    leaves.round_trip_world(
        world, exit_krw=leaves.ENTRY_KRW - 2_000, base_capital_krw=10_000
    )

    denied = board_of(world)
    bare = sb.build_board(
        cfg_of(world),
        day=leaves.DAY9,
        today=leaves.DAY9,
        proc_root=Path("/nonexistent"),
    )

    assert denied["account_risk"]["accounts"][0]["state"] == ar.NEW_RISK_DENIED
    assert bare["account_risk"] is None
    assert denied["issues"] == bare["issues"]
    assert sb.ACCOUNT_RISK_LABEL not in "".join(
        issue["text"] for issue in denied["issues"]
    )


# --- 내보내기 ---------------------------------------------------------------


def test_the_export_carries_the_block_and_redacts_its_free_text(
    world: leaves.World,
) -> None:
    """블록은 화면이 이미 읽는 그 투영 문서로 간다 — 새 파일도 새 호출도 없다."""
    leaves.round_trip_world(world)
    board = board_of(world)

    document = ex.build_document(board, state_dir=str(world.state))

    carried = document["account_risk"]
    assert [row["account_alias"] for row in carried["accounts"]] == [ALIAS]
    # 수치는 상태판의 것 그대로고, 경로만 지워진다 — 기록 파일 자리는 자유 글자다.
    assert carried["accounts"][0]["numbers"] == (
        board["account_risk"]["accounts"][0]["numbers"]
    )
    assert "<경로>" in carried["accounts"][0]["records"]["path"]
    assert str(world.state) not in str(carried)


def test_an_export_that_did_not_measure_carries_null_not_an_empty_block() -> None:
    """측정하지 않은 것과 «계좌가 없다» 는 다른 사실이다 — 화면이 둘을 가른다."""
    document = ex.build_document({"date": "2026-12-09", "issues": []})

    assert document["account_risk"] is None


def test_the_export_asks_the_board_for_the_block_with_the_projection_root(
    world: leaves.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """봉 뿌리는 내보내기의 ``--out-dir`` 이 아니라 투영 뿌리다(A3 의 규약 그대로).

    ``--out-dir`` 을 읽는 자리로도 쓰면, 다른 데로 써 보는 한 번(dry-run)이 모든
    계좌를 ``BARS_ROOT_UNREADABLE`` 로 뒤집는다 — 판정이 **쓸 자리**에 달린다.
    """
    seen: dict[str, Any] = {}

    def spy(_cfg: sb.BoardConfig, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return {"date": "2026-12-09", "issues": []}

    monkeypatch.setattr(sb, "build_board", spy)
    monkeypatch.setattr(export_bars, "_write_atomically", lambda *a, **k: None)

    ex.export_status(
        out_dir=world.state / "elsewhere",
        state_dir=str(world.state),
        date="2026-12-09",
        proc_root=Path("/nonexistent"),
    )

    assert seen["account_risk"] == sb.AccountRiskPaths()


# --- 라우트 모델 ------------------------------------------------------------


def test_the_route_model_mirrors_the_hosts_document_key_for_key(
    world: leaves.World,
) -> None:
    """같은 세계가 CLI · 내보내기 · 라우트에 **한 문서**를 준다(브리프 §5).

    라우트 모델은 ``extra="ignore"`` 다 — 그래서 되읽은 값이 원본과 같다는 것은
    「모델이 호스트가 쓰는 키를 하나도 빠뜨리지 않았다」 는 뜻이다. 호스트가 키를
    더하거나 이름을 바꾸면 여기서 깨진다(화면에서 조용히 «알 수 없음» 이 되지 않는다).
    """
    from services.dashboard.routes.tos_status import TosStatusDocument

    leaves.round_trip_world(
        world, exit_krw=leaves.ENTRY_KRW - 2_000, base_capital_krw=10_000
    )
    document = ex.build_document(board_of(world), state_dir=str(world.state))

    parsed = TosStatusDocument.model_validate(document)

    assert parsed.account_risk is not None
    # 호스트 경로만 떨어진다 — DTO 에 ``path`` 를 선언하는 것은
    # ``test_no_host_path_digest_or_commit_is_declared_on_the_dtos`` 가 막는다.
    expected = _without_paths(document["account_risk"])
    assert parsed.account_risk.model_dump(by_alias=True) == expected
    account = parsed.account_risk.accounts[0]
    assert account.state == ar.NEW_RISK_DENIED
    assert account.exit_allowed is True
    assert account.numbers is not None
    assert account.numbers.daily_loss_path_max_krw == "2000.0"
    # 같은 수치가 A4 의 명령 문서에도 있다 — 세 표면이 같은 값을 말한다.
    facts, verdict, found = arr.evaluate(
        ALIAS,
        evaluated_at=EVALUATED,
        state_dir=world.state,
        config_dir=world.trees,
        bars_dir=world.bars_dir,
        config_path=world.config,
        execution_config=world.execution,
    )
    cli = arr.verdict_document(verdict, facts, found)
    assert cli["numbers"] == account.numbers.model_dump(by_alias=True)
    assert cli["limit_reasons"] == [
        reason.model_dump(by_alias=True) for reason in account.limit_reasons
    ]


def test_the_route_model_takes_an_older_document_without_the_block() -> None:
    """블록을 싣지 않은 옛 문서가 라우트를 깨지 않는다 — 없음은 ``None`` 이다."""
    from services.dashboard.routes.tos_status import TosStatusDocument

    parsed = TosStatusDocument.model_validate(
        {"schema_version": 1, "date": "2026-12-09", "tenants": []}
    )

    assert parsed.account_risk is None


def test_the_route_model_keeps_an_unmeasured_rows_nulls_as_nulls(
    world: leaves.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """재지 못한 줄의 ``null`` 이 라우트에서 0 이나 빈 목록으로 바뀌지 않는다."""
    from services.dashboard.routes.tos_status import TosStatusDocument

    leaves.round_trip_world(world)
    _failing(monkeypatch)
    document = ex.build_document(board_of(world), state_dir=str(world.state))

    parsed = TosStatusDocument.model_validate(document)

    assert parsed.account_risk is not None
    account = parsed.account_risk.accounts[0]
    assert account.numbers is not None
    assert account.numbers.model_dump() == dict.fromkeys(account.numbers.model_dump())
    assert account.measurement_gaps is None
    assert account.records is not None
    assert account.records.count is None and account.records.faults is None


def test_the_route_model_keeps_an_unreadable_config_as_an_error_with_no_accounts(
    world: leaves.World,
) -> None:
    from services.dashboard.routes.tos_status import TosStatusDocument

    leaves.round_trip_world(world)
    document = ex.build_document(
        board_of(world, config_path=world.state / "absent.yaml"),
        state_dir=str(world.state),
    )

    parsed = TosStatusDocument.model_validate(document)

    assert parsed.account_risk is not None
    assert parsed.account_risk.accounts == []
    assert "absent.yaml" in (parsed.account_risk.error or "")


def test_the_board_hands_the_leaves_it_already_read_to_the_account_block(
    world: leaves.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """상태판이 읽은 잎을 계좌 판정이 다시 읽지 않는다(#1333).

    상태판은 자기 칸을 채우려고 그 날 세션의 데이터 잎을 이미 읽는다. 계좌 판정이 같은
    잎을 또 열면 한 판에 두 벌이고, 그 비용은 쌓인 거래일에 비례해 는다 — 세션 종료
    내보내기가 제 제한시간 안에 끝나야 하는 자리다.
    """
    leaves.round_trip_world(world)
    leaf = str(
        leaves.leaf_path(world, tenant=TENANT, instrument=leaves.SYMBOL, tag=None)
    )
    opened: list[str] = []
    derived: list[str] = []
    read_leaf, records_of = sb.read_leaf, leaves.arf.si.live_decision_records

    def spy_read_leaf(path: Path) -> Any:
        opened.append(str(path))
        return read_leaf(path)

    def spy_records(path: Path, **kwargs: Any) -> Any:
        derived.append(str(path))
        return records_of(path, **kwargs)

    monkeypatch.setattr(sb, "read_leaf", spy_read_leaf)
    monkeypatch.setattr(leaves.arf.si, "live_decision_records", spy_records)

    board = board_of(world)

    assert board["account_risk"]["accounts"][0]["state"] == ar.OPEN_ALLOWED
    # 상태판이 그 잎을 읽었고(자기 칸을 채우려고), 계좌 판정은 그것을 넘겨받았다.
    assert opened == [leaf]
    assert derived == [leaf]
