"""Page 4 - Near all-time high + near 52-week high screener (Nifty 500, daily candles).

A stock qualifies when BOTH hold on the last completed daily close:
  * Close is within 20% of its all-time high   (Close >= ATH x 0.80)
  * Close is within  7% of its 52-week high    (Close >= 52w high x 0.93)
Thresholds are adjustable in the sidebar.

All-time high = highest High in Yahoo Finance's full monthly history (split/bonus adjusted),
combined with the daily candles of the last year. For recent IPOs it is the high since listing.
"""
import os
from datetime import datetime

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from data_utils import IST, load_universe, load_fo_universe, load_prices, market_open_now


# ------------------------------------------------------------------ data
@st.cache_data(ttl=12 * 3600, show_spinner=False)
def load_ath(symbols):
    """All-time high and its month for each symbol, from full monthly history."""
    test = os.environ.get("ATH_TEST_PKL")                     # offline test hook
    if test:
        m = pd.read_pickle(test)
        return {s: (g.high.max(), g.high.idxmax()) for s, g in m.groupby("symbol")}
    import yfinance as yf
    out = {}
    syms = list(symbols)
    for i in range(0, len(syms), 100):
        batch = syms[i:i + 100]
        tick = [s + ".NS" for s in batch]
        try:
            raw = yf.download(tick, period="max", interval="1mo", auto_adjust=True,
                              group_by="ticker", threads=True, progress=False)
        except Exception:
            continue
        for s, t in zip(batch, tick):
            try:
                h = (raw[t] if len(tick) > 1 else raw)["High"].dropna()
                if len(h):
                    out[s] = (float(h.max()), h.idxmax())
            except Exception:
                pass
    return out


def scan(prices, ath, ath_pct, hi52_pct, use_live):
    today = datetime.now(IST).date()
    rows = []
    for s, p in prices.items():
        p = p.dropna(subset=["close"])
        if not use_live and market_open_now() and p.index[-1].date() == today:
            p = p.iloc[:-1]                                   # rank on the last full close
        if len(p) < 60:
            continue
        last = p.iloc[-1]
        yr = p.iloc[-252:]
        hi52 = float(yr.high.max())
        hi52_day = yr.high.idxmax()
        a_hi, a_day = ath.get(s, (np.nan, None))
        if np.isnan(a_hi) or a_hi < hi52:                     # include the latest daily highs
            a_hi, a_day = hi52, hi52_day
        c = float(last.close)
        rows.append(dict(
            Stock=s, Close=c,
            From_ATH=(c / a_hi - 1) * 100, ATH=a_hi, ATH_when=pd.Timestamp(a_day),
            From_52w=(c / hi52 - 1) * 100, High_52w=hi52, High_52w_date=pd.Timestamp(hi52_day),
            Days_since_52w=int((p.index[-1] - hi52_day).days),
            Ret_3M=(c / p.close.iloc[-64] - 1) * 100 if len(p) > 64 else np.nan,
            Above_50=c > p.close.iloc[-50:].mean(),
            Above_200=c > p.close.iloc[-200:].mean() if len(p) >= 200 else np.nan,
            AsOf=p.index[-1],
        ))
    df = pd.DataFrame(rows)
    if df.empty:
        return df, df
    hit = df[(df.From_ATH >= -ath_pct) & (df.From_52w >= -hi52_pct)]
    return df, hit


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.header("⚙️ Settings")
    ath_pct = st.slider("Within % of all-time high", 1, 40, 20, key="hi_ath")
    hi52_pct = st.slider("Within % of 52-week high", 1, 20, 7, key="hi_52")
    universe = st.radio("Universe", ["All Nifty 500", "F&O stocks", "Cash-only stocks"], key="hi_uni")
    need200 = st.toggle("Only stocks above 200-day average", value=False, key="hi_200")
    use_live = st.toggle("Preview with today's unfinished candle", value=False, key="hi_live",
                         help="Keep OFF to use the last completed daily close.")
    if st.button("🔄 Refresh data", width="stretch", key="hi_refresh"):
        load_prices.clear()
        st.rerun()
    st.caption("Data: Yahoo Finance. Daily prices cached 15 min, all-time highs 12 h.")

# ------------------------------------------------------------------ run
st.title("🏔️ Near All-Time & 52-Week High")
st.caption(f"Stocks within {ath_pct}% of their all-time high **and** within {hi52_pct}% of their 52-week high.")

uni, uni_src = load_universe()
names = dict(zip(uni["Symbol"], uni["Company Name"]))
fo = load_fo_universe()[0]
fo_set = set(fo["Symbol"].astype(str).str.strip())
symbols = tuple(sorted(uni["Symbol"]))

with st.spinner("Downloading prices… (first load ~1–2 min, then cached)"):
    prices, failed = load_prices(symbols)
    ath = load_ath(symbols)
if not prices:
    st.error("Could not download price data. Press **Refresh data** in a minute.")
    st.stop()

allrows, hit = scan(prices, ath, ath_pct, hi52_pct, use_live)
if allrows.empty:
    st.error("No usable price history came back.")
    st.stop()
for d in (allrows, hit):
    d["Segment"] = np.where(d.Stock.isin(fo_set), "F&O", "Cash")
    d["Company"] = d.Stock.map(names)
if universe != "All Nifty 500":
    seg = "F&O" if universe == "F&O stocks" else "Cash"
    hit = hit[hit.Segment == seg]
if need200:
    hit = hit[hit.Above_200 == True]  # noqa: E712
hit = hit.sort_values(["From_52w", "From_ATH"], ascending=False).reset_index(drop=True)

asof = allrows["AsOf"].max()
c1, c2, c3, c4 = st.columns(4)
c1.metric("Prices as of", asof.strftime("%a %d %b %Y"))
c2.metric("Stocks matching", len(hit))
c3.metric("At a new 52-week high", int((hit.From_52w >= -0.5).sum()))
c4.metric("Within 2% of all-time high", int((hit.From_ATH >= -2).sum()))
if failed:
    st.caption(f"{len(failed)} symbols had no usable data from Yahoo and were skipped.")

tab1, tab2 = st.tabs(["Matching stocks", "Chart"])
with tab1:
    view = hit.assign(
        **{"ATH month": hit.ATH_when.dt.strftime("%b %Y"),
           "52w high date": hit.High_52w_date.dt.strftime("%d %b %Y"),
           ">200 DMA": hit.Above_200.map({True: "Yes", False: "No"}).fillna("—")})
    cols = {"Stock": "Stock", "Company": "Company", "Segment": "Segment", "Close": "Close",
            "From_52w": "From 52w high %", "From_ATH": "From ATH %", "High_52w": "52w high",
            "52w high date": "52w high date", "Days_since_52w": "Days since 52w high",
            "ATH": "All-time high", "ATH month": "ATH month", "Ret_3M": "3-mo return %", ">200 DMA": ">200 DMA"}
    out = view[list(cols)].rename(columns=cols)
    st.dataframe(out.style.format({"Close": "₹{:,.2f}", "From 52w high %": "{:+.1f}", "From ATH %": "{:+.1f}",
                                   "52w high": "₹{:,.2f}", "All-time high": "₹{:,.2f}", "3-mo return %": "{:+.1f}"},
                                  na_rep="—"),
                 hide_index=True, width="stretch", height=560)
    st.download_button("Download list (CSV)", out.to_csv(index=False).encode(),
                       file_name=f"near_highs_{asof:%Y%m%d}.csv", mime="text/csv", key="hi_dl")
    st.caption("Sorted by closeness to the 52-week high. 0% = closed at the high. "
               "All-time high uses Yahoo's full history (split/bonus adjusted); for recent IPOs it is the high since listing.")

with tab2:
    if hit.empty:
        st.info("No stocks match the current settings.")
    else:
        pick = st.selectbox("Stock", hit.Stock.tolist(), key="hi_pick")
        p = prices[pick]
        r = hit[hit.Stock == pick].iloc[0]
        fig = go.Figure(go.Candlestick(x=p.index, open=p.open, high=p.high, low=p.low, close=p.close, name=pick))
        fig.add_hline(y=r.High_52w, line_dash="dot", annotation_text=f"52w high ₹{r.High_52w:,.2f}")
        fig.add_hline(y=r.ATH, line_dash="dash", annotation_text=f"All-time high ₹{r.ATH:,.2f}")
        fig.add_hline(y=r.ATH * (1 - ath_pct / 100), line_width=1, opacity=0.4,
                      annotation_text=f"−{ath_pct}% from ATH")
        fig.update_layout(height=520, xaxis_rangeslider_visible=False, margin=dict(l=10, r=10, t=30, b=10))
        st.plotly_chart(fig, width="stretch")
