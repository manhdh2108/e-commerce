
import json
import os
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.types import TypeDecorator

from ..resources import RESOURCE_ROOT


_PLAIN = (str, int, float, bool, type(None))


def _clean_scalar(x):
    if isinstance(x, _PLAIN):
        return x
    if isinstance(x, Decimal):
        return float(x)
    if isinstance(x, (date, datetime)):
        return x.isoformat()
    raise TypeError


def clean(value):
    # Đường tắt cho dòng phẳng chỉ chứa giá trị đơn; kết quả giống vòng JSON bên dưới.
    if isinstance(value, dict) and all(type(k) is str for k in value):
        try:
            return {k: _clean_scalar(v) for k, v in value.items()}
        except TypeError:
            pass
    return json.loads(
        json.dumps(
            value,
            default=lambda x: float(x) if isinstance(x, Decimal) else x.isoformat(),
        )
    )


class ISODate(TypeDecorator):
    impl = Date
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return date.fromisoformat(value) if isinstance(value, str) else value

    def process_result_value(self, value, dialect):
        return value.isoformat() if value else value


class ISOTime(TypeDecorator):
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return datetime.fromisoformat(value) if isinstance(value, str) else value

    def process_result_value(self, value, dialect):
        return value.isoformat() if value else value


class Database:
    def __init__(self, control_url=None, business_url=None):
        self.control_url = control_url or os.getenv(
            "MOCK_CONTROL_URL",
            "postgresql+psycopg://mock:local_mock_only@127.0.0.1:55432/mock_control",
        )
        self.business_url = business_url or os.getenv(
            "MOCK_BUSINESS_URL",
            "postgresql+psycopg://mock:local_mock_only@127.0.0.1:55432/mock_oltp",
        )
        self.control = create_engine(self.control_url)
        self.business = create_engine(self.business_url)
        c, b = self.control.url, self.business.url
        if c.database == b.database:
            raise ValueError(
                "Control DB và Business DB phải là hai database khác nhau."
            )
        self.cm = MetaData()
        self.records = Table(
            "control_records",
            self.cm,
            Column("kind", String, primary_key=True),
            Column("id", String, primary_key=True),
            Column("data", JSON, nullable=False),
        )
        self.bm = MetaData()
        fields = json.loads(
            (RESOURCE_ROOT / "business_schema.json").read_text()
        )
        types = {
            "int": Integer,
            "bigint": BigInteger().with_variant(Integer, "sqlite"),
            "varchar": String,
            "text": Text,
            "decimal": Numeric(24, 6),
            "boolean": Boolean,
            "date": ISODate,
            "timestamp": ISOTime,
        }
        fks = {("categories", "parent_id"): "categories.id"}
        refs = {
            "customer_id": "customers.id",
            "seller_id": "sellers.id",
            "category_id": "categories.id",
            "product_id": "products.id",
            "order_id": "orders.id",
            "order_item_id": "order_items.id",
            "warehouse_id": "warehouses.id",
            "carrier_id": "carriers.id",
            "promotion_id": "promotions.id",
            "shipping_promotion_id": "promotions.id",
            "session_id": "sessions.id",
            "campaign_id": "marketing_campaigns.id",
            "channel_id": "channels.id",
            "payment_method_id": "payment_methods.id",
            "shipping_address_id": "customer_addresses.id",
            "checkout_id": "checkouts.id",
            "cart_item_id": "cart_items.id",
            "return_id": "returns.id",
            "shipment_id": "shipments.id",
            "seller_payout_id": "seller_payouts.id",
            "commission_category_id": "categories.id",
        }
        checks = {
            "inventory_levels": [
                "quantity_on_hand >= 0 AND quantity_reserved >= 0 AND quantity_reserved <= quantity_on_hand"
            ],
            "inventory_daily_balance": [
                "quantity_on_hand >= 0 AND quantity_reserved >= 0 AND quantity_reserved <= quantity_on_hand"
            ],
            "order_items": [
                "quantity > 0 AND unit_price >= 0 AND discount_amount >= 0 AND net_amount >= 0"
            ],
            "orders": [
                "total_gross_amount >= 0 AND total_discount_amount >= 0 AND shipping_fee >= 0 AND shipping_discount_amount >= 0 AND final_amount >= 0"
            ],
            "payments": ["paid_amount >= 0"],
            "returns": ["quantity > 0 AND refund_amount >= 0"],
            "refunds": ["amount > 0"],
            "product_reviews": ["rating >= 1 AND rating <= 5"],
            "ad_spend_logs": [
                "cost_amount >= 0 AND clicks >= 0 AND impressions >= clicks"
            ],
            "seller_commission_rates": [
                "commission_rate >= 0 AND commission_rate <= 1"
            ],
        }
        for name, cols in fields.items():
            self_table = []
            for col in cols:
                n = col["name"]
                fk = fks.get((name, n), refs.get(n))
                args = [ForeignKey(fk)] if fk else []
                self_table.append(
                    Column(
                        n,
                        types[col["type"]],
                        *args,
                        primary_key=n == "id",
                        nullable=n != "id",
                    )
                )
            unique = {
                "products": [("sku",)],
                "checkouts": [("checkout_code",)],
                "delivery_attempts": [("shipment_id", "attempt_number")],
                "checkout_lines": [("cart_item_id",), ("order_item_id",)],
                "seller_payout_items": [("order_item_id",)],
                "orders": [("order_code",)],
                "order_items": [("order_id", "line_number")],
                "shipments": [("tracking_code",), ("order_code",)],
                "inventory_levels": [("warehouse_id", "sku")],
                "inventory_daily_balance": [("balance_date", "warehouse_id", "sku")],
                "product_reviews": [("order_item_id",)],
                "seller_payouts": [("seller_id", "period_start", "period_end")],
                "ad_spend_logs": [("campaign_id", "channel_code", "log_date")],
            }
            self_table += [UniqueConstraint(*cols) for cols in unique.get(name, [])]
            self_table += [
                CheckConstraint(expression, name=f"ck_mock_{name}_{i}")
                for i, expression in enumerate(checks.get(name, []))
            ]
            table = Table(name, self.bm, *self_table)
            if name == "customer_addresses":
                Index(
                    "uq_mock_customer_default",
                    table.c.customer_id,
                    unique=True,
                    postgresql_where=text("is_default AND customer_id IS NOT NULL"),
                    sqlite_where=text("is_default AND customer_id IS NOT NULL"),
                )
        from .indexes import attach_indexes

        attach_indexes(self.bm)
        if b.drivername.startswith("sqlite"):
            from sqlalchemy import event

            event.listen(
                self.business,
                "connect",
                lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"),
            )

    def start_control(self):
        self.cm.create_all(self.control)

    def get(self, kind, key, default=None, conn=None):
        if conn is None:
            with self.control.connect() as c:
                return self.get(kind, key, default, c)
        row = conn.execute(
            select(self.records.c.data).where(
                self.records.c.kind == kind, self.records.c.id == str(key)
            )
        ).first()
        return row[0] if row else default

    def put(self, kind, key, value, conn=None):
        if conn is None:
            with self.control.begin() as c:
                return self.put(kind, key, value, c)
        t = self.records
        where = (t.c.kind == kind) & (t.c.id == str(key))
        if conn.execute(select(t.c.id).where(where)).first():
            conn.execute(update(t).where(where).values(data=clean(value)))
        else:
            conn.execute(insert(t).values(kind=kind, id=str(key), data=clean(value)))

    def list(self, kind):
        with self.control.connect() as c:
            return [
                {"id": r.id, **r.data}
                for r in c.execute(
                    select(self.records).where(self.records.c.kind == kind)
                )
            ]

    @contextmanager
    def writer(self):
        with self.business.connect() as c:
            pg = c.dialect.name == "postgresql"
            if pg:
                ok = c.execute(text("SELECT pg_try_advisory_lock(746219005)")).scalar()
                c.commit()
                if not ok:
                    raise ValueError(
                        "Môi trường đang có tác vụ ghi. Vui lòng chờ hoặc tạm dừng."
                    )
            try:
                yield
            finally:
                if pg:
                    c.execute(text("SELECT pg_advisory_unlock(746219005)"))
                    c.commit()


class SharedTableCache:
    """Ảnh toàn bảng đã commit, dùng lại giữa các transaction của một tiến trình ghi.

    Chỉ worker ghi nghiệp vụ (đang giữ advisory lock) dùng. Mỗi transaction đọc bản sao riêng;
    chỉ gộp lại sau khi commit, nên rollback không ảnh hưởng bản dùng chung.
    """

    def __init__(self):
        self.tables = {}

    def clear(self):
        self.tables = {}

    def merge(self, uow):
        for name, rows in uow.cache.items():
            positions = uow.positions.get(name)
            if any(rows[i]["id"] > rows[i + 1]["id"] for i in range(len(rows) - 1)):
                rows = sorted(rows, key=lambda r: r["id"])
                positions = None
            if positions is None:
                positions = {r["id"]: i for i, r in enumerate(rows)}
            self.tables[name] = (rows, positions)
        # Bảng đổi trong transaction nhưng không đọc qua rows():
        # áp ảnh sau commit vào bản dùng chung.
        for change in uow.changes:
            name = change["table"]
            if name in uow.cache or name not in self.tables:
                continue
            rows, positions = self.tables[name]
            after, position = change["after"], positions.get(change["id"])
            if after is None:
                self.tables.pop(name)
            elif position is not None:
                rows[position] = after
            elif not rows or rows[-1]["id"] < after["id"]:
                positions[after["id"]] = len(rows)
                rows.append(after)
            else:
                self.tables.pop(name)


class UnitOfWork:
    """Thu ảnh trước/sau của dòng; cache lượt đọc trong một transaction.

    Khi có ``shared`` (SharedTableCache), đọc toàn bảng bắt đầu từ ảnh đã commit thay vì tải lại.
    """

    def __init__(self, db, conn, shared=None):
        self.db, self.conn = db, conn
        self.shared = shared
        self.changes = []
        self.cache = {}
        self.row_cache = {}
        self.next_ids = {}
        self.positions = {}
        self.lookup_cache = {}

    def rows(self, name):
        if name not in self.cache:
            image = self.shared.tables.get(name) if self.shared else None
            if image is not None and not any(
                c["table"] == name for c in self.changes
            ):
                self.cache[name] = list(image[0])
                self.positions[name] = dict(image[1])
                return self.cache[name]
            t = self.db.bm.tables[name]
            self.cache[name] = [
                clean(dict(r))
                for r in self.conn.execute(select(t).order_by(t.c.id)).mappings()
            ]
        return self.cache[name]

    def one(self, name, id):
        if name in self.cache:
            if name not in self.positions:
                self.positions[name] = {
                    r["id"]: i for i, r in enumerate(self.cache[name])
                }
            position = self.positions[name].get(id)
            return self.cache[name][position] if position is not None else None
        image = self.shared.tables.get(name) if self.shared else None
        if (
            image is not None
            and type(id) is int
            and (name, id) not in self.row_cache
            and not any(c["table"] == name for c in self.changes)
        ):
            position = image[1].get(id)
            return image[0][position] if position is not None else None
        if (name, id) not in self.row_cache:
            t = self.db.bm.tables[name]
            r = self.conn.execute(select(t).where(t.c.id == id)).mappings().first()
            self.row_cache[name, id] = clean(dict(r)) if r else None
        return self.row_cache[name, id]

    def prefetch_by(self, name, column, values):
        t = self.db.bm.tables[name]
        missing = list(
            dict.fromkeys(
                v
                for v in values
                if v is not None and (name, column, v) not in self.lookup_cache
            )
        )
        for start in range(0, len(missing), 500):
            part = missing[start : start + 500]
            for value in part:
                self.lookup_cache[name, column, value] = None
            for row in self.conn.execute(
                select(t).where(t.c[column].in_(part))
            ).mappings():
                record = clean(dict(row))
                self.lookup_cache[name, column, record[column]] = record
                self.row_cache[name, record["id"]] = record

    def lookup(self, name, column, value):
        self.prefetch_by(name, column, [value])
        return self.lookup_cache.get((name, column, value))

    def refresh_row(self, name, id):
        t = self.db.bm.tables[name]
        r = self.conn.execute(select(t).where(t.c.id == id)).mappings().first()
        after = clean(dict(r)) if r else None
        self.row_cache[name, id] = after
        if after:
            for column in ("id", "order_code"):
                if (
                    column in after
                    and (name, column, after[column]) in self.lookup_cache
                ):
                    self.lookup_cache[name, column, after[column]] = after
        if name in self.cache:
            if name not in self.positions:
                self.positions[name] = {
                    r["id"]: i for i, r in enumerate(self.cache[name])
                }
            position = self.positions[name].get(id)
            if after is not None:
                if position is None:
                    self.positions[name][id] = len(self.cache[name])
                    self.cache[name].append(after)
                else:
                    self.cache[name][position] = after
            elif position is not None:
                self.cache[name].pop(position)
                self.positions[name] = {
                    r["id"]: i for i, r in enumerate(self.cache[name])
                }
        return after

    def add(self, table_name, **values):
        from sqlalchemy import func

        t = self.db.bm.tables[table_name]
        if "id" not in values:
            if table_name not in self.next_ids:
                self.next_ids[table_name] = (
                    self.conn.execute(select(func.max(t.c.id))).scalar() or 0
                ) + 1
            values["id"] = self.next_ids[table_name]
            self.next_ids[table_name] += 1
        elif table_name in self.next_ids:
            self.next_ids[table_name] = max(self.next_ids[table_name], values["id"] + 1)
        self.conn.execute(insert(t).values(**values))
        after = self.refresh_row(table_name, values["id"])
        self.changes.append(
            {"table": table_name, "id": values["id"], "before": None, "after": after}
        )
        return after

    def change(self, table_name, id, **values):
        t = self.db.bm.tables[table_name]
        before = self.one(table_name, id)
        if before is None:
            raise ValueError(f"Không tìm thấy {table_name} ID {id}.")
        self.conn.execute(update(t).where(t.c.id == id).values(**values))
        after = self.refresh_row(table_name, id)
        if before != after:
            self.changes.append(
                {"table": table_name, "id": id, "before": before, "after": after}
            )
        return after


class RuntimeState:
    """Snapshot metadata đọc khi cần cho một lệnh, không tải toàn bộ nhật ký.

    ``shared`` (tùy chọn, của worker) ánh xạ key → JSON (None nếu không có bản ghi) của bản ghi đã commit;
    giải mã lại cho mỗi lệnh để bên gọi luôn nhận object mới như đọc từ DB.
    """

    def __init__(self, db, shared=None):
        self.db = db
        self.cache = {}
        self.shared = shared

    def prefetch(self, keys):
        missing = list(dict.fromkeys(k for k in keys if k not in self.cache))
        if self.shared is not None:
            rest = []
            for k in missing:
                if k in self.shared:
                    text = self.shared[k]
                    self.cache[k] = None if text is None else json.loads(text)
                else:
                    rest.append(k)
            missing = rest
        t = self.db.records
        if not missing:
            return
        with self.db.control.connect() as c:
            for start in range(0, len(missing), 500):
                part = missing[start : start + 500]
                self.cache.update(dict.fromkeys(part))
                for row in c.execute(
                    select(t.c.id, t.c.data).where(
                        t.c.kind == "runtime", t.c.id.in_(part)
                    )
                ):
                    self.cache[row.id] = row.data
        if self.shared is not None:
            for k in missing:
                v = self.cache[k]
                self.shared[k] = None if v is None else json.dumps(v)

    def get(self, key, default=None):
        if key not in self.cache:
            self.prefetch([key])
        value = self.cache[key]
        return default if value is None else value
