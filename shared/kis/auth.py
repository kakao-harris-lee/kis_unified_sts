"""
KIS API 인증 관리 모듈 (통합)

CP-3 생산자와 브로커 프로브가 쓰는 동기 토큰 발급·파일 캐시.
- 주식/선물 모두 지원
- 파일 기반 토큰 캐싱
- 실전/모의 환경 지원
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

TOKEN_EXPIRED_MSG_CODES = {"EGW00123"}
TOKEN_EXPIRED_MESSAGE_SNIPPETS = (
    "기간이 만료된 token",
    "expired token",
    "token expired",
)


def is_token_expired_error(payload: Any) -> bool:
    """Return True when a KIS response says the access token is expired.

    KIS can reject a token before our local cache timestamp reaches the refresh
    buffer, especially when another process reissues a token for the same app.
    Callers use this to invalidate the local cache and reissue.
    """
    if isinstance(payload, dict):
        msg_cd = str(payload.get("msg_cd") or payload.get("message") or "")
        if msg_cd in TOKEN_EXPIRED_MSG_CODES:
            return True
        text = json.dumps(payload, ensure_ascii=False)
    else:
        text = str(payload or "")

    lowered = text.lower()
    return any(snippet.lower() in lowered for snippet in TOKEN_EXPIRED_MESSAGE_SNIPPETS)


# =============================================================================
# Configuration
# =============================================================================


@dataclass
class KISAuthConfig:
    """KIS API 인증 설정

    YAML 설정 파일에서 로드되는 인증 관련 설정.

    Attributes:
        app_key: KIS API 앱 키
        app_secret: KIS API 앱 시크릿
        is_real: 실전투자 여부 (False: 모의투자)
        token_cache_dir: 토큰 캐시 파일 저장 디렉토리
        token_expiry_buffer_seconds: 토큰 만료 전 갱신 버퍼 (초)
        request_timeout_seconds: API 요청 타임아웃 (초)
    """

    app_key: str = ""
    app_secret: str = ""
    is_real: bool = True
    token_cache_dir: str | None = None
    token_expiry_buffer_seconds: int = 600  # 10분 전 갱신
    request_timeout_seconds: int = 30

    def __post_init__(self):
        # 환경변수 폴백
        if not self.app_key:
            self.app_key = os.getenv("KIS_APP_KEY", "")
        if not self.app_secret:
            self.app_secret = os.getenv("KIS_APP_SECRET", "")
        if not self.token_cache_dir:
            self.token_cache_dir = os.getenv("KIS_TOKEN_CACHE_DIR") or None

    @property
    def base_url(self) -> str:
        """API 기본 URL (실전/모의 환경에 따라 다름)"""
        if self.is_real:
            return "https://openapi.koreainvestment.com:9443"
        return "https://openapivts.koreainvestment.com:29443"

    @property
    def token_cache_path(self) -> Path:
        """토큰 캐시 파일 경로"""
        if self.token_cache_dir:
            cache_dir = Path(self.token_cache_dir)
        else:
            # 기본값: 현재 작업 디렉토리
            cache_dir = Path.cwd()

        # 실전/모의 구분하여 별도 파일 사용
        suffix = "real" if self.is_real else "mock"
        return cache_dir / f".kis_token_{suffix}"


# =============================================================================
# Token Cache
# =============================================================================


@dataclass
class TokenCache:
    """토큰 캐시 데이터"""

    app_key: str
    token: str
    expires_at: float  # Unix timestamp
    issued_at: str  # ISO format datetime

    def is_valid(self, buffer_seconds: int = 60) -> bool:
        """토큰이 유효한지 확인 (버퍼 시간 고려)"""
        return time.time() < (self.expires_at - buffer_seconds)

    def to_dict(self) -> dict[str, Any]:
        """딕셔너리로 변환"""
        return {
            "app_key": self.app_key,
            "token": self.token,
            "expires_at": self.expires_at,
            "issued_at": self.issued_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TokenCache:
        """딕셔너리에서 생성"""
        return cls(
            app_key=data.get("app_key", ""),
            token=data.get("token", ""),
            expires_at=data.get("expires_at", 0),
            issued_at=data.get("issued_at", ""),
        )


# =============================================================================
# Secure Token Cache Save
# =============================================================================


def _save_token_cache_secure(cache: TokenCache, cache_path: Path) -> None:
    """토큰 캐시를 0o600 권한으로, 내용까지 atomic 하게 저장.

    Args:
        cache: 저장할 토큰 캐시
        cache_path: 저장 경로

    Raises:
        OSError: 파일 생성/쓰기 실패
    """
    cache_path = Path(cache_path)
    # SAFETY: 같은 디렉터리의 tmp 에 0o600 으로 쓰고 os.replace 로 갈아끼운다 —
    # 자리에서 덮어쓰면 (a) 생성과 chmod 사이에 토큰이 world-readable 로 노출되고,
    # (b) CP-3 생산자와 band 프로브가 공유하는 캐시를 읽는 쪽이 잘린 파일을 보고
    # 불필요한 재발급을 유발한다 (2026-10-16, PR #906 리뷰 4라운드).
    tmp_path = cache_path.with_name(f".{cache_path.name}.{os.getpid()}.tmp")

    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(cache.to_dict(), f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, cache_path)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise


# =============================================================================
# KIS Auth Manager
# =============================================================================


class KISAuthManager:
    """KIS API 인증 관리자 (통합)

    주식/선물 모두 지원하는 동기 인증 관리자.

    Features:
        - 파일 기반 토큰 캐싱
        - 실전/모의 환경 지원
        - app_key 검증으로 잘못된 캐시 사용 방지

    Usage:
        >>> config = KISAuthConfig(app_key="...", app_secret="...")
        >>> auth = KISAuthManager(config)
        >>> token = auth.get_token()
        >>> headers = auth.get_auth_headers()
    """

    def __init__(self, config: KISAuthConfig, use_singleton: bool = True):
        """
        Args:
            config: 인증 설정
            use_singleton: 무시된다 — 호출부 호환을 위해서만 받는다
        """
        self.config = config
        _ = use_singleton
        self._token: str | None = None
        self._expires_at: float = 0
        self._lock = threading.Lock()

        # 파일 캐시에서 토큰 로드
        self._load_from_cache()

    # -------------------------------------------------------------------------
    # Cache Management
    # -------------------------------------------------------------------------

    def _load_from_cache(self) -> bool:
        """파일 캐시에서 토큰 로드"""
        cache_path = self.config.token_cache_path

        if not cache_path.exists():
            return False

        try:
            with open(cache_path) as f:
                data = json.load(f)

            cache = TokenCache.from_dict(data)

            # app_key 검증 (다른 계정 토큰 사용 방지)
            if cache.app_key != self.config.app_key:
                logger.debug("Token cache app_key mismatch, ignoring")
                return False

            # 유효성 검증
            if not cache.is_valid(self.config.token_expiry_buffer_seconds):
                logger.debug("Token cache expired, will refresh")
                return False

            self._token = cache.token
            self._expires_at = cache.expires_at

            remaining = int(cache.expires_at - time.time())
            logger.info(
                f"[KISAuth] Loaded token from cache "
                f"(expires in {remaining}s, ~{remaining // 3600}h)"
            )
            return True

        except (OSError, json.JSONDecodeError, KeyError) as e:
            logger.warning(f"[KISAuth] Failed to load token cache: {e}")
            return False

    def _save_to_cache(self):
        """토큰을 파일 캐시에 저장"""
        cache_path = self.config.token_cache_path

        try:
            cache = TokenCache(
                app_key=self.config.app_key,
                token=self._token or "",
                expires_at=self._expires_at,
                issued_at=datetime.now().isoformat(),
            )

            # 디렉토리 생성
            cache_path.parent.mkdir(parents=True, exist_ok=True)

            # 보안: os.open으로 파일 생성과 동시에 권한 설정 (atomic)
            _save_token_cache_secure(cache, cache_path)

            logger.debug(f"[KISAuth] Token cached to {cache_path}")

        except OSError as e:
            logger.warning(f"[KISAuth] Failed to save token cache: {e}")

    @property
    def token_expires_at(self) -> float:
        """현재 토큰의 만료 시각 (epoch 초). 토큰이 없으면 ``0``.

        호출자가 «이 토큰이 내 작업보다 오래 사는가» 를 물을 수 있게 하는
        읽기 전용 창구. 토큰을 발급하지도, 갱신하지도 않는다.
        """
        return self._expires_at

    def invalidate(self):
        """토큰 무효화 (재발급 강제)"""
        with self._lock:
            self._token = None
            self._expires_at = 0

            cache_path = self.config.token_cache_path
            if cache_path.exists():
                cache_path.unlink()
                logger.info("[KISAuth] Token invalidated")

    # -------------------------------------------------------------------------
    # Token Validation
    # -------------------------------------------------------------------------

    def _is_token_valid(self) -> bool:
        """현재 토큰이 유효한지 확인"""
        if not self._token:
            return False
        return time.time() < (
            self._expires_at - self.config.token_expiry_buffer_seconds
        )

    # -------------------------------------------------------------------------
    # Sync API
    # -------------------------------------------------------------------------

    def get_token(self) -> str:
        """토큰 반환 (필요시 동기 갱신)

        Returns:
            유효한 액세스 토큰

        Raises:
            ValueError: 인증 정보 누락 또는 토큰 발급 실패
        """
        with self._lock:
            if self._is_token_valid():
                return self._token  # type: ignore

            return self._issue_token_sync()

    def _issue_token_sync(self) -> str:
        """토큰 동기 발급"""
        import requests

        if not self.config.app_key or not self.config.app_secret:
            raise ValueError("KIS_APP_KEY and KIS_APP_SECRET must be set")

        url = f"{self.config.base_url}/oauth2/tokenP"
        payload = {
            "grant_type": "client_credentials",
            "appkey": self.config.app_key,
            "appsecret": self.config.app_secret,
        }

        try:
            resp = requests.post(
                url,
                json=payload,
                timeout=self.config.request_timeout_seconds,
            )
            data = resp.json()

            if "access_token" not in data:
                raise ValueError(f"Token issue failed: {data}")

            expires_in = data.get("expires_in")
            # SAFETY: expires_in 이 없는 응답을 24시간으로 가정하면, 실제 만료 뒤
            # 모든 호출이 EGW00123 을 받을 때까지 캐시가 그 토큰을 유효하다고 적는다.
            # 공식 응답 계약(auth_token)에 항상 있는 값이므로 없으면 발급 실패다.
            if (
                not isinstance(expires_in, int)
                or isinstance(expires_in, bool)
                or expires_in <= 0
            ):
                # SAFETY: 이 본문에는 발급된 access_token 이 들어 있다 — 통째로
                # 예외에 싣지 않는다(아래 logger.error 가 그대로 찍는다).
                raise ValueError(
                    "Token issue failed: no usable expires_in in the token response "
                    f"(msg_cd={data.get('msg_cd')!r})"
                )

            self._token = data["access_token"]
            self._expires_at = time.time() + expires_in

            logger.info(
                f"[KISAuth] Token issued (expires in {expires_in}s, "
                f"~{expires_in // 3600}h)"
            )

            # 캐시 저장
            self._save_to_cache()

            return self._token

        except Exception as e:
            logger.error(f"[KISAuth] Token issue failed: {e}")
            raise

    def get_auth_headers(self) -> dict[str, str]:
        """인증 헤더 반환 (Sync)

        Returns:
            API 요청에 필요한 인증 헤더 딕셔너리
        """
        token = self.get_token()
        return {
            "content-type": "application/json",
            "authorization": f"Bearer {token}",
            "appkey": self.config.app_key,
            "appsecret": self.config.app_secret,
        }
