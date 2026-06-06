"""Volatility & Value-at-Risk helpers (QuantLib-backed, pure-Python fallback).

ADVISORY layer — deliberately separate from risk/risk_gate.py. The risk gate stays a
small, deterministic, non-bypassable safety check; this module only *informs* it. The
outputs (annualised realised vol, parametric/historical VaR, a vol-target sizing
fraction) are surfaced into the reasoning prompt, logged, and exported as metrics. They
never silently change the gate's hard limits.

QuantLib does the descriptive statistics (mean / sample std via IncrementalStatistics)
when installed; a stdlib fallback keeps dev and CI green without the heavy wheel. The
VaR formulas themselves are defined here so behaviour is explicit and testable
regardless of which backend computes the moments.
"""
import math

try:  # QuantLib is a heavy (~50MB) optional accelerator; fall back to stdlib if absent.
    import QuantLib as _ql  # type: ignore
    _HAS_QL = True
except Exception:  # pragma: no cover - exercised only when QuantLib is missing
    _ql = None
    _HAS_QL = False

# Annualisation for 1h candles: 24 h * 365 d.
HOURLY_PERIODS_PER_YEAR = 24 * 365

# One-tailed normal quantiles for parametric VaR.
_Z = {0.90: 1.2815515655, 0.95: 1.6448536270, 0.99: 2.3263478740}


def log_returns(closes: list[float]) -> list[float]:
    """Natural-log returns between consecutive closes. Skips non-positive prices."""
    out: list[float] = []
    for prev, cur in zip(closes, closes[1:]):
        if prev > 0 and cur > 0:
            out.append(math.log(cur / prev))
    return out


def _mean_std(values: list[float]) -> tuple[float, float]:
    """(mean, sample std). Uses QuantLib IncrementalStatistics when available."""
    n = len(values)
    if n == 0:
        return 0.0, 0.0
    if n == 1:
        return values[0], 0.0
    if _HAS_QL:
        stats = _ql.IncrementalStatistics()
        for v in values:
            stats.add(v)
        return stats.mean(), stats.standardDeviation()
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / (n - 1)  # sample (unbiased) variance
    return mean, math.sqrt(var)


def realized_volatility(
    closes: list[float], periods_per_year: int = HOURLY_PERIODS_PER_YEAR
) -> float:
    """Annualised realised volatility = sample std of log returns * sqrt(periods/yr)."""
    rets = log_returns(closes)
    if len(rets) < 2:
        return 0.0
    _, std = _mean_std(rets)
    return std * math.sqrt(periods_per_year)


def parametric_var(returns: list[float], confidence: float = 0.95) -> float:
    """Gaussian (parametric) VaR as a POSITIVE loss fraction per period.

    VaR = -(mean - z*std). With symmetric/zero-mean returns this is ~z*std. Higher
    confidence -> larger z -> larger loss estimate. Empty input -> 0.0.
    """
    if not returns:
        return 0.0
    mean, std = _mean_std(returns)
    z = _Z.get(round(confidence, 2), _Z[0.95])
    return max(0.0, -(mean - z * std))


def historical_var(returns: list[float], confidence: float = 0.95) -> float:
    """Historical VaR as a POSITIVE loss fraction: the (1-confidence) worst-case loss
    from the empirical return distribution. Empty input -> 0.0."""
    if not returns:
        return 0.0
    ordered = sorted(returns)  # ascending: most negative (worst loss) first
    n = len(ordered)
    # Tail size k = floor((1-c)*n); VaR is the least-extreme loss INSIDE that tail,
    # i.e. ordered[k-1]. With k==0 (tiny sample) fall back to the single worst.
    k = int((1.0 - confidence) * n)
    idx = max(0, min(k - 1, n - 1)) if k >= 1 else 0
    return max(0.0, -ordered[idx])


def vol_target_fraction(
    realized_vol: float, target_vol: float, max_fraction: float = 1.0
) -> float:
    """Vol-targeting exposure multiplier: target_vol / realized_vol, capped at
    max_fraction and floored at 0. Scales exposure DOWN when realised vol runs hot;
    never above max_fraction (so it can only de-risk, matching the gate's intent).
    Zero/negative realised vol -> max_fraction (no scaling signal)."""
    if realized_vol <= 0 or target_vol <= 0:
        return max_fraction
    return max(0.0, min(max_fraction, target_vol / realized_vol))
