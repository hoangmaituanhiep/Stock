from datetime import datetime, timedelta
import json
import time
import pandas as pd
import requests
import os, re

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://dchart.vndirect.com.vn/",
    "Origin": "https://dchart.vndirect.com.vn",
}
FINFO_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://dstock.vndirect.com.vn/",
    "Origin": "https://dstock.vndirect.com.vn",
}

def load_env_file(env_path: str = ".env"):
    """Đọc biến môi trường từ file .env bằng thư viện chuẩn Python."""
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)

def get_fundamentals(ticker: str) -> dict:
    """Lấy P/E, P/B, ROE từ v4/ratios và tính tăng trưởng LNST YoY từ BCTC quý."""
    res = {"pe": "N/A", "pb": "N/A", "roe": "N/A", "profit_yoy": "N/A"}
    if ticker == "VNINDEX":
        return res

    # 1. Lấy P/E, P/B, ROE (và Profit YoY nếu có sẵn) từ v4/ratios
    items = []
    queries = [
        ("https://api-finfo.vndirect.com.vn/v4/ratios", {"q": f"code:{ticker}", "sort": "reportDate:desc", "size": 300}),
        ("https://api-finfo.vndirect.com.vn/v4/ratios/latest", {"filter": f"code:{ticker}", "size": 200}),
        ("https://api-finfo.vndirect.com.vn/v4/ratios/latest", {"q": f"code:{ticker}", "size": 200}),
    ]
    for url, params in queries:
        try:
            resp = requests.get(url, params=params, headers=FINFO_HEADERS, timeout=6)
            if resp.status_code == 200:
                data = resp.json().get("data", [])
                if data:
                    items = data
                    break
        except Exception:
            continue

    for it in items:
        val = it.get("value")
        if val is None or pd.isna(val):
            continue
        try:
            num = float(val)
        except (TypeError, ValueError):
            continue

        rcode = str(it.get("ratioCode") or "").upper().strip()
        rname = str(it.get("itemName") or "").lower().strip()

        if res["pe"] == "N/A" and (rcode in {"PRICE_TO_EARNINGS", "PE", "P_E"} or rname in {"p/e", "hệ số p/e"}):
            res["pe"] = f"{num:.1f}"
        elif res["pb"] == "N/A" and (rcode in {"PRICE_TO_BOOK", "PB", "P_B"} or rname in {"p/b", "hệ số p/b"}):
            res["pb"] = f"{num:.2f}"
        elif res["roe"] == "N/A" and (
            rcode in {"ROAE_TR_AVG5Q", "ROAE", "ROE", "ROE_TTM", "RETURN_ON_EQUITY"}
            or rname in {"roe", "roae"}
            or "tỷ suất sinh lời trên vốn chủ" in rname
        ):
            roe_pct = num * 100 if abs(num) < 5 else num
            res["roe"] = f"{roe_pct:.1f}%"
        elif res["profit_yoy"] == "N/A" and (
            rcode in {
                "NET_PROFIT_YOY",
                "PROFIT_AFTER_TAX_YOY",
                "NET_INCOME_YOY",
                "PAT_YOY",
                "EARNINGS_YOY",
                "NPAT_YOY",
                "PROFIT_GROWTH_YOY",
            }
            or ("tăng trưởng lợi nhuận" in rname and ("cùng kỳ" in rname or "yoy" in rname))
        ):
            yoy_pct = num * 100 if abs(num) < 10 else num
            res["profit_yoy"] = f"{yoy_pct:+.1f}%"

    # 2. Dự phòng: tự tính tăng trưởng LNST quý gần nhất YoY từ BCTC quý
    if res["profit_yoy"] == "N/A":
        try:
            fs_url = "https://api-finfo.vndirect.com.vn/v4/financial_statements"
            fs_params = {"q": f"code:{ticker}~reportType:QUARTER", "sort": "fiscalDate:desc", "size": 300}
            resp = requests.get(fs_url, params=fs_params, headers=FINFO_HEADERS, timeout=6)
            fs_items = resp.json().get("data", []) if resp.status_code == 200 else []

            parent_profit = {}
            total_profit = {}
            for row in fs_items:
                fdate = str(row.get("fiscalDate") or "")[:10]
                raw_val = row.get("numericValue") if row.get("numericValue") is not None else row.get("value")
                if not fdate or raw_val is None or pd.isna(raw_val):
                    continue
                iname = str(row.get("itemName") or "").lower().strip()
                if ("cổ đông công ty mẹ" in iname or "cđ công ty mẹ" in iname) and "lợi nhuận" in iname:
                    parent_profit.setdefault(fdate, float(raw_val))
                elif "lợi nhuận sau thuế" in iname:
                    total_profit.setdefault(fdate, float(raw_val))

            series = parent_profit if len(parent_profit) >= 2 else total_profit
            if series:
                dates = sorted(series.keys(), reverse=True)
                latest_date = dates[0]
                prev_yr_date = f"{int(latest_date[:4]) - 1}{latest_date[4:]}"
                if prev_yr_date in series and series[prev_yr_date] != 0:
                    curr_val = series[latest_date]
                    prev_val = series[prev_yr_date]
                    yoy = ((curr_val - prev_val) / abs(prev_val)) * 100
                    res["profit_yoy"] = f"{yoy:+.1f}%"
        except Exception:
            pass

    return res

def load_watchlist_txt(path: str = "input/watchlist.txt") -> list[str] | None:
    """Đọc danh sách mã từ watchlist.txt (hỗ trợ dấu phẩy, xuống dòng và ghi chú sau #)."""
    if not os.path.exists(path):
        return None
    tickers = []
    with open(path, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.split("#", 1)[0]
            for token in re.split(r"[\s,;]+", line):
                sym = token.strip().upper()
                if len(sym) == 3 and sym.isalpha():
                    tickers.append(sym)
    return list(dict.fromkeys(tickers))

def fmt_vol(val: float) -> str:
    if val is None or pd.isna(val):
        return "N/A"
    sign = "+" if val > 0 else ""
    if abs(val) >= 1_000_000:
        return f"{sign}{val / 1_000_000:.2f}M"
    if abs(val) >= 1_000:
        return f"{sign}{val / 1_000:.0f}K"
    return f"{sign}{val:.0f}"

def get_foreign_flow(ticker: str) -> str:
    """Lấy mua/bán ròng khối ngoại 1 phiên & 5 phiên từ API công khai VNDIRECT."""
    if ticker == "VNINDEX":
        return "N/A"
    url = f"https://api-finfo.vndirect.com.vn/v4/foreigns?q=code:{ticker}&size=5&sort=tradingDate:desc"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=6)
        data = resp.json().get("data", [])
        if not data:
            return "N/A"
        net_1d = float(data[0].get("netVol", 0))
        net_5d = sum(float(item.get("netVol", 0)) for item in data[:5])
        return f"1D: {fmt_vol(net_1d)} | 5D: {fmt_vol(net_5d)}"
    except Exception:
        return "N/A"

def fetch_ohlcv_dchart(ticker: str, start_ts: int, end_ts: int) -> tuple[pd.DataFrame | None, str]:
    """Nguồn 1: dchart-api (thử cả resolution D và 1D)."""
    url = "https://dchart-api.vndirect.com.vn/dchart/history"
    last_err = ""
    for res_code in ("D", "1D"):
        params = {"resolution": res_code, "symbol": ticker, "from": start_ts, "to": end_ts}
        try:
            resp = requests.get(url, params=params, headers=HEADERS, timeout=8)
            if resp.status_code != 200:
                last_err = f"HTTP {resp.status_code}: {resp.text[:150]}"
                continue
            payload = resp.json()
            if payload.get("s") == "ok" and payload.get("t"):
                df = pd.DataFrame({
                    "time": pd.to_datetime(payload["t"], unit="s"),
                    "open": pd.to_numeric(payload["o"], errors="coerce"),
                    "high": pd.to_numeric(payload["h"], errors="coerce"),
                    "low": pd.to_numeric(payload["l"], errors="coerce"),
                    "close": pd.to_numeric(payload["c"], errors="coerce"),
                    "volume": pd.to_numeric(payload["v"], errors="coerce"),
                }).sort_values("time").reset_index(drop=True)
                return df, ""
            last_err = f"dchart({res_code}) -> {str(payload)[:150]}"
        except Exception as e:
            last_err = f"dchart({res_code}) exception: {e}"
    return None, last_err


def fetch_ohlcv_finfo(ticker: str, start_date: str) -> tuple[pd.DataFrame | None, str]:
    """Nguồn 2 (dự phòng): api-finfo stock_prices / vnmarket_prices."""
    endpoints = (
        ["https://api-finfo.vndirect.com.vn/v4/vnmarket_prices", "https://api-finfo.vndirect.com.vn/v4/stock_prices"]
        if ticker == "VNINDEX"
        else ["https://api-finfo.vndirect.com.vn/v4/stock_prices"]
    )
    last_err = ""
    for url in endpoints:
        params = {"q": f"code:{ticker}~date:gte:{start_date}", "size": 250, "sort": "date:desc"}
        try:
            resp = requests.get(url, params=params, headers=HEADERS, timeout=8)
            if resp.status_code != 200:
                last_err = f"finfo HTTP {resp.status_code}: {resp.text[:150]}"
                continue
            data = resp.json().get("data", [])
            if data:
                raw_df = pd.DataFrame(data)
                vol_col = "nmVolume" if "nmVolume" in raw_df.columns else ("volume" if "volume" in raw_df.columns else None)
                df = pd.DataFrame({
                    "time": pd.to_datetime(raw_df["date"]),
                    "open": pd.to_numeric(raw_df["open"], errors="coerce"),
                    "high": pd.to_numeric(raw_df["high"], errors="coerce"),
                    "low": pd.to_numeric(raw_df["low"], errors="coerce"),
                    "close": pd.to_numeric(raw_df["close"], errors="coerce"),
                    "volume": pd.to_numeric(raw_df[vol_col], errors="coerce") if vol_col else 0.0,
                }).sort_values("time").reset_index(drop=True)
                return df, ""
            last_err = f"finfo rỗng tại {url}"
        except Exception as e:
            last_err = f"finfo exception: {e}"
    return None, last_err


def get_stock_metrics(ticker: str) -> dict:
    """Lấy dữ liệu lịch sử + nến mới nhất và tính toàn bộ chỉ báo."""
    now = datetime.now()
    end_ts = int(now.timestamp())
    start_dt = now - timedelta(days=230)
    start_ts = int(start_dt.timestamp())
    start_date = start_dt.strftime("%Y-%m-%d")

    df, err1 = fetch_ohlcv_dchart(ticker, start_ts, end_ts)
    if df is None or len(df) < 2:
        df, err2 = fetch_ohlcv_finfo(ticker, start_date)
        if df is None or len(df) < 2:
            raise ValueError(f"{err1} | {err2}")

    # Chuẩn hóa sang VNĐ đầy đủ nếu nguồn trả về đơn vị nghìn đồng
    scale = 1 if ticker == "VNINDEX" else (1000 if df["close"].iloc[-1] < 1000 else 1)
    for col in ["open", "high", "low", "close"]:
        df[col] = df[col] * scale

    df["ma20"] = df["close"].rolling(20).mean()
    df["ma50"] = df["close"].rolling(50).mean()
    df["ma100"] = df["close"].rolling(100).mean()
    df["vol_ma20"] = df["volume"].rolling(20).mean()

    # RSI 14 chuẩn Wilder
    delta = df["close"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, float("nan"))
    df["rsi14"] = 100 - (100 / (1 + rs))

    # MACD (12, 26, 9)
    ema12 = df["close"].ewm(span=12, adjust=False).mean()
    ema26 = df["close"].ewm(span=26, adjust=False).mean()
    df["macd"] = ema12 - ema26
    df["macd_sig"] = df["macd"].ewm(span=9, adjust=False).mean()
    df["macd_hist"] = df["macd"] - df["macd_sig"]

    latest = df.iloc[-1]
    prev_1d = df.iloc[-2]
    prev_5d = df.iloc[-6] if len(df) >= 6 else df.iloc[0]
    prev_20d = df.iloc[-21] if len(df) >= 21 else df.iloc[0]

    day_span = latest["high"] - latest["low"]
    intraday_pos = round(((latest["close"] - latest["low"]) / day_span) * 100) if day_span > 0 else 50

    macd_state = "Dương" if latest["macd"] > latest["macd_sig"] else "Âm"
    hist_trend = "mở rộng" if latest["macd_hist"] > prev_1d["macd_hist"] else "thu hẹp"

    fmt_num = (lambda x: f"{x:,.2f}") if ticker == "VNINDEX" else (lambda x: f"{round(x):,}")

    return {
        "ticker": ticker,
        "close_raw": float(latest["close"]),
        "close": fmt_num(latest["close"]),
        "intraday_range": f"{fmt_num(latest['low'])} - {fmt_num(latest['high'])} (vị thế {intraday_pos}%)",
        "chg_1d": round((latest["close"] / prev_1d["close"] - 1) * 100, 2),
        "chg_5d": round((latest["close"] / prev_5d["close"] - 1) * 100, 2),
        "chg_20d": round((latest["close"] / prev_20d["close"] - 1) * 100, 2),
        "ma20": fmt_num(latest["ma20"]) if pd.notna(latest["ma20"]) else "N/A",
        "ma50": fmt_num(latest["ma50"]) if pd.notna(latest["ma50"]) else "N/A",
        "ma100": fmt_num(latest["ma100"]) if pd.notna(latest["ma100"]) else "N/A",
        "rsi14": round(float(latest["rsi14"]), 1) if pd.notna(latest["rsi14"]) else "N/A",
        "macd": f"{macd_state} ({hist_trend})",
        "vol_ratio": round(float(latest["volume"] / latest["vol_ma20"]), 2) if pd.notna(latest["vol_ma20"]) and latest["vol_ma20"] > 0 else "N/A",
        "range_20d": f"{fmt_num(df['low'].tail(20).min())} - {fmt_num(df['high'].tail(20).max())}",
        "fund": get_fundamentals(ticker),
        "foreign": get_foreign_flow(ticker),
    }


def build_report(portfolio_path: str = "input/portfolio.json") -> str:
    load_env_file(".env")
    if not os.path.exists(portfolio_path) and os.path.exists("input/portfolio.example.json"):
        portfolio_path = "input/portfolio.example.json"
        
    with open(portfolio_path, "r", encoding="utf-8-sig") as f:
        pf = json.load(f)

    rules = pf.get("rules", {})
    max_sl = float(os.getenv("MAX_STOP_LOSS_PCT", rules.get("max_stop_loss_pct", -7.0)))
    max_w = float(os.getenv("MAX_SINGLE_WEIGHT_PCT", rules.get("max_single_weight_pct", 30.0)))
    style_str = os.getenv("INVESTMENT_STYLE", rules.get("style", "Trung hạn"))

    wl_from_txt = load_watchlist_txt("input/watchlist.txt")
    if wl_from_txt is not None:
        held_set = {h["ticker"] for h in pf["holdings"]}
        pf["watchlist"] = [t for t in wl_from_txt if t not in held_set]
    elif os.getenv("WATCHLIST"):
        held_set = {h["ticker"] for h in pf["holdings"]}
        env_wl = [s.strip().upper() for s in os.getenv("WATCHLIST", "").split(",") if len(s.strip()) == 3]
        pf["watchlist"] = [t for t in dict.fromkeys(env_wl) if t not in held_set]

    all_tickers = ["VNINDEX"] + list({h["ticker"] for h in pf["holdings"]} | set(pf.get("watchlist", [])))
    market = {}
    for t in all_tickers:
        print(f"Đang kéo dữ liệu {t}...")
        try:
            market[t] = get_stock_metrics(t)
        except Exception as e:
            print(f"[Lỗi mã {t}]: {e}")
        time.sleep(0.3)

    stock_val = sum(h["qty"] * market[h["ticker"]]["close_raw"] for h in pf["holdings"] if h["ticker"] in market)
    cash = pf.get("cash_vnd", 0)
    margin = pf.get("margin_debt_vnd", 0)
    total_assets = stock_val + cash
    nav = total_assets - margin

    cash_pct = round((cash / total_assets) * 100, 1) if total_assets else 0
    margin_pct = round((margin / nav) * 100, 1) if nav else 0
    now_str = datetime.now().strftime("%H:%M %d/%m/%Y")

    lines = [
        f"## Báo cáo Danh mục & Thị trường ({now_str})",
        f"- **Kỷ luật:** {rules.get('style', 'Trung hạn')} | Cắt lỗ tối đa: **{max_sl}%** | Tỷ trọng tối đa/mã: **{max_w}%**",
        f"- **Phân bổ vốn:** Tiền mặt **{cash_pct}%** | Cổ phiếu **{round(100 - cash_pct, 1)}%** | Nợ Margin/NAV: **{margin_pct}%**",
    ]

    if "VNINDEX" in market:
        vni = market["VNINDEX"]
        lines.append(
            f"- **Nhịp thị trường (VN-Index):** **{vni['close']}** ({vni['chg_1d']:+.2f}% hôm nay | 5D: {vni['chg_5d']:+.1f}% | 20D: {vni['chg_20d']:+.1f}%) "
            f"- MA20: {vni['ma20']} | MA50: {vni['ma50']} | RSI14: {vni['rsi14']} | Vol/TB20: {vni['vol_ratio']}x"
        )

    lines += [
        "",
        "### 1. Danh mục đang nắm giữ",
        "| Mã | Tỷ trọng | Giá vốn | Giá hiện tại | Lãi/Lỗ | Biên độ trong phiên | 1D / 5D / 20D | MA20 / MA50 / MA100 | RSI / MACD | Vol/TB20 | Cơ bản (PE / PB / ROE / LN YoY) | Khối ngoại |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    for h in pf["holdings"]:
        t = h["ticker"]
        if t not in market:
            continue
        m = market[t]
        val = h["qty"] * m["close_raw"]
        weight = round((val / total_assets) * 100, 1) if total_assets else 0
        pnl = round((m["close_raw"] / h["avg_price"] - 1) * 100, 2)

        flags = []
        if pnl <= max_sl:
            flags.append("CHẠM CẮT LỖ")
        if weight > max_w:
            flags.append("VƯỢT TỶ TRỌNG")
        flag_str = f" **[{', '.join(flags)}]**" if flags else ""

        fnd = m["fund"]
        fund_str = f"{fnd['pe']} / {fnd['pb']} / {fnd['roe']} / {fnd['profit_yoy']}"

        lines.append(
            f"| **{t}**{flag_str} | {weight}% | {h['avg_price']:,} | {m['close']} | {pnl:+.2f}% "
            f"| {m['intraday_range']} | {m['chg_1d']:+.1f}% / {m['chg_5d']:+.1f}% / {m['chg_20d']:+.1f}% "
            f"| {m['ma20']} / {m['ma50']} / {m['ma100']} | {m['rsi14']} / {m['macd']} | {m['vol_ratio']}x "
            f"| {fund_str} | {m['foreign']} |"
        )

    watchlist = [t for t in pf.get("watchlist", []) if t in market]
    if watchlist:
        lines += [
            "",
            "### 2. Danh sách theo dõi (Watchlist)",
            "| Mã | Giá hiện tại | Biên độ trong phiên | 1D / 5D / 20D | MA20 / MA50 / MA100 | RSI / MACD | Vol/TB20 | Vùng 20 phiên | Cơ bản (PE / PB / ROE / LN YoY) | Khối ngoại |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for t in watchlist:
            m = market[t]
            fnd = m["fund"]
            fund_str = f"{fnd['pe']} / {fnd['pb']} / {fnd['roe']} / {fnd['profit_yoy']}"
            lines.append(
                f"| **{t}** | {m['close']} | {m['intraday_range']} "
                f"| {m['chg_1d']:+.1f}% / {m['chg_5d']:+.1f}% / {m['chg_20d']:+.1f}% "
                f"| {m['ma20']} / {m['ma50']} / {m['ma100']} | {m['rsi14']} / {m['macd']} | {m['vol_ratio']}x "
                f"| {m['range_20d']} | {fund_str} | {m['foreign']} |"
            )

    report = "\n".join(lines)
    with open("output/report.md", "w", encoding="utf-8") as f:
        f.write(report)
    print("\nĐã xuất xong file report.md!")
    return report


if __name__ == "__main__":
    build_report()