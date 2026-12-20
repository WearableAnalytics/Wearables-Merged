"""The signal catalog: one versioned file names every series signal and every daily metric, for the pipeline, the
APIs, the rules and the model."""

from typing import get_args

from llm_worker.signals import SeriesSignal, Signal
from llm_worker.vitals.catalog import catalog


def test_rule_signals_are_the_catalog_metrics():
    assert set(get_args(Signal)) == set(catalog().metrics)


def test_series_signals_are_the_catalog_series():
    assert set(get_args(SeriesSignal)) == set(catalog().series)


def test_a_metric_derived_from_a_series_names_a_known_series():
    series = catalog().series
    for name, metric in catalog().metrics.items():
        assert metric.source_series is None or metric.source_series in series, name


def test_every_entry_has_a_label_and_a_unit():
    c = catalog()
    for entry in [*c.series.values(), *c.metrics.values()]:
        assert entry.label and entry.unit


def test_night_metrics_and_day_metrics():
    metrics = catalog().metrics
    assert metrics["rhr"].period == "night"
    assert metrics["steps"].period == "day"


def test_sdnn_and_rmssd_are_separate_and_not_comparable_across_sources():
    metrics = catalog().metrics
    assert {"hrv_sdnn", "hrv_rmssd"} <= set(metrics)
    assert not metrics["hrv_sdnn"].comparable_across_sources
    assert metrics["hrv_sdnn"].caveat


def test_the_catalog_has_a_version():
    assert catalog().version >= 1
