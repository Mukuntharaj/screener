"""
Momentum Rotation — live screener page (Streamlit multipage app)
================================================================
Drop this file into your app's `pages/` folder. It is self-contained: it downloads ~1 year of daily
prices from Yahoo Finance, ranks the Nifty 500 by momentum and shows the top-N portfolio for the next rebalance.

Rules (backtested 2010-2026 on Nifty 500 daily data):
  * Score  : MOM = Close 5 trading days ago / Close 125 trading days ago - 1
  * Filter : 20-day avg turnover >= Rs 2 cr, close >= Rs 20, >= 135 bars, no >35% one-day jump in the last 130 days
  * Hold   : top 20 by MOM, equal weight; rebalance every 20 trading days at the next open
  * Exit   : sell only stocks that drop out of the top 20; no stop-loss, no market filter

Stock lists (first one found is used):
  Nifty 500 : ind_nifty500list.csv or data/ind_nifty500list.csv in the repo  -> niftyindices.com download -> file upload
  F&O       : fo_stocks.csv / fo_stocks.xlsx / data/fo_stocks.* in the repo (column 'Ticker' or 'Symbol')
              -> NSE fo_mktlots.csv download -> none (F&O/Cash filters disabled)
requirements.txt needs: streamlit, pandas, numpy, yfinance, plotly, requests, openpyxl
"""
import io
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

IST = timezone(timedelta(hours=5, minutes=30))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
N500_URL = "https://niftyindices.com/IndexConstituent/ind_nifty500list.csv"
FO_URL = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"

st.set_page_config(page_title="Momentum Rotation", page_icon="📈", layout="wide")
st.title("Momentum Rotation Screener")
st.caption("Top Nifty 500 stocks by 6-month momentum (skipping the latest week). Rebalance every 20 trading days.")


# ---------------------------------------------------------------- stock lists
def _first_existing(paths):
    for p in paths:
        if os.path.exists(p):
            return p
    return None


def _symbols_from_frame(d):
    col = next((c for c in d.columns if str(c).strip().lower() in ("symbol", "ticker")), d.columns[0])
    return sorted(d[col].dropna().astype(str).str.strip().str.upper().unique())


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def load_nifty500():
    p = _first_existing(["ind_nifty500list.csv", "data/ind_nifty500list.csv"])
    if p:
        return _symbols_from_frame(pd.read_csv(p)), f"repo file {p}"
    try:
        r = requests.get(N500_URL, headers=UA, timeout=20)
        r.raise_for_status()
        return _symbols_from_frame(pd.read_csv(io.StringIO(r.text))), "niftyindices.com"
    except Exception as e:  # noqa: BLE001
        return [], f"download failed ({e.__class__.__name__})"


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def load_fo():
    p = _first_existing(["fo_stocks.csv", "fo_stocks.xlsx", "data/fo_stocks.csv", "data/fo_stocks.xlsx",
                         "FO_Momentum_Consolidated_7Jul_V2.xlsx", "data/FO_Momentum_Consolidated_7Jul_V2.xlsx"])
    if p:
        d = pd.read_excel(p) if p.endswith(".xlsx") else pd.read_csv(p)
        return set(_symbols_from_frame(d)), f"repo file {p}"
    try:
        r = requests.get(FO_URL, headers=UA, timeout=20)
        r.raise_for_status()
        d = pd.read_csv(io.StringIO(r.text))
        d.columns = [str(c).strip().upper() for c in d.columns]
        syms = d["SYMBOL"].astype(str).str.strip().str.upper()
        syms = syms[~syms.isin(["SYMBOL", "NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"])]
        return set(syms), "NSE fo_mktlots.csv"
    except Exception as e:  # noqa: BLE001
        return set(), f"not available ({e.__class__.__name__})"


# ---------------------------------------------------------------- prices
@st.cache_data(ttl=3 * 3600, show_spinner=False)
def download_prices(symbols: tuple):
    test_pkl = os.environ.get("MOMROT_TEST_PKL")          # offline test hook
    if test_pkl:
        return pd.read_pickle(test_pkl)
    import yfinance as yf
    frames = []
    prog = st.progress(0.0, text="Downloading prices from Yahoo Finance…")
    for i in range(0, len(symbols), 100):
        chunk = list(symbols[i:i + 100])
        try:
            raw = yf.download([s + ".NS" for s in chunk], period="1y", interval="1d", auto_adjust=True,
                              group_by="ticker", threads=True, progress=False)
        except Exception:  # noqa: BLE001
            continue
        for s in chunk:
            try:
                d = raw[s + ".NS"].dropna(subset=["Close"]).reset_index()
            except (KeyError, TypeError):
                continue
            if d.empty:
                continue
            d = d.rename(columns={d.columns[0]: "Date"})
            d["Ticker"] = s
            frames.append(d[["Date", "Ticker", "Open", "High", "Low", "Close", "Volume"]])
        prog.progress(min(1.0, (i + 100) / len(symbols)), text=f"Downloaded {min(i + 100, len(symbols))}/{len(symbols)} stocks")
    prog.empty()
    if not frames:
        return pd.DataFrame(columns=["Date", "Ticker", "Open", "High", "Low", "Close", "Volume"])
    df = pd.concat(frames)
    df["Date"] = pd.to_datetime(df["Date"]).dt.tz_localize(None).dt.normalize()
    return df


def drop_partial_session(df):
    """During market hours Yahoo returns a half-formed bar for today; rank on the last full close instead."""
    now = datetime.now(IST)
    today = pd.Timestamp(now.date())
    if df.Date.max() == today and (now.hour, now.minute) < (15, 45):
        return df[df.Date < today], True
    return df, False


# ---------------------------------------------------------------- scoring
def score(df, lookback=120, skip=5, min_turn=2.0, min_price=20.0):
    df = df.sort_values(["Ticker", "Date"]).drop_duplicates(["Ticker", "Date"])
    df = df[(df.Volume > 0) & (df.High >= df.Low) & (df.Close > 0)]
    g = df.groupby("Ticker", sort=False)
    df = df.assign(
        ret=g.Close.pct_change(),
        turn=g.apply(lambda x: (x.Close * x.Volume).rolling(20).mean(), include_groups=False).reset_index(level=0, drop=True) / 1e7,
    )
    rows = []
    for t, x in df.groupby("Ticker", sort=False):
        if len(x) < lookback + skip + 5:
            continue
        c = x.Close.values
        jump = (x.ret.abs().iloc[-(lookback + skip):] > 0.35).any()
        mom = c[-1 - skip] / c[-1 - skip - lookback] - 1
        rows.append(dict(
            Stock=t, Close=c[-1], MOM=mom * 100,
            Ret_1M=(c[-1] / c[-22] - 1) * 100 if len(c) > 22 else np.nan,
            From_52w_high=(c[-1] / x.High.iloc[-250:].max() - 1) * 100,
            Turnover_cr=x.turn.iloc[-1], Bars=len(x), Jump=jump,
            Above_SMA50=c[-1] > x.Close.iloc[-50:].mean(),
        ))
    s = pd.DataFrame(rows)
    if s.empty:
        return s
    s["Eligible"] = (s.Turnover_cr >= min_turn) & (s.Close >= min_price) & ~s.Jump
    return s


def market_regime(df):
    piv = df.pivot_table(index="Date", columns="Ticker", values="Close")
    r = piv.pct_change(fill_method=None).clip(-0.35, 0.35).mean(axis=1).fillna(0)
    idx = (1 + r).cumprod()
    ma = idx.rolling(200, min_periods=150).mean()
    return (bool(idx.iloc[-1] > ma.iloc[-1]) if not np.isnan(ma.iloc[-1]) else None), idx


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Settings")
    universe = st.radio("Universe", ["All Nifty 500", "F&O stocks", "Cash-only stocks"], key="mr_universe")
    top_n = st.number_input("Stocks to hold", 5, 40, 20, key="mr_topn")
    capital = st.number_input("Capital (₹)", 10_000, 100_000_000, 500_000, step=50_000, key="mr_capital")
    with st.expander("Rule settings (backtested defaults)"):
        lookback = st.number_input("Momentum window (days, before the skip)", 40, 250, 120, key="mr_lb")
        skip = st.number_input("Skip latest days", 0, 20, 5, key="mr_skip")
        min_turn = st.number_input("Min 20-day turnover (₹ cr)", 0.0, 100.0, 2.0, key="mr_turn")
        min_price = st.number_input("Min price (₹)", 0.0, 1000.0, 20.0, key="mr_price")
    if st.button("Refresh prices now", key="mr_refresh"):
        download_prices.clear()

symbols, n500_src = load_nifty500()
if not symbols:
    st.warning(f"Couldn't load the Nifty 500 list ({n500_src}). Add `ind_nifty500list.csv` to the repo, or upload it here.")
    up = st.file_uploader("Nifty 500 list (CSV with a Symbol column)", type=["csv"], key="mr_n500_upload")
    if up is None:
        st.stop()
    symbols = _symbols_from_frame(pd.read_csv(up))
fo_set, fo_src = load_fo()

with st.spinner("Loading prices (about a minute on first run, then cached for 3 hours)…"):
    prices = download_prices(tuple(symbols))
if prices.empty:
    st.error("No prices came back from Yahoo Finance. Try **Refresh prices now** in a few minutes.")
    st.stop()
prices, dropped_today = drop_partial_session(prices)
asof = prices.Date.max()

scores = score(prices, int(lookback), int(skip), float(min_turn), float(min_price))
scores["Segment"] = np.where(scores.Stock.isin(fo_set), "F&O", "Cash") if fo_set else "—"
pool = scores[scores.Eligible]
if universe != "All Nifty 500":
    if not fo_set:
        st.warning("The F&O list isn't available, so showing all Nifty 500 stocks. Add `fo_stocks.csv` to the repo to enable this filter.")
    else:
        pool = pool[pool.Segment == ("F&O" if universe == "F&O stocks" else "Cash")]
pool = pool.sort_values("MOM", ascending=False).reset_index(drop=True)
pool.insert(0, "Rank", np.arange(1, len(pool) + 1))
top = pool.head(int(top_n)).copy()
per_stock = capital / max(len(top), 1)
top["Weight %"] = 100 / max(len(top), 1)
top["Qty"] = np.floor(per_stock / top.Close).astype(int)

regime_up, ew_idx = market_regime(prices)

# ---------------------------------------------------------------- status strip
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Prices as of close", asof.strftime("%a %d %b %Y"))
c2.metric("Stocks ranked", f"{len(pool)}")
c3.metric("Top pick", top.Stock.iloc[0] if len(top) else "—", f"{top.MOM.iloc[0]:.1f}% 6-mo" if len(top) else None)
c4.metric("Market (EW vs 200-DMA)", "Up" if regime_up else ("Down" if regime_up is not None else "—"))
c5.metric("Per-stock allocation", f"₹{per_stock:,.0f}")
if dropped_today:
    st.info("The market is still open, so today's partial candle is ignored. The list uses the last full close.")
if (datetime.now(IST).date() - asof.date()).days > 4:
    st.warning(f"Latest prices are from {asof:%d %b %Y}. Yahoo may be delayed; press **Refresh prices now** later.")

tab1, tab2, tab3, tab4 = st.tabs(["Portfolio to hold", "Rebalance helper", "Chart", "Full ranking & rules"])

fmt = {"Close": "₹{:,.2f}", "MOM": "{:+.1f}%", "Ret_1M": "{:+.1f}%", "From_52w_high": "{:+.1f}%",
       "Turnover_cr": "{:,.1f}", "Weight %": "{:.1f}%"}
cols = ["Rank", "Stock", "Segment", "Close", "MOM", "Ret_1M", "From_52w_high", "Turnover_cr", "Weight %", "Qty"]
rename = {"MOM": "6-mo momentum", "Ret_1M": "1-mo return", "From_52w_high": "From 52w high", "Turnover_cr": "Turnover ₹cr (20d)"}
fmt = {rename.get(k, k): v for k, v in fmt.items()}


def _wide(fn, *a, **kw):
    """Full-width element on both new (width='stretch') and older (use_container_width) Streamlit versions."""
    try:
        return fn(*a, width="stretch", **kw)
    except TypeError:
        return fn(*a, use_container_width=True, **kw)


def show(frame, **kw):
    f = frame.rename(columns=rename)
    _wide(st.dataframe, f.style.format({k: v for k, v in fmt.items() if k in f.columns}), hide_index=True, **kw)

with tab1:
    st.subheader(f"Top {len(top)} to hold from the next rebalance")
    show(top[cols])
    st.download_button("Download this list (CSV)", top[cols].to_csv(index=False).encode(), file_name=f"momentum_rotation_{asof:%Y%m%d}.csv",
                       mime="text/csv", key="mr_dl")
    st.caption("Qty = floor(capital ÷ number of stocks ÷ last close). Buy at the next session's open on rebalance day.")

with tab2:
    st.subheader("What to buy, sell and keep")
    held_txt = st.text_area("Your current holdings (NSE symbols, comma or line separated)", key="mr_holdings",
                            placeholder="e.g. HFCL, CEMPRO, AEGISLOG")
    held = {h.strip().upper() for h in held_txt.replace("\n", ",").split(",") if h.strip()}
    target = set(top.Stock)
    if held:
        k1, k2, k3 = st.columns(3)
        k1.markdown("**Keep**\n\n" + ("\n".join(f"- {s}" for s in sorted(held & target)) or "_none_"))
        k2.markdown("**Sell at next open**\n\n" + ("\n".join(f"- {s}" for s in sorted(held - target)) or "_none_"))
        k3.markdown("**Buy at next open**\n\n" + ("\n".join(f"- {s}" for s in sorted(target - held)) or "_none_"))
        st.caption("Then reset every holding to equal weight (₹{:,.0f} each).".format(per_stock))
    last_reb = st.date_input("Last rebalance date", value=None, key="mr_last_reb")
    if last_reb:
        nxt = pd.bdate_range(pd.Timestamp(last_reb) + pd.Timedelta(days=1), periods=20)[-1]
        st.write(f"Next rebalance due around **{nxt:%a %d %b %Y}** (20 trading days; NSE holidays push it later).")

with tab3:
    pick = st.selectbox("Stock", top.Stock.tolist() + [s for s in pool.Stock if s not in set(top.Stock)], key="mr_chart_pick")
    x = prices[prices.Ticker == pick].sort_values("Date")
    if len(x):
        fig = go.Figure(go.Candlestick(x=x.Date, open=x.Open, high=x.High, low=x.Low, close=x.Close, name=pick))
        fig.add_trace(go.Scatter(x=x.Date, y=x.Close.rolling(50).mean(), name="SMA50", line=dict(width=1.5)))
        if len(x) > lookback + skip:
            a, b = x.iloc[-1 - skip - lookback], x.iloc[-1 - skip]
            fig.add_trace(go.Scatter(x=[a.Date, b.Date], y=[a.Close, b.Close], mode="markers+lines", name="Momentum window",
                                     line=dict(dash="dot", width=1), marker=dict(size=8)))
        fig.update_layout(height=520, xaxis_rangeslider_visible=False, margin=dict(l=10, r=10, t=30, b=10), legend=dict(orientation="h"))
        _wide(st.plotly_chart, fig)

with tab4:
    show(pool[cols[:-2]], height=480)
    st.markdown(f"""
**Rules**
1. Rank liquid Nifty 500 stocks (20-day turnover ≥ ₹{min_turn:g} cr, close ≥ ₹{min_price:g}) by **close {skip} days ago ÷ close {skip + lookback} days ago − 1**.
2. Skip stocks with a one-day jump above 35% in the lookback (usually a split or demerger).
3. Hold the **top {int(top_n)}** in equal weight. Rebalance **every 20 trading days** at the next open.
4. Sell only names that leave the top {int(top_n)}; keep the rest and reset weights. No stop-loss, no market filter.

**Backtest (2010 – Feb 2026, 0.25% cost per side):** 33.6% CAGR, −40% max drawdown vs 21.5% / −45% for an equal-weight hold.
Losing years: 2011, 2018, 2025. On the top 200 most-liquid stocks the edge was about +8% a year. Historical results only, not investment advice.

_Lists: Nifty 500 from {n500_src}; F&O from {fo_src}. Prices: Yahoo Finance, cached 3 hours._
""")
