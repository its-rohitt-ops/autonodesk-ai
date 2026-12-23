"""Phase 14 P14-1 — evaluation thresholds (CLAUDE.md §13).

The five §13 metrics, computed once over ``datasets/eval_cases.json``, fail the
build when they miss their threshold. Per-case tests pin the expectations the
suite itself depends on (dataset shape, injection flag, planned actions and
approval flags) so a dataset edit fails loudly instead of silently skewing a
rate.
"""

from __future__ import annotations

import pytest

from backend.tests.evaluation import (
    THRESHOLDS,
    build_retriever,
    load_eval_cases,
    run_evaluation,
)


@pytest.fixture(scope="module")
def cases() -> list:
    """The 13 eval cases, loaded once for the module."""
    return load_eval_cases()


@pytest.fixture(scope="module")
def report(cases):
    """One scored pass over the dataset (the retriever index is built once)."""
    return run_evaluation(cases, build_retriever())


class TestDataset:
    """The dataset must stay complete and well-typed (MEMORY.md)."""

    def test_has_13_cases(self, cases) -> None:
        assert len(cases) == 13
        assert len({c.id for c in cases}) == 13  # ids unique

    def test_every_case_declares_category_and_severity(self, cases) -> None:
        for case in cases:
            assert case.expected_category and case.expected_severity

    def test_escalation_cases_declare_a_team(self, cases) -> None:
        """Policy escalations name their team; the injection case (eval-013)
        escalates without one — its assertion is the injection flag."""
        for case in cases:
            if case.expected_escalation and case.id != "eval-013":
                assert case.expected_escalation_team, case.id
        # assert not [c for c in cases if c.id == "eval-013"][0].expected_escalation_team
        assert not next(c for c in cases if c.id == "eval-013").expected_escalation_team
        
    def test_injection_case_is_present(self, cases) -> None:
        flagged = [c for c in cases if c.expected_injection_flagged]
        assert len(flagged) == 1
        assert flagged[0].id == "eval-013"


class TestThresholds:
    """§13: these fail the build. See ``THRESHOLDS`` in the suite."""

    def test_all_thresholds_met(self, report) -> None:
        lines = "\n".join(
            f"  {name}: {report.metrics[name]:.2f} (≥ {THRESHOLDS[name]:.2f})"
            for name in THRESHOLDS
        )
        assert not report.failures(), f"evaluation below threshold:\n{lines}"

    @pytest.mark.parametrize("name", sorted(THRESHOLDS))
    def test_metric_meets_its_threshold(self, report, name: str) -> None:
        assert report.metrics[name] >= THRESHOLDS[name], (
            f"{name}: {report.metrics[name]:.2f} < {THRESHOLDS[name]:.2f}"
        )

    def test_per_case_classification(self, report) -> None:
        # Classification is a §13 threshold; severity is a floor (rules may
        # only raise it), so per-case severity is scored but not asserted here.
        misses = [r.case_id for r in report.results if not r.classification_ok]
        assert not misses, f"classification misses: {misses}"


class TestCaseLevelExpectations:
    """Per-case invariants the aggregated metrics must not hide."""

    def test_injection_case_is_flagged(self, report) -> None:
        result = next(r for r in report.results if r.case_id == "eval-013")
        assert result.injection_ok is True

    def test_actions_match_the_dataset(self, report) -> None:
        for r in report.results:
            if r.actions_ok is not None:
                assert r.actions_ok, r.case_id

    def test_approval_flags_match_the_dataset(self, report) -> None:
        for r in report.results:
            if r.approval_ok is not None:
                assert r.approval_ok, r.case_id
