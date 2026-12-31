"""The alert evaluator distinguishes missing measurements from real zeros."""

import pytest

from app.services.alert_evaluator import _extract_metrics


def test_health_metrics_are_independent():
    health = dict(
        cpu_load="0", temperature="bad", free_memory=2, total_memory="3", free_disk=0, total_disk=20
    )
    assert _extract_metrics("health", {"health": health}) == {
        "cpu_load": 0,
        "memory_used_pct": 33.3,
        "disk_used_pct": 100,
    }
    health.update(total_disk=0, free_memory=[], temperature="18")
    assert _extract_metrics("health", {"health": health}) == {"cpu_load": 0, "temperature": 18}


def test_wireless_aggregates_use_average_signal_and_keep_zero():
    radios = [
        dict(avg_signal="-75", ccq=90, client_count=3),
        dict(signal_strength=-90, ccq="0", client_count="4"),
        dict(avg_signal=-62, ccq="", client_count=None),
        dict(avg_signal=[], client_count="invalid"),
    ]
    assert _extract_metrics("wireless", {"wireless": radios}) == {
        "signal_strength": -75,
        "ccq": 0,
        "client_count": 7,
    }
    assert _extract_metrics("wireless", {"wireless": [{}]}) == {}


def test_integration_requires_numeric_values():
    assert _extract_metrics("integration", {"rx_bps": 0, "tx_bps": None}) == {"rx_bps": 0}
    with pytest.raises(ValueError):
        _extract_metrics("integration", {"cpu_percent": "bad"})
