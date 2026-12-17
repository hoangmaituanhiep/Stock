import argparse
import json
import os
import time
from playwright.sync_api import sync_playwright

from sync_from_mydgo import load_env_file, sync_portfolio

MYDGO_URL = "https://mydgo.vndirect.com.vn/bao-cao/bao-cao-tai-san/danh-muc-tai-san"
PROFILE_DIR = os.path.abspath(".browser_profile")
RAW_MYDGO_PATH = "input/raw_mydgo.json"
RAW_CASH_PATH = "input/raw_cash.json"
RAW_SUMMARY_PATH = "input/raw_asset_summary.json"


def parse_num(val) -> float | None:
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


def parse_cash_from_cash_page(data: dict, target_acct: str = "") -> dict | None:
    """Bóc tổng tiền mặt (cashAmt), tiền khả dụng (cashOnHand) và tiền chờ về (ciReceiving)."""
    items = data.get("pageItems")
    if not isinstance(items, list) or not items:
        return None

    matched = [
        row for row in items
        if isinstance(row, dict)
        and (not target_acct or str(row.get("accountNo") or row.get("acctNo") or "").strip() == target_acct)
    ]
    rows = matched or [row for row in items if isinstance(row, dict)]
    if not rows:
        return None

    total_cash = 0.0
    on_hand = 0.0
    receiving = 0.0
    blocked = 0.0
    found_any = False

    for r in rows:
        c_on_hand = parse_num(r.get("cashOnHand")) or 0.0
        c_recv = parse_num(r.get("ciReceiving")) or parse_num(r.get("cashReceiving")) or 0.0
        c_block = parse_num(r.get("ciBlock")) or 0.0
        c_amt = parse_num(r.get("cashAmt"))

        if c_amt is None and (r.get("cashOnHand") is not None or r.get("ciReceiving") is not None):
            c_amt = c_on_hand + c_recv + c_block

        if c_amt is not None:
            total_cash += c_amt
            on_hand += c_on_hand
            receiving += c_recv
            blocked += c_block
            found_any = True

    if not found_any:
        return None

    return {
        "cash_vnd": int(round(total_cash)),
        "cash_on_hand": int(round(on_hand)),
        "ci_receiving": int(round(receiving)),
        "ci_block": int(round(blocked)),
    }


def parse_summary_from_product(data: dict) -> tuple[int | None, int | None]:
    """Lấy dự phòng tiền mặt và tính dư nợ margin từ /report/v3/product-customer."""
    if not isinstance(data, dict):
        return None, None

    cash_amt = parse_num(data.get("cashAmt"))
    cash_vnd = int(round(cash_amt)) if cash_amt is not None else None

    margin_vnd = None
    for debt_key in ("totalDebt", "marginDebt", "principalLoan", "debtAmt", "loanAmt"):
        val = parse_num(data.get(debt_key))
        if val is not None:
            margin_vnd = max(0, int(round(val)))
            break

    if margin_vnd is None:
        total_asset = parse_num(data.get("totalAsset"))
        nav = parse_num(data.get("netAssetValue"))
        if total_asset is not None and nav is not None:
            margin_vnd = max(0, int(round(total_asset - nav)))

    return cash_vnd, margin_vnd


def fetch_raw_mydgo(timeout_sec: int = 180, browser_channel: str = "msedge", headless: bool = False):
    load_env_file(".env")
    target_acct = os.getenv("VNDIRECT_ACCT_NO", "").strip()

    os.makedirs("input", exist_ok=True)
    os.makedirs(PROFILE_DIR, exist_ok=True)

    captured = {
        "stock": None,
        "cash_raw": None,
        "cash_info": None,
        "product_raw": None,
        "product_cash": None,
        "margin_debt_vnd": None,
        "first_hit_at": None,
    }

    def on_response(response):
        try:
            if response.status != 200 or "data-api.vndirect.com.vn" not in response.url:
                return
            ctype = (response.headers.get("content-type") or "").lower()
            if "json" not in ctype:
                return

            path = response.url.split("?", 1)[0]

            if path.endswith("/report/portfolio/stock-customer/page"):
                data = response.json()
                captured["stock"] = data
                captured["first_hit_at"] = captured["first_hit_at"] or time.time()
                n = len(data.get("pageItems", [])) if isinstance(data, dict) else 0
                print(f"[Cổ phiếu] Đã bắt được {n} mã từ stock-customer/page")

            elif path.endswith("/report/portfolio/cash-customer/page"):
                data = response.json()
                captured["cash_raw"] = data
                captured["first_hit_at"] = captured["first_hit_at"] or time.time()
                info = parse_cash_from_cash_page(data, target_acct=target_acct)
                if info is not None:
                    captured["cash_info"] = info
                    print(
                        f"[Tiền mặt] Tổng: {info['cash_vnd']:,} VNĐ "
                        f"(Khả dụng: {info['cash_on_hand']:,} | Chờ về T+2: {info['ci_receiving']:,} | Phong tỏa: {info['ci_block']:,})"
                    )

            elif path.endswith("/report/v3/product-customer"):
                data = response.json()
                captured["product_raw"] = data
                captured["first_hit_at"] = captured["first_hit_at"] or time.time()
                p_cash, p_margin = parse_summary_from_product(data)
                if p_cash is not None:
                    captured["product_cash"] = p_cash
                if p_margin is not None:
                    captured["margin_debt_vnd"] = p_margin
                    print(f"[Tổng quan] Dư nợ margin ước tính: {p_margin:,} VNĐ")
        except Exception:
            pass

    with sync_playwright() as p:
        try:
            context = p.chromium.launch_persistent_context(
                user_data_dir=PROFILE_DIR,
                channel=browser_channel,
                headless=headless,
                viewport={"width": 1280, "height": 800},
            )
        except Exception:
            context = p.chromium.launch_persistent_context(
                user_data_dir=PROFILE_DIR,
                channel="chrome",
                headless=headless,
                viewport={"width": 1280, "height": 800},
            )

        page = context.pages[0] if context.pages else context.new_page()
        page.on("response", on_response)

        print("Đang mở MyDGO... (Nếu hết phiên, ông cứ đăng nhập + nhập OTP trên cửa sổ vừa mở)")
        page.goto(MYDGO_URL, wait_until="domcontentloaded")

        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            got_stock = captured["stock"] is not None
            got_cash = captured["cash_info"] is not None or captured["product_cash"] is not None
            got_product = captured["product_raw"] is not None

            if got_stock and got_cash and got_product:
                page.wait_for_timeout(500)
                break
            # Nếu đã bắt được cổ phiếu + tiền mặt mà sau 4s không thấy product-customer thì thoát luôn
            if got_stock and got_cash and (time.time() - captured["first_hit_at"]) >= 4:
                break
            # Dự phòng: đã có cổ phiếu quá 8s mà không có API tiền
            if got_stock and (time.time() - captured["first_hit_at"]) >= 8:
                break

            page.wait_for_timeout(300)

        context.close()

    if captured["stock"] is None:
        raise TimeoutError(
            f"Hết {timeout_sec}s nhưng chưa bắt được API stock-customer/page. "
            "Kiểm tra xem trang đã đăng nhập vào đúng mục 'Danh mục tài sản' chưa nhé."
        )

    with open(RAW_MYDGO_PATH, "w", encoding="utf-8") as f:
        json.dump(captured["stock"], f, ensure_ascii=False, indent=2)
    print(f"Đã lưu danh mục cổ phiếu mới nhất vào {RAW_MYDGO_PATH}.")

    if captured["cash_raw"] is not None:
        with open(RAW_CASH_PATH, "w", encoding="utf-8") as f:
            json.dump(captured["cash_raw"], f, ensure_ascii=False, indent=2)

    if captured["product_raw"] is not None:
        with open(RAW_SUMMARY_PATH, "w", encoding="utf-8") as f:
            json.dump(captured["product_raw"], f, ensure_ascii=False, indent=2)

    final_cash = (
        captured["cash_info"]["cash_vnd"]
        if captured["cash_info"] is not None
        else captured["product_cash"]
    )
    return final_cash, captured["margin_debt_vnd"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Tự động tải cổ phiếu & tiền mặt từ MyDGO rồi đồng bộ portfolio.json")
    parser.add_argument("--cash", type=int, default=None, help="Ghi đè tiền mặt (VNĐ) nếu không muốn lấy tự động")
    parser.add_argument("--margin", type=int, default=None, help="Ghi đè dư nợ margin (VNĐ)")
    parser.add_argument("--report", action="store_true", help="Chạy luôn build_report.py sau khi đồng bộ xong")
    parser.add_argument("--browser", choices=["msedge", "chrome"], default="msedge", help="Trình duyệt có sẵn trên máy")
    parser.add_argument("--headless", action="store_true", help="Chạy ẩn cửa sổ (khi phiên đăng nhập còn hạn)")
    args = parser.parse_args()

    auto_cash, auto_margin = fetch_raw_mydgo(browser_channel=args.browser, headless=args.headless)

    sync_portfolio(
        raw_path=RAW_MYDGO_PATH,
        portfolio_path="input/portfolio.json",
        cash_vnd=args.cash if args.cash is not None else auto_cash,
        margin_vnd=args.margin if args.margin is not None else auto_margin,
    )

    if args.report:
        from build_report import build_report
        build_report("input/portfolio.json")