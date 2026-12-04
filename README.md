# Momentum Rotation page for your Streamlit screener

## Add it to the app
1. Copy `pages/3_Momentum_Rotation.py` into your app's `pages/` folder (rename the number to set its place in the sidebar).
2. Copy `fo_stocks.csv` to the repo root (or `data/`). It is your 210-stock F&O list and powers the F&O / Cash filter.
   If your repo already has `ind_nifty500list.csv` (root or `data/`), the page uses it; otherwise it downloads the list from niftyindices.com.
3. Make sure `requirements.txt` contains: streamlit, pandas, numpy, yfinance, plotly, requests, openpyxl.
4. Commit and push. Streamlit Community Cloud redeploys automatically.

## What the page does
- Downloads ~1 year of daily prices for the Nifty 500 from Yahoo Finance (about a minute on first load, then cached 3 hours; "Refresh prices now" clears the cache).
- Ignores today's half-formed candle while the market is open, so the ranking always uses the last full close.
- Ranks by close 5 days ago / close 125 days ago - 1, after the liquidity filter (20-day turnover >= Rs 2 cr, price >= Rs 20) and a split/demerger filter.
- Tabs: top-N portfolio with quantities for your capital (CSV download), rebalance helper (keep / sell / buy versus your holdings, next rebalance date), candlestick chart with the momentum window marked, full ranking and rules.
- Sidebar: universe (All / F&O / Cash), number of stocks, capital, and the rule settings (defaults = the backtested rules).

Session keys are all prefixed `mr_`, so the page will not clash with your other pages.
