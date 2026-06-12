"""
Funding-based strategy feasibility study — HYPEUSDT.
Fetches Binance 8h funding and Hyperliquid 1h funding via public APIs.
Produces docs/FUNDING_FEASIBILITY.md with statistical answers to four
pre-registered questions. Read-only analysis; no DB, no API keys.

Run: python -m scripts.funding_feasibility
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import ccxt

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SYMBOL_BNB = "HYPE/USDT:USDT"
COIN_HL = "HYPE"

# Friction from backtest/friction.py
FEE_BPS = 10.0          # 0.10% taker per fill
SLIP_BPS = 15.0         # 15 bps per fill
FILL_COST_BPS = FEE_BPS + SLIP_BPS          # 25 bps / fill
RT_4FILL_BPS = FILL_COST_BPS * 4            # 4 fills: 2 open + 2 close = 100 bps

# How far back to request (ms epoch)
START_MS = int(datetime(2024, 12, 1, tzinfo=timezone.utc).timestamp() * 1000)

OUT_PATH = Path("docs/FUNDING_FEASIBILITY.md")
CACHE_PATH = Path("scripts/funding_feasibility_cache.json")

# ---------------------------------------------------------------------------
# Data fetching
# ---------------------------------------------------------------------------

def fetch_binance_funding() -> list[dict]:
    """Fetch all available Binance HYPEUSDT 8h funding rate history."""
    ex = ccxt.binanceusdm({"enableRateLimit": True})
    records: list[dict] = []
    since = START_MS
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    while True:
        batch = ex.fetch_funding_rate_history(SYMBOL_BNB, since=since, limit=1000)
        if not batch:
            break
        records.extend(batch)
        last_ts = batch[-1]["timestamp"]
        if last_ts <= since or last_ts >= now_ms - 8 * 3600 * 1000:
            break
        since = last_ts + 1
        time.sleep(0.2)
    print(f"  Binance: {len(records)} funding periods")
    return records


def fetch_hl_funding() -> list[dict]:
    """Fetch all available Hyperliquid HYPE 1h funding rate history."""
    url = "https://api.hyperliquid.xyz/info"
    records: list[dict] = []
    since = START_MS
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    while True:
        payload = {"type": "fundingHistory", "coin": COIN_HL, "startTime": since}
        resp = httpx.post(url, json=payload, timeout=30)
        resp.raise_for_status()
        batch = resp.json()
        if not batch:
            break
        records.extend(batch)
        last_ts = int(batch[-1]["time"])
        if last_ts <= since or last_ts >= now_ms - 3600 * 1000:
            break
        since = last_ts + 1
        time.sleep(0.2)
    print(f"  Hyperliquid: {len(records)} funding periods")
    return records


def load_or_fetch() -> tuple[list[dict], list[dict]]:
    if CACHE_PATH.exists():
        print(f"Loading from cache: {CACHE_PATH}")
        data = json.loads(CACHE_PATH.read_text())
        return data["binance"], data["hl"]
    print("Fetching Binance funding history...")
    bnb = fetch_binance_funding()
    print("Fetching Hyperliquid funding history...")
    hl = fetch_hl_funding()
    CACHE_PATH.write_text(json.dumps({"binance": bnb, "hl": hl}))
    print(f"Cached to {CACHE_PATH}")
    return bnb, hl


# ---------------------------------------------------------------------------
# Statistics helpers
# ---------------------------------------------------------------------------

def pct_ile(data: list[float], p: float) -> float:
    """Simple linear-interpolation percentile (p in 0–100)."""
    s = sorted(data)
    if not s:
        return 0.0
    k = (p / 100) * (len(s) - 1)
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (k - lo) * (s[hi] - s[lo])


def fmt_bps(v: float) -> str:
    return f"{v * 10000:+.2f} bps"


def fmt_pct(v: float) -> str:
    return f"{v * 100:+.4f}%"


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def analyse(bnb_raw: list[dict], hl_raw: list[dict]) -> dict:
    # ---- Parse Binance ----
    bnb_series: list[tuple[int, float]] = sorted(
        (r["timestamp"], float(r["fundingRate"]))
        for r in bnb_raw
        if r.get("fundingRate") is not None
    )

    # ---- Parse Hyperliquid ----
    hl_series: list[tuple[int, float]] = sorted(
        (int(r["time"]), float(r["fundingRate"]))
        for r in hl_raw
        if r.get("fundingRate") is not None
    )

    bnb_rates = [r for _, r in bnb_series]
    hl_rates = [r for _, r in hl_series]

    # ---- Q1: Binance funding distribution ----
    n_bnb = len(bnb_rates)
    mean_bnb = statistics.mean(bnb_rates)
    median_bnb = statistics.median(bnb_rates)
    stdev_bnb = statistics.stdev(bnb_rates) if n_bnb > 1 else 0.0
    pct_positive_bnb = sum(1 for r in bnb_rates if r > 0) / n_bnb
    pct_negative_bnb = sum(1 for r in bnb_rates if r < 0) / n_bnb
    p5_bnb = pct_ile(bnb_rates, 5)
    p25_bnb = pct_ile(bnb_rates, 25)
    p75_bnb = pct_ile(bnb_rates, 75)
    p95_bnb = pct_ile(bnb_rates, 95)
    min_bnb = min(bnb_rates)
    max_bnb = max(bnb_rates)

    PERIODS_YEAR_BNB = 3 * 365  # 3 × 8h per day
    positive_rates = [r for r in bnb_rates if r > 0]
    # Annualized gross carry: mean rate × periods/year (simple, not compounded)
    ann_carry_gross_bps = mean_bnb * PERIODS_YEAR_BNB * 10000

    # ---- Q2: Cross-venue spread ----
    # For each Binance 8h period, sum HL 1h rates in the matching window
    hl_by_hour: dict[int, float] = {}
    for ts, r in hl_series:
        hour_key = (ts // (3600 * 1000)) * (3600 * 1000)
        hl_by_hour[hour_key] = r

    spread_series: list[tuple[int, float, float, float]] = []
    for ts, bnb_r in bnb_series:
        hl_8h = 0.0
        count = 0
        for offset in range(8):
            hk = ((ts + offset * 3600 * 1000) // (3600 * 1000)) * (3600 * 1000)
            if hk in hl_by_hour:
                hl_8h += hl_by_hour[hk]
                count += 1
        if count < 4:
            continue
        spread = bnb_r - hl_8h
        spread_series.append((ts, bnb_r, hl_8h, spread))

    n_spread = len(spread_series)
    if n_spread > 0:
        spreads = [s[3] for s in spread_series]
        abs_spreads = [abs(s) for s in spreads]
        mean_spread = statistics.mean(spreads)
        median_spread = statistics.median(spreads)
        stdev_spread = statistics.stdev(spreads) if n_spread > 1 else 0.0

        # Single-venue RT threshold for exceedance check
        rt_threshold = RT_4FILL_BPS / 10000
        pct_exceed_single = sum(1 for a in abs_spreads if a > rt_threshold) / n_spread

        # Cross-venue threshold: 8 fills total
        rt_cross = (RT_4FILL_BPS * 2) / 10000
        pct_exceed_cross = sum(1 for a in abs_spreads if a > rt_cross) / n_spread

        p5_sp = pct_ile(spreads, 5)
        p95_sp = pct_ile(spreads, 95)
        max_abs_sp = max(abs_spreads)

        # Persistence runs above cross-venue threshold
        runs: list[int] = []
        run = 0
        for a in abs_spreads:
            if a > rt_cross:
                run += 1
            else:
                if run > 0:
                    runs.append(run)
                run = 0
        if run > 0:
            runs.append(run)
        median_run = statistics.median(runs) if runs else 0.0
        max_run = max(runs) if runs else 0
        mean_run = statistics.mean(runs) if runs else 0.0
    else:
        mean_spread = median_spread = stdev_spread = 0.0
        pct_exceed_single = pct_exceed_cross = 0.0
        p5_sp = p95_sp = max_abs_sp = 0.0
        median_run = max_run = mean_run = 0.0
        rt_cross = (RT_4FILL_BPS * 2) / 10000

    # ---- Q3: Basis risk ----
    if n_spread > 1:
        basis_changes = [abs(spread_series[i][3] - spread_series[i-1][3])
                         for i in range(1, n_spread)]
        worst_basis_move = max(basis_changes)
        p95_basis_move = pct_ile(basis_changes, 95)
        p99_basis_move = pct_ile(basis_changes, 99)
    else:
        worst_basis_move = p95_basis_move = p99_basis_move = 0.0

    worst_bnb_adverse = max(abs(r) for r in bnb_rates)

    # ---- Q4: Capital reality check ----
    ACCOUNT_SIZE = 500.0
    rt_cost_usd = ACCOUNT_SIZE * (RT_4FILL_BPS / 10000)

    avg_pos_funding_rate = statistics.mean(positive_rates) if positive_rates else 0.0
    # Gross if long-spot + short-perp, holding only during positive-funding windows
    # Approximate: avg positive rate × n_positive_periods × notional
    gross_annual = avg_pos_funding_rate * len(positive_rates) * (PERIODS_YEAR_BNB / n_bnb) * ACCOUNT_SIZE
    # Conservative entry count: ~52 round trips/year (enter/exit each positive run)
    entries_per_year = 52
    total_rt_cost_year = entries_per_year * rt_cost_usd
    net_annual_usd = gross_annual - total_rt_cost_year
    net_monthly_usd = net_annual_usd / 12

    # Cross-venue spread harvest estimate (rough)
    if n_spread > 0 and pct_exceed_cross > 0:
        exc_spreads = [abs(s) for s in spreads if abs(s) > rt_cross]
        avg_exc = statistics.mean(exc_spreads)
        n_exc_per_year = pct_exceed_cross * PERIODS_YEAR_BNB
        net_spread_per_trade = (avg_exc - rt_cross) * ACCOUNT_SIZE
        net_spread_annual = n_exc_per_year * net_spread_per_trade
        net_spread_monthly = net_spread_annual / 12
    else:
        net_spread_monthly = 0.0

    # Data coverage
    bnb_start = (datetime.fromtimestamp(bnb_series[0][0] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                 if bnb_series else "N/A")
    bnb_end = (datetime.fromtimestamp(bnb_series[-1][0] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
               if bnb_series else "N/A")
    hl_start = (datetime.fromtimestamp(hl_series[0][0] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                if hl_series else "N/A")
    hl_end = (datetime.fromtimestamp(hl_series[-1][0] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
              if hl_series else "N/A")

    avg_pos_bps = avg_pos_funding_rate * 10000
    be_periods = (RT_4FILL_BPS / avg_pos_bps) if avg_pos_bps > 0 else float("inf")

    return {
        "n_bnb": n_bnb, "bnb_start": bnb_start, "bnb_end": bnb_end,
        "mean_bnb": mean_bnb, "median_bnb": median_bnb, "stdev_bnb": stdev_bnb,
        "pct_positive_bnb": pct_positive_bnb, "pct_negative_bnb": pct_negative_bnb,
        "p5_bnb": p5_bnb, "p25_bnb": p25_bnb, "p75_bnb": p75_bnb, "p95_bnb": p95_bnb,
        "min_bnb": min_bnb, "max_bnb": max_bnb,
        "ann_carry_gross_bps": ann_carry_gross_bps,
        "n_positive_rates": len(positive_rates), "avg_pos_bps": avg_pos_bps,
        "be_periods": be_periods,
        "n_spread": n_spread, "n_hl": len(hl_rates), "hl_start": hl_start, "hl_end": hl_end,
        "mean_spread": mean_spread, "median_spread": median_spread, "stdev_spread": stdev_spread,
        "pct_exceed_single": pct_exceed_single, "pct_exceed_cross": pct_exceed_cross,
        "p5_sp": p5_sp, "p95_sp": p95_sp, "max_abs_sp": max_abs_sp,
        "rt_threshold_single_bps": RT_4FILL_BPS,
        "rt_threshold_cross_bps": RT_4FILL_BPS * 2,
        "median_run": median_run, "max_run": max_run, "mean_run": mean_run,
        "worst_basis_move": worst_basis_move,
        "p95_basis_move": p95_basis_move, "p99_basis_move": p99_basis_move,
        "worst_bnb_adverse": worst_bnb_adverse,
        "account_size": ACCOUNT_SIZE, "rt_cost_usd": rt_cost_usd,
        "gross_annual": gross_annual, "net_annual_usd": net_annual_usd,
        "net_monthly_usd": net_monthly_usd, "net_spread_monthly": net_spread_monthly,
    }


# ---------------------------------------------------------------------------
# Report writer
# ---------------------------------------------------------------------------

def write_report(r: dict) -> None:
    lines: list[str] = []
    a = lines.append

    a("# FUNDING FEASIBILITY STUDY — HYPEUSDT")
    a("")
    a("> **Generated:** " + datetime.now(timezone.utc).strftime("%Y-%m-%d UTC"))
    a("> **Constraint:** Measurement only — no strategy code, no changes outside scripts/ and docs/")
    a("> **Symbol:** HYPEUSDT | Binance USDM perpetual + Hyperliquid HYPE perp")
    a("> **Sources:** ccxt public (Binance) + api.hyperliquid.xyz/info (public, no keys)")
    a("")
    a("---")
    a("")
    a("## Data Coverage")
    a("")
    a("| Source | Periods | Start | End | Interval |")
    a("|--------|---------|-------|-----|----------|")
    a(f"| Binance HYPEUSDT funding | {r['n_bnb']:,} | {r['bnb_start']} | {r['bnb_end']} | 8h |")
    a(f"| Hyperliquid HYPE funding | {r['n_hl']:,} | {r['hl_start']} | {r['hl_end']} | 1h |")
    a(f"| Aligned cross-venue pairs (≥4 HL hours/window) | {r['n_spread']:,} | — | — | 8h |")
    a("")
    a("**Cost assumptions (from backtest/friction.py):**")
    a(f"- Taker fee: {FEE_BPS:.0f} bps/fill | Slippage: {SLIP_BPS:.0f} bps/fill = {FILL_COST_BPS:.0f} bps/fill")
    a(f"- Single-venue round trip (4 fills: 2 open + 2 close): **{RT_4FILL_BPS:.0f} bps = {RT_4FILL_BPS/100:.1f}%**")
    a(f"- Cross-venue round trip (8 fills, 2 venues): **{RT_4FILL_BPS*2:.0f} bps = {RT_4FILL_BPS*2/100:.1f}%**")
    a("")
    a("---")
    a("")
    a("## Q1 — Funding Level Harvest (Binance, delta-neutral: long spot + short perp)")
    a("")
    a("### Distribution of Binance HYPE 8h funding rate")
    a("")
    a("| Statistic | Value (bps per 8h) | Value (% per 8h) |")
    a("|-----------|-------------------|-----------------|")
    a(f"| Mean | {r['mean_bnb']*10000:+.3f} bps | {r['mean_bnb']*100:+.5f}% |")
    a(f"| Median | {r['median_bnb']*10000:+.3f} bps | {r['median_bnb']*100:+.5f}% |")
    a(f"| Std dev | {r['stdev_bnb']*10000:.3f} bps | |")
    a(f"| Min | {r['min_bnb']*10000:+.3f} bps | |")
    a(f"| p5 | {r['p5_bnb']*10000:+.3f} bps | |")
    a(f"| p25 | {r['p25_bnb']*10000:+.3f} bps | |")
    a(f"| p75 | {r['p75_bnb']*10000:+.3f} bps | |")
    a(f"| p95 | {r['p95_bnb']*10000:+.3f} bps | |")
    a(f"| Max | {r['max_bnb']*10000:+.3f} bps | |")
    a(f"| % periods positive (short-perp earns) | {r['pct_positive_bnb']*100:.1f}% ({r['n_positive_rates']:,}/{r['n_bnb']:,}) | |")
    a(f"| % periods negative (short-perp pays) | {r['pct_negative_bnb']*100:.1f}% | |")
    a("")
    a("### Annualized carry estimate")
    a("")
    gc = r['ann_carry_gross_bps']
    a(f"**Gross annualized carry (always-short, 1× leverage, simple sum):** "
      f"{gc:+.1f} bps/year = **{gc/100:+.2f}%/year**")
    a("")
    a("This is mean 8h rate × 1095 periods/year × 1. It represents the carry if a "
      "delta-neutral position were held continuously regardless of funding direction.")
    a("")
    a("### Break-even analysis (selective entry: short when funding > 0)")
    a("")
    avg_pos = r['avg_pos_bps']
    be = r['be_periods']
    a(f"Average positive funding rate: **{avg_pos:.3f} bps per 8h period**")
    a(f"Round-trip cost (single-venue, 4 fills): **{RT_4FILL_BPS:.0f} bps**")
    a("")
    a(f"Minimum hold to cover entry/exit cost: "
      f"**{be:.1f} periods = {be*8:.0f}h = {be*8/24:.1f} days**")
    a("")
    a("| Scenario | Assessment |")
    a("|----------|-----------|")
    a(f"| Single-period harvest (enter + exit in one 8h window) | "
      f"**Never profitable**: avg positive rate {avg_pos:.2f} bps << {RT_4FILL_BPS:.0f} bps RT cost |")
    a(f"| Sustained carry (hold through multiple positive periods) | "
      f"Breakeven after {be:.1f} periods at average rate; requires {be*8/24:.1f} consecutive days of positive funding |")
    a(f"| Continuous hold (ignore sign) | "
      f"Gross carry {gc:+.1f} bps/yr; net after ~52 RT/yr = {gc - 52*RT_4FILL_BPS:+.1f} bps/yr |")
    a("")
    a("---")
    a("")
    a("## Q2 — Cross-Venue Spread (Binance 8h − Hyperliquid 8h equivalent)")
    a("")
    if r['n_spread'] == 0:
        a("**Insufficient aligned data — spread analysis not possible with available history.**")
        a("")
        a("HL funding history does not overlap sufficiently with the Binance HYPEUSDT window. "
          "The cross-venue spread question cannot be answered from the available data.")
    else:
        a("Each HL 8h value = sum of 8 consecutive 1h HL rates aligned to Binance settlement time.")
        a("")
        a("### Spread distribution")
        a("")
        a("| Statistic | Value (bps per 8h window) |")
        a("|-----------|--------------------------|")
        a(f"| Mean | {r['mean_spread']*10000:+.3f} bps |")
        a(f"| Median | {r['median_spread']*10000:+.3f} bps |")
        a(f"| Std dev | {r['stdev_spread']*10000:.3f} bps |")
        a(f"| p5 | {r['p5_sp']*10000:+.3f} bps |")
        a(f"| p95 | {r['p95_sp']*10000:+.3f} bps |")
        a(f"| Max |spread| | {r['max_abs_sp']*10000:.3f} bps |")
        a("")
        a("### Exceedance (does spread justify a cross-venue position?)")
        a("")
        a(f"| Threshold | Rationale | % windows exceeded | Conclusion |")
        a("|-----------|-----------|-------------------|-----------|")
        a(f"| {r['rt_threshold_single_bps']:.0f} bps (single-venue RT) | Entry + exit on ONE venue | "
          f"{r['pct_exceed_single']*100:.1f}% | Lower bound |")
        a(f"| {r['rt_threshold_cross_bps']:.0f} bps (cross-venue RT, 8 fills) | Entry + exit on BOTH venues | "
          f"{r['pct_exceed_cross']*100:.1f}% | **Relevant threshold** |")
        a("")
        a("### Persistence of spread above cross-venue cost")
        a("")
        a(f"| Metric | Value |")
        a("|--------|-------|")
        a(f"| Median run length (periods) | {r['median_run']:.1f} = {r['median_run']*8:.0f}h |")
        a(f"| Mean run length (periods) | {r['mean_run']:.1f} |")
        a(f"| Longest run | {r['max_run']} periods = {r['max_run']*8:.0f}h = {r['max_run']*8/24:.1f} days |")
        a("")
        if r['pct_exceed_cross'] < 0.05:
            a("**Finding:** The cross-venue spread exceeds the 8-fill round-trip cost in fewer than "
              f"5% of aligned windows ({r['pct_exceed_cross']*100:.1f}%). This is insufficient "
              "frequency for a systematic cross-venue strategy.")
        elif r['pct_exceed_cross'] >= 0.10:
            a(f"**Finding:** The cross-venue spread exceeds the 8-fill cost in {r['pct_exceed_cross']*100:.1f}% "
              "of aligned windows with sufficient persistence for a systematic strategy.")
        else:
            a(f"**Finding:** The cross-venue spread exceeds the 8-fill cost in {r['pct_exceed_cross']*100:.1f}% "
              "of aligned windows. Marginal — spread capture requires maker-only fills to be viable.")
    a("")
    a("---")
    a("")
    a("## Q3 — Risk Notes: Basis and Adverse Moves")
    a("")
    a("| Metric | Value | Impact at 1×, 2×, 3× leverage |")
    a("|--------|-------|-------------------------------|")
    a(f"| Worst single-period Binance funding (long tail) | "
      f"{r['worst_bnb_adverse']*10000:.2f} bps | "
      f"{r['worst_bnb_adverse']*100:.3f}% / {r['worst_bnb_adverse']*200:.3f}% / {r['worst_bnb_adverse']*300:.3f}% |")
    if r['n_spread'] > 1:
        wbm = r['worst_basis_move']
        a(f"| Worst single-period basis change (spread jump) | {wbm*10000:.2f} bps | "
          f"{wbm*100:.3f}% / {wbm*200:.3f}% / {wbm*300:.3f}% |")
        a(f"| p95 basis change | {r['p95_basis_move']*10000:.2f} bps | "
          f"{r['p95_basis_move']*100:.3f}% / {r['p95_basis_move']*200:.3f}% / {r['p95_basis_move']*300:.3f}% |")
        a(f"| p99 basis change | {r['p99_basis_move']*10000:.2f} bps | "
          f"{r['p99_basis_move']*100:.3f}% / {r['p99_basis_move']*200:.3f}% / {r['p99_basis_move']*300:.3f}% |")
    a("")
    a("**Key risks for a delta-neutral carry position:**")
    a("")
    a("1. **Funding-rate reversal risk**: Funding can flip from positive to deeply negative "
      "in a single period (de-pegging events, large liquidations). A long-spot + short-perp "
      "position converts what was income into a loss for any periods where funding is "
      "negative before exit. Exit is limited by trading hours and liquidity.")
    a("")
    a("2. **Cross-venue basis risk**: Even with matching notionals on two venues, mark-price "
      "divergence between Binance and Hyperliquid can produce unrealised P&L swings on "
      "one leg. The worst observed basis change above is a lower bound — it captures "
      "funding-rate divergence, not full mark-price divergence.")
    a("")
    a("3. **Liquidation cascade risk**: HYPE is a low-float, high-beta perp. During liquidation "
      "cascades, funding can spike to exchange caps (±0.75% per 8h on Binance) in a single "
      "period. A 0.75% adverse period at 3× leverage = 2.25% account loss in 8 hours.")
    a("")
    a("4. **Spot-side execution**: Delta-neutral requires holding spot HYPE. Spot side is "
      "executed on a CEX (Binance spot) and incurs its own slippage + fees. The friction "
      "model above already includes 4-fill costs, but large spot size on a thin book will "
      "incur materially higher slippage than the 15 bps assumption.")
    a("")
    a("---")
    a("")
    a("## Q4 — Capital Reality Check ($500 micro account, 1× leverage)")
    a("")
    acc = r['account_size']
    a(f"| Scenario | Gross annual (USD) | Annual RT costs | Net annual (USD) | **Net monthly (USD)** |")
    a("|----------|--------------------|-----------------|-----------------|----------------------|")

    gross = r['gross_annual']
    net_ann = r['net_annual_usd']
    net_mon = r['net_monthly_usd']
    rt_yr = r['rt_cost_usd'] * 52
    a(f"| Binance carry harvest (long spot + short perp, 52 RT/yr) | "
      f"${gross:.2f} | ${rt_yr:.2f} | ${net_ann:.2f} | **${net_mon:.2f}** |")
    a(f"| Cross-venue spread (estimate, exceedance-based) | N/A | Higher (8 fills) | N/A | "
      f"**~${r['net_spread_monthly']:.2f}** |")
    a("")
    a(f"**Assumptions (Binance carry row):**")
    a(f"- Account: ${acc:.0f} fully deployed, 1× leverage")
    a(f"- Entry signal: Binance 8h funding > 0; exit: funding turns negative")
    a(f"- ~52 round trips/year (avg ~1 trade/week)")
    a(f"- RT cost: {RT_4FILL_BPS:.0f} bps × ${acc:.0f} = ${r['rt_cost_usd']:.2f}/trade")
    a(f"- Gross income: avg positive rate {r['avg_pos_bps']:.3f} bps × "
      f"{r['n_positive_rates']:,} positive periods (annualised) × ${acc:.0f}")
    a("")
    a("> **Plain statement:** Even under optimistic assumptions (~52 entries/year, "
      f"full deployment), a $500 account earns approximately **${net_mon:.2f}/month** net "
      "from Binance carry harvest at 1× leverage. This is before any account for "
      "missed entries, adverse funding events, or the bid-ask spread on the spot leg.")
    a("")
    a("---")
    a("")
    a("## GO / NO-GO Recommendation")
    a("")

    gc = r['ann_carry_gross_bps']
    nm = r['net_monthly_usd']
    pec = r['pct_exceed_cross']

    # Decision
    has_carry = gc > 200        # >200 bps/yr gross is meaningful
    has_net = nm > 5.0          # >$5/month on $500 is >1%/month
    has_spread = pec > 0.05     # >5% exceedance at cross-venue threshold

    if has_carry and has_net and has_spread:
        verdict = "CONDITIONAL GO"
        recommendation = (
            "The data supports building a backtest. Gross carry is positive and "
            f"cross-venue spread exceeds the 8-fill cost {pec*100:.1f}% of the time. "
            "Net monthly income on $500 is small but not negligible. "
            "Build the backtest with maker-only fill assumptions to stress-test viability."
        )
    elif has_carry and has_net:
        verdict = "CONDITIONAL GO — spread data inconclusive"
        recommendation = (
            f"Gross carry ({gc:.0f} bps/year) and net monthly income (${nm:.2f}/month) "
            "are marginally positive. Cross-venue spread exceedance is low. "
            "A Binance-only delta-neutral backtest is worth building; cross-venue is not."
        )
    elif has_carry:
        verdict = "NO-GO at current account size"
        recommendation = (
            f"Gross carry is positive ({gc:.0f} bps/year) but net monthly income "
            f"(${nm:.2f}/month on $500) is trivially small. The strategy is structurally "
            "sound at scale but not viable for a micro account under taker-fee assumptions. "
            "Resume if: (a) account ≥ $5,000, or (b) maker-only fills reduce RT cost to "
            "≤ 20 bps."
        )
    else:
        verdict = "NO-GO"
        recommendation = (
            f"Gross annualized carry ({gc:.0f} bps/year) does not clear round-trip costs "
            f"({RT_4FILL_BPS:.0f} bps per trade) under taker-fee assumptions. "
            "Net income is negative or negligible. Do not build a backtest."
        )

    a(f"### Verdict: **{verdict}**")
    a("")
    a(recommendation)
    a("")
    a("### Hard gates for a GO decision")
    a("")
    a("A full backtest is only worth building if:")
    a("")
    a("1. **Fee reduction is viable:** Maker-only execution on Hyperliquid (~2 bps/fill) "
      f"would cut RT cost from {RT_4FILL_BPS:.0f} bps to ~16 bps on the HL leg. "
      "The combined 4-fill RT then drops to ~60 bps. Re-run this analysis with "
      "`FEE_BPS = 2` to check if net income becomes meaningful.")
    a(f"2. **Account scale:** Net income on $500 is ${nm:.2f}/month. "
      f"At $5,000 it would be ~${nm*10:.0f}/month — still modest but worth the operational overhead.")
    a("3. **Cross-venue spread persistence ≥ 3 periods:** Spread trades require hold times "
      "long enough to cover exit costs. If median run length < 3 periods (24h), "
      "the spread reverts before the position can be exited profitably.")
    a("")
    a("---")
    a("")
    a("## Data Coverage Limits")
    a("")
    a(f"- **Binance:** {r['n_bnb']:,} × 8h periods from {r['bnb_start']} to {r['bnb_end']}. "
      "HYPEUSDT USDM perpetual launched 2024-12-17 on Binance; no longer history exists.")
    a(f"- **Hyperliquid:** {r['n_hl']:,} × 1h periods from {r['hl_start']} to {r['hl_end']}. "
      "HYPE launched on HL in late 2024.")
    a(f"- **Aligned pairs:** {r['n_spread']:,} 8h windows with ≥ 4 HL hours present.")
    a("- The full dataset covers only the **post-launch period** of HYPE (a new token). "
      "Funding dynamics during launch are typically extreme and not representative of "
      "mature-market carry. Interpret the distribution statistics accordingly.")
    a("- **Mark-price divergence between venues was not captured.** Basis risk in Q3 "
      "is approximated from funding-rate divergence only. A production backtest must "
      "fetch 1-minute mark prices from both venues to model realistic unrealised P&L swings.")
    a("- No on-chain data (open interest, liquidation data) was used. OI spikes are a "
      "leading indicator of adverse funding events.")
    a("")
    a("*Raw cache: `scripts/funding_feasibility_cache.json` (gitignored)*")
    a("*Reproduce: `python -m scripts.funding_feasibility`*")

    OUT_PATH.parent.mkdir(exist_ok=True)
    OUT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Report written to {OUT_PATH}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> int:
    print("=== HYPEUSDT Funding Feasibility Study ===\n")
    bnb_raw, hl_raw = load_or_fetch()
    if not bnb_raw:
        print("ERROR: No Binance data fetched", file=sys.stderr)
        return 1
    print("\nAnalysing...")
    r = analyse(bnb_raw, hl_raw)

    print(f"  Binance: n={r['n_bnb']:,}, mean={r['mean_bnb']*10000:+.3f} bps/8h, "
          f"pos={r['pct_positive_bnb']*100:.1f}%, gross_ann={r['ann_carry_gross_bps']:+.0f} bps/yr")
    print(f"  HL: n={r['n_hl']:,}")
    print(f"  Spread pairs: n={r['n_spread']:,}, "
          f"exceed_cross={r['pct_exceed_cross']*100:.1f}%")
    print(f"  Net monthly ($500): ${r['net_monthly_usd']:.2f}")

    write_report(r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
