"""Write the numbers and README charts of the public results page (docs/):  python -m research.export_site   (about half a minute)

Same runs, periods and costs as research.evaluate and research.arena, so the page, the README and the dashboard agree.
Run those two first. The tables further down the page are copied from the files they write."""
import json
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from engine import backtester, simulator
from engine.config import RESEARCH_DIR
from engine.strategies import STRATEGIES
from research import arena

DOCS = RESEARCH_DIR.parents[1] / "docs"
POINTS = 420
SAVED = json.loads(arena.FILE.read_text(encoding="utf-8"))["markets"]
LAST = max(line[-1][0] for m in SAVED.values() for line in m["lines"].values())            # the day the other tests end
HOLD = {"hold_core": backtester.BENCHMARKS["Hold XNAS + SMH"], "sp500": backtester.BENCHMARKS["Hold S&P 500"]}
MIXES = {"investor": {"core_trend": .5, "global_momentum": .5}, "core_trend": {"core_trend": 1.0}, "global_momentum": {"global_momentum": 1.0},
         "ai_suppliers": {"ai_suppliers": 1.0}}
# market -> periods (the first one is shown first) and lines
OWN = {
    "investor": ({"2016–2026": ("2016-01-01", LAST), "2024–2026": ("2024-01-01", LAST), "2007–2015": ("2007-06-01", "2015-12-31")},
                 ("investor", "core_trend", "global_momentum", "hold_core", "sp500")),
    "trader": ({"2018–2026": ("2018-07-02", LAST), "2023–2026": ("2023-01-01", LAST), "2018–2022": ("2018-07-02", "2022-12-31")},
               ("ai_suppliers", "hold_core", "sp500")),
}
ARENA = {"2020–2026": ("2020-01-01", LAST), "2026 only": ("2026-01-01", LAST), "2012–2019": arena.EARLY}
TABLES = ("AI arena: US stocks", "AI arena: world funds", "AI arena: commodities", "The Trend Investor account", "Which trend rule", "How many markets to hold", "Do LLMs improve the rule?",
          "The AI Investor account", "The day trader: opening-range breakouts")
CHARTS = {
    "results": ("investor", "2016–2026", "Trend Investor: growth of €10,000, backtest after costs",
                {"investor": "Trend Investor", "core_trend": "XNAS and SMH Trend", "global_momentum": "Strongest Markets", "hold_core": "Hold XNAS + SMH", "sp500": "Hold S&P 500"}),
    "arena": ("stocks", "2020–2026", "US stocks: growth of €10,000, backtest after costs",
              {"stock_ranker": "AI Stock Ranker", "ai_suppliers": "AI Company Finder", "stock_momentum": "Strongest Stocks", "hold_sp500": "Hold S&P 500"}),
}
THEMES = {
    "light": {"bg": "#ffffff", "ink": "#191919", "soft": "#666666", "grid": "#e6e6e6", "a": "#1240e0", "b": "#f47230", "c": "#00a07f", "hold": "#8a8a8a"},
    "dark": {"bg": "#0d1117", "ink": "#efefef", "soft": "#9c9c9c", "grid": "#2a2f37", "a": "#8fa8ff", "b": "#e76624", "c": "#00a888", "hold": "#8f8f8f"},
}
COLORS = {"investor": "ink", "core_trend": "a", "global_momentum": "b", "hold_core": "c", "sp500": "hold",
          "stock_ranker": "a", "ai_suppliers": "c", "stock_momentum": "b", "hold_sp500": "hold"}


def packed(curves: dict[str, pd.Series]) -> dict:
    """Exact figures from every day, and enough days for a chart: always with the top and the bottom of each largest drop."""
    days = next(iter(curves.values())).index
    curves = {k: e.reindex(days).ffill().bfill() for k, e in curves.items()}
    keep = set(range(len(days) - 1, -1, -max(1, len(days) // POINTS))) | {0}
    for e in curves.values():
        low = int(np.argmin((e / e.cummax()).to_numpy()))
        keep |= {low, int(np.argmax(e.to_numpy()[:low + 1]))}
    keep = sorted(keep)
    return {"dates": [f"{days[i]:%Y-%m-%d}" for i in keep],
            "lines": {k: [round(float(v)) for v in (e / e.iloc[0] * 10_000).iloc[keep]] for k, e in curves.items()}}


def figures(equity: pd.Series) -> list:
    p = simulator.performance(equity)
    return [round(p[k], d) for k, d in (("return_pct", 1), ("cagr_pct", 1), ("max_drawdown_pct", 1), ("sharpe", 2))]


def market(name: str) -> dict:
    if name in OWN:
        periods, keys = OWN[name]
        weights = {k: backtester.mixed_weights(MIXES[k]) for k in keys if k in MIXES}
    else:
        methods, periods = arena.PLAN[name][1], {k: v for k, v in ARENA.items() if name == "stocks" or k != "2026 only"}
        keys, panel, weights = methods, arena.panel_for(name), {}
        for key in keys:
            own = arena.panel_for("funds") if key == "hold_sp500" else panel
            w = STRATEGIES[key].weights_history(own)
            weights[key] = w.loc[:, (w > 0).any()], own
    out = {}
    for label, (start, end) in periods.items():
        out[label] = {}
        for cost in (1, 2):
            curves = {}
            for key in keys:
                if name not in OWN and pd.Timestamp(start) + pd.Timedelta(days=5) < pd.Timestamp(arena.FROM.get(key, "2000-01-01")):
                    continue
                curves[key] = (simulator.simulate(*weights[key], start, end, cost_scale=cost).equity if key in weights
                               else simulator.buy_and_hold(backtester.panel_of("funds"), HOLD[key], start, end))
            out[label][str(cost)] = {**packed(curves), "figures": {k: figures(e) for k, e in curves.items()}}
    return out


def chart_svg(run: dict, title: str, names: dict, theme: dict) -> str:
    """A still picture for the README, which cannot run scripts."""
    width, height, left, right, top, bottom = 880, 400, 70, 205, 56, 34
    days = pd.to_datetime(run["dates"])
    span, high = (days[-1] - days[0]).days, max(max(run["lines"][k]) for k in names)
    step = next(s for s in (5_000, 10_000, 20_000, 25_000, 50_000) if high / s <= 6.5)
    high = int(np.ceil(high / step)) * step
    x = lambda d: left + (width - left - right) * (d - days[0]).days / span
    y = lambda v: top + (height - top - bottom) * (high - v) / high
    text = lambda px, py, s, fill, size=13, extra="": f'<text x="{px:.0f}" y="{py:.0f}" fill="{fill}" font-size="{size}" {extra}>{s}</text>'
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{title.replace("&", "&amp;")}" '
             'font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif">', f'<rect width="{width}" height="{height}" fill="{theme["bg"]}"/>',
             text(left, 26, title, theme["ink"], 16, 'font-weight="600"')]
    for value in range(0, high + 1, step):
        parts.append(f'<line x1="{left}" x2="{width - right}" y1="{y(value):.1f}" y2="{y(value):.1f}" stroke="{theme["grid"]}"/>')
        parts.append(text(left - 8, y(value) + 4, f"€{value:,}", theme["soft"], 12, 'text-anchor="end"'))
    years = range(days[0].year, days[-1].year + 1)
    for year in years[::2 if len(years) > 8 else 1]:
        parts.append(text(max(x(pd.Timestamp(year, 1, 1)), left), height - 10, year, theme["soft"], 12))
    ends = []
    for key in reversed(names):
        color, values = theme[COLORS[key]], run["lines"][key]
        parts.append(f'<polyline points="{" ".join(f"{x(d):.1f},{y(v):.1f}" for d, v in zip(days, values))}" fill="none" stroke="{color}" stroke-width="{3 if key == next(iter(names)) else 2}" stroke-linejoin="round"/>')
        ends.append((y(values[-1]), color, f"{names[key]} {run['figures'][key][0]:+.0f}%".replace("&", "&amp;")))
    ends.sort()
    label_y = [e[0] for e in ends]
    for _ in range(50):                                     # push touching labels apart
        for i in range(len(label_y) - 1):
            overlap = 19 - (label_y[i + 1] - label_y[i])
            if overlap > 0:
                label_y[i] -= overlap / 2
                label_y[i + 1] += overlap / 2
    for ly, (ey, color, words) in zip(label_y, ends):
        end = width - right
        parts += [f'<path d="M{end + 3},{ey:.1f} L{end + 14},{ly:.1f} H{end + 24}" fill="none" stroke="{color}" stroke-width="2"/>', text(end + 30, ly + 4, words, theme["ink"])]
    return "\n".join(parts + ["</svg>\n"])


def main() -> None:
    names = (*OWN, *arena.PLAN)
    with ProcessPoolExecutor(3) as pool:
        runs = dict(zip(names, pool.map(market, names)))
    sections = {s["title"]: s["table"] for s in json.loads((RESEARCH_DIR / "results.json").read_text(encoding="utf-8"))["sections"] if s["title"] in TABLES}
    duels = {k: [{**d, "periods": dict(zip(m["periods"], d["periods"]))} for d in m["duels"]] for k, m in SAVED.items()}
    DOCS.mkdir(exist_ok=True)
    (DOCS / "data.js").write_text("window.RESULTS=" + json.dumps({"runs": runs, "tables": sections, "duels": duels}, separators=(",", ":"), ensure_ascii=False) + ";\n", encoding="utf-8", newline="\n")
    for file, (name, period, title, lines) in CHARTS.items():
        for theme, colors in THEMES.items():
            (DOCS / f"{file}-{theme}.svg").write_text(chart_svg(runs[name][period]["1"], title, lines, colors), encoding="utf-8", newline="\n")
    for name, periods in runs.items():
        for label, costs in periods.items():
            for key, f in costs["1"]["figures"].items():
                print(f"{name:12} {label:10} {key:26} {f[0]:+9.1f}% {f[1]:+6.1f}% a year  drop {f[2]:6.1f}%  Sharpe {f[3]:.2f}   double costs {costs['2']['figures'][key][0]:+.1f}%")


if __name__ == "__main__":
    main()
