"""The tenant's DECLARATION: what computes this session's published fields."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.indicators.fields import (  # noqa: E402
    VENUE_TICK_LADDER,
    FieldError,
    FieldsDocument,
    PriceGrid,
    parse_fields_document,
)
from tools.tos_cp3.live_producer.band_line import (  # noqa: E402
    BandLineError,
    load_tick_ladder,
)
from tools.tos_cp3.live_producer.config import LiveProducerRefused  # noqa: E402
from tools.tos_cp3.produce_fields import (  # noqa: E402
    OpenAnchor,
    ProduceFieldsError,
    assert_declaration_binds_to_the_run,
    assert_dsl_refs_are_published,
    assert_publish_matches_critical_inputs,
)

#: The tree file whose ``price_band_ticks`` IS the venue tick ladder — the
#: runtime enforces this same table, so the declaration snaps to the grid the
#: order will be judged against rather than to a second copy of it.
VENUE_POLICY_NAME = "venue_constraint_policy.yaml"


def fields_yaml_of(tenant_tree: Path) -> Path:
    """The declaration a tenant tree publishes from."""
    return tenant_tree / "fields.yaml"


def tenant_grids(tenant_tree: Path, document: FieldsDocument) -> dict[str, PriceGrid]:
    """The price grid behind every name *document* snaps to, read from the tree.

    Empty when the declaration snaps to nothing, so a tenant without a ladder
    (the futures trees carry one ``tick_size``, not a table) never reads one.
    """
    names = {entry.snap.grid for entry in document.publish if entry.snap is not None}
    if not names:
        return {}
    return {VENUE_TICK_LADDER: load_tick_ladder(tenant_tree / VENUE_POLICY_NAME)}


def load_declaration(
    tenant_tree: Path, *, anchor: OpenAnchor
) -> tuple[FieldsDocument, dict[str, PriceGrid], dict[str, Any]]:
    """Load and bind the tenant's ``fields.yaml``, or refuse to start."""
    fields_yaml = fields_yaml_of(tenant_tree)
    try:
        raw_bytes = fields_yaml.read_bytes()
        document = parse_fields_document(yaml.safe_load(raw_bytes.decode("utf-8")))
        assert_dsl_refs_are_published(
            document, strategies_dir=tenant_tree / "strategies"
        )
        assert_publish_matches_critical_inputs(
            document, policy_path=tenant_tree / "critical_input_policy.yaml"
        )
        assert_declaration_binds_to_the_run(document, anchor=anchor)
        grids = tenant_grids(tenant_tree, document)
    except (
        FieldError,
        ProduceFieldsError,
        BandLineError,
        OSError,
        yaml.YAMLError,
    ) as exc:
        raise LiveProducerRefused(
            f"{fields_yaml}: the tenant declaration is not usable for this "
            f"session — {exc}"
        ) from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise LiveProducerRefused(
            f"{fields_yaml}: the tenant declaration is not usable for this "
            f"session — binding it ended in a raw lookup/coercion error "
            f"({type(exc).__name__}: {exc})"
        ) from exc
    record = {
        "stage": "declaration",
        "fields_yaml": str(fields_yaml),
        "fields_yaml_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "schema": document.schema,
        "catalog": document.catalog,
        "published": [entry.name for entry in document.publish],
        "grids": sorted(grids),
    }
    return document, grids, record
