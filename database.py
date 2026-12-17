"""دیتابیس SQLite + ذخیره عکس فاکتور/رسید + بکاپ ZIP + صورتحساب اختصاصی هر واحد"""
import json
import os
import shutil
import sqlite3
import zipfile
from datetime import date, datetime
from pathlib import Path

try:
    from jalali_utils import gregorian_to_jalali, today_jalali
except ImportError:
    from .jalali_utils import gregorian_to_jalali, today_jalali

DB_NAME = "yas_building.db"
MAX_BACKUPS = 10


def get_data_dir() -> Path:
    env_dir = os.environ.get("FLET_APP_STORAGE_DATA")
    if env_dir:
        base = Path(env_dir)
    else:
        base = Path.cwd()
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_downloads_dir() -> Path:
    if os.name != "nt":
        for cand in [
            Path("/storage/emulated/0/Download"),
            Path("/sdcard/Download"),
            Path.home() / "Downloads",
        ]:
            try:
                if cand.exists() and os.access(cand, os.W_OK):
                    return cand
            except Exception:
                pass
    dl = Path.home() / "Downloads"
    try:
        dl.mkdir(parents=True, exist_ok=True)
        return dl
    except Exception:
        return get_data_dir() / "reports"


def get_db_path() -> Path:
    return get_data_dir() / DB_NAME


def get_media_dir() -> Path:
    d = get_data_dir() / "media"
    (d / "invoices").mkdir(parents=True, exist_ok=True)
    (d / "receipts").mkdir(parents=True, exist_ok=True)
    return d


def get_backups_dir() -> Path:
    d = get_data_dir() / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def connect():
    conn = sqlite3.connect(str(get_db_path()), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    except Exception:
        pass
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def _migrate_columns(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS app_config (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )

    cols_exp = [r[1] for r in conn.execute("PRAGMA table_info(expenses)").fetchall()]
    if "invoice_path" not in cols_exp:
        conn.execute("ALTER TABLE expenses ADD COLUMN invoice_path TEXT DEFAULT ''")

    cols_pay = [r[1] for r in conn.execute("PRAGMA table_info(payments)").fetchall()]
    if "receipt_path" not in cols_pay:
        conn.execute("ALTER TABLE payments ADD COLUMN receipt_path TEXT DEFAULT ''")

    cols_cat = [r[1] for r in conn.execute("PRAGMA table_info(categories)").fetchall()]
    if "is_water" not in cols_cat:
        conn.execute("ALTER TABLE categories ADD COLUMN is_water INTEGER DEFAULT 0")
    if "is_fixed_charge" not in cols_cat:
        conn.execute("ALTER TABLE categories ADD COLUMN is_fixed_charge INTEGER DEFAULT 0")

    conn.execute("UPDATE categories SET is_water = 1 WHERE name LIKE '%آب%'")
    conn.execute(
        "INSERT OR IGNORE INTO categories (name, is_water, is_fixed_charge) VALUES ('آسانسور', 0, 0)"
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS unit_period_residents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_id INTEGER NOT NULL,
            period_id INTEGER NOT NULL,
            residents_count INTEGER NOT NULL DEFAULT 0,
            UNIQUE(unit_id, period_id),
            FOREIGN KEY(unit_id) REFERENCES units(id) ON DELETE CASCADE,
            FOREIGN KEY(period_id) REFERENCES periods(id) ON DELETE CASCADE
        );
        """
    )

    conn.execute(
        """
        INSERT OR IGNORE INTO unit_period_residents (unit_id, period_id, residents_count)
        SELECT u.id, p.id, COALESCE(u.residents_count, 0)
        FROM units u CROSS JOIN periods p
        """
    )
    conn.commit()


def ensure_schema():
    get_media_dir()
    get_backups_dir()
    conn = connect()
    try:
        c = conn.cursor()
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS app_config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS units (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                number INTEGER UNIQUE NOT NULL,
                owner_name TEXT DEFAULT '',
                tenant_name TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                residents_count INTEGER DEFAULT 0,
                opening_balance INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                is_active INTEGER DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                is_water INTEGER DEFAULT 0,
                is_fixed_charge INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS periods (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                year INTEGER NOT NULL,
                month INTEGER NOT NULL,
                UNIQUE(year, month)
            );
            CREATE TABLE IF NOT EXISTS expenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category_id INTEGER,
                amount INTEGER NOT NULL,
                date TEXT NOT NULL,
                period_id INTEGER,
                description TEXT DEFAULT '',
                allocation TEXT DEFAULT 'equal',
                single_unit_id INTEGER,
                is_fixed_charge INTEGER DEFAULT 0,
                invoice_path TEXT DEFAULT '',
                FOREIGN KEY(category_id) REFERENCES categories(id),
                FOREIGN KEY(period_id) REFERENCES periods(id)
            );
            CREATE TABLE IF NOT EXISTS expense_shares (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                expense_id INTEGER NOT NULL,
                unit_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                FOREIGN KEY(expense_id) REFERENCES expenses(id) ON DELETE CASCADE,
                FOREIGN KEY(unit_id) REFERENCES units(id)
            );
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unit_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                date TEXT NOT NULL,
                period_id INTEGER,
                description TEXT DEFAULT '',
                receipt_path TEXT DEFAULT '',
                FOREIGN KEY(unit_id) REFERENCES units(id),
                FOREIGN KEY(period_id) REFERENCES periods(id)
            );
            CREATE TABLE IF NOT EXISTS fund (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                name TEXT DEFAULT 'صندوق ساختمان',
                opening_balance INTEGER DEFAULT 0,
                notes TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS balances (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unit_id INTEGER NOT NULL,
                period_id INTEGER NOT NULL,
                previous_balance INTEGER DEFAULT 0,
                total_charges INTEGER DEFAULT 0,
                total_payments INTEGER DEFAULT 0,
                closing_balance INTEGER DEFAULT 0,
                UNIQUE(unit_id, period_id),
                FOREIGN KEY(unit_id) REFERENCES units(id),
                FOREIGN KEY(period_id) REFERENCES periods(id)
            );
            """
        )
        for name, water, fixed in [
            ("آب", 1, 0),
            ("برق", 0, 0),
            ("گاز", 0, 0),
            ("شارژ ثابت", 0, 1),
            ("نظافت", 0, 0),
            ("آسانسور", 0, 0),
            ("سایر", 0, 0),
        ]:
            c.execute(
                "INSERT OR IGNORE INTO categories (name, is_water, is_fixed_charge) VALUES (?,?,?)",
                (name, water, fixed),
            )
        c.execute(
            "INSERT OR IGNORE INTO fund (id, name, opening_balance) VALUES (1, 'صندوق ساختمان', 0)"
        )
        conn.commit()
        _migrate_columns(conn)
    finally:
        conn.close()


def is_setup_completed() -> bool:
    ensure_schema()
    conn = connect()
    try:
        row = conn.execute("SELECT value FROM app_config WHERE key='unit_count_locked'").fetchone()
        units_cnt = conn.execute("SELECT COUNT(*) AS c FROM units").fetchone()["c"]
        if row and str(row["value"]) == "1" and int(units_cnt or 0) > 0:
            return True
        if int(units_cnt or 0) > 0:
            conn.execute(
                "INSERT OR REPLACE INTO app_config (key, value) VALUES ('unit_count_locked', '1')"
            )
            conn.execute(
                "INSERT OR REPLACE INTO app_config (key, value) VALUES ('locked_unit_count', ?)",
                (str(int(units_cnt)),),
            )
            conn.commit()
            return True
        return False
    finally:
        conn.close()


def setup_initial_units(unit_count: int):
    n = int(unit_count)
    if n <= 0 or n > 500:
        raise ValueError("تعداد واحدها باید عددی بین ۱ تا ۵۰۰ باشد")
    ensure_schema()
    conn = connect()
    try:
        row = conn.execute("SELECT value FROM app_config WHERE key='unit_count_locked'").fetchone()
        existing = conn.execute("SELECT COUNT(*) AS c FROM units").fetchone()["c"]
        if (row and str(row["value"]) == "1") or int(existing or 0) > 0:
            raise RuntimeError("تعداد واحدها قبلاً ثبت و قفل شده است و دیگر قابل تغییر نیست.")

        for i in range(1, n + 1):
            conn.execute(
                "INSERT INTO units (number, owner_name) VALUES (?, ?)",
                (i, f"مالک {i}"),
            )
        conn.execute(
            "INSERT OR REPLACE INTO app_config (key, value) VALUES ('unit_count_locked', '1')"
        )
        conn.execute(
            "INSERT OR REPLACE INTO app_config (key, value) VALUES ('locked_unit_count', ?)",
            (str(n),),
        )
        conn.commit()
    finally:
        conn.close()


def init_db(default_unit_count: int = None):
    ensure_schema()
    if default_unit_count is not None and not is_setup_completed():
        setup_initial_units(default_unit_count)


def save_media_file(src_path: str, kind: str) -> str:
    src = Path(src_path)
    if not src.is_file():
        raise FileNotFoundError(f"فایل یافت نشد: {src_path}")
    folder = "invoices" if kind == "invoice" else "receipts"
    dest_dir = get_media_dir() / folder
    dest_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    jy, jm, jd = gregorian_to_jalali(now.year, now.month, now.day)
    safe_name = f"{jy}{jm:02d}{jd:02d}_{now.strftime('%H%M%S_%f')}_{src.name}"
    safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in safe_name)
    dest = dest_dir / safe_name
    shutil.copy2(src, dest)
    if kind == "invoice":
        try:
            copy_to_downloads_folder(dest, "گزارش ساختمان/فاکتورها")
        except Exception:
            pass
    return f"{folder}/{safe_name}"


def delete_media_file(rel_path: str):
    if not rel_path:
        return
    try:
        p = get_media_dir() / rel_path
        if p.is_file():
            p.unlink()
    except Exception:
        pass


def media_abs(rel: str) -> Path:
    if not rel:
        return Path()
    return get_media_dir() / rel


def _ensure_period_residents_snapshot(conn, period_id: int):
    p_row = conn.execute("SELECT id, year, month FROM periods WHERE id=?", (int(period_id),)).fetchone()
    prev_p = None
    if p_row:
        prev_p = conn.execute(
            """SELECT id FROM periods
               WHERE (year < ?) OR (year = ? AND month < ?)
               ORDER BY year DESC, month DESC LIMIT 1""",
            (p_row["year"], p_row["year"], p_row["month"]),
        ).fetchone()
    if prev_p:
        conn.execute(
            """INSERT OR IGNORE INTO unit_period_residents (unit_id, period_id, residents_count)
               SELECT u.id, ?, COALESCE(upr.residents_count, u.residents_count, 0)
               FROM units u
               LEFT JOIN unit_period_residents upr
                 ON upr.unit_id = u.id AND upr.period_id = ?""",
            (int(period_id), int(prev_p["id"])),
        )
    else:
        conn.execute(
            """INSERT OR IGNORE INTO unit_period_residents (unit_id, period_id, residents_count)
               SELECT id, ?, COALESCE(residents_count, 0) FROM units""",
            (int(period_id),),
        )


def get_or_create_period(d: date):
    jy, jm, _ = gregorian_to_jalali(d.year, d.month, d.day)
    return get_or_create_period_ym(jy, jm)


def get_or_create_period_ym(jy: int, jm: int):
    conn = connect()
    try:
        c = conn.cursor()
        c.execute("INSERT OR IGNORE INTO periods (year, month) VALUES (?,?)", (int(jy), int(jm)))
        row = c.execute(
            "SELECT id FROM periods WHERE year=? AND month=?", (int(jy), int(jm))
        ).fetchone()
        pid = row["id"]
        _ensure_period_residents_snapshot(conn, pid)
        conn.commit()
        return pid, int(jy), int(jm)
    finally:
        conn.close()


def list_units(active_only=False):
    conn = connect()
    try:
        q = "SELECT * FROM units"
        if active_only:
            q += " WHERE is_active=1"
        q += " ORDER BY number"
        return [dict(r) for r in conn.execute(q).fetchall()]
    finally:
        conn.close()


def update_unit(unit_id, effective_year=None, effective_month=None, **kwargs):
    allowed = {
        "owner_name",
        "tenant_name",
        "phone",
        "residents_count",
        "opening_balance",
        "notes",
        "is_active",
    }
    fields = {k: v for k, v in kwargs.items() if k in allowed}
    if not fields:
        return

    cur_jy, cur_jm, _ = today_jalali()
    eff_y = int(effective_year) if effective_year else cur_jy
    eff_m = int(effective_month) if effective_month else cur_jm
    eff_pid, _, _ = get_or_create_period_ym(eff_y, eff_m)

    sets = ", ".join(f"{k}=?" for k in fields)
    conn = connect()
    try:
        conn.execute(f"UPDATE units SET {sets} WHERE id=?", (*fields.values(), int(unit_id)))
        conn.commit()

        if "residents_count" in fields:
            new_res = max(0, int(fields["residents_count"] or 0))
            target_periods = conn.execute(
                """SELECT id FROM periods
                   WHERE (year > ?) OR (year = ? AND month >= ?)
                   ORDER BY year ASC, month ASC""",
                (eff_y, eff_y, eff_m),
            ).fetchall()

            for pr in target_periods:
                pid = pr["id"]
                _ensure_period_residents_snapshot(conn, pid)
                conn.execute(
                    """INSERT INTO unit_period_residents (unit_id, period_id, residents_count)
                       VALUES (?,?,?)
                       ON CONFLICT(unit_id, period_id) DO UPDATE SET
                       residents_count = excluded.residents_count""",
                    (int(unit_id), pid, new_res),
                )

                exp_rows = conn.execute(
                    """SELECT e.id, e.amount, e.allocation, e.single_unit_id, e.period_id, c.is_water, c.name
                       FROM expenses e
                       LEFT JOIN categories c ON c.id = e.category_id
                       WHERE e.period_id = ?""",
                    (pid,),
                ).fetchall()
                for er in exp_rows:
                    is_water = (
                        bool(er["is_water"])
                        or (er["allocation"] == "water")
                        or ("آب" in (er["name"] or ""))
                    )
                    if is_water and (er["allocation"] != "single"):
                        conn.execute("DELETE FROM expense_shares WHERE expense_id=?", (er["id"],))
                        new_shares = _compute_shares(
                            conn,
                            er["id"],
                            int(er["amount"]),
                            "water",
                            er["single_unit_id"],
                            is_water=True,
                            period_id=pid,
                        )
                        conn.executemany(
                            "INSERT INTO expense_shares (expense_id, unit_id, amount) VALUES (?,?,?)",
                            new_shares,
                        )

            conn.commit()
            recalculate_from_period(eff_pid, conn)
        elif "opening_balance" in fields or "is_active" in fields:
            recalculate_all_periods(conn)
    finally:
        conn.close()


def get_unit_history(unit_id: int, start_date: date = None, end_date: date = None):
    conn = connect()
    try:
        unit_row = conn.execute("SELECT * FROM units WHERE id=?", (int(unit_id),)).fetchone()
        if not unit_row:
            return None

        unit = dict(unit_row)
        opening_initial = int(unit.get("opening_balance") or 0)

        all_exp_rows = conn.execute(
            """SELECT e.id AS expense_id, e.title, e.date, e.amount AS total_expense_amount,
                      e.description, e.allocation, es.amount AS unit_share,
                      c.name AS category_name
               FROM expense_shares es
               JOIN expenses e ON e.id = es.expense_id
               LEFT JOIN categories c ON c.id = e.category_id
               WHERE es.unit_id = ?
               ORDER BY e.date ASC, e.id ASC""",
            (int(unit_id),),
        ).fetchall()

        all_pay_rows = conn.execute(
            """SELECT p.id AS payment_id, p.date, p.amount, p.description
               FROM payments p
               WHERE p.unit_id = ?
               ORDER BY p.date ASC, p.id ASC""",
            (int(unit_id),),
        ).fetchall()
    finally:
        conn.close()

    start_iso = start_date.isoformat() if start_date else None
    end_iso = end_date.isoformat() if end_date else None

    prior_charges = 0
    prior_payments = 0
    filtered_expenses = []
    filtered_payments = []
    ledger = []

    for r in all_exp_rows:
        d_str = r["date"]
        share_amt = int(r["unit_share"] or 0)
        if start_iso and d_str < start_iso:
            prior_charges += share_amt
            continue
        if end_iso and d_str > end_iso:
            continue
        item = dict(r)
        filtered_expenses.append(item)
        ledger.append(
            {
                "kind": "expense",
                "id": r["expense_id"],
                "date": d_str,
                "title": r["title"],
                "category_name": r["category_name"] or "عمومی",
                "allocation": r["allocation"] or "equal",
                "description": r["description"] or "",
                "total_expense_amount": int(r["total_expense_amount"] or 0),
                "amount": share_amt,
            }
        )

    for r in all_pay_rows:
        d_str = r["date"]
        pay_amt = int(r["amount"] or 0)
        if start_iso and d_str < start_iso:
            prior_payments += pay_amt
            continue
        if end_iso and d_str > end_iso:
            continue
        item = dict(r)
        filtered_payments.append(item)
        ledger.append(
            {
                "kind": "payment",
                "id": r["payment_id"],
                "date": d_str,
                "title": "پرداخت شارژ / بدهی",
                "category_name": "پرداخت",
                "allocation": "",
                "description": r["description"] or "",
                "total_expense_amount": pay_amt,
                "amount": pay_amt,
            }
        )

    ledger.sort(key=lambda x: (x["date"], 0 if x["kind"] == "expense" else 1, x["id"]))

    balance_before_range = opening_initial + prior_charges - prior_payments
    running = balance_before_range
    for entry in ledger:
        if entry["kind"] == "expense":
            running += entry["amount"]
        else:
            running -= entry["amount"]
        entry["running_balance"] = running

    period_charges = sum(int(x["unit_share"] or 0) for x in filtered_expenses)
    period_payments = sum(int(x["amount"] or 0) for x in filtered_payments)

    return {
        "unit": unit,
        "from_beginning": start_iso is None,
        "start_iso": start_iso,
        "end_iso": end_iso,
        "opening_initial": opening_initial,
        "balance_before_range": balance_before_range,
        "period_charges": period_charges,
        "period_payments": period_payments,
        "closing_balance": running,
        "expenses": filtered_expenses,
        "payments": filtered_payments,
        "ledger": ledger,
    }


def list_categories():
    conn = connect()
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM categories ORDER BY id").fetchall()]
    finally:
        conn.close()


def _is_water_expense(conn, category_id, allocation: str) -> bool:
    if allocation == "water":
        return True
    if category_id:
        row = conn.execute(
            "SELECT name, is_water FROM categories WHERE id=?", (int(category_id),)
        ).fetchone()
        if row:
            if int(row["is_water"] or 0) == 1:
                return True
            if "آب" in (row["name"] or ""):
                return True
    return False


def _get_units_for_period(conn, period_id=None):
    if period_id is not None:
        _ensure_period_residents_snapshot(conn, int(period_id))
        rows = conn.execute(
            """SELECT u.*, COALESCE(upr.residents_count, u.residents_count, 0) AS period_residents
               FROM units u
               LEFT JOIN unit_period_residents upr
                 ON upr.unit_id = u.id AND upr.period_id = ?
               WHERE u.is_active = 1
               ORDER BY u.number""",
            (int(period_id),),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT u.*, COALESCE(u.residents_count, 0) AS period_residents
               FROM units u
               WHERE u.is_active = 1
               ORDER BY u.number"""
        ).fetchall()
    return [dict(r) for r in rows]


def _compute_shares(
    conn,
    exp_id: int,
    amount: int,
    allocation: str,
    single_unit_id,
    is_water: bool = False,
    period_id=None,
):
    units = _get_units_for_period(conn, period_id)
    shares = []
    amt = int(amount)

    if not units:
        return shares

    if allocation == "single" and single_unit_id:
        shares = [(exp_id, int(single_unit_id), amt)]
    elif is_water or allocation == "water":
        occ = [u for u in units if int(u.get("period_residents") or 0) > 0]
        empty = [u for u in units if int(u.get("period_residents") or 0) <= 0]
        total_r = sum(int(u.get("period_residents") or 0) for u in occ)
        if occ and total_r > 0:
            allocated = 0
            for i, u in enumerate(occ):
                if i == len(occ) - 1:
                    share = amt - allocated
                else:
                    share = int(round(amt * int(u.get("period_residents") or 0) / total_r))
                    allocated += share
                shares.append((exp_id, u["id"], share))
            for u in empty:
                shares.append((exp_id, u["id"], 0))
        else:
            n = len(units)
            base = amt // n
            rem = amt - base * n
            for i, u in enumerate(units):
                shares.append((exp_id, u["id"], base + (rem if i == 0 else 0)))
    else:
        n = len(units)
        base = amt // n
        rem = amt - base * n
        for i, u in enumerate(units):
            shares.append((exp_id, u["id"], base + (rem if i == 0 else 0)))
    return shares


def add_expense(
    title,
    category_id,
    amount,
    d: date,
    description="",
    allocation="equal",
    single_unit_id=None,
    is_fixed_charge=0,
    invoice_src=None,
):
    period_id, _, _ = get_or_create_period(d)
    invoice_path = ""
    if invoice_src:
        invoice_path = save_media_file(invoice_src, "invoice")

    conn = connect()
    try:
        c = conn.cursor()
        is_water = _is_water_expense(conn, category_id, allocation)
        eff_alloc = "water" if is_water and allocation != "single" else allocation

        c.execute(
            """INSERT INTO expenses
               (title, category_id, amount, date, period_id, description,
                allocation, single_unit_id, is_fixed_charge, invoice_path)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                title,
                category_id,
                int(amount),
                d.isoformat(),
                period_id,
                description,
                eff_alloc,
                single_unit_id,
                is_fixed_charge,
                invoice_path,
            ),
        )
        exp_id = c.lastrowid
        shares = _compute_shares(
            conn,
            exp_id,
            int(amount),
            eff_alloc,
            single_unit_id,
            is_water=is_water,
            period_id=period_id,
        )
        c.executemany(
            "INSERT INTO expense_shares (expense_id, unit_id, amount) VALUES (?,?,?)",
            shares,
        )
        conn.commit()
        recalculate_from_period(period_id, conn)
        return exp_id
    finally:
        conn.close()


def get_expense(exp_id: int):
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM expenses WHERE id=?", (int(exp_id),)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def update_expense(
    exp_id: int,
    title: str,
    category_id: int,
    amount: int,
    d: date,
    description: str = "",
    allocation: str = "equal",
    single_unit_id=None,
    invoice_src=None,
    remove_invoice: bool = False,
):
    old = get_expense(exp_id)
    if not old:
        raise ValueError("هزینه مورد نظر یافت نشد")

    old_period_id = old["period_id"]
    new_period_id, _, _ = get_or_create_period(d)

    old_inv = old.get("invoice_path") or ""
    invoice_path = old_inv
    if remove_invoice:
        if old_inv:
            delete_media_file(old_inv)
        invoice_path = ""
    if invoice_src:
        new_saved = save_media_file(invoice_src, "invoice")
        if old_inv and old_inv != new_saved:
            delete_media_file(old_inv)
        invoice_path = new_saved

    conn = connect()
    try:
        c = conn.cursor()
        is_water = _is_water_expense(conn, category_id, allocation)
        eff_alloc = "water" if is_water and allocation != "single" else allocation

        c.execute(
            """UPDATE expenses
               SET title=?, category_id=?, amount=?, date=?, period_id=?,
                   description=?, allocation=?, single_unit_id=?, invoice_path=?
               WHERE id=?""",
            (
                title,
                int(category_id),
                int(amount),
                d.isoformat(),
                new_period_id,
                description,
                eff_alloc,
                single_unit_id,
                invoice_path,
                int(exp_id),
            ),
        )
        c.execute("DELETE FROM expense_shares WHERE expense_id=?", (int(exp_id),))
        shares = _compute_shares(
            conn,
            int(exp_id),
            int(amount),
            eff_alloc,
            single_unit_id,
            is_water=is_water,
            period_id=new_period_id,
        )
        c.executemany(
            "INSERT INTO expense_shares (expense_id, unit_id, amount) VALUES (?,?,?)",
            shares,
        )
        conn.commit()
        start_pids = [pid for pid in (old_period_id, new_period_id) if pid]
        if start_pids:
            recalculate_from_period(min(start_pids), conn)
        conn.commit()
        try:
            conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except Exception:
            pass
    finally:
        conn.close()


def delete_expense(exp_id: int):
    old = get_expense(exp_id)
    if not old:
        return
    old_period_id = old["period_id"]
    old_inv = old.get("invoice_path") or ""
    conn = connect()
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("DELETE FROM expense_shares WHERE expense_id=?", (int(exp_id),))
        conn.execute("DELETE FROM expenses WHERE id=?", (int(exp_id),))
        conn.commit()
        if old_inv:
            delete_media_file(old_inv)
        if old_period_id:
            recalculate_from_period(old_period_id, conn)
        else:
            recalculate_all_periods(conn)
        conn.commit()
        try:
            conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except Exception:
            pass
    finally:
        conn.close()


def add_fixed_charge_per_unit(title, per_unit_amount, d: date, description=""):
    units = list_units(active_only=True)
    n = len(units) or 1
    total = int(per_unit_amount) * n
    conn = connect()
    try:
        cat = conn.execute("SELECT id FROM categories WHERE is_fixed_charge=1 LIMIT 1").fetchone()
        if not cat:
            conn.execute(
                "INSERT INTO categories (name, is_fixed_charge) VALUES ('شارژ ثابت', 1)"
            )
            conn.commit()
            cat = conn.execute(
                "SELECT id FROM categories WHERE is_fixed_charge=1 LIMIT 1"
            ).fetchone()
        cat_id = cat["id"]
    finally:
        conn.close()

    return add_expense(
        title=title,
        category_id=cat_id,
        amount=total,
        d=d,
        description=description or f"هر واحد: {int(per_unit_amount):,}",
        allocation="equal",
        is_fixed_charge=1,
    )


def add_payment(unit_id, amount, d: date, description="", receipt_src=None):
    period_id, _, _ = get_or_create_period(d)
    receipt_path = ""
    if receipt_src:
        receipt_path = save_media_file(receipt_src, "receipt")
    conn = connect()
    try:
        cur = conn.execute(
            """INSERT INTO payments (unit_id, amount, date, period_id, description, receipt_path)
               VALUES (?,?,?,?,?,?)""",
            (int(unit_id), int(amount), d.isoformat(), period_id, description, receipt_path),
        )
        new_id = cur.lastrowid
        conn.commit()
        recalculate_from_period(period_id, conn)
        conn.commit()
        try:
            conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except Exception:
            pass
        return new_id
    finally:
        conn.close()


def get_payment(pay_id: int):
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM payments WHERE id=?", (int(pay_id),)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def update_payment(
    pay_id: int,
    unit_id: int,
    amount: int,
    d: date,
    description: str = "",
    receipt_src=None,
    remove_receipt: bool = False,
):
    old = get_payment(pay_id)
    if not old:
        raise ValueError("پرداخت مورد نظر یافت نشد")

    old_period_id = old["period_id"]
    new_period_id, _, _ = get_or_create_period(d)

    old_rcpt = old.get("receipt_path") or ""
    receipt_path = old_rcpt
    if remove_receipt:
        if old_rcpt:
            delete_media_file(old_rcpt)
        receipt_path = ""
    if receipt_src:
        new_saved = save_media_file(receipt_src, "receipt")
        if old_rcpt and old_rcpt != new_saved:
            delete_media_file(old_rcpt)
        receipt_path = new_saved

    conn = connect()
    try:
        conn.execute(
            """UPDATE payments
               SET unit_id=?, amount=?, date=?, period_id=?, description=?, receipt_path=?
               WHERE id=?""",
            (
                int(unit_id),
                int(amount),
                d.isoformat(),
                new_period_id,
                description,
                receipt_path,
                int(pay_id),
            ),
        )
        conn.commit()
        start_pids = [pid for pid in (old_period_id, new_period_id) if pid]
        if start_pids:
            recalculate_from_period(min(start_pids), conn)
    finally:
        conn.close()


def delete_payment(pay_id: int):
    old = get_payment(pay_id)
    if not old:
        return
    old_period_id = old["period_id"]
    old_rcpt = old.get("receipt_path") or ""
    conn = connect()
    try:
        conn.execute("DELETE FROM payments WHERE id=?", (int(pay_id),))
        conn.commit()
        if old_rcpt:
            delete_media_file(old_rcpt)
        if old_period_id:
            recalculate_from_period(old_period_id, conn)
        else:
            recalculate_all_periods(conn)
    finally:
        conn.close()


def recalculate_from_period(start_period_id, conn=None):
    own = conn is None
    if own:
        conn = connect()
    try:
        c = conn.cursor()
        start_p = c.execute("SELECT * FROM periods WHERE id=?", (start_period_id,)).fetchone()
        if not start_p:
            return

        later_periods = c.execute(
            """SELECT id FROM periods
               WHERE (year > ?) OR (year = ? AND month >= ?)
               ORDER BY year ASC, month ASC""",
            (start_p["year"], start_p["year"], start_p["month"]),
        ).fetchall()

        for lp in later_periods:
            recalculate_period(lp["id"], conn)
    finally:
        if own:
            conn.close()


def recalculate_all_periods(conn=None):
    own = conn is None
    if own:
        conn = connect()
    try:
        all_p = conn.execute("SELECT id FROM periods ORDER BY year ASC, month ASC").fetchall()
        for p in all_p:
            recalculate_period(p["id"], conn)
    finally:
        if own:
            conn.close()


def recalculate_period(period_id, conn=None):
    own = conn is None
    if own:
        conn = connect()
    try:
        c = conn.cursor()
        period = c.execute("SELECT * FROM periods WHERE id=?", (period_id,)).fetchone()
        if not period:
            return
        _ensure_period_residents_snapshot(conn, period_id)
        prev = c.execute(
            """SELECT * FROM periods WHERE (year < ?) OR (year=? AND month < ?)
               ORDER BY year DESC, month DESC LIMIT 1""",
            (period["year"], period["year"], period["month"]),
        ).fetchone()
        units = c.execute("SELECT * FROM units WHERE is_active=1").fetchall()
        for u in units:
            if prev:
                pb = c.execute(
                    "SELECT closing_balance FROM balances WHERE unit_id=? AND period_id=?",
                    (u["id"], prev["id"]),
                ).fetchone()
                previous = int(pb["closing_balance"]) if pb else int(u["opening_balance"] or 0)
            else:
                previous = int(u["opening_balance"] or 0)

            charges = c.execute(
                """SELECT COALESCE(SUM(amount),0) AS s FROM expense_shares
                   WHERE unit_id=? AND expense_id IN
                   (SELECT id FROM expenses WHERE period_id=?)""",
                (u["id"], period_id),
            ).fetchone()["s"]
            pays = c.execute(
                "SELECT COALESCE(SUM(amount),0) AS s FROM payments WHERE unit_id=? AND period_id=?",
                (u["id"], period_id),
            ).fetchone()["s"]
            closing = previous + int(charges or 0) - int(pays or 0)
            c.execute(
                """INSERT INTO balances
                   (unit_id, period_id, previous_balance, total_charges, total_payments, closing_balance)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(unit_id, period_id) DO UPDATE SET
                   previous_balance=excluded.previous_balance,
                   total_charges=excluded.total_charges,
                   total_payments=excluded.total_payments,
                   closing_balance=excluded.closing_balance""",
                (u["id"], period_id, previous, int(charges or 0), int(pays or 0), closing),
            )
        conn.commit()
    finally:
        if own:
            conn.close()


def list_expenses(limit=100):
    conn = connect()
    try:
        rows = conn.execute(
            """SELECT e.*, c.name AS category_name
               FROM expenses e
               LEFT JOIN categories c ON c.id=e.category_id
               ORDER BY e.date DESC, e.id DESC LIMIT ?""",
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_payments(limit=100):
    conn = connect()
    try:
        rows = conn.execute(
            """SELECT p.*, u.number AS unit_number
               FROM payments p JOIN units u ON u.id=p.unit_id
               ORDER BY p.date DESC, p.id DESC LIMIT ?""",
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_documents():
    conn = connect()
    try:
        invoices = [
            dict(r)
            for r in conn.execute(
                """SELECT e.id, e.title, e.date, e.amount, e.invoice_path
                   FROM expenses e
                   WHERE e.invoice_path IS NOT NULL AND e.invoice_path != ''
                   ORDER BY e.date DESC, e.id DESC"""
            ).fetchall()
        ]
        receipts = [
            dict(r)
            for r in conn.execute(
                """SELECT p.id, p.date, p.amount, p.receipt_path, u.number AS unit_number
                   FROM payments p JOIN units u ON u.id=p.unit_id
                   WHERE p.receipt_path IS NOT NULL AND p.receipt_path != ''
                   ORDER BY p.date DESC, p.id DESC"""
            ).fetchall()
        ]
        return invoices, receipts
    finally:
        conn.close()


def update_document_image(kind: str, item_id: int, new_src_path: str = None, remove: bool = False):
    if kind == "invoice":
        exp = get_expense(item_id)
        if not exp:
            raise ValueError("هزینه یافت نشد")
        old_path = exp.get("invoice_path") or ""
        final_path = old_path
        if remove:
            if old_path:
                delete_media_file(old_path)
            final_path = ""
        elif new_src_path:
            saved = save_media_file(new_src_path, "invoice")
            if old_path and old_path != saved:
                delete_media_file(old_path)
            final_path = saved
        conn = connect()
        try:
            conn.execute("UPDATE expenses SET invoice_path=? WHERE id=?", (final_path, int(item_id)))
            conn.commit()
        finally:
            conn.close()
    elif kind == "receipt":
        pay = get_payment(item_id)
        if not pay:
            raise ValueError("پرداخت یافت نشد")
        old_path = pay.get("receipt_path") or ""
        final_path = old_path
        if remove:
            if old_path:
                delete_media_file(old_path)
            final_path = ""
        elif new_src_path:
            saved = save_media_file(new_src_path, "receipt")
            if old_path and old_path != saved:
                delete_media_file(old_path)
            final_path = saved
        conn = connect()
        try:
            conn.execute("UPDATE payments SET receipt_path=? WHERE id=?", (final_path, int(item_id)))
            conn.commit()
        finally:
            conn.close()


def get_report(year, month):
    conn = connect()
    try:
        period = conn.execute(
            "SELECT * FROM periods WHERE year=? AND month=?", (int(year), int(month))
        ).fetchone()
        if not period:
            return None, [], [], []

        recalculate_all_periods(conn)
        rows = conn.execute(
            """SELECT b.*, u.number AS unit_number, u.owner_name, u.tenant_name,
                      COALESCE(upr.residents_count, u.residents_count, 0) AS residents_count
               FROM balances b
               JOIN units u ON u.id=b.unit_id
               LEFT JOIN unit_period_residents upr
                 ON upr.unit_id = u.id AND upr.period_id = b.period_id
               WHERE b.period_id=?
               ORDER BY u.number""",
            (period["id"],),
        ).fetchall()

        month_expenses = conn.execute(
            """SELECT e.*, c.name AS category_name
               FROM expenses e
               LEFT JOIN categories c ON c.id=e.category_id
               WHERE e.period_id=?
               ORDER BY e.date ASC, e.id ASC""",
            (period["id"],),
        ).fetchall()

        shares_rows = conn.execute(
            """SELECT es.expense_id, es.unit_id, es.amount, u.number AS unit_number
               FROM expense_shares es
               JOIN units u ON u.id=es.unit_id
               WHERE es.expense_id IN (SELECT id FROM expenses WHERE period_id=?)
               ORDER BY u.number""",
            (period["id"],),
        ).fetchall()

        shares_by_exp = {}
        for s in shares_rows:
            shares_by_exp.setdefault(s["expense_id"], []).append(dict(s))

        exp_list = []
        for e in month_expenses:
            d_exp = dict(e)
            d_exp["shares"] = shares_by_exp.get(e["id"], [])
            exp_list.append(d_exp)

        month_payments = conn.execute(
            """SELECT p.*, u.number AS unit_number, u.owner_name
               FROM payments p
               JOIN units u ON u.id=p.unit_id
               WHERE p.period_id=?
               ORDER BY p.date ASC, p.id ASC""",
            (period["id"],),
        ).fetchall()

        return (
            dict(period),
            [dict(r) for r in rows],
            exp_list,
            [dict(p) for p in month_payments],
        )
    finally:
        conn.close()


def get_comprehensive_annual_report(year: int):
    """گزارش جامع سالانه شامل وضعیت ماه به ماه (۱۲ ماه سال شمسی) + خلاصه تفکیکی هر واحد"""
    y = int(year)
    conn = connect()
    try:
        recalculate_all_periods(conn)
        units = [dict(r) for r in conn.execute("SELECT * FROM units ORDER BY number").fetchall()]
        periods = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM periods WHERE year=? ORDER BY month ASC", (y,)
            ).fetchall()
        ]
        period_map = {int(p["month"]): p for p in periods}

        months_data = []
        annual_total_expenses = 0
        annual_total_payments = 0
        annual_expense_count = 0
        annual_payment_count = 0

        for m in range(1, 13):
            p = period_map.get(m)
            if p:
                pid = p["id"]
                exps = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT e.*, c.name AS category_name
                           FROM expenses e
                           LEFT JOIN categories c ON c.id = e.category_id
                           WHERE e.period_id = ?
                           ORDER BY e.date ASC, e.id ASC""",
                        (pid,),
                    ).fetchall()
                ]
                pays = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT p.*, u.number AS unit_number, u.owner_name
                           FROM payments p
                           JOIN units u ON u.id = p.unit_id
                           WHERE p.period_id = ?
                           ORDER BY p.date ASC, p.id ASC""",
                        (pid,),
                    ).fetchall()
                ]
                bals = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT b.*, u.number AS unit_number, u.owner_name
                           FROM balances b
                           JOIN units u ON u.id = b.unit_id
                           WHERE b.period_id = ?
                           ORDER BY u.number ASC""",
                        (pid,),
                    ).fetchall()
                ]
                m_exp_sum = sum(int(e.get("amount") or 0) for e in exps)
                m_pay_sum = sum(int(p_row.get("amount") or 0) for p_row in pays)
                m_prev_sum = sum(int(b.get("previous_balance") or 0) for b in bals)
                m_chg_sum = sum(int(b.get("total_charges") or 0) for b in bals)
                m_close_sum = sum(int(b.get("closing_balance") or 0) for b in bals)
            else:
                exps = []
                pays = []
                bals = []
                m_exp_sum = 0
                m_pay_sum = 0
                m_prev_sum = 0
                m_chg_sum = 0
                m_close_sum = 0

            annual_total_expenses += m_exp_sum
            annual_total_payments += m_pay_sum
            annual_expense_count += len(exps)
            annual_payment_count += len(pays)

            months_data.append(
                {
                    "year": y,
                    "month": m,
                    "has_data": bool(p),
                    "expenses": exps,
                    "payments": pays,
                    "balances": bals,
                    "expense_count": len(exps),
                    "payment_count": len(pays),
                    "total_expenses": m_exp_sum,
                    "total_payments": m_pay_sum,
                    "net_flow": m_exp_sum - m_pay_sum,
                    "sum_previous_balance": m_prev_sum,
                    "sum_charges": m_chg_sum,
                    "sum_closing_balance": m_close_sum,
                }
            )
    finally:
        conn.close()

    return {
        "year": y,
        "units": units,
        "months": months_data,
        "annual_total_expenses": annual_total_expenses,
        "annual_total_payments": annual_total_payments,
        "annual_net_flow": annual_total_expenses - annual_total_payments,
        "annual_expense_count": annual_expense_count,
        "annual_payment_count": annual_payment_count,
    }


def fund_status():
    conn = connect()
    try:
        f_row = conn.execute("SELECT * FROM fund WHERE id=1").fetchone()
        fund = dict(f_row) if f_row else {"id": 1, "name": "صندوق ساختمان", "opening_balance": 0, "notes": ""}
        payments = conn.execute("SELECT COALESCE(SUM(amount),0) AS s FROM payments").fetchone()["s"]
        expenses = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS s FROM expenses WHERE is_fixed_charge=0"
        ).fetchone()["s"]
        current = int(fund.get("opening_balance") or 0) + int(payments or 0) - int(expenses or 0)
        return fund, int(payments or 0), int(expenses or 0), current
    finally:
        conn.close()


def set_fund_opening(amount, name=None, notes=None):
    conn = connect()
    try:
        if name is not None:
            conn.execute(
                "UPDATE fund SET opening_balance=?, name=?, notes=? WHERE id=1",
                (int(amount), name, notes or ""),
            )
        else:
            conn.execute("UPDATE fund SET opening_balance=? WHERE id=1", (int(amount),))
        conn.commit()
    finally:
        conn.close()


def dashboard_stats():
    conn = connect()
    try:
        units = conn.execute("SELECT COUNT(*) AS c FROM units WHERE is_active=1").fetchone()["c"]
        expenses = conn.execute("SELECT COALESCE(SUM(amount),0) AS s FROM expenses").fetchone()["s"]
        payments = conn.execute("SELECT COALESCE(SUM(amount),0) AS s FROM payments").fetchone()["s"]
    finally:
        conn.close()
    _, _, _, fund_cur = fund_status()
    return int(units or 0), int(expenses or 0), int(payments or 0), fund_cur


def _build_backup_dict():
    conn = connect()
    try:
        f_row = conn.execute("SELECT * FROM fund WHERE id=1").fetchone()
        return {
            "exported_at": datetime.now().isoformat(),
            "app": "مدیریت ساختمان یاس — موبایل",
            "units": [dict(r) for r in conn.execute("SELECT * FROM units").fetchall()],
            "categories": [dict(r) for r in conn.execute("SELECT * FROM categories").fetchall()],
            "periods": [dict(r) for r in conn.execute("SELECT * FROM periods").fetchall()],
            "unit_period_residents": [
                dict(r) for r in conn.execute("SELECT * FROM unit_period_residents").fetchall()
            ],
            "expenses": [dict(r) for r in conn.execute("SELECT * FROM expenses").fetchall()],
            "shares": [dict(r) for r in conn.execute("SELECT * FROM expense_shares").fetchall()],
            "payments": [dict(r) for r in conn.execute("SELECT * FROM payments").fetchall()],
            "balances": [dict(r) for r in conn.execute("SELECT * FROM balances").fetchall()],
            "fund": dict(f_row) if f_row else {"id": 1, "name": "صندوق ساختمان", "opening_balance": 0, "notes": ""},
        }
    finally:
        conn.close()


def backup_zip_name():
    now = datetime.now()
    jy, jm, jd = gregorian_to_jalali(now.year, now.month, now.day)
    return f"backup_yas_{jy:04d}-{jm:02d}-{jd:02d}_{now.strftime('%H%M%S')}.zip"


def prune_backups(keep=MAX_BACKUPS):
    d = get_backups_dir()
    files = sorted(d.glob("backup_yas_*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for old in files[keep:]:
        try:
            old.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def export_backup_zip() -> Path:
    data = json.dumps(_build_backup_dict(), ensure_ascii=False, indent=2).encode("utf-8")
    name = backup_zip_name()
    path = get_backups_dir() / name
    tmp = path.with_suffix(".zip.tmp")
    media_root = get_media_dir()

    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("data.json", data)
        if media_root.exists():
            for f in media_root.rglob("*"):
                if f.is_file():
                    arc = Path("media") / f.relative_to(media_root)
                    zf.write(f, arcname=arc.as_posix())
    tmp.replace(path)
    prune_backups()
    return path


def copy_to_downloads_folder(src_path: Path, subfolder: str) -> Path:
    dl_dir = get_downloads_dir()
    sub_dir = dl_dir / subfolder
    try:
        sub_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        sub_dir = get_data_dir() / subfolder
        sub_dir.mkdir(parents=True, exist_ok=True)
    dest = sub_dir / src_path.name
    if dest.resolve() != src_path.resolve():
        shutil.copy2(src_path, dest)
    return dest


def copy_file_to_downloads(src_path: Path, subfolder: str = "گزارش ساختمان/بکاپ") -> Path:
    return copy_to_downloads_folder(src_path, subfolder)


def copy_report_to_downloads(src_path: Path, subfolder: str = "گزارش ساختمان/گزارش") -> Path:
    return copy_to_downloads_folder(src_path, subfolder)


def import_backup_zip(zip_path: str) -> int:
    zpath = Path(zip_path)
    if not zpath.is_file():
        raise FileNotFoundError("فایل بکاپ یافت نشد")

    media_root = get_media_dir()
    restored = 0

    with zipfile.ZipFile(zpath, "r") as zf:
        names = zf.namelist()
        json_name = (
            "data.json"
            if "data.json" in names
            else next(
                (
                    n
                    for n in names
                    if n.endswith("data.json")
                    or (n.count("/") <= 1 and n.endswith(".json") and not n.startswith("media/"))
                ),
                None,
            )
        )
        if not json_name:
            raise ValueError("داخل بکاپ data.json نیست")
        data = json.loads(zf.read(json_name).decode("utf-8"))

        for name in names:
            if name.endswith("/"):
                continue
            rel = None
            if name.startswith("media/"):
                rel = name[len("media/") :]
            elif name.startswith("invoices/") or name.startswith("receipts/"):
                rel = name
            if not rel or ".." in rel:
                continue
            rel = rel.replace(chr(92), "/").lstrip("/")
            dest = media_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(name) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
            restored += 1

    conn = connect()
    try:
        c = conn.cursor()
        for table in (
            "unit_period_residents",
            "expense_shares",
            "payments",
            "balances",
            "expenses",
            "periods",
            "units",
        ):
            c.execute(f"DELETE FROM {table}")

        units_list = data.get("units", [])
        for u in units_list:
            c.execute(
                """INSERT OR REPLACE INTO units
                   (id, number, owner_name, tenant_name, phone, residents_count,
                    opening_balance, notes, is_active)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    u.get("id"),
                    u["number"],
                    u.get("owner_name", ""),
                    u.get("tenant_name", ""),
                    u.get("phone", ""),
                    u.get("residents_count", 0),
                    u.get("opening_balance", 0),
                    u.get("notes", ""),
                    u.get("is_active", 1),
                ),
            )
        if units_list:
            c.execute(
                "INSERT OR REPLACE INTO app_config (key, value) VALUES ('unit_count_locked', '1')"
            )
            c.execute(
                "INSERT OR REPLACE INTO app_config (key, value) VALUES ('locked_unit_count', ?)",
                (str(len(units_list)),),
            )
        if data.get("fund"):
            f = data["fund"]
            c.execute(
                "UPDATE fund SET name=?, opening_balance=?, notes=? WHERE id=1",
                (f.get("name", "صندوق"), f.get("opening_balance", 0), f.get("notes", "")),
            )
        for p in data.get("periods", []):
            c.execute(
                "INSERT OR IGNORE INTO periods (id, year, month) VALUES (?,?,?)",
                (p.get("id"), p["year"], p["month"]),
            )
        if data.get("unit_period_residents"):
            for upr in data["unit_period_residents"]:
                c.execute(
                    """INSERT OR REPLACE INTO unit_period_residents (unit_id, period_id, residents_count)
                       VALUES (?,?,?)""",
                    (upr["unit_id"], upr["period_id"], upr["residents_count"]),
                )
        else:
            c.execute(
                """INSERT OR IGNORE INTO unit_period_residents (unit_id, period_id, residents_count)
                   SELECT u.id, p.id, COALESCE(u.residents_count, 0) FROM units u CROSS JOIN periods p"""
            )

        for e in data.get("expenses", []):
            inv = (e.get("invoice_path") or "").strip()
            if inv and not (media_root / inv).is_file():
                inv = ""
            c.execute(
                """INSERT OR REPLACE INTO expenses
                   (id, title, category_id, amount, date, period_id, description,
                    allocation, single_unit_id, is_fixed_charge, invoice_path)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    e.get("id"),
                    e["title"],
                    e.get("category_id"),
                    e["amount"],
                    e["date"],
                    e.get("period_id"),
                    e.get("description", ""),
                    e.get("allocation", "equal"),
                    e.get("single_unit_id"),
                    e.get("is_fixed_charge", 0),
                    inv,
                ),
            )
        for s in data.get("shares", []):
            c.execute(
                "INSERT INTO expense_shares (expense_id, unit_id, amount) VALUES (?,?,?)",
                (s["expense_id"], s["unit_id"], s["amount"]),
            )
        for p in data.get("payments", []):
            rcpt = (p.get("receipt_path") or "").strip()
            if rcpt and not (media_root / rcpt).is_file():
                rcpt = ""
            c.execute(
                """INSERT OR REPLACE INTO payments
                   (id, unit_id, amount, date, period_id, description, receipt_path)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    p.get("id"),
                    p["unit_id"],
                    p["amount"],
                    p["date"],
                    p.get("period_id"),
                    p.get("description", ""),
                    rcpt,
                ),
            )
        for b in data.get("balances", []):
            c.execute(
                """INSERT OR REPLACE INTO balances
                   (unit_id, period_id, previous_balance, total_charges, total_payments, closing_balance)
                   VALUES (?,?,?,?,?,?)""",
                (
                    b["unit_id"],
                    b["period_id"],
                    b["previous_balance"],
                    b["total_charges"],
                    b["total_payments"],
                    b["closing_balance"],
                ),
            )
        conn.commit()
        recalculate_all_periods(conn)
    finally:
        conn.close()
    return restored


def list_saved_backups(limit=MAX_BACKUPS):
    d = get_backups_dir()
    files = sorted(d.glob("backup_yas_*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for f in files[:limit]:
        st = f.stat()
        out.append(
            {
                "name": f.name,
                "path": str(f),
                "size": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime),
            }
        )
    return out


def delete_backup_zip(backup_path: str) -> bool:
    if not backup_path:
        return False
    backups_root = get_backups_dir().resolve()
    target = Path(backup_path).resolve()
    if target.parent != backups_root:
        raise ValueError("مسیر فایل بکاپ معتبر نیست")
    if not target.is_file():
        return False
    target.unlink()
    return True


def delete_all_backups() -> int:
    backups_root = get_backups_dir()
    removed = 0
    if not backups_root.exists():
        return 0
    for f in backups_root.glob("backup_yas_*.zip"):
        if f.is_file():
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def get_period_residents_list(d: date):
    period_id, jy, jm = get_or_create_period(d)
    conn = connect()
    try:
        rows = _get_units_for_period(conn, period_id)
        return period_id, jy, jm, rows
    finally:
        conn.close()


def update_period_residents_batch(d: date, unit_res_map: dict, target_year: int = None, target_month: int = None):
    if target_year is not None and target_month is not None:
        period_id, jy, jm = get_or_create_period_ym(int(target_year), int(target_month))
    else:
        period_id, jy, jm = get_or_create_period(d)

    # Ensure any earlier periods already have their own snapshot before modifying this period
    conn = connect()
    try:
        earlier_periods = conn.execute(
            """SELECT id FROM periods
               WHERE (year < ?) OR (year = ? AND month < ?)
               ORDER BY year ASC, month ASC""",
            (jy, jy, jm),
        ).fetchall()
        for ep in earlier_periods:
            _ensure_period_residents_snapshot(conn, ep["id"])

        _ensure_period_residents_snapshot(conn, period_id)
        for uid, cnt in unit_res_map.items():
            val = max(0, int(cnt or 0))
            conn.execute(
                """INSERT INTO unit_period_residents (unit_id, period_id, residents_count)
                   VALUES (?,?,?)
                   ON CONFLICT(unit_id, period_id) DO UPDATE SET
                   residents_count = excluded.residents_count""",
                (int(uid), period_id, val),
            )

        # Propagate new headcount to later periods (>= jy, jm) while keeping earlier periods (< jy, jm) untouched
        later_periods = conn.execute(
            """SELECT id FROM periods
               WHERE (year > ?) OR (year = ? AND month > ?)
               ORDER BY year ASC, month ASC""",
            (jy, jy, jm),
        ).fetchall()
        for lp in later_periods:
            lpid = lp["id"]
            _ensure_period_residents_snapshot(conn, lpid)
            for uid, cnt in unit_res_map.items():
                val = max(0, int(cnt or 0))
                conn.execute(
                    """INSERT INTO unit_period_residents (unit_id, period_id, residents_count)
                       VALUES (?,?,?)
                       ON CONFLICT(unit_id, period_id) DO UPDATE SET
                       residents_count = excluded.residents_count""",
                    (int(uid), lpid, val),
                )

        # Update current reference residents_count on units only if editing current or latest period
        cur_jy, cur_jm, _ = today_jalali()
        if (jy, jm) >= (cur_jy, cur_jm):
            for uid, cnt in unit_res_map.items():
                val = max(0, int(cnt or 0))
                conn.execute("UPDATE units SET residents_count=? WHERE id=?", (val, int(uid)))

        target_and_later = conn.execute(
            """SELECT id FROM periods
               WHERE (year > ?) OR (year = ? AND month >= ?)
               ORDER BY year ASC, month ASC""",
            (jy, jy, jm),
        ).fetchall()
        for tp in target_and_later:
            tpid = tp["id"]
            exp_rows = conn.execute(
                """SELECT e.id, e.amount, e.allocation, e.single_unit_id, c.is_water, c.name
                   FROM expenses e
                   LEFT JOIN categories c ON c.id = e.category_id
                   WHERE e.period_id = ?""",
                (tpid,),
            ).fetchall()
            for er in exp_rows:
                is_water = (
                    bool(er["is_water"])
                    or (er["allocation"] == "water")
                    or ("آب" in (er["name"] or ""))
                )
                if is_water and (er["allocation"] != "single"):
                    conn.execute("DELETE FROM expense_shares WHERE expense_id=?", (er["id"],))
                    new_shares = _compute_shares(
                        conn,
                        er["id"],
                        int(er["amount"]),
                        "water",
                        er["single_unit_id"],
                        is_water=True,
                        period_id=tpid,
                    )
                    conn.executemany(
                        "INSERT INTO expense_shares (expense_id, unit_id, amount) VALUES (?,?,?)",
                        new_shares,
                    )
        conn.commit()
        # Recalculate starting from this month forward (never earlier months)
        recalculate_from_period(period_id, conn)
    finally:
        conn.close()
