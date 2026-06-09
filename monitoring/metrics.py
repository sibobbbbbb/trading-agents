from prometheus_client import Counter, Gauge, Histogram, make_asgi_app

signals_total = Counter("agent_signals_total", "Trade signals generated", ["action"])
risk_rejections_total = Counter("agent_risk_rejections_total", "Risk rejections", ["reason"])
daily_pnl_usdt = Gauge("agent_daily_pnl_usdt", "Current day PnL USDT")
equity_usdt = Gauge("agent_equity_usdt", "Total account equity USDT")
open_position = Gauge("agent_open_position", "1 if position open")
graph_latency_seconds = Histogram(
    "agent_graph_latency_seconds", "Graph execution latency",
    buckets=[0.5, 1, 2, 5, 10, 30],
)

# Strategy-edge gauges (T7), labelled by decision arm + run_mode so TA-only vs TA+LLM
# (and live vs paper) can be compared in Grafana.
edge_expectancy_usdt = Gauge("agent_edge_expectancy_usdt", "Expectancy per trade (USDT)", ["arm", "run_mode"])
edge_profit_factor = Gauge("agent_edge_profit_factor", "Profit factor", ["arm", "run_mode"])
edge_win_rate = Gauge("agent_edge_win_rate", "Win rate (0..1)", ["arm", "run_mode"])
edge_avg_r = Gauge("agent_edge_avg_r", "Average R multiple", ["arm", "run_mode"])
edge_total_trades = Gauge("agent_edge_total_trades", "Closed trade count", ["arm", "run_mode"])

# External advisory context (FinceptTerminal-inspired): HyperLiquid venue positioning,
# realised volatility, and parametric VaR. Surfaced for Grafana; do not gate orders.
hl_funding_spread_gauge = Gauge("agent_hl_funding_spread", "HyperLiquid minus Binance funding rate")
hl_open_interest_gauge = Gauge("agent_hl_open_interest", "HYPE open interest on HyperLiquid")
realized_vol_gauge = Gauge("agent_realized_vol_annual", "Annualised realised volatility of 1h closes")
var_95_gauge = Gauge("agent_var_95", "95% parametric VaR (per-1h loss fraction)")
fear_greed_gauge = Gauge("agent_fear_greed_index", "Crypto Fear & Greed Index (0=extreme fear..100=extreme greed)")
onchain_flow_imbalance_gauge = Gauge("agent_onchain_flow_imbalance", "Hyperliquid taker buy-vs-sell imbalance (-1..1)")
onchain_cascade_score_gauge = Gauge("agent_onchain_cascade_score", "On-chain D3 cascade score (+1 short-squeeze, -1 long-cascade)")
whale_score_gauge = Gauge("agent_whale_score", "Smart-money E score (-2..+2) from large Hyperliquid prints")
whale_net_flow_gauge = Gauge("agent_whale_net_flow_usd", "Whale net taker flow USD (large buys minus large sells)")

metrics_app = make_asgi_app()
