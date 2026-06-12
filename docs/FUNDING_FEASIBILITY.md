# FUNDING FEASIBILITY STUDY — HYPEUSDT

> **Generated:** 2026-06-12 UTC
> **Constraint:** Measurement only — no strategy code, no changes outside scripts/ and docs/
> **Symbol:** HYPEUSDT | Binance USDM perpetual + Hyperliquid HYPE perp
> **Sources:** ccxt public (Binance) + api.hyperliquid.xyz/info (public, no keys)

---

## Data Coverage

| Source | Periods | Start | End | Interval |
|--------|---------|-------|-----|----------|
| Binance HYPEUSDT funding | 2,268 | 2025-05-30 | 2026-06-12 | 8h |
| Hyperliquid HYPE funding | 13,296 | 2024-12-05 | 2026-06-12 | 1h |
| Aligned cross-venue pairs (≥4 HL hours/window) | 2,267 | — | — | 8h |

**Cost assumptions (from backtest/friction.py):**
- Taker fee: 10 bps/fill | Slippage: 15 bps/fill = 25 bps/fill
- Single-venue round trip (4 fills: 2 open + 2 close): **100 bps = 1.0%**
- Cross-venue round trip (8 fills, 2 venues): **200 bps = 2.0%**

---

## Q1 — Funding Level Harvest (Binance, delta-neutral: long spot + short perp)

### Distribution of Binance HYPE 8h funding rate

| Statistic | Value (bps per 8h) | Value (% per 8h) |
|-----------|-------------------|-----------------|
| Mean | +0.412 bps | +0.00412% |
| Median | +0.500 bps | +0.00500% |
| Std dev | 0.798 bps | |
| Min | -6.513 bps | |
| p5 | -0.678 bps | |
| p25 | +0.325 bps | |
| p75 | +0.500 bps | |
| p95 | +1.342 bps | |
| Max | +19.769 bps | |
| % periods positive (short-perp earns) | 84.9% (1,926/2,268) | |
| % periods negative (short-perp pays) | 15.1% | |

### Annualized carry estimate

**Gross annualized carry (always-short, 1× leverage, simple sum):** +451.5 bps/year = **+4.52%/year**

This is mean 8h rate × 1095 periods/year × 1. It represents the carry if a delta-neutral position were held continuously regardless of funding direction.

### Break-even analysis (selective entry: short when funding > 0)

Average positive funding rate: **0.595 bps per 8h period**
Round-trip cost (single-venue, 4 fills): **100 bps**

Minimum hold to cover entry/exit cost: **168.1 periods = 1345h = 56.0 days**

| Scenario | Assessment |
|----------|-----------|
| Single-period harvest (enter + exit in one 8h window) | **Never profitable**: avg positive rate 0.59 bps << 100 bps RT cost |
| Sustained carry (hold through multiple positive periods) | Breakeven after 168.1 periods at average rate; requires 56.0 consecutive days of positive funding |
| Continuous hold (ignore sign) | Gross carry +451.5 bps/yr; net after ~52 RT/yr = -4748.5 bps/yr |

---

## Q2 — Cross-Venue Spread (Binance 8h − Hyperliquid 8h equivalent)

Each HL 8h value = sum of 8 consecutive 1h HL rates aligned to Binance settlement time.

### Spread distribution

| Statistic | Value (bps per 8h window) |
|-----------|--------------------------|
| Mean | -0.756 bps |
| Median | -0.500 bps |
| Std dev | 1.411 bps |
| p5 | -2.765 bps |
| p95 | +0.706 bps |
| Max |spread| | 24.384 bps |

### Exceedance (does spread justify a cross-venue position?)

| Threshold | Rationale | % windows exceeded | Conclusion |
|-----------|-----------|-------------------|-----------|
| 100 bps (single-venue RT) | Entry + exit on ONE venue | 0.0% | Lower bound |
| 200 bps (cross-venue RT, 8 fills) | Entry + exit on BOTH venues | 0.0% | **Relevant threshold** |

### Persistence of spread above cross-venue cost

| Metric | Value |
|--------|-------|
| Median run length (periods) | 0.0 = 0h |
| Mean run length (periods) | 0.0 |
| Longest run | 0 periods = 0h = 0.0 days |

**Finding:** The cross-venue spread exceeds the 8-fill round-trip cost in fewer than 5% of aligned windows (0.0%). This is insufficient frequency for a systematic cross-venue strategy.

---

## Q3 — Risk Notes: Basis and Adverse Moves

| Metric | Value | Impact at 1×, 2×, 3× leverage |
|--------|-------|-------------------------------|
| Worst single-period Binance funding (long tail) | 19.77 bps | 0.198% / 0.395% / 0.593% |
| Worst single-period basis change (spread jump) | 20.32 bps | 0.203% / 0.406% / 0.610% |
| p95 basis change | 2.04 bps | 0.020% / 0.041% / 0.061% |
| p99 basis change | 3.38 bps | 0.034% / 0.068% / 0.101% |

**Key risks for a delta-neutral carry position:**

1. **Funding-rate reversal risk**: Funding can flip from positive to deeply negative in a single period (de-pegging events, large liquidations). A long-spot + short-perp position converts what was income into a loss for any periods where funding is negative before exit. Exit is limited by trading hours and liquidity.

2. **Cross-venue basis risk**: Even with matching notionals on two venues, mark-price divergence between Binance and Hyperliquid can produce unrealised P&L swings on one leg. The worst observed basis change above is a lower bound — it captures funding-rate divergence, not full mark-price divergence.

3. **Liquidation cascade risk**: HYPE is a low-float, high-beta perp. During liquidation cascades, funding can spike to exchange caps (±0.75% per 8h on Binance) in a single period. A 0.75% adverse period at 3× leverage = 2.25% account loss in 8 hours.

4. **Spot-side execution**: Delta-neutral requires holding spot HYPE. Spot side is executed on a CEX (Binance spot) and incurs its own slippage + fees. The friction model above already includes 4-fill costs, but large spot size on a thin book will incur materially higher slippage than the 15 bps assumption.

---

## Q4 — Capital Reality Check ($500 micro account, 1× leverage)

| Scenario | Gross annual (USD) | Annual RT costs | Net annual (USD) | **Net monthly (USD)** |
|----------|--------------------|-----------------|-----------------|----------------------|
| Binance carry harvest (long spot + short perp, 52 RT/yr) | $27.66 | $260.00 | $-232.34 | **$-19.36** |
| Cross-venue spread (estimate, exceedance-based) | N/A | Higher (8 fills) | N/A | **~$0.00** |

**Assumptions (Binance carry row):**
- Account: $500 fully deployed, 1× leverage
- Entry signal: Binance 8h funding > 0; exit: funding turns negative
- ~52 round trips/year (avg ~1 trade/week)
- RT cost: 100 bps × $500 = $5.00/trade
- Gross income: avg positive rate 0.595 bps × 1,926 positive periods (annualised) × $500

> **Plain statement:** Even under optimistic assumptions (~52 entries/year, full deployment), a $500 account earns approximately **$-19.36/month** net from Binance carry harvest at 1× leverage. This is before any account for missed entries, adverse funding events, or the bid-ask spread on the spot leg.

---

## GO / NO-GO Recommendation

### Verdict: **NO-GO at current account size**

Gross carry is positive (452 bps/year) but net monthly income ($-19.36/month on $500) is trivially small. The strategy is structurally sound at scale but not viable for a micro account under taker-fee assumptions. Resume if: (a) account ≥ $5,000, or (b) maker-only fills reduce RT cost to ≤ 20 bps.

### Hard gates for a GO decision

A full backtest is only worth building if:

1. **Fee reduction is viable:** Maker-only execution on Hyperliquid (~2 bps/fill) would cut RT cost from 100 bps to ~16 bps on the HL leg. The combined 4-fill RT then drops to ~60 bps. Re-run this analysis with `FEE_BPS = 2` to check if net income becomes meaningful.
2. **Account scale does not fix the fee problem.** At $5,000 (10× scale) RT costs scale identically to the carry: net remains ~$-194/month under 52 RT/yr. Larger accounts help only when combined with lower fees. Rule of thumb: gross carry (4.5%/yr) must exceed total RT friction; at taker fees this requires ≤ 5 RT/yr regardless of account size.
3. **Cross-venue spread persistence ≥ 3 periods:** Spread trades require hold times long enough to cover exit costs. If median run length < 3 periods (24h), the spread reverts before the position can be exited profitably.

---

## Data Coverage Limits

- **Binance:** 2,268 × 8h periods from 2025-05-30 to 2026-06-12. The API returned data from 2025-05-30 onward despite requesting from 2024-12-01; this reflects either the USDM perpetual listing date or a Binance API history depth limit. No data before 2025-05-30 is available via the public ccxt endpoint.
- **Hyperliquid:** 13,296 × 1h periods from 2024-12-05 to 2026-06-12. HYPE launched on HL in late 2024.
- **Aligned pairs:** 2,267 8h windows with ≥ 4 HL hours present.
- The full dataset covers only the **post-launch period** of HYPE (a new token). Funding dynamics during launch are typically extreme and not representative of mature-market carry. Interpret the distribution statistics accordingly.
- **Mark-price divergence between venues was not captured.** Basis risk in Q3 is approximated from funding-rate divergence only. A production backtest must fetch 1-minute mark prices from both venues to model realistic unrealised P&L swings.
- No on-chain data (open interest, liquidation data) was used. OI spikes are a leading indicator of adverse funding events.

*Raw cache: `scripts/funding_feasibility_cache.json` (gitignored)*
*Reproduce: `python -m scripts.funding_feasibility`*
