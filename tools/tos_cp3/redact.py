#!/usr/bin/env python3
"""내보내는 문서에서 호스트 경로와 계좌를 지운다 — 키를 고르지 않고 **전부** 훑어서.

``/tos`` 는 Cloudflare Access 뒤에서 인터넷에 열려 있고 앱 자체 인증이 없다. 그런데
상태판과 종목 문서가 싣는 문장 중 여럿은 **자유 텍스트**다 — 러너의 ``die`` 메시지
(``$TENANT_CUSTODY_ROOT`` · ``$TENANT_LOG`` · ``$DATA_LEAF`` 를 그대로 끼워 넣는다),
``f"{type(exc).__name__}: {exc}"`` 로 만든 잎/달력 오류, 그리고 그 문장들을 다시
감싼 상태판 이슈. 실제 사고 모양(#1179 리뷰): 세션 로그의
``ABORT: cannot create data leaf /home/deploy/.local/state/tos/...`` 한 줄이
``board.json`` 에 세 번 실려 라우트를 타고 브라우저까지 갔다.

**키를 골라 지우지 않는다.** 「이 필드는 자유 텍스트니까 여기만」 식으로 막으면
다음에 필드가 하나 늘어날 때 조용히 새는 길이 생긴다 — 실제로 그래서 샜다. 그래서
:func:`redact_document` 는 완성된 문서를 통째로 걸어 **모든 문자열 잎**(과 키)을
지운다. 새 필드는 기본적으로 지워진 채 나간다.

면제는 선언으로만 열린다(:class:`DocumentPolicy`) — 읽는 쪽이 값의 **뜻**으로
대조하는 닫힌 어휘(``schema`` · ``role`` · 날짜)와, 반대로 키가 **자료**인 셈
매핑(``exits_by_rule``)이다. 어느 쪽도 「이 문서의 키는 전부 코드의 글자」 를 전제하지
않는다: 자료인 키는 이름으로 선언하고 그 키는 값과 같이 지운다.

**기본은 경로를 통째로 지우는 것이다.** basename 만 남기는 선택지가 있지만, 이
저장소의 basename 은 잎 이름(``A05612``)이나 계좌 지문처럼 **그 자체가 식별자**인
경우가 많다. 가장 안전한 쪽을 고른다 — :data:`PATH_PLACEHOLDER` 하나로 바꾼다.

지우는 것이 **사유를 지우지는 않는다**: 「무엇이 막혔나」 는 문장에 그대로 남고
경로만 자리 표시로 바뀐다. 운영자가 경로를 봐야 하면 호스트의 로그에 있다.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "ACCOUNT_ENV_SUBSTRING",
    "ACCOUNT_PLACEHOLDER",
    "DEFAULT_POLICY",
    "IDENTIFIER_KEYS",
    "PATH_PLACEHOLDER",
    "SHA_KEYS",
    "DocumentPolicy",
    "account_values_from_env",
    "redact_document",
    "redact_mapping",
    "redact_text",
]

#: 경로가 있던 자리. 사람이 읽는 문장 안에 들어가므로 한국어로 적는다.
PATH_PLACEHOLDER = "<경로>"

#: 계좌로 보이는 수가 있던 자리.
ACCOUNT_PLACEHOLDER = "<계좌>"

#: 웹 URL. 스킴과 호스트는 그대로 돌려주되(경로 규칙이 ``//host/path`` 를 잘라
#: 주소를 반쪽으로 만들지 않게) **호스트 뒤의 경로는 아래에서 다시 본다**.
#:
#: SAFETY: http(s) 만이다 — ``file:///home/…`` · ``sqlite:////home/…`` 는 스킴을 쓴 호스트 경로이고, 일반 ``\w+://`` 면제는 그걸 그대로 내보낸다
_URL = r"(?P<url>https?://[^\s'\"<>]*)"

#: 매치한 URL 을 ``scheme://host`` 와 그 뒤 경로로 가른다.
_URL_PARTS = re.compile(
    r"(?P<scheme>https?://)(?:(?P<userinfo>[^/@\s'\"<>]*)@)?"
    r"(?P<host>[^/\s'\"<>]*)(?P<path>.*)"
)

#: 대시보드 라우트 경로. 그대로 둔다 — ``/api/tos/status`` 는 이 서비스의 공개
#: 표면이고, 가리면 안내 문장이 «<경로>» 가 된다.
#:
#: SAFETY: 실제 표면(``/api/tos/``)에만 걸고 뒤에 상위 이동이나 알려진 루트가 있으면 면제를 거둔다 — ``/api/../home/deploy/x`` 는 라우트가 아니라 호스트 경로인데 이전 ``/api/`` 접두 면제가 통째로 내보냈다
_ROUTE = r"(?P<route>(?<![A-Za-z0-9_./])/api/tos/[A-Za-z0-9_.\-/]*)"

#: 면제를 잃게 하는 모양: 상위 이동(``..``) 또는 파일시스템 루트 구획.
#: 라우트 꼬리와 URL 경로에 같은 규칙을 쓴다.
_UNSAFE_IN_EXEMPT = re.compile(
    r"\.\.|/\.|/(?:home|tmp|var|mnt|root|etc|usr|opt|srv|data)(?:/|$)",
    re.IGNORECASE,
)

#: 상위 이동 묶음 — ``root/api/../../home/…`` 의 호스트 경로를 상위 이동부터
#: 잘라, 화면에 ``../..`` 만 남지 않게 한다.
_TRAVERSAL = r"(?P<traversal>(?:/\.\.)+/[A-Za-z0-9_./@%+\-]*)"

#: ASCII 단어에 바로 붙은 절대 경로(``data_leaf/home/…``). POSIX 규칙의
#: lookbehind 가 거부하는 모양이라 따로 받는다. 잘 알려진 루트만 — 단어 뒤의
#: 평범한 두 구획 경로까지 쓸어 담지 않기 위해서다.
_GLUED_ROOT = (
    r"(?P<glued>/(?i:home|tmp|var|mnt|root|etc|usr|opt|srv|data)"
    r"/[A-Za-z0-9_./@%+\-]*)"
)

#: 윈도 경로. ``C:\...`` · ``C:/...`` 와 ``\\wsl$\...`` 같은 UNC.
_WINDOWS = (
    r"(?P<win>(?<![A-Za-z0-9_])"
    r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.$-]+\\)[^\s'\"<>]*)"
)

#: ``$HOME/...`` · ``${TENANT_CUSTODY_ROOT}/...`` — 러너가 끼워 넣는 모양.
_SHELL = r"(?P<shell>\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/[A-Za-z0-9_./@%+\-]*)"

#: 절대 경로 토큰. ``~/`` 로 시작하거나 ``/`` 구획이 둘 이상인 덩어리.
#:
#: 앞이 ASCII 단어 문자나 ``.`` 이면 매치하지 않는다 — ``0/143`` 같은 비율을
#: 경로로 오인하지 않기 위해서다. 한글은 여기서 **빠진다**: ``잎/home/deploy/x``
#: 처럼 조사 바로 뒤에 붙은 경로가 그대로 새 나갔다(#1179 리뷰 LOW).
#: 구획을 둘 이상 요구하므로 ``확인/막힘`` · ``손익/pnl`` 은 경로가 아니다.
# SAFETY: 한글은 앞 문맥 규칙에서 빠진다 — 조사 바로 뒤에 붙은 경로(``잎/home/deploy/x``)가 그대로 새 나갔다(#1179 리뷰 LOW)
_POSIX = (
    r"(?P<posix>(?<![A-Za-z0-9_.])"
    r"(?:~/[A-Za-z0-9_./@%+\-]*|/[A-Za-z0-9_.@%+\-]+(?:/[A-Za-z0-9_.@%+\-]*)+))"
)

#: ``.local/state/tos/...`` 처럼 숨은 디렉터리로 시작하는 상대 경로. 첫 구획에
#: 글자가 있어야 한다 — 아니면 ``.5/2`` 가 경로로 읽혀 소수 쌍이 가려진다.
_RELATIVE = (
    r"(?P<rel>(?<![A-Za-z0-9_./~])"
    r"\.[A-Za-z0-9_\-]*[A-Za-z][A-Za-z0-9_\-]*(?:/[A-Za-z0-9_.@%+\-]+)+)"
)

_PATH_TOKEN = re.compile(
    "|".join(
        (_URL, _WINDOWS, _SHELL, _ROUTE, _TRAVERSAL, _GLUED_ROOT, _POSIX, _RELATIVE)
    )
)

#: 따옴표 안이 경로로 시작하면 **닫는 따옴표까지** 지운다 — 공백이 든 경로의
#: 꼬리(``'/home/deploy/my data/x.yaml'`` 의 ``my data/x.yaml``)가 남지 않게.
_QUOTED_PATH = re.compile(
    r"""(['"])((?:~?/|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/|[A-Za-z]:[\\/]|\\\\)[^'"]*)\1"""
)

_ASCII_LETTER = re.compile(r"[A-Za-z]")

#: 계좌 번호 모양. 하이픈 형(``12345678-01``)과 10~12 자리 숫자.
#:
#: 자릿수 하한이 10 인 이유는 이 문서들이 정상적으로 싣는 수가 전부 그 아래이기
#: 때문이다 — 세션 이름의 날짜(``20261125``, 8자리) · 종목(``000660``, 6자리) ·
#: 원화 가격(7자리 이하). 하한을 8 로 내리면 날짜가 전부 가려진다.
_HYPHENATED_ACCOUNT = re.compile(r"(?<!\d)\d{8}-\d{2}(?!\d)")
_BARE_ACCOUNT = re.compile(r"(?<!\d)\d{10,12}(?!\d)")

#: 계좌라고 **이름표가 붙은** 8자리. ``CANO=50205915`` · ``계좌 50205915``.
#:
#: SAFETY: 이름표 없는 8자리는 절대 지우지 않는다 — 거래일(20261125)이 전부 가려진다
_LABELLED_ACCOUNT = re.compile(
    r"((?:CANO|ACNO|ACCT|ACCOUNT|계좌)[A-Za-z0-9_가-힣]*"  # 「계좌번호」 까지
    r"(?:\s*(?:no|num|number)\.?)?"  # 「acct no」 · 「Account No.」
    r"\s*[:=]?\s*)(\d{8})(?![\d-])",
    re.IGNORECASE,
)

#: 이 글자를 이름에 담은 환경변수의 값은 계좌로 보고 지운다
#: (``KIS_STOCK_ACCOUNT_NO`` · ``KIS_FUTURES_ACCOUNT_NO`` …).
ACCOUNT_ENV_SUBSTRING = "ACCOUNT"

#: 계좌 **패턴** 규칙에서 빼는 키.
#:
#: SAFETY: broker_execution_id 는 주문번호(odno)이지 계좌가 아니다 — 10자리라 계좌 패턴에 걸리는데, 가리면 운영자가 브로커에서 그 주문을 찾을 길이 사라진다
#:
#: 경로 규칙과 「환경변수에서 읽은 **실제 계좌 값**」 규칙은 이 키에도 그대로
#: 적용된다. 빠지는 것은 「10자리니까 계좌일 것」 이라는 추측뿐이다.
IDENTIFIER_KEYS = frozenset({"broker_execution_id"})

#: 커밋 sha 를 싣는 키. :data:`IDENTIFIER_KEYS` 와 달리 **값이 sha 모양일 때만**
#: 계좌 패턴에서 뺀다.
#:
#: 이 키 하나뿐이다 — ``day_report`` 의 ``revision.sha``(웹 쪽
#: ``DaysRevision.sha``). ``session_inputs`` · ``produce_fields`` · bars 문서의
#: ``sha256`` 은 어느 redactor 도 거치지 않으므로 넣지 않는다.
SHA_KEYS = frozenset({"sha"})

#: 커밋 sha 통째 — 16진 7~40자. #1217: ``a1234567890bcdef…`` 안의 10자리 숫자열이
#: :data:`_BARE_ACCOUNT` 에 걸려 고정 리비전 표기가 깨지고 ``redacted=true`` 경고가
#: 거짓으로 떴다.
#:
#: SAFETY: 키 이름만으로 면제하지 않고 값이 sha 모양일 때만 면제한다 — `revision.sha` 는 고정 리비전 파일의 한 줄과 러너 로그의 `source_revision` 에서 그대로 읽은 값이라 무엇이든 들어올 수 있고, 키만 보고 면제하면 그 자리에 든 계좌가 공개 표면으로 나간다
#:
#: SAFETY: ``a``~``f`` 를 하나 요구한다 — 순수 10~12자리 숫자는 16진으로도 유효하면서 계좌 모양 그대로다. 실제 sha 가 그 모양일 확률((10/16)^10 미만, 40자 전체면 사실상 0)보다 계좌가 새는 쪽이 비싸므로, 숫자뿐인 값은 가린다
# SAFETY: 커밋 sha 를 통째로 알아보지 않으면 그 안의 10자리 숫자열이 :data:`_BARE_ACCOUNT` 에 걸려 고정 리비전 표기가 깨지고 ``redacted=true`` 경고가 거짓으로 뜬다(#1217)
_COMMIT_SHA = re.compile(r"(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}", re.IGNORECASE)


def _masks_account_pattern(key: str | None, value: str) -> bool:
    """그 키의 그 값에 「계좌처럼 보이는 수」 규칙을 걸지."""
    if key in IDENTIFIER_KEYS:
        return False
    return not (key in SHA_KEYS and _COMMIT_SHA.fullmatch(value))


@dataclass(frozen=True)
class DocumentPolicy:
    """그 문서의 이름들에 관한 선언 — 무엇이 닫힌 어휘이고 무엇이 자료인가.

    기본값은 이 모듈의 원래 규칙이다(모든 키와 값을 지우고 면제는 :data:`SHA_KEYS` ·
    :data:`IDENTIFIER_KEYS` 뿐). 읽는 쪽이 필드 **이름**과 **값의 뜻**으로 대조하는
    문서만 이 선언을 건넨다.

    ``vocabulary`` 는 「키 이름 → 그 어휘의 모양」 이고, 값이 **그 모양일 때만** 그 잎을
    그대로 둔다 — :data:`SHA_KEYS` 와 같은 규칙이다(키 이름만으로 면제하지 않는다).
    닫힌 어휘의 낱말은 비밀이 무엇이든 그 자리에 있으므로 가려서 숨길 것이 없고,
    가리면 읽는 쪽이 그 값의 뜻을 잃는다 — ``schema`` 한 글자가 바뀌면 문서 전체가
    «모르는 스키마» 이고, ``role`` 이 바뀌면 전략 tenant 가 하나도 없는 문서가 된다.
    그 모양이 아닌 값은 그 필드에서도 전과 같이 지운다.

    ``count_maps`` 는 키가 **자료**인 셈 매핑들의 이름이다(``exits_by_rule`` 의 규칙
    id 는 선언에서, ``impossible_by_reason`` 의 사유 코드는 런타임 기록에서 온다).
    그 키에는 계좌 값과 경로를 그대로 걸고, 지운 뒤 같아진 칸은 더해서 합친다.

    ``mask_keys`` 를 끄면 키는 하나도 바뀌지 않는다(``count_maps`` 는 예외다). 읽는
    쪽이 필드 이름으로 대조하는 문서에서 끈다 — 설정된 계좌 값이 그 이름 중 하나와
    같으면(``…ACCOUNT…=tax_krw``) 그 필드가 사라져 문서가 통째로 거부된다.
    """

    vocabulary: Mapping[str, re.Pattern[str]] = field(default_factory=dict)
    count_maps: frozenset[str] = frozenset()
    mask_keys: bool = True


#: 선언이 없는 문서의 규칙 — 모든 키와 값을 지운다.
DEFAULT_POLICY = DocumentPolicy()


def account_values_from_env(
    environ: Mapping[str, str] | None = None,
) -> frozenset[str]:
    """환경에 설정된 계좌 값들 — 이름에 ``ACCOUNT`` 를 담은 변수의 값.

    값 자체로 지우므로 패턴이 놓치는 모양(짧은 계좌 · 접미사가 붙은 것)도 걸린다.
    너무 짧은 값은 버린다 — 두세 글자를 문서 전체에서 지우면 멀쩡한 문장이 깨진다.
    """
    items = (os.environ if environ is None else environ).items()
    return frozenset(
        value.strip()
        for name, value in items
        if ACCOUNT_ENV_SUBSTRING in name.upper() and len(value.strip()) >= 6
    )


def _replace_path_token(match: re.Match[str]) -> str:
    """한 토큰을 자리 표시로 — URL·라우트·숫자뿐인 비율은 원문 그대로.

    두 면제는 조건부다: 꼬리에 상위 이동이나 파일시스템 루트가 있으면 라우트·
    URL 을 쓴 호스트 경로이므로 그 꼬리는 면제를 잃는다.
    """
    token = match.group(0)
    if match.lastgroup == "route":
        return PATH_PLACEHOLDER if _UNSAFE_IN_EXEMPT.search(token) else token
    if match.lastgroup == "url":
        parts = _URL_PARTS.fullmatch(token)
        if parts is None:  # pragma: no cover - 매치했으면 반드시 쪼개진다
            return token
        # SAFETY: userinfo 는 자격증명이다 — 주소를 살리려고 `user:pw@` 까지 내보내면 그게 유출이다
        origin = f"{parts.group('scheme')}{parts.group('host')}"
        path = parts.group("path")
        if path and _UNSAFE_IN_EXEMPT.search(path):
            return f"{origin}{PATH_PLACEHOLDER}"
        return token if parts.group("userinfo") is None else f"{origin}{path}"

    # SAFETY: 「3 /378」 처럼 숫자뿐인 덩어리는 비율이지 경로가 아니다 — 지우면 측정값이 사라진다
    if match.lastgroup == "posix" and not _ASCII_LETTER.search(token):
        return token
    return PATH_PLACEHOLDER


def redact_text(
    text: str,
    *,
    account_values: Iterable[str] = (),
    extra_paths: Iterable[str] = (),
    mask_account_pattern: bool = True,
) -> str:
    """한 문장에서 경로와 계좌를 자리 표시로 바꾼다.

    Args:
        text: 바꿀 문장.
        account_values: 지울 실제 계좌 값(환경에서 읽은 것).
        extra_paths: 지울 경로 문자열(상태 루트 등). 절대 경로 규칙이 이미 잡지만,
            규칙이 바뀌어도 상태 루트만은 반드시 지워지게 따로 받는다.
        mask_account_pattern: ``False`` 면 「계좌처럼 보이는 수」 규칙을 끈다
            (:func:`_masks_account_pattern` 이 정하는 키·값에만 쓴다).
    """
    out = text
    # 긴 것부터 — 짧은 접두가 긴 값을 반쪽만 지우는 일이 없게.
    for value in sorted((v for v in extra_paths if v), key=len, reverse=True):
        out = out.replace(value, PATH_PLACEHOLDER)
    # 따옴표가 먼저다 — 토큰 규칙이 공백에서 끊고 나면 꼬리만 남은 채 닫힌다.
    out = _QUOTED_PATH.sub(lambda m: f"{m.group(1)}{PATH_PLACEHOLDER}{m.group(1)}", out)
    out = _PATH_TOKEN.sub(_replace_path_token, out)
    for value in sorted((v for v in account_values if v), key=len, reverse=True):
        out = out.replace(value, ACCOUNT_PLACEHOLDER)
    if mask_account_pattern:
        out = _HYPHENATED_ACCOUNT.sub(ACCOUNT_PLACEHOLDER, out)
        out = _LABELLED_ACCOUNT.sub(rf"\1{ACCOUNT_PLACEHOLDER}", out)
        out = _BARE_ACCOUNT.sub(ACCOUNT_PLACEHOLDER, out)
    return out


def _redact_counts(
    value: Mapping[Any, Any],
    *,
    account_values: Sequence[str],
    extra_paths: Sequence[str],
    policy: DocumentPolicy,
) -> dict[Any, Any]:
    """키가 자료인 셈 매핑 — 키에도 계좌·경로를 걸고, 같아진 칸은 **더해서** 합친다."""
    out: dict[Any, Any] = {}
    for key, item in value.items():
        name = (
            redact_text(key, account_values=account_values, extra_paths=extra_paths)
            if isinstance(key, str)
            else key
        )
        counted = redact_document(
            item, account_values=account_values, extra_paths=extra_paths, policy=policy
        )
        previous = out.get(name)
        # SAFETY: 지운 뒤 이름이 같아진 두 칸을 더하지 않고 덮으면 그 날의 건수가 조용히 줄어든다
        if (
            name in out
            and isinstance(previous, (int, float))
            and isinstance(counted, (int, float))
        ):
            out[name] = previous + counted
        else:
            out[name] = counted
    return out


def redact_document(
    value: Any,
    *,
    account_values: Iterable[str] = (),
    extra_paths: Iterable[str] = (),
    policy: DocumentPolicy = DEFAULT_POLICY,
    _key: str | None = None,
) -> Any:
    """문서를 통째로 걸으며 **모든** 문자열(키와 값)을 :func:`redact_text` 에 건다.

    이 함수의 일은 「어느 필드가 위험한가」 를 알지 않는 것이다. 내보내기가 필드를
    하나 더해도 기본값이 「지워진 채 나간다」 가 되게 하는 것이 전부다.

    키에는 호출자가 건넨 ``extra_paths`` 만 걸지 않는다 — 키는 스키마가 정한 이름이고
    ``extra_paths`` 는 통째 치환이라, 상대 경로가 키의 부분 문자열이면 그 필드의 이름이
    바뀐다(#1306). 패턴 규칙과 ``account_values`` 는 키에도 그대로 적용한다.

    ``policy`` 는 그 문서가 자기 이름들에 대해 선언하는 예외다(:class:`DocumentPolicy`).
    선언이 없으면 위 규칙 그대로다.
    """
    # SAFETY: 「이 필드는 자유 텍스트니까 여기만」 으로 막으면 다음에 필드가 하나 늘어날 때 조용히 새는 길이 생긴다 — 실제로 그래서 샜다(#1179 리뷰)
    # SAFETY: 키에는 호출자가 건넨 ``extra_paths`` 를 걸지 않는다 — 통째 치환이라 상대 경로가 키의 부분 문자열이면 그 필드의 이름이 바뀐다(#1306)
    values = tuple(account_values)
    paths = tuple(extra_paths)
    if isinstance(value, str):
        shape = policy.vocabulary.get(_key) if _key is not None else None
        # SAFETY: 닫힌 어휘는 그 **모양일 때만** 면제한다 — 키 이름만 보고 면제하면 그 자리에 든 자유 텍스트나 계좌가 공개 표면으로 나간다
        if shape is not None and shape.fullmatch(value):
            return value
        return redact_text(
            value,
            account_values=values,
            extra_paths=paths,
            mask_account_pattern=_masks_account_pattern(_key, value),
        )
    if isinstance(value, Mapping):
        if _key in policy.count_maps:
            return _redact_counts(
                value, account_values=values, extra_paths=paths, policy=policy
            )
        return {
            (
                redact_text(key, account_values=values)
                if policy.mask_keys and isinstance(key, str)
                else key
            ): redact_document(
                item,
                account_values=values,
                extra_paths=paths,
                policy=policy,
                _key=key,
            )
            for key, item in value.items()
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [
            redact_document(
                item,
                account_values=values,
                extra_paths=paths,
                policy=policy,
                _key=_key,
            )
            for item in value
        ]
    return value


def redact_mapping(
    document: Mapping[str, Any],
    *,
    account_values: Iterable[str] = (),
    extra_paths: Iterable[str] = (),
    policy: DocumentPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """문서 하나를 지운 결과 — 최상위가 매핑임을 타입으로 말하는 입구.

    :func:`redact_document` 는 어떤 값이든 받는 walker 라 반환이 ``Any`` 다. 문서를
    닫는 자리에서는 ``dict`` 임이 분명하므로, 내보내기 쪽이 ``Any`` 를 돌려주지
    않도록 여기서 한 번 좁힌다.
    """
    redacted = redact_document(
        dict(document),
        account_values=account_values,
        extra_paths=extra_paths,
        policy=policy,
    )
    if not isinstance(redacted, dict):  # pragma: no cover - 위 분기상 닿지 않는다
        raise TypeError("redact_document가 매핑을 돌려주지 않았다")
    return redacted
