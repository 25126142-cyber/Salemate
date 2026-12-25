"""SaleMate: dữ liệu, phân tích và lưu trữ dùng chung cho toàn bộ website.

TUẦN 1–2: đọc/kiểm tra nguồn. TUẦN 3–4: KPI và ABC.
TUẦN 5–6: hành động, giỏ hàng, SQLite. TUẦN 10–12: xuất và kiểm tra.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import csv
import gzip
import hashlib
import io
import json
import math
import re
import sqlite3
import tempfile
import uuid
import zipfile

import numpy as np
import pandas as pd


RULE_VERSION = "salemate-v2-keep-duplicates"
REQUIRED_COLUMNS = ["InvoiceNo", "StockCode", "Description", "Quantity",
                    "InvoiceDate", "UnitPrice", "CustomerID", "Country"]
ALIASES = {"Invoice": "InvoiceNo", "Price": "UnitPrice", "Customer ID": "CustomerID"}
NON_PRODUCT_CODES = {"POST", "DOT", "M", "D", "S", "B", "C2", "CRUK",
                     "AMAZONFEE", "BANK CHARGES"}
ACTION_STATUSES = ("Chưa xử lý", "Đang thực hiện", "Hoàn thành", "Không áp dụng")
MAX_SOURCE_BYTES = 250 * 1024 * 1024
PRODUCT_COLUMNS = ["StockCode", "Description", "TotalQuantity", "TotalRevenue",
                   "OrderCount", "WeightedPrice", "RevenueShare",
                   "CumulativeRevenueShare", "ABC"]


@dataclass
class Dataset:
    sales: pd.DataFrame
    excluded: pd.DataFrame
    quality: dict
    dataset_id: str
    currency: str
    name: str


def _date_text(value):
    return None if pd.isna(value) else value.isoformat(sep=" ")


def _json(value):
    """Không chấp nhận NaN/Infinity trong dữ liệu ghi cơ sở dữ liệu hoặc báo cáo."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


# -----------------------------------------------------------------------------
# TUẦN 1–2 — Nguồn được giữ nguyên; mọi dòng có lý do xử lý kiểm tra được.
# -----------------------------------------------------------------------------
def load_dataset(path, currency="GBP"):
    path = Path(path)
    currency = str(currency).upper().strip()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("Tiền tệ cần là mã ba chữ, ví dụ GBP, VND hoặc USD.")
    suffix = path.name.lower()
    if not (suffix.endswith(".csv") or suffix.endswith(".csv.gz")):
        raise ValueError("Hãy dùng CSV UTF-8 hoặc CSV.GZ; không đổi đuôi tệp Excel thành CSV.")
    opener = gzip.open if suffix.endswith(".gz") else open
    try:
        with opener(path, "rb") as stream:
            content = stream.read(MAX_SOURCE_BYTES + 1)
    except (OSError, EOFError) as exc:
        raise ValueError(f"Không đọc được nguồn: {exc}") from exc
    if len(content) > MAX_SOURCE_BYTES:
        raise ValueError("Dữ liệu sau giải nén vượt 250 MiB; hãy chia nguồn trước khi nhập.")
    try:
        reader = csv.reader(io.TextIOWrapper(io.BytesIO(content), encoding="utf-8-sig"))
        header = next(reader)
        names = [ALIASES.get(name.strip(), name.strip()) for name in header]
        if len(set(names)) != len(names):
            raise ValueError("Tên cột bị trùng sau chuẩn hóa. Hãy giữ mỗi cột đúng một lần.")
        missing = sorted(set(REQUIRED_COLUMNS) - set(names))
        if missing:
            raise ValueError("Thiếu cột bắt buộc: " + ", ".join(missing))
        for record_number, record in enumerate(reader, start=1):
            if record and len(record) != len(header):
                raise ValueError(f"Bản ghi {record_number} có {len(record)} ô; tiêu đề có {len(header)} cột. "
                                 "Kiểm tra dấu phẩy và dấu nháy trong CSV.")
        raw = pd.read_csv(io.BytesIO(content), encoding="utf-8-sig", dtype=str,
                          keep_default_na=False, on_bad_lines="error", skip_blank_lines=False)
    except (StopIteration, pd.errors.EmptyDataError) as exc:
        raise ValueError("CSV rỗng, chưa có tiêu đề và dữ liệu.") from exc
    except UnicodeDecodeError as exc:
        raise ValueError("Không đọc được mã chữ; hãy lưu file thành CSV UTF-8.") from exc
    except pd.errors.ParserError as exc:
        raise ValueError("CSV sai cấu trúc dấu phẩy/dấu nháy: " + str(exc)) from exc
    except csv.Error as exc:
        raise ValueError("CSV có ô quá dài hoặc sai cấu trúc: " + str(exc)) from exc
    raw.columns = names
    if raw.empty:
        raise ValueError("CSV chỉ có tiêu đề, chưa có dòng dữ liệu.")
    if "Currency" in raw:
        currencies = set(raw["Currency"].str.strip().str.upper()) - {""}
        if currencies and currencies != {currency}:
            raise ValueError("Tiền tệ trong file không khớp lựa chọn hoặc có nhiều loại tiền.")

    duplicate_all, duplicate_excess = raw.duplicated(keep=False), raw.duplicated(keep="first")
    df = raw[REQUIRED_COLUMNS].copy()
    df = df.apply(lambda column: column.str.strip())
    df.insert(0, "SourceRow", np.arange(1, len(raw) + 1))
    missing_customer, missing_description = df.CustomerID.eq(""), df.Description.eq("")
    quantity, price = (pd.to_numeric(df[column], errors="coerce")
                       for column in ("Quantity", "UnitPrice"))
    finite_quantity = np.isfinite(quantity)
    integer_quantity = quantity.where(finite_quantity).mod(1).eq(0)
    # Chỉ nhận ngày ISO, không đoán 01/02 là ngày 1 tháng 2 hay ngày 2 tháng 1.
    date_string = df.InvoiceDate.str.replace("T", " ", regex=False)
    date_only = date_string.str.fullmatch(r"\d{4}-\d{2}-\d{2}")
    date_string = date_string.where(~date_only, date_string + " 00:00:00")
    shape = date_string.str.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
    dates = pd.to_datetime(date_string.where(shape), format="%Y-%m-%d %H:%M:%S", errors="coerce")
    with np.errstate(over="ignore", invalid="ignore"):
        revenues = quantity * price
    flags = {
        "missing_identifiers": df.InvoiceNo.eq("") | df.StockCode.eq(""),
        "invalid_date": dates.isna(),
        "invalid_quantity": ~finite_quantity | ~integer_quantity | quantity.abs().gt(2**53 - 1),
        "invalid_price": ~np.isfinite(price),
        "invalid_line_revenue": ~np.isfinite(revenues),
        "cancelled_invoice": df.InvoiceNo.str.upper().str.startswith("C"),
        "negative_quantity": quantity.lt(0),
        "nonpositive_quantity": quantity.le(0),
        "nonpositive_price": price.le(0),
        "non_product_code": df.StockCode.str.upper().isin(NON_PRODUCT_CODES),
        "voucher": df.StockCode.str.upper().str.startswith("GIFT_"),
    }
    reason = pd.Series("", index=df.index, dtype="object")
    for name, mask in flags.items():
        reason.loc[reason.eq("") & mask] = name
    df["Quantity"], df["UnitPrice"], df["InvoiceDate"] = quantity, price, dates
    df["LineRevenue"], df["ExclusionReason"] = revenues, reason
    df["DuplicateExact"], df["DuplicateExcess"] = duplicate_all, duplicate_excess
    df["CustomerID"] = df.CustomerID.str.replace(r"^(\d+)\.0+$", r"\1", regex=True)
    df.loc[missing_description, "Description"] = "Chưa có tên — " + df.loc[missing_description, "StockCode"]
    sales, excluded = df.loc[reason.eq("")].copy(), df.loc[reason.ne("")].copy()
    if sales.empty:
        raise ValueError("Không có dòng bán hàng hóa hợp lệ. Kiểm tra ngày ISO, số lượng, giá và mã đơn.")
    sales["Quantity"] = sales.Quantity.astype("int64")
    if sum(map(int, sales.Quantity)) > np.iinfo(np.int64).max or not math.isfinite(float(sales.LineRevenue.sum())):
        raise ValueError("Tổng số lượng hoặc số tiền quá lớn để tính an toàn.")
    for column in REQUIRED_COLUMNS:
        excluded["Raw" + column] = raw.loc[excluded.index, column]
    source_hash = hashlib.sha256(content).hexdigest()
    dataset_id = hashlib.sha256((source_hash + RULE_VERSION + currency).encode()).hexdigest()
    quality = {
        "rule_version": RULE_VERSION, "source_file": path.name, "source_sha256": source_hash,
        "source_columns": names, "rows_read": int(len(raw)), "accepted_rows": int(len(sales)),
        "excluded_rows": int(len(excluded)), "raw_date_min": _date_text(dates.min()),
        "raw_date_max": _date_text(dates.max()), "sales_date_min": _date_text(sales.InvoiceDate.min()),
        "sales_date_max": _date_text(sales.InvoiceDate.max()), "currency": currency,
        "missing_customer_rows": int(missing_customer.sum()),
        "missing_description_rows": int(missing_description.sum()),
        "missing_country_rows": int(df.Country.eq("").sum()),
        "exact_duplicate_rows_all": int(duplicate_all.sum()),
        "exact_duplicate_excess": int(duplicate_excess.sum()),
        "sales_duplicate_excess": int(sales.DuplicateExcess.sum()),
        "flags_overlapping": {key: int(mask.sum()) for key, mask in flags.items()},
        "exclusion_reasons": {key: int(count) for key, count in excluded.ExclusionReason.value_counts().items()},
        "duplicate_policy": "Giữ nguyên bản ghi trùng; báo cáo thêm kịch bản bỏ dòng trùng dư.",
        "non_product_codes": sorted(NON_PRODUCT_CODES), "voucher_policy": "Tách mã GIFT_.",
        "money_definition": "Doanh thu gộp hàng hóa; chưa trừ hủy/điều chỉnh; không phải lợi nhuận.",
        "missing_customer_policy": "Giữ cho KPI sản phẩm và giỏ hàng theo InvoiceNo.",
        "date_format": "YYYY-MM-DD HH:MM:SS hoặc YYYY-MM-DD",
    }
    quality["duplicate_sensitivity"] = compute_kpis(sales.loc[~sales.DuplicateExcess], currency)
    quality["reconciliation_passed"] = len(raw) == len(sales) + len(excluded)
    return Dataset(sales, excluded, quality, dataset_id, currency, path.name)


# -----------------------------------------------------------------------------
# TUẦN 3–4 — Một bộ công thức, dùng chung cho bảng, biểu đồ và báo cáo.
# -----------------------------------------------------------------------------
def compute_kpis(df, currency="GBP"):
    revenue, orders = float(df.LineRevenue.sum()), int(df.InvoiceNo.nunique())
    return {"rows": int(len(df)), "gross_product_sales": revenue,
            "units": int(df.Quantity.sum()), "orders": orders,
            "skus": int(df.StockCode.nunique()), "aov": revenue / orders if orders else None,
            "currency": currency}


def product_summary(df):
    if df.empty:
        return pd.DataFrame(columns=PRODUCT_COLUMNS)

    def representative_name(values):
        modes = values.mode()
        return str(modes.iloc[0]) if len(modes) else "Chưa có tên"

    products = df.groupby("StockCode", as_index=False).agg(
        Description=("Description", representative_name), TotalQuantity=("Quantity", "sum"),
        TotalRevenue=("LineRevenue", "sum"), OrderCount=("InvoiceNo", "nunique"))
    products = products.sort_values(["TotalRevenue", "StockCode"], ascending=[False, True], kind="stable").reset_index(drop=True)
    products["WeightedPrice"] = products.TotalRevenue / products.TotalQuantity
    products["RevenueShare"] = products.TotalRevenue / products.TotalRevenue.sum()
    products["CumulativeRevenueShare"] = products.RevenueShare.cumsum()
    before = products.CumulativeRevenueShare.shift(fill_value=0.0)
    below_a = before.lt(0.80) & ~np.isclose(before, 0.80, atol=1e-12, rtol=0)
    below_b = before.lt(0.95) & ~np.isclose(before, 0.95, atol=1e-12, rtol=0)
    products["ABC"] = np.select([below_a, below_b], ["A", "B"], default="C")
    return products[PRODUCT_COLUMNS]


def filter_sales(dataset, days=None, country=None):
    df = dataset.sales
    mask = pd.Series(True, index=df.index)
    if days is not None:
        if isinstance(days, bool) or int(days) != days or int(days) < 1:
            raise ValueError("Số ngày cần là số nguyên dương.")
        cutoff = df.InvoiceDate.max().normalize()
        mask &= df.InvoiceDate.ge(cutoff - pd.Timedelta(days=int(days) - 1))
    if country and country != "Tất cả":
        mask &= df.Country.eq(str(country))
    return df.loc[mask].copy()


def period_comparison(dataset, days=28, country=None):
    """Hai khoảng ngày lịch bằng nhau, gắn với mốc dữ liệu, không gắn ngày máy."""
    days = int(days or 28)
    if days < 1:
        raise ValueError("Số ngày cần lớn hơn 0.")
    end = dataset.sales.InvoiceDate.max().normalize() + pd.Timedelta(days=1)
    start, previous_start = end - pd.Timedelta(days=days), end - pd.Timedelta(days=2 * days)
    base = filter_sales(dataset, country=country)
    current = base.loc[base.InvoiceDate.ge(start) & base.InvoiceDate.lt(end)].copy()
    previous = base.loc[base.InvoiceDate.ge(previous_start) & base.InvoiceDate.lt(start)].copy()
    full_previous = dataset.sales.InvoiceDate.min().normalize() <= previous_start
    return current, previous, {"days": days, "current_start": str(start.date()),
        "current_end": str((end - pd.Timedelta(days=1)).date()),
        "previous_start": str(previous_start.date()), "previous_end": str((start - pd.Timedelta(days=1)).date()),
        "comparable": bool(full_previous), "country": country or "Tất cả"}


# -----------------------------------------------------------------------------
# TUẦN 5–6 — Đề xuất có căn cứ; trạng thái chỉ ghi việc làm, không chứng minh hiệu quả.
# -----------------------------------------------------------------------------
def make_actions(dataset, days=28, country=None):
    current, previous, period = period_comparison(dataset, days, country)
    products = product_summary(current)
    if products.empty:
        return []
    actions = []

    def add(sku, kind, title, reason, priority, evidence, score):
        identifier = hashlib.sha256(f"{kind}|{sku}|{period['days']}|{country or ''}".encode()).hexdigest()[:20]
        actions.append({"id": identifier, "sku": str(sku), "title": title, "reason": reason,
                        "priority": priority, "type": kind, "evidence": {**period, **evidence}, "_score": score})

    for row in products.head(3).itertuples():
        add(row.StockCode, "focus", "Theo dõi sản phẩm đóng góp cao",
            f"{row.Description} đóng góp {row.RevenueShare:.1%} doanh thu hàng hóa trong kỳ. "
            "Ưu tiên theo dõi và kiểm tra khả năng cung ứng trước khi đẩy bán.", "Vừa",
            {"revenue": float(row.TotalRevenue), "share": float(row.RevenueShare),
             "orders": int(row.OrderCount), "currency": dataset.currency}, 20 + row.RevenueShare)
    if period["comparable"] and not previous.empty:
        country_sales = filter_sales(dataset, country=country)
        first_seen = country_sales.groupby("StockCode").InvoiceDate.min()
        before = previous.groupby("StockCode").agg(revenue=("LineRevenue", "sum"), orders=("InvoiceNo", "nunique"))
        now = current.groupby("StockCode").agg(revenue=("LineRevenue", "sum"), orders=("InvoiceNo", "nunique"))
        names = country_sales.groupby("StockCode").Description.last().to_dict()
        previous_total = float(previous.LineRevenue.sum())
        current_total = max(float(current.LineRevenue.sum()), 1e-12)
        for sku, old in before.iterrows():
            if old.orders < 5 or old.revenue <= 0 or first_seen[sku].normalize() > pd.Timestamp(period["previous_start"]):
                continue
            new = now.loc[sku] if sku in now.index else pd.Series({"revenue": 0.0, "orders": 0})
            change = float(new.revenue / old.revenue - 1)
            evidence = {"previous_revenue": float(old.revenue), "current_revenue": float(new.revenue),
                        "previous_orders": int(old.orders), "current_orders": int(new.orders),
                        "change_ratio": change, "currency": dataset.currency}
            if change <= -0.20:
                add(sku, "review_decline", "Rà soát sản phẩm giảm bán",
                    f"{names[sku]} giảm {abs(change):.1%} doanh thu so với kỳ trước cùng độ dài "
                    f"({int(old.orders)} → {int(new.orders)} đơn). Kiểm tra giá, hiển thị và tình trạng còn hàng; "
                    "dữ liệu hiện tại chưa xác định nguyên nhân.", "Cao", evidence,
                    80 + 10 * float(old.revenue - new.revenue) / previous_total)
            elif change >= 0.20 and new.orders >= 5:
                add(sku, "trial_visibility", "Thử tăng vị trí giới thiệu",
                    f"{names[sku]} tăng {change:.1%} doanh thu, có {int(new.orders)} đơn trong kỳ. "
                    "Có thể thử tăng vị trí giới thiệu và đo kết quả trước khi mở rộng.", "Vừa", evidence,
                    40 + 10 * float(new.revenue - old.revenue) / current_total)
    actions.sort(key=lambda action: (-action["_score"], action["sku"], action["type"]))
    # Ưu tiên mức doanh thu thay đổi, tránh đưa món giảm 100% nhưng vài bảng lên đầu.
    # Giới hạn mỗi loại để danh sách còn đủ việc rà soát, thử tăng hiển thị và theo dõi.
    selected, counts = [], {}
    limits = {"review_decline": 12, "trial_visibility": 10, "focus": 3}
    for action in actions:
        kind = action["type"]
        if counts.get(kind, 0) >= limits[kind]:
            continue
        counts[kind] = counts.get(kind, 0) + 1
        action.pop("_score")
        selected.append(action)
    return selected


class Store:
    """Mỗi thao tác mở kết nối riêng: dùng được từ các callback/background thread."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS actions (
                    dataset_id TEXT, action_id TEXT, status TEXT, note TEXT, updated_at TEXT,
                    PRIMARY KEY (dataset_id, action_id));
                CREATE TABLE IF NOT EXISTS demo_orders (
                    id TEXT PRIMARY KEY, dataset_id TEXT, items_json TEXT, total REAL,
                    currency TEXT, created_at TEXT);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, dataset_id TEXT, event TEXT,
                    payload_json TEXT, created_at TEXT);
                CREATE TABLE IF NOT EXISTS results (
                    dataset_id TEXT, kind TEXT, value_json TEXT, updated_at TEXT,
                    PRIMARY KEY (dataset_id, kind));
            """)

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def set_action(self, dataset_id, action_id, status, note=""):
        if status not in ACTION_STATUSES:
            raise ValueError("Trạng thái hành động không hợp lệ.")
        if len(str(note)) > 2000:
            raise ValueError("Ghi chú tối đa 2.000 ký tự.")
        with self._connection() as db:
            db.execute("INSERT INTO actions VALUES (?,?,?,?,?) ON CONFLICT(dataset_id,action_id) "
                       "DO UPDATE SET status=excluded.status,note=excluded.note,updated_at=excluded.updated_at",
                       (dataset_id, action_id, status, str(note), self._now()))

    def get_actions(self, dataset_id):
        with self._connection() as db:
            rows = db.execute("SELECT action_id,status,note,updated_at FROM actions WHERE dataset_id=?", (dataset_id,)).fetchall()
        return {row["action_id"]: {key: row[key] for key in ("status", "note", "updated_at")} for row in rows}

    def create_demo_order(self, dataset_id, items, currency):
        if not isinstance(items, list) or not 1 <= len(items) <= 500:
            raise ValueError("Giỏ hàng cần có từ 1 đến 500 dòng sản phẩm.")
        clean = []
        for item in items:
            qty, price = item.get("quantity"), item.get("unit_price")
            if isinstance(qty, bool) or not isinstance(qty, (int, np.integer)) or not 1 <= qty <= 999:
                raise ValueError("Số lượng trong giỏ phải là số nguyên từ 1 đến 999.")
            if not isinstance(price, (float, int)) or not math.isfinite(price) or price <= 0:
                raise ValueError("Đơn giá demo phải là số dương hữu hạn.")
            sku = str(item.get("sku", "")).strip()
            if not sku:
                raise ValueError("Thiếu mã sản phẩm trong giỏ.")
            clean.append({"sku": sku, "name": str(item.get("name", sku)), "quantity": int(qty), "unit_price": float(price)})
        total = math.fsum(item["quantity"] * item["unit_price"] for item in clean)
        if not math.isfinite(total):
            raise ValueError("Tổng giỏ hàng vượt phạm vi số.")
        order_id, now = "DEMO-" + uuid.uuid4().hex[:12].upper(), self._now()
        with self._connection() as db:
            db.execute("INSERT INTO demo_orders VALUES (?,?,?,?,?,?)", (order_id, dataset_id, _json(clean), total, currency, now))
            db.execute("INSERT INTO events(dataset_id,event,payload_json,created_at) VALUES (?,?,?,?)",
                       (dataset_id, "demo_order_created", _json({"order_id": order_id, "line_count": len(clean)}), now))
        return order_id

    def list_orders(self, dataset_id):
        with self._connection() as db:
            rows = db.execute("SELECT id,items_json,total,currency,created_at FROM demo_orders WHERE dataset_id=? "
                              "ORDER BY created_at DESC,id DESC LIMIT 200", (dataset_id,)).fetchall()
        return [{"id": row["id"], "items": json.loads(row["items_json"]), "total": row["total"],
                 "currency": row["currency"], "created_at": row["created_at"]} for row in rows]

    def record_event(self, dataset_id, event, payload=None):
        if not str(event).strip() or len(str(event)) > 100:
            raise ValueError("Tên sự kiện không hợp lệ.")
        with self._connection() as db:
            db.execute("INSERT INTO events(dataset_id,event,payload_json,created_at) VALUES (?,?,?,?)",
                       (dataset_id, str(event), _json(payload or {}), self._now()))

    def event_summary(self, dataset_id):
        with self._connection() as db:
            rows = db.execute("SELECT event,COUNT(*) AS n FROM events WHERE dataset_id=? GROUP BY event", (dataset_id,)).fetchall()
            orders = db.execute("SELECT COUNT(*) FROM demo_orders WHERE dataset_id=?", (dataset_id,)).fetchone()[0]
        counts = {row["event"]: int(row["n"]) for row in rows}
        return {"total_events": sum(counts.values()), "counts": counts, "demo_orders": int(orders)}

    def save_result(self, dataset_id, kind, value):
        encoded = _json(value)
        with self._connection() as db:
            db.execute("INSERT INTO results VALUES (?,?,?,?) ON CONFLICT(dataset_id,kind) "
                       "DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                       (dataset_id, kind, encoded, self._now()))

    def get_result(self, dataset_id, kind):
        with self._connection() as db:
            row = db.execute("SELECT value_json FROM results WHERE dataset_id=? AND kind=?", (dataset_id, kind)).fetchone()
        return json.loads(row["value_json"]) if row else None


# -----------------------------------------------------------------------------
# TUẦN 10–12 — Báo cáo có thể kiểm chứng, kiểm thử nhỏ có đáp án tính tay.
# -----------------------------------------------------------------------------
def product_csv(products):
    """Xuất bảng sản phẩm, giữ số và tránh diễn giải tên/mã thành công thức Excel."""
    safe_products = products.copy()
    for column in ("StockCode", "Description"):
        safe_products[column] = safe_products[column].map(
            lambda value: "'" + str(value)
            if str(value).lstrip().startswith(("=", "+", "-", "@")) else str(value))
    return safe_products.to_csv(index=False).encode("utf-8-sig")


def export_report(dataset, days=None, country=None):
    df = filter_sales(dataset, days, country)
    products = product_summary(df)
    kpis = compute_kpis(df, dataset.currency)
    metadata = {"dataset_id": dataset.dataset_id, "source": dataset.name, "currency": dataset.currency,
                "days": days, "country": country or "Tất cả", "cutoff": _date_text(dataset.sales.InvoiceDate.max()),
                "rule_version": RULE_VERSION, "note": "Phạm vi hàng hóa; chưa trừ hủy/điều chỉnh; giữ dòng trùng."}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, value in (("kpis.json", kpis), ("quality.json", dataset.quality), ("scope.json", metadata)):
            archive.writestr(name, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        archive.writestr("products_abc.csv", product_csv(products))
    return buffer.getvalue()


def run_self_tests():
    checks = {}
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        def row(invoice="I1", sku="001A", qty="2", price="10", date="2011-01-03 09:00:00"):
            return dict(zip(REQUIRED_COLUMNS, (invoice, sku, "Mặt hàng", qty, date, price, "", "United Kingdom")))
        records = [row(), row(sku="002B", qty="3", price="5"), row(),
                   row(invoice="I2", qty="1", price="10.125"),
                   row(invoice="I3", sku="PADS", qty="3", price="0.001"),
                   row(invoice="I4", sku="DCGSSBOY", qty="1", price="0.55"),
                   row(invoice="C5", qty="-1"), row(invoice="I6", sku="POST"),
                   row(invoice="I7", sku="gift_0001_10"), row(invoice="I8", date="03/01/2011"),
                   row(invoice="I9", price="inf"), row(invoice="I10", qty="1.5")]
        path = root / "orders.csv"
        pd.DataFrame(records).to_csv(path, index=False)
        original = path.read_bytes()
        dataset = load_dataset(path)
        kpi = compute_kpis(dataset.sales)
        checks["hand_ledger"] = math.isclose(kpi["gross_product_sales"], 65.678, abs_tol=1e-9) and kpi["orders"] == 4 and kpi["units"] == 12
        checks["source_unchanged"] = path.read_bytes() == original
        checks["all_rows_accounted"] = len(dataset.sales) == 6 and len(dataset.excluded) == 6
        checks["missing_customer_retained"] = bool(dataset.sales.CustomerID.eq("").all())
        checks["duplicates_retained"] = dataset.sales.DuplicateExcess.sum() == 1
        summary = product_summary(dataset.sales)
        checks["sku_totals_reconcile"] = math.isclose(summary.TotalRevenue.sum(), 65.678, abs_tol=1e-9)
        checks["bad_date_not_guessed"] = dataset.quality["exclusion_reasons"].get("invalid_date") == 1
        malformed = root / "malformed.csv"
        malformed.write_text(",".join(REQUIRED_COLUMNS) + "\n" + ",".join(["X"] * 9), encoding="utf-8")
        try:
            load_dataset(malformed)
            checks["malformed_csv_rejected"] = False
        except ValueError:
            checks["malformed_csv_rejected"] = True
        boundary = pd.DataFrame([row(sku="P1", qty="1", price="80"), row(sku="P2", qty="1", price="15"), row(sku="P3", qty="1", price="5")])
        boundary.to_csv(root / "abc.csv", index=False)
        checks["abc_boundaries"] = product_summary(load_dataset(root / "abc.csv").sales).ABC.tolist() == ["A", "B", "C"]
        store = Store(root / "state.sqlite")
        store.set_action(dataset.dataset_id, "a1", "Hoàn thành", "Đã kiểm tra")
        order_id = store.create_demo_order(dataset.dataset_id, [{"sku": "001A", "name": "Ly", "quantity": 2, "unit_price": 10.125}], "GBP")
        store.save_result(dataset.dataset_id, "model", {"status": "ready", "score": 0.5})
        reopened = Store(root / "state.sqlite")
        checks["sqlite_persists"] = reopened.get_actions(dataset.dataset_id)["a1"]["status"] == "Hoàn thành" and reopened.list_orders(dataset.dataset_id)[0]["id"] == order_id
        checks["order_total_exact"] = reopened.list_orders(dataset.dataset_id)[0]["total"] == 20.25
        checks["dataset_isolation"] = reopened.get_actions("different") == {} and reopened.get_result("different", "model") is None
        checks["json_model_cache"] = reopened.get_result(dataset.dataset_id, "model")["score"] == 0.5
        checks["demo_order_not_analytics"] = compute_kpis(dataset.sales)["orders"] == 4
        with zipfile.ZipFile(io.BytesIO(export_report(dataset))) as archive:
            checks["report_reconciles"] = json.loads(archive.read("kpis.json"))["orders"] == 4 and archive.testzip() is None
    return {"passed": all(bool(value) for value in checks.values()), "checks": {key: bool(value) for key, value in checks.items()}}


if __name__ == "__main__":
    print(json.dumps(run_self_tests(), ensure_ascii=False, indent=2))
