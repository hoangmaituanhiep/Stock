import argparse
import json
import os
import requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://trade.vndirect.com.vn/",
    "Origin": "https://trade.vndirect.com.vn",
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


def parse_vnd(val) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        cleaned = val.replace(",", "").strip()
        if not cleaned:
            return None
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def extract_watchlist_symbols(payload, list_name: str | None = None) -> list[str]:
    containers = payload if isinstance(payload, list) else (
        payload.get("data") or payload.get("watchlists") or [payload]
        if isinstance(payload, dict) else []
    )
    symbols = []
    seen = set()
    for wl in containers:
        if not isinstance(wl, dict):
            continue
        if list_name:
            wl_title = str(wl.get("name") or wl.get("title") or "").strip().lower()
            if list_name.strip().lower() not in wl_title:
                continue
        raw_list = wl.get("symbols") or wl.get("items") or wl.get("codes") or []
        if not isinstance(raw_list, list):
            continue
        for entry in raw_list:
            sym = ""
            if isinstance(entry, str):
                sym = entry.strip().upper()
            elif isinstance(entry, dict):
                sym = str(entry.get("code") or entry.get("symbol") or "").strip().upper()
            if len(sym) == 3 and sym.isalpha() and sym not in seen:
                seen.add(sym)
                symbols.append(sym)
    return symbols


def load_watchlist(raw_wl_path: str = "raw_watchlist.json", creator: str | None = None, list_name: str | None = None) -> list[str] | None:
    if os.path.exists(raw_wl_path) and os.path.getsize(raw_wl_path) > 0:
        with open(raw_wl_path, "r", encoding="utf-8-sig") as f:
            syms = extract_watchlist_symbols(json.load(f), list_name=list_name)
        print(f"[Watchlist] Đã đọc {len(syms)} mã từ {raw_wl_path}.")
        return syms

    env_wl = os.getenv("WATCHLIST", "").strip()
    if env_wl:
        syms = [s.strip().upper() for s in env_wl.split(",") if len(s.strip()) == 3]
        if syms:
            return list(dict.fromkeys(syms))

    if creator:
        url = "https://watchlist-api.vndirect.com.vn/api/v3/watchlists"
        try:
            resp = requests.get(url, params={"channel": "web,app", "creator": creator}, headers=HEADERS, timeout=6)
            if resp.status_code == 200:
                syms = extract_watchlist_symbols(resp.json(), list_name=list_name)
                if syms:
                    return syms
        except Exception:
            pass
    return None


def sync_portfolio(
    raw_path: str = "input/raw_mydgo.json",
    portfolio_path: str = "input/portfolio.json",
    raw_wl_path: str = "input/raw_watchlist.json",
    use_adjusted_cost: bool = False,
    cash_vnd: int | None = None,
    margin_vnd: int | None = None,
    watchlist_override: str | None = None,
    watchlist_name: str | None = None,
):
    load_env_file(".env")

    with open(raw_path, "r", encoding="utf-8-sig") as f:
        raw_data = json.load(f)

    default_pf = {
        "rules": {
            "style": os.getenv("INVESTMENT_STYLE", "Trung hạn theo sóng/ngành (có lướt sóng phụ)"),
            "max_stop_loss_pct": float(os.getenv("MAX_STOP_LOSS_PCT", "-7.0")),
            "max_single_weight_pct": float(os.getenv("MAX_SINGLE_WEIGHT_PCT", "30.0")),
        },
        "cash_vnd": int(os.getenv("CASH_VND", "0")),
        "margin_debt_vnd": int(os.getenv("MARGIN_DEBT_VND", "0")),
        "holdings": [],
        "watchlist": [],
    }

    pf = default_pf
    if os.path.exists(portfolio_path) and os.path.getsize(portfolio_path) > 0:
        try:
            with open(portfolio_path, "r", encoding="utf-8-sig") as f:
                pf = json.load(f)
        except json.JSONDecodeError:
            pf = default_pf

    # Đồng bộ lại kỷ luật từ .env nếu có cấu hình
    pf["rules"] = {
        "style": os.getenv("INVESTMENT_STYLE", pf.get("rules", {}).get("style", "Trung hạn theo sóng/ngành (có lướt sóng phụ)")),
        "max_stop_loss_pct": float(os.getenv("MAX_STOP_LOSS_PCT", pf.get("rules", {}).get("max_stop_loss_pct", -7.0))),
        "max_single_weight_pct": float(os.getenv("MAX_SINGLE_WEIGHT_PCT", pf.get("rules", {}).get("max_single_weight_pct", 30.0))),
    }

    items = raw_data.get("pageItems", [])
    if not isinstance(items, list):
        print("Không tìm thấy mảng 'pageItems' trong raw_mydgo.json.")
        return

    target_acct = os.getenv("VNDIRECT_ACCT_NO", "").strip()
    cost_key = "costPrice" if use_adjusted_cost else "avgCostPrice"

    holdings = []
    detected_cust_id = os.getenv("VNDIRECT_CUST_ID", "").strip() or None
    for item in items:
        if not isinstance(item, dict):
            continue
        if target_acct and str(item.get("acctNo", "")).strip() != target_acct:
            continue
        if not detected_cust_id and item.get("custId"):
            detected_cust_id = str(item["custId"]).strip()
        if str(item.get("type", "")).upper() != "STOCK":
            continue

        symbol = str(item.get("symbol", "")).strip().upper()
        qty_num = parse_vnd(item.get("totalQuantity"))
        cost_num = parse_vnd(item.get(cost_key)) or parse_vnd(item.get("costPrice"))

        if symbol and qty_num and qty_num > 0 and cost_num and cost_num > 0:
            holdings.append({
                "ticker": symbol,
                "qty": int(round(qty_num)),
                "avg_price": int(round(cost_num)),
            })

    if not holdings:
        print("Không bóc tách được mã cổ phiếu nào từ pageItems (kiểm tra lại VNDIRECT_ACCT_NO trong .env nếu có).")
        return

    pf["holdings"] = holdings
    if cash_vnd is not None:
        pf["cash_vnd"] = cash_vnd
    elif "CASH_VND" in os.environ:
        pf["cash_vnd"] = int(os.environ["CASH_VND"])

    if margin_vnd is not None:
        pf["margin_debt_vnd"] = margin_vnd
    elif "MARGIN_DEBT_VND" in os.environ:
        pf["margin_debt_vnd"] = int(os.environ["MARGIN_DEBT_VND"])

    held_set = {h["ticker"] for h in holdings}
    if watchlist_override is not None:
        wl_symbols = [s.strip().upper() for s in watchlist_override.split(",") if len(s.strip()) == 3]
        pf["watchlist"] = [s for s in dict.fromkeys(wl_symbols) if s not in held_set]
    else:
        creator = f"vnds-{detected_cust_id}" if detected_cust_id else None
        wl_symbols = load_watchlist(raw_wl_path=raw_wl_path, creator=creator, list_name=watchlist_name)
        if wl_symbols is not None:
            pf["watchlist"] = [s for s in wl_symbols if s not in held_set]

    with open(portfolio_path, "w", encoding="utf-8") as f:
        json.dump(pf, f, ensure_ascii=False, indent=2)

    print(f"\nĐã đồng bộ xong {len(pf['holdings'])} mã nắm giữ vào {portfolio_path} (theo {cost_key}):")
    for h in pf["holdings"]:
        print(f"  - {h['ticker']}: {h['qty']:,} cp | Giá vốn: {h['avg_price']:,} VNĐ")
    print(f"  - Tiền mặt: {pf['cash_vnd']:,} VNĐ | Dư nợ margin: {pf['margin_debt_vnd']:,} VNĐ")
    print(f"  - Watchlist ({len(pf.get('watchlist', []))} mã chưa cầm): {', '.join(pf.get('watchlist', [])) or 'Trống'}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Đồng bộ danh mục VNDIRECT sang portfolio.json")
    parser.add_argument("--cash", type=int, default=None, help="Ghi đè số dư tiền mặt (VNĐ)")
    parser.add_argument("--margin", type=int, default=None, help="Ghi đè dư nợ margin (VNĐ)")
    parser.add_argument("--adjusted-cost", action="store_true", help="Dùng costPrice thay vì avgCostPrice")
    parser.add_argument("--watchlist", type=str, default=None, help="Nhập tay watchlist nhanh, vd: SSB,SHB,VIB")
    parser.add_argument("--watchlist-name", type=str, default=None, help="Lọc theo tên tab watchlist cụ thể")
    args = parser.parse_args()

    sync_portfolio(
        use_adjusted_cost=args.adjusted_cost,
        cash_vnd=args.cash,
        margin_vnd=args.margin,
        watchlist_override=args.watchlist,
        watchlist_name=args.watchlist_name,
    )