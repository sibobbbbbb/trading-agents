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

metrics_app = make_asgi_app()
