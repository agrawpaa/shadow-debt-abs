"""Bloomberg-terminal visual language: dark panels, amber headers, mono type.

Centralized so every chart and the global CSS share one palette.
"""

# Core palette (classic terminal: black background, amber accents, green/red P&L)
BG = "#000000"
PANEL = "#0b0e11"
GRID = "#1c2128"
AMBER = "#ffb000"
ORANGE = "#ff7a00"
GREEN = "#17c964"
RED = "#f31260"
CYAN = "#17b8c9"
BLUE = "#4d7cff"
TEXT = "#e6e6e6"
MUTED = "#8a8f98"

# Ordered categorical palette for multi-series charts
SERIES = [AMBER, CYAN, GREEN, BLUE, ORANGE, RED, "#b980ff", "#9aa0a6"]

PLOTLY_LAYOUT = dict(
    paper_bgcolor=PANEL,
    plot_bgcolor=PANEL,
    font=dict(family="Consolas, 'Courier New', monospace", color=TEXT, size=12),
    margin=dict(l=48, r=16, t=36, b=36),
    xaxis=dict(gridcolor=GRID, zerolinecolor=GRID, linecolor=GRID),
    yaxis=dict(gridcolor=GRID, zerolinecolor=GRID, linecolor=GRID),
    legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(size=10)),
    colorway=SERIES,
)


def style_fig(fig, title: str | None = None, height: int = 300):
    fig.update_layout(**PLOTLY_LAYOUT, height=height)
    if title:
        fig.update_layout(
            title=dict(text=title.upper(), font=dict(color=AMBER, size=13), x=0.01)
        )
    return fig


GLOBAL_CSS = f"""
<style>
  .stApp {{ background: {BG}; }}
  html, body, [class*="css"] {{
    font-family: Consolas, 'Courier New', monospace !important;
    color: {TEXT};
  }}
  section[data-testid="stSidebar"] {{ background: {PANEL}; border-right: 1px solid {GRID}; }}
  h1, h2, h3, h4 {{ color: {AMBER}; letter-spacing: 0.5px; }}
  .term-header {{
    background: {PANEL}; border: 1px solid {GRID}; border-left: 3px solid {AMBER};
    padding: 8px 14px; margin-bottom: 10px;
  }}
  .term-header .ticker {{ color: {AMBER}; font-size: 20px; font-weight: 700; letter-spacing: 1px; }}
  .term-header .sub {{ color: {MUTED}; font-size: 12px; }}
  .metric-card {{
    background: {PANEL}; border: 1px solid {GRID}; border-top: 2px solid {AMBER};
    padding: 8px 12px; height: 100%;
  }}
  .metric-card .label {{ color: {MUTED}; font-size: 10px; text-transform: uppercase; letter-spacing: 1px; }}
  .metric-card .value {{ color: {TEXT}; font-size: 20px; font-weight: 700; }}
  .metric-card .delta-up {{ color: {GREEN}; font-size: 11px; }}
  .metric-card .delta-down {{ color: {RED}; font-size: 11px; }}
  .panel-title {{
    color: {AMBER}; font-size: 13px; letter-spacing: 1px; text-transform: uppercase;
    border-bottom: 1px solid {GRID}; padding-bottom: 4px; margin: 6px 0 8px 0;
  }}
  .tape {{
    background: {PANEL}; border: 1px solid {GRID}; padding: 6px 10px; overflow: hidden;
    white-space: nowrap; font-size: 12px; color: {TEXT};
  }}
  .tape .up {{ color: {GREEN}; }}
  .tape .down {{ color: {RED}; }}
  .tape .k {{ color: {MUTED}; }}
  .stDataFrame {{ border: 1px solid {GRID}; }}
  [data-testid="stMetricValue"] {{ font-family: Consolas, monospace; color: {TEXT}; }}
  [data-testid="stMetricLabel"] {{ color: {MUTED}; }}
</style>
"""
