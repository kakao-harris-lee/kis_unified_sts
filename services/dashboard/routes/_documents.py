from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, TypeVar

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_PROJECTION_PATH = "data/tos_runtime/operator_projection.json"

ResponseT = TypeVar("ResponseT")


def exported_document_path(
    subdirectory: str | None = None, document_name: str | None = None
) -> Path:
    raw = os.environ.get("TOS_OPERATOR_PROJECTION_PATH", _DEFAULT_PROJECTION_PATH)
    path = Path(raw)
    if not path.is_absolute():
        path = _REPO_ROOT / path
    if subdirectory is None:
        return path
    path = path.parent / subdirectory
    return path if document_name is None else path / document_name


class DocumentReadError(Exception):
    def __init__(
        self,
        *,
        age_seconds: float | None = None,
        error: Exception | None = None,
        value: object = None,
        expected: str | int | None = None,
    ) -> None:
        super().__init__()
        self.age_seconds = age_seconds
        self.error = error
        self.value = value
        self.expected = expected


class DocumentAbsent(DocumentReadError):
    pass


class DocumentInvalidJson(DocumentReadError):
    pass


class DocumentUnreadable(DocumentReadError):
    pass


class DocumentNotObject(DocumentReadError):
    pass


class DocumentUnsupportedSchema(DocumentReadError):
    pass


def read_json_document(
    path: Path,
    *,
    schema_field: str = "schema_version",
    expected_schema: str | int = 1,
    file_age: bool = True,
) -> tuple[dict[str, Any], float | None]:
    age_seconds: float | None = None
    try:
        # Read age and content from the same inode across an atomic replacement.
        with path.open(encoding="utf-8") as stream:
            if file_age:
                delta = time.time() - os.fstat(stream.fileno()).st_mtime
                age_seconds = delta if delta >= 0 else None
            payload = json.load(stream)
    except FileNotFoundError as exc:
        raise DocumentAbsent() from exc
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise DocumentInvalidJson(error=exc, age_seconds=age_seconds) from exc
    except OSError as exc:
        raise DocumentUnreadable(error=exc, age_seconds=age_seconds) from exc

    if not isinstance(payload, dict):
        raise DocumentNotObject(age_seconds=age_seconds)

    schema = payload.get(schema_field)
    # Strict type equality keeps JSON true from passing as schema_version 1.
    if type(schema) is not type(expected_schema) or schema != expected_schema:
        raise DocumentUnsupportedSchema(
            value=schema, expected=expected_schema, age_seconds=age_seconds
        )

    return payload, age_seconds


def unavailable_response(
    response_type: type[ResponseT],
    logger: logging.Logger,
    log_name: str,
    reason: str,
    path: Path,
    age_seconds: float | None = None,
    *,
    level: int = logging.WARNING,
    **response_fields: Any,
) -> ResponseT:
    logger.log(level, "%s unavailable (%s): %s", log_name, reason, path)
    return response_type(
        available=False,
        reason=reason,
        age_seconds=age_seconds,
        **response_fields,
    )
