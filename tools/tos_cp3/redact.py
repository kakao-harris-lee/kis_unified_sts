#!/usr/bin/env python3
"""내보내는 문서에서 호스트 경로와 계좌를 지운다 — 키를 고르지 않고 **전부** 훑어서."""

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

PATH_PLACEHOLDER = "<경로>"

ACCOUNT_PLACEHOLDER = "<계좌>"

#: SAFETY: http(s) 만이다 — ``file:///home/…`` · ``sqlite:////home/…`` 는 스킴을 쓴 호스트 경로이고, 일반 ``\w+://`` 면제는 그걸 그대로 내보낸다
_URL = r"(?P<url>https?://[^\s'\"<>]*)"

_URL_PARTS = re.compile(
    r"(?P<scheme>https?://)(?:(?P<userinfo>[^/@\s'\"<>]*)@)?"
    r"(?P<host>[^/\s'\"<>]*)(?P<path>.*)"
)

#: SAFETY: 실제 표면(``/api/tos/``)에만 걸고 뒤에 상위 이동이나 알려진 루트가 있으면 면제를 거둔다 — ``/api/../home/deploy/x`` 는 라우트가 아니라 호스트 경로인데 이전 ``/api/`` 접두 면제가 통째로 내보냈다
_ROUTE = r"(?P<route>(?<![A-Za-z0-9_./])/api/tos/[A-Za-z0-9_.\-/]*)"

_UNSAFE_IN_EXEMPT = re.compile(
    r"\.\.|/\.|/(?:home|tmp|var|mnt|root|etc|usr|opt|srv|data)(?:/|$)",
    re.IGNORECASE,
)

_TRAVERSAL = r"(?P<traversal>(?:/\.\.)+/[A-Za-z0-9_./@%+\-]*)"

_GLUED_ROOT = (
    r"(?P<glued>/(?i:home|tmp|var|mnt|root|etc|usr|opt|srv|data)"
    r"/[A-Za-z0-9_./@%+\-]*)"
)

_WINDOWS = (
    r"(?P<win>(?<![A-Za-z0-9_])"
    r"(?:[A-Za-z]:[\\/]|\\\\[A-Za-z0-9_.$-]+\\)[^\s'\"<>]*)"
)

_SHELL = r"(?P<shell>\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/[A-Za-z0-9_./@%+\-]*)"

# SAFETY: 한글은 앞 문맥 규칙에서 빠진다 — 조사 바로 뒤에 붙은 경로(``잎/home/deploy/x``)가 그대로 새 나갔다(#1179 리뷰 LOW)
_POSIX = (
    r"(?P<posix>(?<![A-Za-z0-9_.])"
    r"(?:~/[A-Za-z0-9_./@%+\-]*|/[A-Za-z0-9_.@%+\-]+(?:/[A-Za-z0-9_.@%+\-]*)+))"
)

_RELATIVE = (
    r"(?P<rel>(?<![A-Za-z0-9_./~])"
    r"\.[A-Za-z0-9_\-]*[A-Za-z][A-Za-z0-9_\-]*(?:/[A-Za-z0-9_.@%+\-]+)+)"
)

_PATH_TOKEN = re.compile(
    "|".join(
        (_URL, _WINDOWS, _SHELL, _ROUTE, _TRAVERSAL, _GLUED_ROOT, _POSIX, _RELATIVE)
    )
)

_QUOTED_PATH = re.compile(
    r"""(['"])((?:~?/|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/|[A-Za-z]:[\\/]|\\\\)[^'"]*)\1"""
)

_ASCII_LETTER = re.compile(r"[A-Za-z]")

_HYPHENATED_ACCOUNT = re.compile(r"(?<!\d)\d{8}-\d{2}(?!\d)")
_BARE_ACCOUNT = re.compile(r"(?<!\d)\d{10,12}(?!\d)")

#: SAFETY: 이름표 없는 8자리는 절대 지우지 않는다 — 거래일(20261125)이 전부 가려진다
_LABELLED_ACCOUNT = re.compile(
    r"((?:CANO|ACNO|ACCT|ACCOUNT|계좌)[A-Za-z0-9_가-힣]*"
    r"(?:\s*(?:no|num|number)\.?)?"
    r"\s*[:=]?\s*)(\d{8})(?![\d-])",
    re.IGNORECASE,
)

ACCOUNT_ENV_SUBSTRING = "ACCOUNT"

#: SAFETY: broker_execution_id 는 주문번호(odno)이지 계좌가 아니다 — 10자리라 계좌 패턴에 걸리는데, 가리면 운영자가 브로커에서 그 주문을 찾을 길이 사라진다
#:
#: 경로 규칙과 「환경변수에서 읽은 **실제 계좌 값**」 규칙은 이 키에도 그대로
#: 적용된다. 빠지는 것은 「10자리니까 계좌일 것」 이라는 추측뿐이다.
IDENTIFIER_KEYS = frozenset({"broker_execution_id"})

SHA_KEYS = frozenset({"sha"})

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
    """그 문서의 이름들에 관한 선언 — 무엇이 닫힌 어휘이고 무엇이 자료인가."""

    vocabulary: Mapping[str, re.Pattern[str]] = field(default_factory=dict)
    count_maps: frozenset[str] = frozenset()
    mask_keys: bool = True


DEFAULT_POLICY = DocumentPolicy()


def account_values_from_env(
    environ: Mapping[str, str] | None = None,
) -> frozenset[str]:
    """환경에 설정된 계좌 값들 — 이름에 ``ACCOUNT`` 를 담은 변수의 값."""
    items = (os.environ if environ is None else environ).items()
    return frozenset(
        value.strip()
        for name, value in items
        if ACCOUNT_ENV_SUBSTRING in name.upper() and len(value.strip()) >= 6
    )


def _replace_path_token(match: re.Match[str]) -> str:
    """한 토큰을 자리 표시로 — URL·라우트·숫자뿐인 비율은 원문 그대로."""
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
    """한 문장에서 경로와 계좌를 자리 표시로 바꾼다."""
    out = text
    for value in sorted((v for v in extra_paths if v), key=len, reverse=True):
        out = out.replace(value, PATH_PLACEHOLDER)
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
    """문서를 통째로 걸으며 **모든** 문자열(키와 값)을 :func:`redact_text` 에 건다."""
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
    """문서 하나를 지운 결과 — 최상위가 매핑임을 타입으로 말하는 입구."""
    redacted = redact_document(
        dict(document),
        account_values=account_values,
        extra_paths=extra_paths,
        policy=policy,
    )
    if not isinstance(redacted, dict):  # pragma: no cover - 위 분기상 닿지 않는다
        raise TypeError("redact_document가 매핑을 돌려주지 않았다")
    return redacted
