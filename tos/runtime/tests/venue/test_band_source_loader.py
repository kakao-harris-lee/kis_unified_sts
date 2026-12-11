"""The ``_runtime.band_source`` / ``_runtime.price_scale`` loader rules — CP-3 band 원천 웨이브"""

from __future__ import annotations

from pathlib import Path

import pytest
from tos_runtime.venue import VenuePolicyConfigError, load_venue_constraint_policy
from tos_runtime.venue.band_journal import ProducerJournalBandSource

from ._documents import (
    SCHEME,
    producer_journal_band_source_runtime_extra,
    venue_policy_yaml,
)

_INSTRUMENT = "K200F"


def _write(
    tmp_path: Path,
    *,
    runtime_extra: str,
    price_min: str = "null",
    price_max: str = "null",
) -> Path:
    """A fixture venue policy with ``runtime_extra`` in its ``_runtime`` block."""
    path = tmp_path / "venue_constraint_policy.yaml"
    path.write_text(
        venue_policy_yaml(
            price_min=price_min,
            price_max=price_max,
            runtime_extra=runtime_extra,
        ),
        encoding="utf-8",
    )
    return path


def _load(path: Path):
    return load_venue_constraint_policy(path, scheme=SCHEME)


class TestEveryRuleIsReachedAlone:
    """The baseline: the unmutated declaration LOADS, and loads with the values it declared."""

    def test_no_declaration_at_all_loads_with_none_and_demands_no_price_scale(
        self, tmp_path: Path
    ) -> None:
        """Plan §4.1's 재리뷰 MEDIUM: an ABSENT key is ``null``, and a tree that declares none"""
        path = tmp_path / "venue_constraint_policy.yaml"
        path.write_text(venue_policy_yaml(), encoding="utf-8")

        loaded = load_venue_constraint_policy(path, scheme=SCHEME)

        assert loaded.band_source is None
        assert loaded.band_source_digest is None
        assert loaded.price_scale is None

    def test_an_explicit_null_declaration_is_the_same_as_absence(
        self, tmp_path: Path
    ) -> None:
        loaded = _load(
            _write(
                tmp_path,
                runtime_extra="band_source: null\n",
                price_min="100",
                price_max="500",
            )
        )

        assert loaded.band_source is None

    def test_a_price_scale_without_a_band_source_is_returned(
        self, tmp_path: Path
    ) -> None:
        """PR #927 review M1: a kis-mock boot cross-checks its codec's ``price_scale`` against"""
        loaded = _load(_write(tmp_path, runtime_extra="price_scale: 100\n"))

        assert loaded.band_source is None
        assert loaded.price_scale == 100

    @pytest.mark.parametrize("value", ["0", "-100", '"100"', "1.5", "true"])
    def test_a_malformed_price_scale_without_a_band_source_refuses(
        self, tmp_path: Path, value: str
    ) -> None:
        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(_write(tmp_path, runtime_extra=f"price_scale: {value}\n"))
        assert "_runtime.price_scale must be a positive int" in str(excinfo.value)


class TestPriceScale:
    """Plan §8 4d — the price-scale rules apply ONLY to a tree that declares a band source."""

    def test_an_absent_price_scale_refuses(self, tmp_path: Path) -> None:
        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(
                _write(
                    tmp_path,
                    runtime_extra=producer_journal_band_source_runtime_extra(
                        instrument=_INSTRUMENT, price_scale=None
                    ),
                )
            )

        assert "_runtime.price_scale must be a positive int" in str(excinfo.value)


class TestDeclaredVocabulary:
    """Plan §4.1 — ``kind``/``bound``/``failure``/``read_on``."""

    def test_an_unreadable_kind_refuses(self, tmp_path: Path) -> None:
        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(
                _write(
                    tmp_path,
                    runtime_extra=producer_journal_band_source_runtime_extra(
                        instrument=_INSTRUMENT, kind='"regulation_calc"'
                    ),
                )
            )

        assert "is not one of ['producer_journal']" in str(excinfo.value)

    def test_an_unimplemented_bound_refuses(self, tmp_path: Path) -> None:
        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(
                _write(
                    tmp_path,
                    runtime_extra=producer_journal_band_source_runtime_extra(
                        instrument=_INSTRUMENT, bound='"session"'
                    ),
                )
            )

        assert "is not 'trading_date_kst'" in str(excinfo.value)

    def test_a_failure_response_other_than_unknown_refuses(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(
                _write(
                    tmp_path,
                    runtime_extra=producer_journal_band_source_runtime_extra(
                        instrument=_INSTRUMENT, failure='"last_known"'
                    ),
                )
            )

        assert "is not 'unknown'" in str(excinfo.value)

    @pytest.mark.parametrize("value", ['["boot", "every_tick"]', '["intraday"]', "[]"])
    def test_a_read_on_outside_the_two_tokens_refuses(
        self, tmp_path: Path, value: str
    ) -> None:
        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(
                _write(
                    tmp_path,
                    runtime_extra=producer_journal_band_source_runtime_extra(
                        instrument=_INSTRUMENT, read_on=value
                    ),
                )
            )

        assert "must be a non-empty subset of" in str(excinfo.value)

    def test_a_read_on_subset_of_one_token_loads(self, tmp_path: Path) -> None:
        """The rule is SUBSET, not equality — ``["boot"]`` is a legitimate declaration, and"""
        loaded = _load(
            _write(
                tmp_path,
                runtime_extra=producer_journal_band_source_runtime_extra(
                    instrument=_INSTRUMENT, read_on='["boot"]'
                ),
            )
        )

        assert loaded.band_source is not None
        assert loaded.band_source.read_on == ("boot",)

    def test_a_non_mapping_band_source_refuses(self, tmp_path: Path) -> None:
        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(_write(tmp_path, runtime_extra='band_source: "FHMIF10000000"\n'))

        assert "_runtime.band_source must be a mapping or null" in str(excinfo.value)


class TestPerKindRequiredKeys:
    """2026-10-15 plan §3.3 — "로더는 kind 마다 필수 키를 따로 요구한다"."""

    def test_the_producer_journal_baseline_loads(self, tmp_path: Path) -> None:
        """The baseline every mutation below departs from in ONE leaf. Without it a refusal"""
        loaded = _load(
            _write(
                tmp_path,
                runtime_extra=producer_journal_band_source_runtime_extra(
                    instrument=_INSTRUMENT
                ),
            ),
        )

        assert isinstance(loaded.band_source, ProducerJournalBandSource)
        assert loaded.band_source.band_journal_path == "/nonexistent/band.jsonl"
        assert loaded.band_source.approved_source_prefixes == ("tos-cp3-live",)
        assert loaded.price_scale == 100
        assert loaded.band_source_digest is not None

    @pytest.mark.parametrize("leaf", ["band_journal_path", "approved_source_prefixes"])
    def test_a_missing_producer_journal_leaf_refuses(
        self, tmp_path: Path, leaf: str
    ) -> None:
        """Each of the two keys this kind actually READS, removed one at a time."""
        block = producer_journal_band_source_runtime_extra(instrument=_INSTRUMENT)
        mutated = "\n".join(
            line
            for line in block.splitlines()
            if not line.strip().startswith(f"{leaf}:")
        )

        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(_write(tmp_path, runtime_extra=mutated + "\n"))

        assert leaf in str(excinfo.value)

    @pytest.mark.parametrize("value", ["[]", '[""]'])
    def test_an_empty_approved_prefix_list_or_entry_refuses(
        self, tmp_path: Path, value: str
    ) -> None:
        """``[]`` approves no writer, so the band would be permanently absent for a reason no"""
        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(
                _write(
                    tmp_path,
                    runtime_extra=producer_journal_band_source_runtime_extra(
                        instrument=_INSTRUMENT, approved_source_prefixes=value
                    ),
                )
            )

        assert "approved_source_prefixes" in str(excinfo.value)

    def test_the_contract_bond_still_holds_for_this_kind(self, tmp_path: Path) -> None:
        """Band plan 2026-10-08 §4.4b is kind-independent: the source's instrument must be"""
        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(
                _write(
                    tmp_path,
                    runtime_extra=producer_journal_band_source_runtime_extra(
                        instrument="A05611"
                    ),
                )
            )

        assert "scope.instruments" in str(excinfo.value)

    def test_the_price_scale_bond_still_holds_for_this_kind(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(
                _write(
                    tmp_path,
                    runtime_extra=producer_journal_band_source_runtime_extra(
                        instrument=_INSTRUMENT, band_price_scale="1"
                    ),
                )
            )

        assert "price_scale" in str(excinfo.value)

    def test_the_two_literal_bounds_rule_still_holds_for_this_kind(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(VenuePolicyConfigError) as excinfo:
            _load(
                _write(
                    tmp_path,
                    runtime_extra=producer_journal_band_source_runtime_extra(
                        instrument=_INSTRUMENT
                    ),
                    price_min="100",
                    price_max="500",
                )
            )

        assert "two sources for one bound" in str(excinfo.value)
