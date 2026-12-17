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


def load_watchlist(
    raw_wl_path: str = "input/raw_watchlist.json",
    creator: str | None = None,
    list_name: str | None = None,
) -> list[str] | None:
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


def load_portfolio_state(portfolio_path: str) -> tuple[dict, bool]:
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

    existed = False
    pf = default_pf
    if os.path.exists(portfolio_path) and os.path.getsize(portfolio_path) > 0:
        try:
            with open(portfolio_path, "r", encoding="utf-8-sig") as f:
                pf = json.load(f)
            existed = True
        except json.JSONDecodeError:
            pf = default_pf

    pf["rules"] = {
        "style": os.getenv("INVESTMENT_STYLE", pf.get("rules", {}).get("style", "Trung hạn theo sóng/ngành (có lướt sóng phụ)")),
        "max_stop_loss_pct": float(os.getenv("MAX_STOP_LOSS_PCT", pf.get("rules", {}).get("max_stop_loss_pct", -7.0))),
        "max_single_weight_pct": float(os.getenv("MAX_SINGLE_WEIGHT_PCT", pf.get("rules", {}).get("max_single_weight_pct", 30.0))),
    }
    return pf, existed


def save_and_print(pf: dict, portfolio_path: str, label: str):
    os.makedirs(os.path.dirname(portfolio_path) or ".", exist_ok=True)
    with open(portfolio_path, "w", encoding="utf-8") as f:
        json.dump(pf, f, ensure_ascii=False, indent=2)

    print(f"\n{label} ({len(pf['holdings'])} mã nắm giữ trong {portfolio_path}):")
    if not pf["holdings"]:
        print("  - (Đang cầm 100% tiền mặt, không có cổ phiếu nào)")
    for h in pf["holdings"]:
        print(f"  - {h['ticker']}: {h['qty']:,} cp | Giá vốn: {h['avg_price']:,} VNĐ")
    print(f"  - Tiền mặt: {pf['cash_vnd']:,} VNĐ | Dư nợ margin: {pf['margin_debt_vnd']:,} VNĐ")
    print(f"  - Watchlist ({len(pf.get('watchlist', []))} mã chưa cầm): {', '.join(pf.get('watchlist', [])) or 'Trống'}")


def apply_trade(
    pf: dict,
    buy_args: list[str] | None = None,
    sell_args: list[str] | None = None,
    cash_vnd: int | None = None,
    margin_vnd: int | None = None,
) -> bool:
    """Cập nhật nhanh lệnh mua/bán trực tiếp vào portfolio.json (không đụng raw_mydgo.json)."""
    changed = False

    if buy_args:
        ticker = buy_args[0].strip().upper()
        qty_num = parse_vnd(buy_args[1])
        price_num = parse_vnd(buy_args[2])
        if not qty_num or qty_num <= 0 or not price_num or price_num <= 0:
            print("[Lỗi --buy] Cú pháp đúng: --buy <MÃ> <SỐ_LƯỢNG> <GIÁ_KHỚP>")
            return False
        qty = int(round(qty_num))
        price = int(round(price_num))

        existing = next((h for h in pf["holdings"] if h["ticker"] == ticker), None)
        if existing:
            total_qty = existing["qty"] + qty
            existing["avg_price"] = round((existing["qty"] * existing["avg_price"] + qty * price) / total_qty)
            existing["qty"] = total_qty
        else:
            pf["holdings"].append({"ticker": ticker, "qty": qty, "avg_price": price})

        if cash_vnd is None:
            est_cash = pf.get("cash_vnd", 0) - qty * price
            pf["cash_vnd"] = max(0, est_cash)
            if est_cash < 0:
                print("[Lưu ý] Tiền mặt ước tính bị âm (có thể ông chưa cộng tiền mới nạp). Dùng thêm --cash để chốt chuẩn.")
        print(f"[Khớp MUA] +{qty:,} {ticker} giá {price:,} VNĐ (chưa gồm phí).")
        changed = True

    if sell_args:
        if len(sell_args) not in (2, 3):
            print("[Lỗi --sell] Cú pháp đúng: --sell <MÃ> <SỐ_LƯỢNG|ALL> [GIÁ_KHỚP]")
            return False
        ticker = sell_args[0].strip().upper()
        qty_raw = sell_args[1].strip().upper()
        price_num = parse_vnd(sell_args[2]) if len(sell_args) == 3 else None

        existing = next((h for h in pf["holdings"] if h["ticker"] == ticker), None)
        if not existing:
            print(f"[Lỗi --sell] Không tìm thấy mã {ticker} trong danh mục hiện tại.")
            return False

        if qty_raw == "ALL":
            sell_qty = existing["qty"]
        else:
            parsed_q = parse_vnd(qty_raw)
            if not parsed_q or parsed_q <= 0:
                print("[Lỗi --sell] Số lượng bán không hợp lệ.")
                return False
            sell_qty = int(round(parsed_q))

        actual_sold = min(sell_qty, existing["qty"])
        remaining = existing["qty"] - actual_sold
        if remaining == 0:
            pf["holdings"] = [h for h in pf["holdings"] if h["ticker"] != ticker]
        else:
            existing["qty"] = remaining

        if cash_vnd is None and price_num and price_num > 0:
            pf["cash_vnd"] = pf.get("cash_vnd", 0) + int(round(actual_sold * price_num))
        print(f"[Khớp BÁN] -{actual_sold:,} {ticker}" + (f" giá {int(round(price_num)):,} VNĐ (chưa trừ phí/thuế)." if price_num else "."))
        changed = True

    if cash_vnd is not None:
        pf["cash_vnd"] = cash_vnd
        changed = True
    if margin_vnd is not None:
        pf["margin_debt_vnd"] = margin_vnd
        changed = True

    return changed


def sync_portfolio(
    raw_path: str = "input/raw_mydgo.json",
    portfolio_path: str = "input/portfolio.json",
    raw_wl_path: str = "input/raw_watchlist.json",
    use_adjusted_cost: bool = False,
    cash_vnd: int | None = None,
    margin_vnd: int | None = None,
    watchlist_override: str | None = None,
    watchlist_name: str | None = None,
    buy_args: list[str] | None = None,
    sell_args: list[str] | None = None,
):
    load_env_file(".env")
    pf, existed = load_portfolio_state(portfolio_path)

    # Nhánh 1: Cập nhật lệnh nhanh bằng --buy / --sell (bỏ qua file raw_mydgo.json cũ)
    if buy_args or sell_args:
        if not apply_trade(pf, buy_args=buy_args, sell_args=sell_args, cash_vnd=cash_vnd, margin_vnd=margin_vnd):
            return
        if watchlist_override is not None:
            held_set = {h["ticker"] for h in pf["holdings"]}
            wl_symbols = [s.strip().upper() for s in watchlist_override.split(",") if len(s.strip()) == 3]
            pf["watchlist"] = [s for s in dict.fromkeys(wl_symbols) if s not in held_set]
        save_and_print(pf, portfolio_path, "Đã cập nhật giao dịch nhanh")
        return

    # Nhánh 2: Đồng bộ toàn bộ từ file input/raw_mydgo.json
    with open(raw_path, "r", encoding="utf-8-sig") as f:
        raw_data = json.load(f)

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

    # Nếu pageItems có dữ liệu mà lọc xong vẫn rỗng -> cảnh báo VNDIRECT_ACCT_NO
    if items and not holdings:
        print("pageItems có dữ liệu nhưng không lọc được mã cổ phiếu nào (kiểm tra lại VNDIRECT_ACCT_NO trong .env).")
        return

    pf["holdings"] = holdings
    if cash_vnd is not None:
        pf["cash_vnd"] = cash_vnd
    elif not existed and "CASH_VND" in os.environ:
        pf["cash_vnd"] = int(os.environ["CASH_VND"])

    if margin_vnd is not None:
        pf["margin_debt_vnd"] = margin_vnd
    elif not existed and "MARGIN_DEBT_VND" in os.environ:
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

    save_and_print(pf, portfolio_path, f"Đã đồng bộ từ {raw_path} (theo {cost_key})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Đồng bộ hoặc cập nhật lệnh mua/bán vào portfolio.json")
    parser.add_argument("--buy", nargs=3, metavar=("MA", "SL", "GIA"), default=None, help="Ghi nhận lệnh mua, vd: --buy SHB 10 10300")
    parser.add_argument("--sell", nargs="+", metavar="ARG", default=None, help="Ghi nhận lệnh bán, vd: --sell ABS ALL 2840 hoặc --sell ABS 25")
    parser.add_argument("--cash", type=int, default=None, help="Chốt lại số dư tiền mặt thực tế (VNĐ)")
    parser.add_argument("--margin", type=int, default=None, help="Chốt lại dư nợ margin thực tế (VNĐ)")
    parser.add_argument("--adjusted-cost", action="store_true", help="Dùng costPrice thay vì avgCostPrice khi đọc raw JSON")
    parser.add_argument("--watchlist", type=str, default=None, help="Nhập tay watchlist nhanh, vd: SSB,SHB,VIB")
    parser.add_argument("--watchlist-name", type=str, default=None, help="Lọc theo tên tab watchlist cụ thể")
    args = parser.parse_args()

    sync_portfolio(
        use_adjusted_cost=args.adjusted_cost,
        cash_vnd=args.cash,
        margin_vnd=args.margin,
        watchlist_override=args.watchlist,
        watchlist_name=args.watchlist_name,
        buy_args=args.buy,
        sell_args=args.sell,
    )