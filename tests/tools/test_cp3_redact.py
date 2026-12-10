"""``tools/tos_cp3/redact.py`` — 내보내는 문서에서 경로와 계좌를 지운다.

사례는 ``tests/fixtures/tos/redaction-cases.json`` 하나를 양쪽(내보내기 · 웹)이
함께 본다. ``services/`` 는 ``tools/`` 를 import 할 수 없으므로 구현이 둘인데,
**사례표는 하나**여야 두 쪽이 갈라지는 것을 테스트가 잡는다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from tools.tos_cp3 import redact as r

_CASES = json.loads(
    (
        Path(__file__).resolve().parents[1]
        / "fixtures"
        / "tos"
        / "redaction-cases.json"
    ).read_text(encoding="utf-8")
)


def test_the_placeholders_match_the_shared_fixture() -> None:
    """두 쪽이 다른 자리 표시를 쓰면 화면에 두 가지 «지움» 이 생긴다."""
    assert _CASES["path_placeholder"] == r.PATH_PLACEHOLDER
    assert _CASES["account_placeholder"] == r.ACCOUNT_PLACEHOLDER


@pytest.mark.parametrize("case", _CASES["redacted"], ids=lambda c: c["why"])
def test_every_leaking_shape_is_redacted(case: dict[str, str]) -> None:
    assert r.redact_text(case["input"]) == case["expected"]


@pytest.mark.parametrize("case", _CASES["kept"], ids=lambda c: c["why"])
def test_a_careless_rule_would_break_these_and_must_not(case: dict[str, str]) -> None:
    """사유를 지우면 안 된다 — 경로만 자리 표시로 바뀌고 문장은 남는다."""
    assert r.redact_text(case["input"]) == case["input"]


@pytest.mark.parametrize("case", _CASES["keyed"], ids=lambda c: c["why"])
def test_the_key_decides_these_and_both_sides_must_decide_alike(
    case: dict[str, str],
) -> None:
    """키가 정하는 사례 — 면제는 키 이름만이 아니라 **값의 모양**까지 본다(#1217)."""
    out = r.redact_document({case["key"]: case["input"]})
    assert out[case["key"]] == case["expected"]


def test_the_fixture_is_not_empty() -> None:
    """빈 표 위에서 위 세 루프가 공허하게 통과하지 않게."""
    assert len(_CASES["redacted"]) >= 33
    assert len(_CASES["kept"]) >= 16
    assert len(_CASES["keyed"]) >= 10


def test_configured_account_values_are_removed_even_when_the_pattern_misses() -> None:
    """패턴은 모양만 안다 — 실제로 설정된 값은 모양과 상관없이 지운다."""
    env = {"KIS_STOCK_ACCOUNT_NO": "50205915", "HOME": "/home/deploy"}
    values = r.account_values_from_env(env)
    assert values == {"50205915"}
    assert "50205915" not in r.redact_text("acct 50205915", account_values=values)
    # …그리고 계좌와 무관한 변수의 값은 건드리지 않는다.
    assert r.account_values_from_env({"HOME": "/home/deploy"}) == frozenset()


def test_a_too_short_account_value_is_ignored() -> None:
    """두세 글자를 문서 전체에서 지우면 멀쩡한 문장이 깨진다."""
    assert r.account_values_from_env({"ACCOUNT": "12"}) == frozenset()


def test_the_state_root_is_removed_even_if_the_path_rule_changed() -> None:
    """상태 루트만은 규칙과 무관하게 반드시 지워지도록 따로 건넨다."""
    out = r.redact_text(
        "leaf under /srv/state/tos/leaf", extra_paths=["/srv/state/tos"]
    )
    assert "/srv/state/tos" not in out


def test_the_walk_reaches_every_string_including_keys_and_nested_lists() -> None:
    """키를 고르지 않는 것이 요점이다 — 새 필드도 기본적으로 지워진 채 나간다."""
    document: dict[str, Any] = {
        "issues": [
            {"level": "막힘", "text": "ABORT: see /home/deploy/.local/state/tos/x"}
        ],
        "nested": {"deep": [["/home/deploy/secret"]]},
        "a_field_added_tomorrow": "/home/deploy/also-this",
        "/home/deploy/as-a-key": 1,
        "untouched": 42,
        "nothing": None,
    }
    out = r.redact_document(document)
    rendered = json.dumps(out, ensure_ascii=False)
    assert "/home/deploy" not in rendered
    assert out["issues"][0]["level"] == "막힘"
    assert out["issues"][0]["text"] == "ABORT: see <경로>"
    assert out["nested"]["deep"] == [["<경로>"]]
    assert out["a_field_added_tomorrow"] == "<경로>"
    assert r.PATH_PLACEHOLDER in list(out)
    assert out["untouched"] == 42
    assert out["nothing"] is None


def test_an_extra_path_that_is_a_substring_of_a_key_renames_nothing() -> None:
    """키는 스키마가 정한 이름이다 — 부분 일치로 바꾸면 그 필드가 문서에서 사라진다.

    ``extra_paths`` 는 통째 치환이라, 호출자가 건넨 상대 경로가 키의 부분 문자열이면
    키가 자리 표시로 바뀐다(#1306: ``CP3_DAILY_SESSION_REF=tax_krw``). 값은 그대로
    지운다 — 중첩 아래까지.
    """
    out = r.redact_document(
        {"tax_krw": "under tax_krw", "nested": {"tax_krw": ["under tax_krw"]}},
        extra_paths=["tax_krw"],
    )
    assert list(out) == ["tax_krw", "nested"]
    assert out["tax_krw"] == f"under {r.PATH_PLACEHOLDER}"
    assert list(out["nested"]) == ["tax_krw"]
    assert out["nested"]["tax_krw"] == [f"under {r.PATH_PLACEHOLDER}"]


def test_the_pattern_and_configured_account_rules_still_reach_keys() -> None:
    """키에서 빠지는 것은 호출자가 건넨 ``extra_paths`` 뿐이고 나머지는 그대로다."""
    out = r.redact_document(
        {"계좌 50205915": 1, "5020591501": 2}, account_values={"5020591501"}
    )
    assert set(out) == {f"계좌 {r.ACCOUNT_PLACEHOLDER}", r.ACCOUNT_PLACEHOLDER}


def test_a_broker_order_number_survives_but_the_same_digits_in_prose_do_not() -> None:
    """``broker_execution_id`` 는 주문번호다 — 가리면 브로커에서 찾을 길이 없다.

    그 키에서 빠지는 것은 「10자리니까 계좌일 것」 이라는 **추측**뿐이고, 같은
    숫자가 자유 텍스트에 있으면 그대로 지운다.
    """
    out = r.redact_document(
        {"broker_execution_id": "0000027053", "reason": "odno 0000027053 미접수"}
    )
    assert out["broker_execution_id"] == "0000027053"
    assert out["reason"] == "odno <계좌> 미접수"


def test_a_real_account_value_is_removed_even_from_an_identifier_key() -> None:
    """면제는 패턴 추측에만 해당한다 — 실제 계좌 값은 어느 키에서도 지운다."""
    out = r.redact_document(
        {"broker_execution_id": "5020591501"}, account_values={"5020591501"}
    )
    assert out["broker_execution_id"] == "<계좌>"


def test_a_policy_can_leave_the_schema_names_alone_and_still_redact_values() -> None:
    """키를 **이름으로 대조하는** 문서는 키가 하나 바뀌면 통째로 거부된다.

    설정된 계좌 값이 그 이름 중 하나와 같으면(``…ACCOUNT…=tax_krw``) 그 필드가
    사라진다. 그래서 그런 문서를 닫는 자리는 키를 그대로 두고 — 값은 그대로 다 지운다.
    """
    out = r.redact_document(
        {
            "tax_krw": "/home/deploy/x",
            "계좌 50205915": {"5020591501": "acct 5020591501"},
        },
        account_values={"5020591501"},
        policy=r.DocumentPolicy(mask_keys=False),
    )
    assert list(out) == ["tax_krw", "계좌 50205915"]
    assert out["tax_krw"] == r.PATH_PLACEHOLDER
    assert list(out["계좌 50205915"]) == ["5020591501"]
    assert out["계좌 50205915"]["5020591501"] == f"acct {r.ACCOUNT_PLACEHOLDER}"


def test_a_declared_vocabulary_is_exempt_only_when_the_value_has_its_shape() -> None:
    """닫힌 어휘는 비밀이 무엇이든 그 자리에 있는 낱말이다 — 가리면 뜻만 잃는다.

    면제는 **값의 모양**까지 본다(:data:`SHA_KEYS` 와 같은 규칙). 같은 키에 든 다른
    값은 전과 같이 지운다 — 키 이름만으로 면제하면 그 자리에 든 경로가 그대로 나간다.
    """
    policy = r.DocumentPolicy(vocabulary={"role": re.compile("strategy|canary")})
    out = r.redact_document(
        {"role": "strategy", "label": "strategy", "note": ["strategy"]},
        extra_paths=["strategy"],
        policy=policy,
    )
    assert out["role"] == "strategy"
    assert out["label"] == r.PATH_PLACEHOLDER
    assert out["note"] == [r.PATH_PLACEHOLDER]
    other = r.redact_document(
        {"role": "/home/deploy/x", "nested": {"role": "strategy-and-more"}},
        extra_paths=["more"],
        policy=policy,
    )
    assert other["role"] == r.PATH_PLACEHOLDER
    assert other["nested"]["role"] == f"strategy-and-{r.PATH_PLACEHOLDER}"


def test_a_count_map_has_its_data_keys_redacted_and_merged() -> None:
    """키가 **자료**인 셈 매핑은 키도 지운다 — 같아진 칸은 더해서 합친다.

    ``exits_by_rule`` 의 규칙 id 는 선언에서, ``impossible_by_reason`` 의 사유 코드는
    런타임 기록에서 온다. 그 키를 그대로 내보내면 그 안의 계좌가 공개 표면으로 나가고,
    지운 뒤 같아진 두 칸 중 하나를 버리면 그 날의 건수가 줄어든다.
    """
    out = r.redact_document(
        {
            "exits_by_rule": {"R-50205915-A": 2, "R-50205915-B": 3, "R-OTHER": 1},
            "contract": {"50205915": 1},
        },
        account_values={"50205915"},
        policy=r.DocumentPolicy(
            count_maps=frozenset({"exits_by_rule"}), mask_keys=False
        ),
    )
    assert out["exits_by_rule"] == {
        f"R-{r.ACCOUNT_PLACEHOLDER}-A": 2,
        f"R-{r.ACCOUNT_PLACEHOLDER}-B": 3,
        "R-OTHER": 1,
    }
    merged = r.redact_document(
        {"exits_by_rule": {"R-50205915-A": 2, "R-50205916-A": 3}},
        account_values={"50205915", "50205916"},
        policy=r.DocumentPolicy(
            count_maps=frozenset({"exits_by_rule"}), mask_keys=False
        ),
    )
    assert merged["exits_by_rule"] == {f"R-{r.ACCOUNT_PLACEHOLDER}-A": 5}
    assert out["contract"] == {"50205915": 1}
