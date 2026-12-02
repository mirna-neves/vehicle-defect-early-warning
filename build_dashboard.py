"""
build_dashboard.py  -  Vehicle Defect Early-Warning dashboard
-------------------------------------------------------------
Reads the tables already built in nhtsa.duckdb and writes ONE self-contained
web page: dashboard/index.html  (ready for GitHub Pages).

Run it from your notebook, in the nhtsa_project folder:
    %pip install plotly          # once
    %run -i build_dashboard.py   # -i reuses your open `con` connection

Tables it needs (all created earlier in the notebook):
    complaints, recalls, chart, recall_signal_light, light_makes
"""

import os, html
import duckdb
import pandas as pd
import plotly.graph_objects as go

# ---------------------------------------------------------------- settings
AUTHOR      = "Mirna Neves"            # <- put your name here
LINKEDIN    = "https://www.linkedin.com/in/mirna-neves"   # <- your LinkedIn URL
GITHUB_REPO = "https://github.com/mirna-neves/vehicle-defect-early-warning"

MIN_N, SIGMA = 2, 3          # recommended operating point from the sensitivity test
BASE_RATE    = 21.8          # % of vehicle/system series recalled within 24 months (sampled earlier)
CASE_CAMPNO  = None          # set to a recall number (e.g. "19V123000") to force a case study

# Sensitivity results from the notebook (min complaints, sigma, detection %, precision %, alerted series)
SENSITIVITY = [
    (2, 2, 37.5, 41.5, 7681), (2, 3, 34.2, 39.6, 6950),
    (3, 2, 23.6, 40.7, 3280), (3, 3, 22.1, 39.3, 3034),
    (5, 2, 14.1, 42.8, 1353), (5, 3, 13.4, 42.0, 1278),
]

# Palette (validated categorical slots 1-2 + text inks)
BLUE, ORANGE = "#257de0", "#f47230"
TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"

try:
    con  # reuse the notebook's connection when run with %run -i
except NameError:
    con = duckdb.connect("nhtsa.duckdb")

q  = lambda sql: con.sql(sql).df()
one = lambda sql: con.sql(sql).fetchall()[0][0]
esc = lambda s: str(s).replace("'", "''")

# ---------------------------------------------------- alerts at chosen setting
con.sql(f"""
  CREATE OR REPLACE TEMP TABLE alerts_sel AS
  SELECT * FROM chart WHERE n >= {MIN_N} AND n > baseline + {SIGMA} * SQRT(baseline)
""")
con.sql("""
  CREATE OR REPLACE TEMP TABLE backtest_sel AS
  WITH r AS (
    SELECT DISTINCT rc.campno, rc.make, rc.model, rc.model_year, rc.system
    FROM recalls rc JOIN recall_signal_light s ON s.campno = rc.campno AND s.system = rc.system
  ),
  fa AS (
    SELECT s.campno, s.system, s.recall_date, s.influenced_by, MIN(a.m) AS first_alert_month
    FROM recall_signal_light s
    JOIN r ON r.campno = s.campno AND r.system = s.system
    LEFT JOIN alerts_sel a
      ON a.make = r.make AND a.model = r.model AND a.model_year = r.model_year
     AND a.system = r.system AND a.m + INTERVAL 1 MONTH <= s.recall_date
    GROUP BY s.campno, s.system, s.recall_date, s.influenced_by
  )
  SELECT *, DATE_DIFF('month', CAST(first_alert_month + INTERVAL 1 MONTH AS DATE), recall_date) AS lead_months
  FROM fa
""")

last_month = one("SELECT MAX(m) FROM chart")

# ------------------------------------------------------------------- KPIs
k = q("""
  SELECT COUNT(*) AS recalls,
         100.0 * AVG((complaints_before > 0)::INT) AS pct_prior,
         MEDIAN(DATE_DIFF('day', first_complaint, recall_date)) / 30.4 AS months_prior
  FROM recall_signal_light
""").iloc[0]
d = q("""
  SELECT 100.0 * AVG((first_alert_month IS NOT NULL)::INT) AS detection,
         MEDIAN(lead_months) AS lead
  FROM backtest_sel
""").iloc[0]
precision = next(p for m, s, det, p, n in SENSITIVITY if m == MIN_N and s == SIGMA)
lift = precision / BASE_RATE

# -------------------------------------------------------- MFR vs ODI table
reg = q("""
  SELECT s.influenced_by,
         COUNT(*) AS recalls,
         100.0 * AVG((s.complaints_before > 0)::INT) AS pct_prior,
         MEDIAN(s.complaints_before) AS median_before,
         MEDIAN(DATE_DIFF('day', s.first_complaint, s.recall_date)) / 30.4 AS months,
         100.0 * AVG((b.first_alert_month IS NOT NULL)::INT) AS flagged
  FROM recall_signal_light s JOIN backtest_sel b USING (campno, system)
  WHERE s.influenced_by IN ('MFR', 'ODI')
  GROUP BY 1
""").set_index("influenced_by")

# ------------------------------------------------------------ chart helpers
def style(fig, height=380):
    fig.update_layout(
        template="plotly_white", height=height,
        margin=dict(l=10, r=20, t=10, b=40),
        font=dict(family="system-ui, -apple-system, Segoe UI, sans-serif", size=13, color=TEXT),
        hoverlabel=dict(bgcolor="white", font_size=13),
        showlegend=False,
    )
    fig.update_xaxes(gridcolor=GRID, zeroline=False, linecolor=GRID, tickfont_color=TEXT2)
    fig.update_yaxes(gridcolor=GRID, zeroline=False, linecolor=GRID, tickfont_color=TEXT2)
    return fig

to_div = lambda fig: fig.to_html(full_html=False, include_plotlyjs=False,
                                 config={"displayModeBar": False, "responsive": True})

# ------------------------------------------------------- 1. case study chart
if CASE_CAMPNO:
    case = q(f"""SELECT campno, system, recall_date, lead_months FROM backtest_sel
                 WHERE campno = '{esc(CASE_CAMPNO)}' AND first_alert_month IS NOT NULL LIMIT 1""")
else:
    case = q("""
      SELECT b.campno, b.system, b.recall_date, b.lead_months
      FROM backtest_sel b JOIN recall_signal_light s USING (campno, system)
      WHERE b.influenced_by = 'ODI' AND b.first_alert_month IS NOT NULL AND b.lead_months BETWEEN 6 AND 36
      ORDER BY s.complaints_before DESC LIMIT 1
    """)
if case.empty:   # fallback: any flagged recall
    case = q("""SELECT campno, system, recall_date, lead_months FROM backtest_sel
                WHERE first_alert_month IS NOT NULL ORDER BY lead_months DESC LIMIT 1""")
case = case.iloc[0]
camp, csys, rdate = case.campno, case.system, pd.Timestamp(case.recall_date)

veh = q(f"""
  SELECT rc.make, rc.model, rc.model_year, SUM(ch.n) AS tot
  FROM (SELECT DISTINCT make, model, model_year, system FROM recalls
        WHERE campno = '{esc(camp)}' AND system = '{esc(csys)}') rc
  JOIN chart ch USING (make, model, model_year, system)
  WHERE ch.m < DATE '{rdate.date()}'
  GROUP BY ALL ORDER BY tot DESC LIMIT 1
""").iloc[0]

series = q(f"""
  SELECT m, n, baseline + {SIGMA} * SQRT(baseline) AS ucl FROM chart
  WHERE make = '{esc(veh.make)}' AND model = '{esc(veh.model)}'
    AND model_year = {int(veh.model_year)} AND system = '{esc(csys)}'
    AND m BETWEEN DATE '{(rdate - pd.DateOffset(months=48)).date()}'
              AND DATE '{(rdate + pd.DateOffset(months=12)).date()}'
  ORDER BY m
""")
series["alert"] = (series.n >= MIN_N) & (series.n > series.ucl)
first_alert = series.loc[series.alert & (series.m < rdate), "m"].min()
defect = one(f"SELECT ANY_VALUE(defect) FROM recalls WHERE campno = '{esc(camp)}'") or ""
defect = (defect[:280] + "...") if len(defect) > 280 else defect
case_title = f"{int(veh.model_year)} {veh.make.title()} {veh.model.title()} - {csys.title()} (recall {camp})"

f1 = go.Figure()
f1.add_scatter(x=series.m, y=series.ucl, mode="lines", line=dict(color=TEXT2, width=1.5, dash="dot"),
               name="Alert threshold", hovertemplate="%{x|%b %Y}<br>Threshold: %{y:.1f}<extra></extra>")
f1.add_scatter(x=series.m, y=series.n, mode="lines", line=dict(color=BLUE, width=2),
               name="Complaints", hovertemplate="%{x|%b %Y}<br>Complaints: %{y}<extra></extra>")
al = series[series.alert]
f1.add_scatter(x=al.m, y=al.n, mode="markers", name="Alert",
               marker=dict(color=ORANGE, size=10, line=dict(color="white", width=2)),
               hovertemplate="%{x|%b %Y}<br>Alert: %{y} complaints<extra></extra>")
f1.add_vline(x=rdate, line=dict(color=TEXT, width=1.5))
f1.add_annotation(x=rdate, y=1, yref="paper", text="Recall filed", showarrow=False,
                  xanchor="right", xshift=-6, font=dict(color=TEXT))
if pd.notna(first_alert):
    f1.add_vline(x=first_alert, line=dict(color=ORANGE, width=1.5, dash="dash"))
    f1.add_annotation(x=first_alert, y=1, yref="paper", text="First alert", showarrow=False,
                      xanchor="left", xshift=6, font=dict(color=TEXT))
style(f1, 360)
f1.update_layout(showlegend=True, legend=dict(orientation="h", y=-0.15, x=0))
f1.update_yaxes(title_text="Complaints per month", title_font_color=TEXT2)

# -------------------------------------------------- 2. warning by system bar
sysdf = q("""
  SELECT system, COUNT(*) AS recalls, 100.0 * AVG((complaints_before > 0)::INT) AS pct
  FROM recall_signal_light GROUP BY 1 HAVING COUNT(*) >= 30 ORDER BY pct
""")
f2 = go.Figure(go.Bar(
    x=sysdf.pct, y=sysdf.system.str.title(), orientation="h",
    marker=dict(color=BLUE, cornerradius=4), customdata=sysdf.recalls,
    hovertemplate="<b>%{y}</b><br>%{x:.1f}% had complaints first<br>%{customdata} recalls<extra></extra>"))
style(f2, 460)
f2.update_layout(bargap=0.35)
f2.update_xaxes(title_text="% of recalls with owner complaints before the recall",
                title_font_color=TEXT2, range=[0, 100], ticksuffix="%")

# ------------------------------------------------------ 3. trade-off chart
sens = pd.DataFrame(SENSITIVITY, columns=["min_n", "sigma", "det", "prec", "alerts"])
sens["label"] = "min " + sens.min_n.astype(str) + ", " + sens.sigma.astype(str) + "σ"
pick = (sens.min_n == MIN_N) & (sens.sigma == SIGMA)
f3 = go.Figure()
f3.add_scatter(x=sens.alerts, y=sens.det, mode="markers+text", text=sens.label,
               textposition="top center", textfont=dict(color=TEXT2, size=12),
               marker=dict(color=BLUE, size=10, line=dict(color="white", width=2)),
               customdata=sens.prec,
               hovertemplate="<b>%{text}</b><br>Detection: %{y}%<br>Alerts to review: %{x:,}"
                             "<br>Precision: %{customdata}%<extra></extra>")
f3.add_scatter(x=sens.alerts[pick], y=sens.det[pick], mode="markers",
               marker=dict(color=ORANGE, size=16, line=dict(color="white", width=2)),
               hoverinfo="skip")
style(f3, 360)
f3.update_xaxes(title_text="Alerts to review (workload)", title_font_color=TEXT2)
f3.update_yaxes(title_text="Recalls flagged early", title_font_color=TEXT2,
                ticksuffix="%", range=[0, max(sens.det) * 1.25])

# ----------------------------------------------------------- 4. watchlist
watch = q(f"""
  WITH recent AS (
    SELECT make, model, model_year, system, MAX(m) AS last_alert
    FROM alerts_sel WHERE m > DATE '{last_month}' - INTERVAL 3 MONTH GROUP BY ALL
  ),
  rc AS (SELECT make, model, model_year, system, MAX(recall_date) AS last_recall FROM recalls GROUP BY ALL),
  c12 AS (
    SELECT make, model, model_year, system,
           COUNT(DISTINCT odino) AS complaints_12m,
           COUNT(DISTINCT odino) FILTER (WHERE crash OR fire) AS crash_fire_12m
    FROM complaints WHERE received_date > DATE '{last_month}' - INTERVAL 12 MONTH GROUP BY ALL
  )
  SELECT r.model_year AS "Year", r.make AS "Make", r.model AS "Model", r.system AS "System",
         STRFTIME(r.last_alert, '%b %Y') AS "Latest alert",
         c.complaints_12m AS "Complaints (12 mo)", c.crash_fire_12m AS "Crash/fire (12 mo)"
  FROM recent r
  LEFT JOIN rc USING (make, model, model_year, system)
  LEFT JOIN c12 c USING (make, model, model_year, system)
  WHERE rc.last_recall IS NULL OR rc.last_recall < r.last_alert - INTERVAL 12 MONTH
  ORDER BY c.complaints_12m DESC NULLS LAST
  LIMIT 20
""")

# ------------------------------------------------------------------ page
def tile(value, label):
    return f'<div class="tile"><div class="v">{value}</div><div class="l">{label}</div></div>'

def regrow(label, key):
    r = reg.loc[key]
    return (f"<tr><td>{label}</td><td>{int(r.recalls):,}</td><td>{r.pct_prior:.0f}%</td>"
            f"<td>{r.median_before:.0f}</td><td>{r.months:.0f}</td><td>{r.flagged:.0f}%</td></tr>")

page = f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vehicle Defect Early-Warning | {html.escape(AUTHOR)}</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
  :root {{ --text:{TEXT}; --text2:{TEXT2}; --grid:{GRID}; --blue:{BLUE}; --orange:{ORANGE}; }}
  body {{ margin:0; font-family:system-ui,-apple-system,"Segoe UI",sans-serif; color:var(--text); background:#fafafa; }}
  main {{ max-width:1100px; margin:0 auto; padding:32px 20px 60px; }}
  h1 {{ font-size:30px; margin:0 0 6px; }} h2 {{ font-size:20px; margin:0 0 4px; }}
  .sub, .note {{ color:var(--text2); }} .sub {{ font-size:16px; margin:0 0 24px; line-height:1.5; }}
  .note {{ font-size:13px; line-height:1.5; margin:8px 0 0; }}
  .tiles {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:12px; margin-bottom:20px; }}
  .tile, .card {{ background:#fff; border:1px solid var(--grid); border-radius:10px; }}
  .tile {{ padding:16px 18px; }} .tile .v {{ font-size:30px; font-weight:650; }}
  .tile .l {{ color:var(--text2); font-size:14px; margin-top:4px; line-height:1.35; }}
  .card {{ padding:20px; margin-bottom:20px; }}
  .grid2 {{ display:grid; grid-template-columns:1fr 1fr; gap:20px; }}
  @media (max-width:800px) {{ .grid2 {{ grid-template-columns:1fr; }} }}
  table {{ border-collapse:collapse; width:100%; font-size:14px; margin-top:10px; }}
  th, td {{ text-align:left; padding:8px 10px; border-bottom:1px solid var(--grid); }}
  th {{ color:var(--text2); font-weight:600; }} td {{ font-variant-numeric:tabular-nums; }}
  .key {{ display:inline-block; width:10px; height:10px; border-radius:50%; background:var(--orange); margin-right:6px; }}
  footer {{ color:var(--text2); font-size:13px; line-height:1.6; }} a {{ color:var(--blue); }}
</style></head>
<body><main>

<h1>Can owner complaints predict vehicle recalls?</h1>
<p class="sub">An early-warning analysis of {k.recalls:,.0f} U.S. light-vehicle safety recalls (model years 2015+)
and {one("SELECT COUNT(DISTINCT odino) FROM complaints"):,} NHTSA owner complaints, using a
statistical process control (c-chart) alert on monthly complaint volume.</p>

<div class="tiles">
  {tile(f"{k.pct_prior:.0f}%", "of recalls had owner complaints on the same vehicle &amp; system first")}
  {tile(f"{k.months_prior:.0f} mo", "median time from first complaint to recall filing")}
  {tile(f"{d.detection:.0f}%", f"of recalls flagged early by the alert (≥{MIN_N} complaints, {SIGMA}σ)")}
  {tile(f"{d.lead:.0f} mo", "median lead time of the alert before the recall")}
  {tile(f"{lift:.1f}×", f"recall likelihood after an alert vs. the {BASE_RATE:.0f}% base rate")}
</div>

<div class="card">
  <h2>Case study: the alert fired {int(case.lead_months)} months before the recall</h2>
  <p class="note">{html.escape(case_title)}. Monthly owner complaints vs. the alert threshold
  (12-month baseline + {SIGMA}σ). <span class="key"></span>Orange dots are months that crossed it.</p>
  {to_div(f1)}
  <p class="note"><b>Recall defect (NHTSA):</b> {html.escape(defect.capitalize())}</p>
</div>

<div class="card">
  <h2>Regulator-influenced recalls had years of warning</h2>
  <p class="note">Recalls NHTSA's Office of Defects Investigation influenced vs. those automakers launched on their own.</p>
  <table>
    <tr><th></th><th>Recalls</th><th>Complaints first</th><th>Median complaints before</th>
        <th>Median months (first complaint → recall)</th><th>Flagged by alert</th></tr>
    {regrow("Automaker-initiated", "MFR")}
    {regrow("NHTSA-influenced", "ODI")}
  </table>
  <p class="note">Caveat: NHTSA chooses what to investigate partly because complaints exist, so this is not a like-for-like comparison.</p>
</div>

<div class="grid2">
  <div class="card">
    <h2>Which systems give early warning?</h2>
    <p class="note">Share of recalls preceded by owner complaints (systems with 30+ recalls).</p>
    {to_div(f2)}
  </div>
  <div class="card">
    <h2>The operating decision: catch more vs. review more</h2>
    <p class="note">Each point is an alert setting. Precision stays near 40% at every setting, so the real choice is
    investigation capacity. <span class="key"></span>Recommended: min {MIN_N}, {SIGMA}σ.</p>
    {to_div(f3)}
  </div>
</div>

<div class="card">
  <h2>Current watchlist</h2>
  <p class="note">Vehicle/system groups that crossed the alert threshold in the last 3 months of data with no recall
  in the prior year. <b>These are statistical flags for further review, not safety determinations.</b></p>
  {watch.to_html(index=False, border=0, na_rep="0")}
</div>

<div class="card">
  <h2>Method &amp; limitations</h2>
  <p class="note">
  <b>Data:</b> NHTSA ODI complaints, recalls (Part 573 report date), investigations and manufacturer communications;
  Transport Canada Vehicle Recalls Database. Scope: 39 light-vehicle brands, recalls covering 1,000+ vehicles,
  model years 2015+. Complaints are de-duplicated by ODI number and matched to recalls on make, model, model year
  and a harmonized system grouping.<br>
  <b>Alert:</b> c-chart per vehicle/system; a month alerts when complaints ≥ {MIN_N} and exceed the trailing 12-month
  mean + {SIGMA}·√mean. Backtested against every in-scope recall; precision measured as the share of alerted
  series recalled within 24 months.<br>
  <b>Limitations:</b> complaints are self-reported and spike with media coverage; no public sales volumes, so
  high-volume models naturally generate more complaints; strict system matching makes results conservative;
  complaint files begin January 2015, so the earliest complaints on model-year 2015 vehicles are missing.
  </p>
</div>

<footer>
  Built by {html.escape(AUTHOR)} · <a href="{LINKEDIN}">LinkedIn</a> · <a href="{GITHUB_REPO}">Code on GitHub</a><br>
  Data through {last_month:%B %Y}. Public data from NHTSA and Transport Canada; this analysis is independent and not
  affiliated with either agency or any automaker.
</footer>
</main></body></html>"""

os.makedirs("dashboard", exist_ok=True)
with open("dashboard/index.html", "w", encoding="utf-8") as f:
    f.write(page)
print("Saved dashboard/index.html  - open it in your browser.")
print(f"Case study: {case_title}")
