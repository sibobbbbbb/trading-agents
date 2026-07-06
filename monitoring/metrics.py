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

# Candle-derived risk context: realised volatility and parametric VaR.
# Surfaced for Grafana; never gate orders.
realized_vol_gauge = Gauge("agent_realized_vol_annual", "Annualised realised volatility of 1h closes")
var_95_gauge = Gauge("agent_var_95", "95% parametric VaR (per-1h loss fraction)")

metrics_app = make_asgi_app()
