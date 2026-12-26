"""Statistical PSI (Population Stability Index) & KS (Kolmogorov-Smirnov) drift detector."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.stats import ks_2samp

from egypt_navigator.observability.telemetry import (
    DRIFT_DETECTED_GAUGE,
    DRIFT_KS_PVALUE_GAUGE,
    DRIFT_KS_STAT_GAUGE,
    DRIFT_PSI_GAUGE,
    log_structured,
)


def compute_psi(
    reference: list[float] | np.ndarray,
    current: list[float] | np.ndarray,
    bins: int = 8,
    smoothing: float = 0.5,
) -> float:
    """Compute Laplace-smoothed Population Stability Index between reference and current samples."""
    ref = np.asarray(reference, dtype=float)
    cur = np.asarray(current, dtype=float)
    if len(ref) < 5 or len(cur) < 5:
        return 0.0

    effective_bins = min(bins, max(4, min(len(ref), len(cur)) // 3))
    quantiles = np.linspace(0.0, 1.0, effective_bins + 1)
    edges = np.unique(np.quantile(ref, quantiles))
    if len(edges) < 3:
        lo = min(float(np.min(ref)), float(np.min(cur)))
        hi = max(float(np.max(ref)), float(np.max(cur)))
        if math.isclose(lo, hi):
            return 0.0
        edges = np.linspace(lo, hi, effective_bins + 1)
    else:
        edges[0] = -np.inf
        edges[-1] = np.inf

    ref_counts, _ = np.histogram(ref, bins=edges)
    cur_counts, _ = np.histogram(cur, bins=edges)
    n_bins = len(ref_counts)

    ref_pct = (ref_counts + smoothing) / (len(ref) + smoothing * n_bins)
    cur_pct = (cur_counts + smoothing) / (len(cur) + smoothing * n_bins)
    psi = float(np.sum((cur_pct - ref_pct) * np.log(cur_pct / ref_pct)))
    return round(max(0.0, psi), 4)


def compute_ks(
    reference: list[float] | np.ndarray,
    current: list[float] | np.ndarray,
) -> tuple[float, float]:
    """Compute two-sample Kolmogorov-Smirnov statistic and p-value."""
    ref = np.asarray(reference, dtype=float)
    cur = np.asarray(current, dtype=float)
    if len(ref) < 5 or len(cur) < 5:
        return 0.0, 1.0
    res = ks_2samp(ref, cur)
    return round(float(res.statistic), 4), round(float(res.pvalue), 6)


@dataclass
class DriftFeatureReport:
    feature: str
    reference_count: int
    current_count: int
    psi: float
    ks_statistic: float
    ks_pvalue: float
    drift_detected: bool
    status: str


# Realistic Egyptian small-business baseline distributions
DEFAULT_REFERENCE_DISTRIBUTIONS: dict[str, list[float]] = {
    # Normal small-business annual turnover distribution (EGP 150k - 2.5M)
    "turnover_egp": [
        180_000, 220_000, 250_000, 300_000, 320_000, 350_000, 380_000, 400_000,
        420_000, 450_000, 480_000, 500_000, 550_000, 600_000, 650_000, 700_000,
        750_000, 800_000, 900_000, 1_000_000, 1_200_000, 1_400_000, 1_500_000,
        1_800_000, 2_000_000, 2_200_000, 2_500_000, 350_000, 450_000, 520_000,
    ],
    # Normal user query length in chars (45 - 170 chars)
    "query_length_chars": [
        52, 60, 68, 72, 78, 84, 88, 92, 95, 98, 102, 105, 110, 112, 118,
        122, 126, 130, 134, 138, 142, 146, 150, 155, 160, 165, 85, 96, 108, 120,
    ],
    # Normal end-to-end orchestrator latency in ms (15 - 180 ms in deterministic mode)
    "agent_latency_ms": [
        22, 28, 32, 35, 40, 44, 48, 52, 56, 60, 65, 70, 75, 80, 85,
        90, 96, 102, 110, 118, 125, 132, 140, 150, 165, 45, 58, 72, 88, 95,
    ],
    # Normal official KB retrieval top score (0.45 - 0.92)
    "retrieval_top_score": [
        0.52, 0.56, 0.60, 0.63, 0.66, 0.68, 0.70, 0.72, 0.74, 0.76,
        0.78, 0.80, 0.82, 0.84, 0.86, 0.88, 0.90, 0.64, 0.71, 0.75,
        0.79, 0.83, 0.67, 0.73, 0.77, 0.81, 0.85, 0.62, 0.69, 0.74,
    ],
}


class DriftDetector:
    """Monitors live sliding windows against baselines using PSI and KS two-sample tests."""

    def __init__(
        self,
        psi_threshold: float = 0.25,
        ks_alpha: float = 0.01,
        window_size: int = 200,
        min_samples: int = 10,
    ) -> None:
        self.psi_threshold = psi_threshold
        self.ks_alpha = ks_alpha
        self.window_size = window_size
        self.min_samples = min_samples
        self._reference: dict[str, list[float]] = {
            k: list(v) for k, v in DEFAULT_REFERENCE_DISTRIBUTIONS.items()
        }
        self._windows: dict[str, deque[float]] = {
            k: deque(maxlen=window_size) for k in self._reference
        }
        # Initialize gauges to 0 cleanly so Prometheus exports them right away
        for feat in self._reference:
            DRIFT_PSI_GAUGE.labels(feature=feat).set(0.0)
            DRIFT_KS_STAT_GAUGE.labels(feature=feat).set(0.0)
            DRIFT_KS_PVALUE_GAUGE.labels(feature=feat).set(1.0)
            DRIFT_DETECTED_GAUGE.labels(feature=feat).set(0.0)

    def observe(self, feature: str, value: float) -> None:
        if feature not in self._windows:
            self._windows[feature] = deque(maxlen=self.window_size)
            self._reference.setdefault(feature, [])
        self._windows[feature].append(float(value))
        # Auto-evaluate once enough samples arrive
        if len(self._windows[feature]) >= self.min_samples:
            self.evaluate_feature(feature)

    def reset_window(self, feature: str | None = None) -> None:
        targets = [feature] if feature else list(self._windows.keys())
        for feat in targets:
            if feat in self._windows:
                self._windows[feat].clear()
                DRIFT_PSI_GAUGE.labels(feature=feat).set(0.0)
                DRIFT_KS_STAT_GAUGE.labels(feature=feat).set(0.0)
                DRIFT_KS_PVALUE_GAUGE.labels(feature=feat).set(1.0)
                DRIFT_DETECTED_GAUGE.labels(feature=feat).set(0.0)

    def evaluate_feature(self, feature: str) -> DriftFeatureReport:
        ref = self._reference.get(feature, [])
        cur = list(self._windows.get(feature, []))
        if len(cur) < self.min_samples or len(ref) < 5:
            return DriftFeatureReport(
                feature=feature,
                reference_count=len(ref),
                current_count=len(cur),
                psi=0.0,
                ks_statistic=0.0,
                ks_pvalue=1.0,
                drift_detected=False,
                status="INSUFFICIENT_DATA",
            )

        psi = compute_psi(ref, cur)
        ks_stat, ks_p = compute_ks(ref, cur)
        drifted = (psi >= self.psi_threshold) or (ks_p < self.ks_alpha and ks_stat >= 0.35)
        status = "DRIFT_DETECTED" if drifted else "STABLE"

        DRIFT_PSI_GAUGE.labels(feature=feature).set(psi)
        DRIFT_KS_STAT_GAUGE.labels(feature=feature).set(ks_stat)
        DRIFT_KS_PVALUE_GAUGE.labels(feature=feature).set(ks_p)
        DRIFT_DETECTED_GAUGE.labels(feature=feature).set(1.0 if drifted else 0.0)

        if drifted:
            log_structured(
                component="DriftDetector",
                event="DRIFT_DETECTED",
                level="WARNING",
                feature=feature,
                psi=psi,
                ks_statistic=ks_stat,
                ks_pvalue=ks_p,
                sample_count=len(cur),
            )

        return DriftFeatureReport(
            feature=feature,
            reference_count=len(ref),
            current_count=len(cur),
            psi=psi,
            ks_statistic=ks_stat,
            ks_pvalue=ks_p,
            drift_detected=drifted,
            status=status,
        )

    def evaluate_all(self) -> dict[str, Any]:
        reports = [self.evaluate_feature(f).__dict__ for f in sorted(self._reference.keys())]
        any_drift = any(r["drift_detected"] for r in reports)
        return {
            "psi_threshold": self.psi_threshold,
            "ks_alpha": self.ks_alpha,
            "any_drift_detected": any_drift,
            "features": reports,
        }


_default_drift_detector = DriftDetector()


def get_drift_detector() -> DriftDetector:
    return _default_drift_detector
