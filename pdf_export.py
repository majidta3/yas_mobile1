"""تولید فایل PDF واقعی با پشتیبانی از متن فارسی (ReportLab + arabic_reshaper + python-bidi)"""
from datetime import date, datetime
from pathlib import Path
from typing import Optional

try:
    from jalali_utils import MONTH_NAMES, gregorian_to_jalali
except ImportError:
    from .jalali_utils import MONTH_NAMES, gregorian_to_jalali


def _shape_fa(text: str) -> str:
    s = str(text or "")
    if not s:
        return ""
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(s))
    except Exception:
        return s


def _find_font() -> Optional[str]:
    here = Path(__file__).resolve().parent
    candidates = [
        here / "Vazirmatn-Regular.ttf",
        here / "assets" / "Vazirmatn-Regular.ttf",
        Path("/system/fonts/NotoNaskhArabic-Regular.ttf"),
        Path("/system/fonts/NotoSansArabic-Regular.ttf"),
        Path("/system/fonts/DroidSansArabic.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("C:/Windows/Fonts/tahoma.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
    ]
    for p in candidates:
        try:
            if p.is_file():
                return str(p)
        except Exception:
            pass
    return None


def _fmt_num(val) -> str:
    try:
        v = int(val)
        return f"-{abs(v):,}" if v < 0 else f"{v:,}"
    except Exception:
        return str(val)


def _fmt_bal(val) -> str:
    try:
        v = int(val)
    except Exception:
        return str(val)
    if v > 0:
        return f"{_fmt_num(v)} (بدهکار)"
    if v < 0:
        return f"{_fmt_num(abs(v))} (بستانکار)"
    return "0 (تسویه)"


def _iso_to_j(iso_str: str) -> str:
    try:
        d = date.fromisoformat(str(iso_str))
        jy, jm, jd = gregorian_to_jalali(d.year, d.month, d.day)
        return f"{jy:04d}/{jm:02d}/{jd:02d}"
    except Exception:
        return str(iso_str or "")




def _calc_water_by_unit_from_expenses(expenses: list) -> dict:
    """جمع سهم هزینه آب (بر اساس دسته آب یا تخصیص water) به تفکیک unit_id"""
    water_map = {}
    for e in expenses or []:
        cat_name = str(e.get("category_name") or "")
        alloc = str(e.get("allocation") or "")
        if alloc == "water" or "آب" in cat_name:
            for s in e.get("shares") or []:
                uid = s.get("unit_id")
                if uid is not None:
                    water_map[int(uid)] = water_map.get(int(uid), 0) + int(s.get("amount") or 0)
    return water_map


def _calc_unit_water_from_history(hist: dict) -> int:
    total = 0
    for ex in hist.get("expenses") or []:
        cat_name = str(ex.get("category_name") or "")
        alloc = str(ex.get("allocation") or "")
        if alloc == "water" or "آب" in cat_name:
            total += int(ex.get("unit_share") or 0)
    return total


def _setup_styles():
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    font_path = _find_font()
    font_name = "Helvetica"
    has_unicode = False
    if font_path:
        try:
            pdfmetrics.registerFont(TTFont("YasUnicode", font_path))
            font_name = "YasUnicode"
            has_unicode = True
        except Exception:
            font_name = "Helvetica"
            has_unicode = False

    styles = getSampleStyleSheet()
    title_st = ParagraphStyle(
        "YasTitle", parent=styles["Heading1"], fontName=font_name, fontSize=14, alignment=1, spaceAfter=6
    )
    meta_st = ParagraphStyle(
        "YasMeta", parent=styles["Normal"], fontName=font_name, fontSize=9.5, alignment=1, spaceAfter=12
    )
    sec_st = ParagraphStyle(
        "YasSec",
        parent=styles["Heading2"],
        fontName=font_name,
        fontSize=11.5,
        alignment=2 if has_unicode else 0,
        spaceBefore=10,
        spaceAfter=6,
    )
    cell_st = ParagraphStyle(
        "YasCell",
        parent=styles["Normal"],
        fontName=font_name,
        fontSize=8,
        alignment=1,
        leading=10.5,
    )
    return font_name, has_unicode, title_st, meta_st, sec_st, cell_st


def _p_cell(text: str, cell_st, has_uni: bool):
    from reportlab.platypus import Paragraph
    raw = str(text or "—")
    if not has_uni:
        return Paragraph(raw, cell_st)
    # Shape line by line so multi-line descriptions wrap cleanly in RTL
    lines = [_shape_fa(line) for line in raw.splitlines() if line.strip()] or [_shape_fa("—")]
    return Paragraph("<br/>".join(lines), cell_st)


def _base_table_style(font_name: str, header_hex: str = "#2b6cb0"):
    from reportlab.lib import colors
    from reportlab.platypus import TableStyle

    return TableStyle(
        [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(header_hex)),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, -1), font_name),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7fafc")]),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e0")),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ]
    )


def generate_monthly_pdf(
    output_path: Path,
    year: int,
    month: int,
    balance_rows: list,
    expenses: list,
    payments: list,
    fund_current=None,
) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

    output_path.parent.mkdir(parents=True, exist_ok=True)
    font_name, has_uni, title_st, meta_st, sec_st, cell_st = _setup_styles()
    t = (lambda s: _shape_fa(s)) if has_uni else (lambda s: str(s))

    m_name = MONTH_NAMES.get(int(month), str(month))
    now = datetime.now()
    ry, rm, rd = gregorian_to_jalali(now.year, now.month, now.day)

    doc = SimpleDocTemplate(
        str(output_path), pagesize=A4, rightMargin=20, leftMargin=20, topMargin=22, bottomMargin=22
    )
    elems = []

    if has_uni:
        elems.append(Paragraph(t(f"گزارش کامل ماهانه ساختمان یاس — {m_name} {year}"), title_st))
        elems.append(
            Paragraph(
                t(f"تاریخ تهیه: {ry:04d}/{rm:02d}/{rd:02d} — {now.strftime('%H:%M')} | واحد مبالغ: تومان"),
                meta_st,
            )
        )
    else:
        elems.append(Paragraph(f"Yas Building Monthly Report - {year}/{month:02d}", title_st))
        elems.append(Paragraph(f"Generated: {ry:04d}/{rm:02d}/{rd:02d}", meta_st))

    total_prev = sum(int(r.get("previous_balance") or 0) for r in balance_rows)
    total_chg = sum(int(r.get("total_charges") or 0) for r in balance_rows)
    total_pay = sum(int(r.get("total_payments") or 0) for r in balance_rows)
    total_cls = sum(int(r.get("closing_balance") or 0) for r in balance_rows)
    total_res = sum(int(r.get("residents_count") or 0) for r in balance_rows)

    sum_rows = (
        [
            [t("مانده پایان ماه"), t("جمع پرداخت‌ها"), t("جمع هزینه‌ها"), t("مانده از قبل"), t("کل نفرات ماه")],
            [t(_fmt_bal(total_cls)), _fmt_num(total_pay), _fmt_num(total_chg), t(_fmt_bal(total_prev)), f"{total_res}"],
        ]
        if has_uni
        else [
            ["Residents", "Previous", "Charges", "Payments", "Closing"],
            [str(total_res), _fmt_num(total_prev), _fmt_num(total_chg), _fmt_num(total_pay), _fmt_num(total_cls)],
        ]
    )
    st_tbl = Table(sum_rows, colWidths=[125, 100, 100, 125, 75])
    st_tbl.setStyle(_base_table_style(font_name, "#1e3a5f"))
    elems.extend([st_tbl, Spacer(1, 8)])

    if fund_current is not None:
        fund_rows = (
            [[t(f"{_fmt_num(fund_current)} تومان"), t("موجودی کل صندوق")]]
            if has_uni
            else [[f"{_fmt_num(fund_current)} Toman", "Total Fund Balance"]]
        )
        f_tbl = Table(fund_rows, colWidths=[262, 263])
        f_tbl.setStyle(_base_table_style(font_name, "#276749"))
        elems.extend([f_tbl, Spacer(1, 10)])
    else:
        elems.append(Spacer(1, 2))

    water_by_unit = _calc_water_by_unit_from_expenses(expenses)
    elems.append(Paragraph(t("خلاصه حساب، هزینه آب مجزا، نفرات و مانده واحدها") if has_uni else "Unit Balances", sec_st))
    b_rows = [[t("مانده پایان"), t("پرداخت ماه"), t("سایر هزینه‌ها"), t("سهم آب"), t("مانده قبل"), t("نفرات"), t("مالک"), t("واحد")]]
    for r in balance_rows:
        uid = int(r.get("unit_id") or 0)
        res_c = int(r.get("residents_count") or 0)
        res_txt = f"{res_c} نفر" if res_c > 0 else "0 (خالی)"
        tot_u_chg = int(r.get("total_charges") or 0)
        w_share = int(water_by_unit.get(uid, 0))
        other_chg = tot_u_chg - w_share
        b_rows.append(
            [
                _p_cell(_fmt_bal(r.get("closing_balance", 0)), cell_st, has_uni),
                _fmt_num(r.get("total_payments", 0)),
                _fmt_num(other_chg),
                _fmt_num(w_share),
                _p_cell(_fmt_bal(r.get("previous_balance", 0)), cell_st, has_uni),
                _p_cell(res_txt, cell_st, has_uni),
                _p_cell(r.get("owner_name") or "—", cell_st, has_uni),
                _p_cell(f"واحد {r['unit_number']}", cell_st, has_uni),
            ]
        )
    b_tbl = Table(b_rows, colWidths=[92, 62, 62, 62, 88, 45, 86, 48], repeatRows=1)
    b_tbl.setStyle(_base_table_style(font_name, "#2b6cb0"))
    elems.extend([b_tbl, Spacer(1, 10)])

    elems.append(Paragraph(t(f"ریز هزینه‌های ماه همراه با توضیحات ({len(expenses)} مورد)") if has_uni else "Expenses", sec_st))
    e_rows = [[t("مبلغ (تومان)"), t("توضیحات"), t("دسته‌بندی"), t("تاریخ"), t("عنوان هزینه"), "#"]]
    if not expenses:
        e_rows.append(["—", "—", "—", "—", t("هزینه‌ای ثبت نشده است"), "—"])
    else:
        for idx, e in enumerate(expenses, 1):
            desc_str = (e.get("description") or "").strip() or "—"
            e_rows.append(
                [
                    _fmt_num(e.get("amount", 0)),
                    _p_cell(desc_str, cell_st, has_uni),
                    _p_cell(e.get("category_name") or "عمومی", cell_st, has_uni),
                    _iso_to_j(e.get("date")),
                    _p_cell(e.get("title") or "", cell_st, has_uni),
                    str(idx),
                ]
            )
    e_tbl = Table(e_rows, colWidths=[80, 165, 72, 70, 128, 30], repeatRows=1)
    e_tbl.setStyle(_base_table_style(font_name, "#9b2c2c"))
    elems.extend([e_tbl, Spacer(1, 10)])

    elems.append(Paragraph(t(f"ریز پرداختی‌های ماه ({len(payments)} مورد)") if has_uni else "Payments", sec_st))
    p_rows = [[t("مبلغ (تومان)"), t("توضیحات"), t("تاریخ"), t("واحد / مالک"), "#"]]
    if not payments:
        p_rows.append(["—", "—", "—", t("پرداختی ثبت نشده است"), "—"])
    else:
        for idx, p in enumerate(payments, 1):
            u_lbl = f"واحد {p.get('unit_number')}"
            if p.get("owner_name"):
                u_lbl += f" ({p.get('owner_name')})"
            p_rows.append(
                [
                    _fmt_num(p.get("amount", 0)),
                    _p_cell((p.get("description") or "").strip() or "—", cell_st, has_uni),
                    _iso_to_j(p.get("date")),
                    _p_cell(u_lbl, cell_st, has_uni),
                    str(idx),
                ]
            )
    p_tbl = Table(p_rows, colWidths=[85, 215, 75, 140, 30], repeatRows=1)
    p_tbl.setStyle(_base_table_style(font_name, "#276749"))
    elems.append(p_tbl)

    doc.build(elems)
    return output_path


def generate_unit_history_pdf(output_path: Path, hist: dict) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

    output_path.parent.mkdir(parents=True, exist_ok=True)
    font_name, has_uni, title_st, meta_st, sec_st, cell_st = _setup_styles()
    t = (lambda s: _shape_fa(s)) if has_uni else (lambda s: str(s))

    u = hist["unit"]
    res_cnt = int(u.get("residents_count") or 0)
    now = datetime.now()
    ry, rm, rd = gregorian_to_jalali(now.year, now.month, now.day)
    range_label = (
        "از ابتدا تا امروز"
        if hist["from_beginning"]
        else f"از {_iso_to_j(hist['start_iso'])} تا {_iso_to_j(hist['end_iso']) if hist['end_iso'] else 'امروز'}"
    )

    doc = SimpleDocTemplate(
        str(output_path), pagesize=A4, rightMargin=20, leftMargin=20, topMargin=22, bottomMargin=22
    )
    elems = [
        Paragraph(
            t(f"صورتحساب اختصاصی واحد {u['number']} — مالک: {u.get('owner_name') or '—'} (نفرات فعلی: {res_cnt} نفر)"),
            title_st,
        ),
        Paragraph(t(f"بازه: {range_label} | تاریخ تهیه: {ry:04d}/{rm:02d}/{rd:02d}"), meta_st),
    ]

    u_water_total = _calc_unit_water_from_history(hist)
    u_other_total = int(hist.get("period_charges") or 0) - u_water_total
    sum_rows = [
        [t("مانده نهایی"), t("جمع پرداختی"), t("سایر هزینه‌ها"), t("سهم هزینه آب"), t("مانده ابتدای بازه"), t("نفرات")],
        [
            _p_cell(_fmt_bal(hist["closing_balance"]), cell_st, has_uni),
            _fmt_num(hist["period_payments"]),
            _fmt_num(u_other_total),
            _fmt_num(u_water_total),
            _p_cell(_fmt_bal(hist["balance_before_range"]), cell_st, has_uni),
            _p_cell(f"{res_cnt} نفر", cell_st, has_uni),
        ],
    ]
    st_tbl = Table(sum_rows, colWidths=[108, 82, 82, 82, 108, 58])
    st_tbl.setStyle(_base_table_style(font_name, "#1e3a5f"))
    elems.extend([st_tbl, Spacer(1, 10)])

    elems.append(Paragraph(t(f"ریز سهم هزینه‌های واحد {u['number']} (با توضیحات)"), sec_st))
    e_rows = [[t("سهم واحد (تومان)"), t("کل فاکتور"), t("توضیحات"), t("تاریخ"), t("عنوان هزینه"), "#"]]
    for idx, ex in enumerate(hist["expenses"], 1):
        e_rows.append(
            [
                _fmt_num(ex.get("unit_share", 0)),
                _fmt_num(ex.get("total_expense_amount", 0)),
                _p_cell((ex.get("description") or "").strip() or "—", cell_st, has_uni),
                _iso_to_j(ex.get("date")),
                _p_cell(ex.get("title") or "", cell_st, has_uni),
                str(idx),
            ]
        )
    if len(e_rows) == 1:
        e_rows.append(["—", "—", "—", "—", t("هزینه‌ای ثبت نشده است"), "—"])
    e_tbl = Table(e_rows, colWidths=[80, 80, 165, 70, 120, 30], repeatRows=1)
    e_tbl.setStyle(_base_table_style(font_name, "#9b2c2c"))
    elems.extend([e_tbl, Spacer(1, 10)])

    elems.append(Paragraph(t(f"ریز پرداختی‌های واحد {u['number']}"), sec_st))
    p_rows = [[t("مبلغ پرداختی (تومان)"), t("توضیحات"), t("تاریخ"), "#"]]
    for idx, p in enumerate(hist["payments"], 1):
        p_rows.append(
            [
                _fmt_num(p.get("amount", 0)),
                _p_cell((p.get("description") or "").strip() or "—", cell_st, has_uni),
                _iso_to_j(p.get("date")),
                str(idx),
            ]
        )
    if len(p_rows) == 1:
        p_rows.append(["—", "—", t("پرداختی ثبت نشده است"), "—"])
    p_tbl = Table(p_rows, colWidths=[110, 315, 90, 30], repeatRows=1)
    p_tbl.setStyle(_base_table_style(font_name, "#276749"))
    elems.append(p_tbl)

    doc.build(elems)
    return output_path


def generate_annual_pdf(output_path: Path, year: int, unit_histories: list) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

    output_path.parent.mkdir(parents=True, exist_ok=True)
    font_name, has_uni, title_st, meta_st, _, cell_st = _setup_styles()
    t = (lambda s: _shape_fa(s)) if has_uni else (lambda s: str(s))

    doc = SimpleDocTemplate(
        str(output_path), pagesize=A4, rightMargin=20, leftMargin=20, topMargin=22, bottomMargin=22
    )
    elems = [Paragraph(t(f"گزارش سالانه تفکیکی واحدها — سال {year}"), title_st)]
    rows = [[t("مانده پایان سال"), t("پرداخت سال"), t("سایر هزینه‌ها"), t("سهم آب سال"), t("ابتدای سال"), t("نفرات"), t("مالک"), t("واحد")]]
    for item in unit_histories:
        h = item["hist"]
        u = h["unit"]
        res_c = int(u.get("residents_count") or 0)
        u_w = _calc_unit_water_from_history(h)
        u_oth = int(h.get("period_charges") or 0) - u_w
        rows.append(
            [
                _p_cell(_fmt_bal(h["closing_balance"]), cell_st, has_uni),
                _fmt_num(h["period_payments"]),
                _fmt_num(u_oth),
                _fmt_num(u_w),
                _p_cell(_fmt_bal(h["balance_before_range"]), cell_st, has_uni),
                _p_cell(f"{res_c} نفر", cell_st, has_uni),
                _p_cell(u.get("owner_name") or "—", cell_st, has_uni),
                _p_cell(f"واحد {u['number']}", cell_st, has_uni),
            ]
        )
    tbl = Table(rows, colWidths=[92, 62, 62, 62, 88, 45, 86, 48], repeatRows=1)
    tbl.setStyle(_base_table_style(font_name, "#2b6cb0"))
    elems.extend([tbl, Spacer(1, 8)])
    doc.build(elems)
    return output_path


def generate_comprehensive_annual_pdf(output_path: Path, comp_report: dict, unit_histories: list) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

    output_path.parent.mkdir(parents=True, exist_ok=True)
    font_name, has_uni, title_st, meta_st, sec_st, cell_st = _setup_styles()
    t = (lambda s: _shape_fa(s)) if has_uni else (lambda s: str(s))

    y_val = int(comp_report.get("year") or 0)
    now = datetime.now()
    ry, rm, rd = gregorian_to_jalali(now.year, now.month, now.day)

    doc = SimpleDocTemplate(
        str(output_path), pagesize=A4, rightMargin=20, leftMargin=20, topMargin=22, bottomMargin=22
    )
    elems = [
        Paragraph(t(f"گزارش جامع سالانه ساختمان یاس — سال {y_val}"), title_st),
        Paragraph(
            t(f"تاریخ تهیه: {ry:04d}/{rm:02d}/{rd:02d} — {now.strftime('%H:%M')} | واحد مبالغ: تومان"),
            meta_st,
        ),
    ]

    tot_exp = int(comp_report.get("annual_total_expenses") or 0)
    tot_pay = int(comp_report.get("annual_total_payments") or 0)
    tot_net = int(comp_report.get("annual_net_flow") or 0)
    exp_cnt = int(comp_report.get("annual_expense_count") or 0)
    pay_cnt = int(comp_report.get("annual_payment_count") or 0)

    ov_rows = [
        [t("خالص هزینه-پرداخت"), t("جمع پرداخت سال"), t("جمع هزینه سال"), t("تعداد تراکنش")],
        [
            _p_cell(_fmt_bal(tot_net), cell_st, has_uni),
            _fmt_num(tot_pay),
            _fmt_num(tot_exp),
            _p_cell(f"{exp_cnt} هزینه / {pay_cnt} پرداخت", cell_st, has_uni),
        ],
    ]
    ov_tbl = Table(ov_rows, colWidths=[136] * 4)
    ov_tbl.setStyle(_base_table_style(font_name, "#1e3a5f"))
    elems.extend([ov_tbl, Spacer(1, 10)])

    elems.append(Paragraph(t("ریز عملکرد ماه به ماه (۱۲ ماه سال)"), sec_st))
    m_rows = [[t("اختلاف"), t("جمع پرداخت"), t("جمع هزینه"), t("تعداد"), t("ماه")]]
    for md in comp_report.get("months", []):
        m_num = int(md["month"])
        m_name = MONTH_NAMES.get(m_num, str(m_num))
        m_rows.append(
            [
                _fmt_num(md.get("net_flow", 0)),
                _fmt_num(md.get("total_payments", 0)),
                _fmt_num(md.get("total_expenses", 0)),
                _p_cell(f"{md.get('expense_count', 0)}ه / {md.get('payment_count', 0)}پ", cell_st, has_uni),
                _p_cell(m_name, cell_st, has_uni),
            ]
        )
    m_tbl = Table(m_rows, colWidths=[110, 110, 110, 120, 95], repeatRows=1)
    m_tbl.setStyle(_base_table_style(font_name, "#2b6cb0"))
    elems.extend([m_tbl, Spacer(1, 10)])

    elems.append(Paragraph(t("خلاصه حساب تفکیکی واحدها در طول سال (با هزینه آب مجزا و نفرات)"), sec_st))
    u_rows = [[t("مانده پایان سال"), t("پرداخت سال"), t("سایر هزینه‌ها"), t("سهم آب سال"), t("ابتدای سال"), t("نفرات"), t("مالک"), t("واحد")]]
    for item in unit_histories:
        h = item["hist"]
        u = h["unit"]
        res_c = int(u.get("residents_count") or 0)
        u_w = _calc_unit_water_from_history(h)
        u_oth = int(h.get("period_charges") or 0) - u_w
        u_rows.append(
            [
                _p_cell(_fmt_bal(h["closing_balance"]), cell_st, has_uni),
                _fmt_num(h["period_payments"]),
                _fmt_num(u_oth),
                _fmt_num(u_w),
                _p_cell(_fmt_bal(h["balance_before_range"]), cell_st, has_uni),
                _p_cell(f"{res_c} نفر", cell_st, has_uni),
                _p_cell(u.get("owner_name") or "—", cell_st, has_uni),
                _p_cell(f"واحد {u['number']}", cell_st, has_uni),
            ]
        )
    u_tbl = Table(u_rows, colWidths=[92, 62, 62, 62, 88, 45, 86, 48], repeatRows=1)
    u_tbl.setStyle(_base_table_style(font_name, "#276749"))
    elems.extend([u_tbl, Spacer(1, 10)])

    # همچنین فهرست کل هزینه‌های سال با توضیحات را در انتهای گزارش جامع سالانه بیاوریم
    all_year_expenses = []
    for md in comp_report.get("months", []):
        for ex in md.get("expenses", []):
            all_year_expenses.append(ex)

    elems.append(Paragraph(t(f"ریز کامل هزینه‌های ثبت‌شده در سال {y_val} با توضیحات ({len(all_year_expenses)} مورد)"), sec_st))
    ye_rows = [[t("مبلغ (تومان)"), t("توضیحات"), t("دسته"), t("تاریخ"), t("عنوان هزینه"), "#"]]
    if not all_year_expenses:
        ye_rows.append(["—", "—", "—", "—", t("هزینه‌ای در این سال ثبت نشده است"), "—"])
    else:
        for idx, ex in enumerate(all_year_expenses, 1):
            ye_rows.append(
                [
                    _fmt_num(ex.get("amount", 0)),
                    _p_cell((ex.get("description") or "").strip() or "—", cell_st, has_uni),
                    _p_cell(ex.get("category_name") or "عمومی", cell_st, has_uni),
                    _iso_to_j(ex.get("date")),
                    _p_cell(ex.get("title") or "", cell_st, has_uni),
                    str(idx),
                ]
            )
    ye_tbl = Table(ye_rows, colWidths=[80, 165, 72, 70, 128, 30], repeatRows=1)
    ye_tbl.setStyle(_base_table_style(font_name, "#9b2c2c"))
    elems.append(ye_tbl)

    doc.build(elems)
    return output_path
