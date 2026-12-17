"""
ساختمان یاس — نسخه موبایل و دسکتاپ (Flet + SQLite)
- راه‌اندازی اولیه با قفل دائمی تعداد واحدها
- تولید فایل PDF واقعی در تمام بخش‌های پرینت
- باز شدن مستقیم گالری در اندروید و دسکتاپ برای انتخاب عکس فاکتور/رسید + تغییر/حذف عکس پس از ثبت
- دانلود مستقیم بکاپ ZIP در پوشه Downloads
- حذف مطمئن هزینه‌ها با دکمه مستقیم در لیست و صفحه ویرایش
- گزارش جامع سالانه (۱۲ ماه + تفکیک واحدها + PDF)
"""
import asyncio
import inspect
import os
import subprocess
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import flet as ft

try:
    import database as db
    from jalali_utils import MONTH_NAMES, gregorian_to_jalali, jalali_to_gregorian, today_jalali
    from pdf_export import (
        generate_annual_pdf,
        generate_comprehensive_annual_pdf,
        generate_monthly_pdf,
        generate_unit_history_pdf,
    )
except ImportError:
    from . import database as db
    from .jalali_utils import MONTH_NAMES, gregorian_to_jalali, jalali_to_gregorian, today_jalali
    from .pdf_export import (
        generate_annual_pdf,
        generate_comprehensive_annual_pdf,
        generate_monthly_pdf,
        generate_unit_history_pdf,
    )

PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _border_all(width: float = 1, color: str = "#cbd5e0"):
    w = float(width)
    b_mod = getattr(ft, "border", None)
    if b_mod is not None and hasattr(b_mod, "all"):
        return b_mod.all(w, color)
    border_cls = getattr(ft, "Border", None) or getattr(b_mod, "Border", None)
    side_cls = getattr(ft, "BorderSide", None) or getattr(b_mod, "BorderSide", None)
    if border_cls is not None and hasattr(border_cls, "all"):
        return border_cls.all(w, color)
    if border_cls is not None and side_cls is not None:
        side = side_cls(w, color)
        return border_cls(top=side, right=side, bottom=side, left=side)
    return None


def _btn(text, on_click=None, icon=None, bgcolor=None, color=None, width=None, expand=False):
    cls = (
        getattr(ft, "Button", None)
        or getattr(ft, "FilledButton", None)
        or getattr(ft, "OutlinedButton", None)
    )
    if cls is None:
        raise RuntimeError("هیچ کلاس دکمه‌ای در flet یافت نشد.")
    kwargs = {"on_click": on_click}
    if expand:
        kwargs["expand"] = expand
    if icon is not None:
        kwargs["icon"] = icon
    if bgcolor is not None:
        kwargs["bgcolor"] = bgcolor
    if color is not None:
        kwargs["color"] = color
    if width is not None:
        kwargs["width"] = width
    return cls(text, **kwargs)


def normalize_digits(s: str) -> str:
    return (s or "").translate(PERSIAN_DIGITS)


def fmt_money(n):
    try:
        val = int(n)
        if val < 0:
            return f"-{abs(val):,}"
        return f"{val:,}"
    except Exception:
        return str(n)


def fmt_balance_status(n) -> str:
    try:
        val = int(n)
    except Exception:
        return str(n)
    if val > 0:
        return f"{fmt_money(val)} تومان (بدهکار)"
    if val < 0:
        return f"{fmt_money(abs(val))} تومان (اضافه‌پرداختی / بستانکار)"
    return "0 تومان (تسویه)"


def parse_money(s):
    s = normalize_digits(s).replace(",", "").replace("،", "").replace(" ", "").strip()
    if not s:
        raise ValueError("مبلغ را وارد کنید")
    return int(Decimal(s))


def iso_to_jalali_tuple(iso_str: str):
    try:
        d = date.fromisoformat(iso_str)
        return gregorian_to_jalali(d.year, d.month, d.day)
    except Exception:
        return today_jalali()


def iso_to_jalali_str(iso_str: str) -> str:
    jy, jm, jd = iso_to_jalali_tuple(iso_str)
    return f"{jy:04d}/{jm:02d}/{jd:02d}"


def _open_and_export_pdf(pdf_path: Path):
    exported_pdf = None
    try:
        exported_pdf = db.copy_report_to_downloads(pdf_path, "گزارش ساختمان/گزارش")
    except Exception:
        exported_pdf = None

    target_to_open = exported_pdf if (exported_pdf and exported_pdf.is_file()) else pdf_path
    opened = False
    if os.name == "nt":
        try:
            os.startfile(str(target_to_open))
            opened = True
        except Exception:
            opened = False
    elif sys.platform == "darwin":
        try:
            subprocess.Popen(["open", str(target_to_open)])
            opened = True
        except Exception:
            opened = False
    elif "ANDROID_STORAGE" not in os.environ and "ANDROID_ROOT" not in os.environ:
        try:
            subprocess.Popen(["xdg-open", str(target_to_open)])
            opened = True
        except Exception:
            opened = False

    return exported_pdf, opened


def _set_tf_error(tf_control, msg):
    try:
        if hasattr(tf_control, "error_text"):
            setattr(tf_control, "error_text", msg)
        elif hasattr(tf_control, "error"):
            setattr(tf_control, "error", msg)
    except Exception:
        pass


def make_money_field(
    label: str, initial_value: str = "", allow_negative: bool = False, on_extra_change=None
):
    tf = ft.TextField(
        label=label,
        value=initial_value,
        keyboard_type=ft.KeyboardType.NUMBER,
        text_align=ft.TextAlign.RIGHT,
    )

    def _on_change(e):
        raw = normalize_digits(tf.value or "")
        neg = allow_negative and raw.strip().startswith("-")
        digits = "".join(ch for ch in raw if ch.isdigit())
        if digits:
            formatted = f"{int(digits):,}"
            if neg:
                formatted = "-" + formatted
        else:
            formatted = "-" if neg else ""

        if tf.value != formatted:
            tf.value = formatted
            try:
                tf.selection = ft.TextSelection(
                    base_offset=len(formatted), extent_offset=len(formatted)
                )
            except Exception:
                pass
            tf.update()

        if on_extra_change:
            on_extra_change(formatted)

    tf.on_change = _on_change
    return tf


def _alloc_label(alloc: str) -> str:
    mapping = {
        "equal": "مساوی بین واحدها",
        "water": "بر اساس نفرات همان ماه (بدون ساکن = 0)",
        "single": "فقط یک واحد",
    }
    return mapping.get(alloc or "equal", alloc or "مساوی")


def main(page: ft.Page):
    page.title = "ساختمان یاس — مجید اقدم"
    page.rtl = True
    page.theme_mode = ft.ThemeMode.LIGHT
    page.padding = 0
    page.bgcolor = "#f0f4f8"

    db.ensure_schema()

    snack = ft.SnackBar(content=ft.Text(""))
    page.overlay.append(snack)

    def notify(msg, error=False):
        snack.content = ft.Text(msg, color="white")
        snack.bgcolor = "#c53030" if error else "#276749"
        snack.open = True
        try:
            if hasattr(page, "open"):
                page.open(snack)
        except Exception:
            pass
        try:
            page.update()
        except Exception:
            pass

    def _is_android() -> bool:
        return (
            "ANDROID_STORAGE" in os.environ
            or "ANDROID_ROOT" in os.environ
            or os.environ.get("FLET_PLATFORM", "").lower() == "android"
        )

    picker_state = {"callback": None}

    def _handle_flet_picker_result(e):
        files = getattr(e, "files", None) or []
        cb = picker_state.get("callback")
        if files and cb:
            f0 = files[0]
            fpath = getattr(f0, "path", None)
            fname = getattr(f0, "name", None) or (Path(fpath).name if fpath else "file")
            if fpath and Path(fpath).is_file():
                cb(str(fpath), str(fname))
            else:
                notify("مسیر فایل انتخاب‌شده قابل خواندن نبود", error=True)

    # در نسخه‌های جدید Flet، FilePicker یک Service است و نباید به page.overlay اضافه شود
    flet_file_picker = None
    try:
        fp_cls = getattr(ft, "FilePicker", None)
        if fp_cls is not None:
            try:
                flet_file_picker = fp_cls(on_result=_handle_flet_picker_result)
            except TypeError:
                flet_file_picker = fp_cls()
                if hasattr(flet_file_picker, "on_result"):
                    flet_file_picker.on_result = _handle_flet_picker_result
            if hasattr(page, "services") and isinstance(getattr(page, "services", None), list):
                try:
                    page.services.append(flet_file_picker)
                except Exception:
                    pass
    except Exception:
        flet_file_picker = None

    def _pick_via_tkinter(allowed_extensions=None):
        if _is_android():
            return None
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            try:
                root.attributes("-topmost", True)
            except Exception:
                pass
            filetypes = []
            if allowed_extensions:
                exts = " ".join(f"*.{e.lstrip('.')}" for e in allowed_extensions)
                filetypes.append(("فایل‌های مجاز", exts))
            filetypes.append(("همه فایل‌ها", "*.*"))
            selected = filedialog.askopenfilename(filetypes=filetypes)
            root.destroy()
            if selected:
                p = Path(selected)
                return str(p), p.name
        except Exception:
            pass
        return None

    def _show_gallery_browser_dialog(callback, allowed_extensions=None):
        img_exts = {"jpg", "jpeg", "png", "webp", "bmp", "gif", "heic"}
        target_exts = {e.lower().lstrip(".") for e in allowed_extensions} if allowed_extensions else img_exts

        search_dirs = [
            Path("/storage/emulated/0/DCIM/Camera"),
            Path("/storage/emulated/0/DCIM"),
            Path("/storage/emulated/0/Pictures"),
            Path("/storage/emulated/0/Download"),
            db.get_downloads_dir(),
            db.get_backups_dir(),
            db.get_media_dir(),
            db.get_data_dir(),
        ]
        candidates = []
        seen = set()
        for d in search_dirs:
            try:
                if d and d.exists() and d.is_dir():
                    files_in_d = sorted(
                        [x for x in d.rglob("*") if x.is_file()],
                        key=lambda x: x.stat().st_mtime,
                        reverse=True,
                    )
                    for f in files_in_d:
                        res_p = str(f.resolve())
                        if res_p in seen:
                            continue
                        ext = f.suffix.lstrip(".").lower()
                        if target_exts and ext not in target_exts:
                            continue
                        seen.add(res_p)
                        candidates.append(f)
                        if len(candidates) >= 30:
                            break
            except Exception:
                pass
            if len(candidates) >= 30:
                break

        path_tf = ft.TextField(
            label="یا مسیر کامل فایل روی دستگاه را وارد کنید",
            hint_text="/storage/emulated/0/DCIM/Camera/IMG.jpg",
            text_align=ft.TextAlign.LEFT,
        )

        def _close_dlg():
            dlg.open = False
            page.update()

        def _confirm_manual(ev):
            raw_p = (path_tf.value or "").strip().strip('"').strip("'")
            if not raw_p:
                notify("یک عکس از گالری انتخاب کنید یا مسیر فایل را بنویسید", error=True)
                return
            p = Path(raw_p)
            if not p.is_file():
                notify("فایل در این مسیر یافت نشد", error=True)
                return
            _close_dlg()
            callback(str(p), p.name)

        cand_controls = []
        for cf in candidates:
            is_img = cf.suffix.lstrip(".").lower() in img_exts
            leading_ctrl = (
                ft.Image(src=str(cf), width=46, height=46, border_radius=6)
                if is_img
                else ft.Icon(ft.Icons.FOLDER_ZIP, size=28, color="#2b6cb0")
            )
            cand_controls.append(
                ft.ListTile(
                    dense=True,
                    leading=leading_ctrl,
                    title=ft.Text(cf.name, size=12, weight=ft.FontWeight.BOLD),
                    subtitle=ft.Text(str(cf.parent), size=10),
                    on_click=lambda ev, fp=str(cf), fn_name=cf.name: (_close_dlg(), callback(fp, fn_name)),
                )
            )

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("انتخاب از گالری / فایل‌های دستگاه", size=15, weight=ft.FontWeight.BOLD),
            content=ft.Container(
                width=420,
                content=ft.Column(
                    [
                        ft.Text(
                            f"فایل‌های یافت‌شده در گالری و دانلودها ({len(cand_controls)} مورد):",
                            size=12,
                            weight=ft.FontWeight.BOLD,
                            color="#2b6cb0",
                        ),
                        ft.Column(cand_controls, scroll=ft.ScrollMode.AUTO, height=230)
                        if cand_controls
                        else ft.Text(
                            "عکسی در پوشه‌های پیش‌فرض یافت نشد. مسیر فایل را زیر وارد کنید:",
                            size=11,
                            color="#718096",
                        ),
                        path_tf,
                    ],
                    tight=True,
                    spacing=8,
                ),
            ),
            actions=[
                ft.TextButton("انصراف", on_click=lambda ev: _close_dlg()),
                _btn("تأیید", on_click=_confirm_manual, bgcolor="#2b6cb0", color="white"),
            ],
        )
        page.overlay.append(dlg)
        dlg.open = True
        page.update()

    def pick_file(callback, allowed_extensions=None, is_image: bool = True):
        tk_res = _pick_via_tkinter(allowed_extensions)
        if tk_res:
            callback(tk_res[0], tk_res[1])
            return

        if flet_file_picker is not None and hasattr(flet_file_picker, "pick_files"):
            picker_state["callback"] = callback
            try:
                ft_enum = getattr(ft, "FilePickerFileType", None)
                kwargs = {"allow_multiple": False}
                if is_image and ft_enum is not None and hasattr(ft_enum, "IMAGE"):
                    kwargs["file_type"] = ft_enum.IMAGE
                elif allowed_extensions and ft_enum is not None and hasattr(ft_enum, "CUSTOM"):
                    kwargs["file_type"] = ft_enum.CUSTOM
                    kwargs["allowed_extensions"] = list(allowed_extensions)

                res = flet_file_picker.pick_files(**kwargs)
                if inspect.isawaitable(res):
                    async def _await_pick():
                        try:
                            files = await res
                            if files:
                                f0 = files[0]
                                fpath = getattr(f0, "path", None)
                                fname = getattr(f0, "name", None) or (Path(fpath).name if fpath else "image.jpg")
                                if fpath and Path(fpath).is_file():
                                    callback(str(fpath), str(fname))
                        except Exception:
                            _show_gallery_browser_dialog(callback, allowed_extensions)

                    if hasattr(page, "run_task"):
                        page.run_task(_await_pick)
                    else:
                        asyncio.ensure_future(_await_pick())
                return
            except Exception:
                pass

        _show_gallery_browser_dialog(callback, allowed_extensions)

    def _share_or_download_file(file_path: Path, label: str = "فایل"):
        try:
            dest = db.copy_file_to_downloads(file_path)
            notify(f"{label} در پوشه Downloads ذخیره شد:\n{dest}")
            return dest
        except Exception as ex:
            notify(f"خطا در ذخیره {label}: {ex}", error=True)
            return None

    _back_exit_armed = {"v": False}

    def _app_bar(title_text, show_nav: bool = True):
        if not show_nav:
            return ft.AppBar(
                title=ft.Text(title_text or "راه‌اندازی ساختمان یاس"),
                bgcolor="#2b6cb0",
                color="white",
            )
        return ft.AppBar(
            leading=ft.IconButton(
                ft.Icons.ARROW_BACK,
                on_click=lambda e: go_back(),
                tooltip="برگشت",
            ),
            title=ft.Text(title_text or "ساختمان یاس"),
            bgcolor="#2b6cb0",
            color="white",
            actions=[
                ft.IconButton(ft.Icons.HOME, on_click=lambda e: show_dashboard(), tooltip="داشبورد"),
                ft.IconButton(
                    ft.Icons.LIST_ALT, on_click=lambda e: show_expense_list(), tooltip="هزینه‌ها"
                ),
                ft.IconButton(
                    ft.Icons.ACCOUNT_BALANCE_WALLET,
                    on_click=lambda e: show_payment_list(),
                    tooltip="پرداخت‌ها",
                ),
                ft.IconButton(
                    ft.Icons.PHOTO_LIBRARY, on_click=lambda e: show_documents(), tooltip="اسناد"
                ),
            ],
        )

    _view_seq = {"n": 0}
    _action_guard = {"busy": False}

    def _run_locked(ev, fn):
        if _action_guard["busy"]:
            return
        _action_guard["busy"] = True
        try:
            fn()
        finally:
            _action_guard["busy"] = False

    def _open_dialog(dlg: ft.AlertDialog):
        try:
            page.overlay[:] = [
                c for c in page.overlay if not (isinstance(c, ft.AlertDialog) and not getattr(c, "open", False))
            ]
        except Exception:
            pass
        page.overlay.append(dlg)
        dlg.open = True
        page.update()

    def set_content(controls, title="", *, root=False, show_nav=True, replace=False):
        title_text = title or "ساختمان یاس"
        base_route = "/" + title_text.replace(" ", "_")
        _view_seq["n"] += 1
        unique_route = f"{base_route}_{_view_seq['n']}"

        body = ft.Column(
            controls=list(controls),
            expand=True,
            scroll=ft.ScrollMode.AUTO,
            spacing=10,
        )
        view = ft.View(
            route=unique_route,
            appbar=_app_bar(title_text, show_nav=show_nav),
            controls=[ft.Container(content=body, padding=16, expand=True)],
            scroll=ft.ScrollMode.AUTO,
            bgcolor="#f0f4f8",
        )
        try:
            view.data = base_route
        except Exception:
            pass
        if root:
            page.views.clear()
        else:
            if replace and len(page.views) > 1:
                page.views.pop()
            # حذف صفحات تکراری قبلی با همین مسیر تا Navigator قفل نکند
            dup_idx = next(
                (i for i in range(1, len(page.views)) if getattr(page.views[i], "data", None) == base_route),
                None,
            )
            if dup_idx is not None:
                del page.views[dup_idx:]
            elif len(page.views) > 6:
                page.views[:] = [page.views[0]] + page.views[-3:]
        page.views.append(view)
        _back_exit_armed["v"] = False
        page.update()

    def go_back(e=None):
        if len(page.views) > 1:
            page.views.pop()
            _back_exit_armed["v"] = False
            if len(page.views) == 1:
                show_dashboard(replace=True)
                return True
            page.update()
            return True
        if not _back_exit_armed["v"]:
            _back_exit_armed["v"] = True
            notify("برای خروج دوباره دکمه برگشت را بزنید")
            return True
        try:
            page.window.close()
        except Exception:
            try:
                page.window.destroy()
            except Exception:
                pass
        return False

    def on_view_pop(e):
        go_back()

    def show_initial_setup():
        count_tf = ft.TextField(
            label="تعداد کل واحدهای ساختمان",
            hint_text="مثلاً 10",
            keyboard_type=ft.KeyboardType.NUMBER,
            text_align=ft.TextAlign.RIGHT,
        )

        def on_confirm_setup(e):
            try:
                raw = normalize_digits(count_tf.value or "").strip()
                if not raw or not raw.isdigit():
                    raise ValueError("لطفاً یک عدد صحیح بزرگ‌تر از صفر وارد کنید")
                n = int(raw)
                if n <= 0 or n > 500:
                    raise ValueError("تعداد واحدها باید بین ۱ تا ۵۰۰ باشد")
                db.setup_initial_units(n)
                notify(f"ساختمان با {n} واحد راه‌اندازی شد و تعداد واحدها قفل گردید")
                show_dashboard()
            except Exception as ex:
                notify(f"خطا: {ex}", error=True)

        set_content(
            [
                ft.Container(
                    content=ft.Column(
                        [
                            ft.Row(
                                [
                                    ft.Icon(ft.Icons.APARTMENT, color="#2b6cb0", size=32),
                                    ft.Text(
                                        "خوش آمدید — راه‌اندازی اولیه ساختمان یاس",
                                        weight=ft.FontWeight.BOLD,
                                        size=16,
                                        color="#2b6cb0",
                                    ),
                                ]
                            ),
                            ft.Text(
                                "لطفاً تعداد کل واحدهای ساختمان را وارد کنید.\n"
                                "توجه: پس از تایید، تعداد واحدها به‌صورت دائمی قفل می‌شود و دیگر امکان تغییر آن وجود نخواهد داشت.",
                                size=13,
                                color="#1a202c",
                            ),
                            count_tf,
                            _btn(
                                "تأیید و ورود به برنامه",
                                icon=ft.Icons.LOCK,
                                on_click=on_confirm_setup,
                                bgcolor="#276749",
                                color="white",
                                width=999,
                            ),
                        ],
                        spacing=12,
                    ),
                    bgcolor="white",
                    border=_border_all(1, "#cbd5e0"),
                    padding=18,
                    border_radius=12,
                )
            ],
            "تنظیم اولیه تعداد واحدها",
            root=True,
            show_nav=False,
        )

    def show_dashboard(e=None, *, replace: bool = False):
        if not db.is_setup_completed():
            show_initial_setup()
            return

        units, expenses, payments, fund = db.dashboard_stats()
        jy, jm, jd = today_jalali()

        def card(title, value, color):
            return ft.Container(
                content=ft.Column(
                    [
                        ft.Text(title, size=12, color="#718096"),
                        ft.Text(value, size=18, weight=ft.FontWeight.BOLD, color=color),
                    ],
                    spacing=4,
                ),
                bgcolor="white",
                padding=14,
                border_radius=12,
                expand=True,
            )

        set_content(
            [
                ft.Text(f"امروز: {jy}/{jm:02d}/{jd:02d}", size=13, color="#4a5568"),
                ft.Text("طراحی و توسعه: مجید اقدم (Majid Aghdam)", size=11, color="#a0aec0"),
                ft.Row(
                    [
                        card("واحد (قفل‌شده)", str(units), "#2b6cb0"),
                        card("صندوق", fmt_money(fund), "#276749"),
                    ]
                ),
                ft.Row(
                    [
                        card("جمع هزینه‌ها", fmt_money(expenses), "#c53030"),
                        card("جمع پرداخت‌ها", fmt_money(payments), "#276749"),
                    ]
                ),
                ft.Text("دسترسی سریع", weight=ft.FontWeight.BOLD),
                _btn(
                    "واحدها (ویرایش مشخصات + سوابق)",
                    icon=ft.Icons.HOME,
                    on_click=show_units,
                    width=999,
                ),
                _btn(
                    "ثبت هزینه + عکس فاکتور",
                    icon=ft.Icons.RECEIPT_LONG,
                    on_click=show_add_expense,
                    width=999,
                ),
                _btn(
                    "لیست / ویرایش / حذف هزینه‌ها",
                    icon=ft.Icons.EDIT_NOTE,
                    on_click=show_expense_list,
                    width=999,
                ),
                _btn(
                    "شارژ ثابت", icon=ft.Icons.PAYMENTS, on_click=show_fixed_charge, width=999
                ),
                _btn(
                    "ثبت پرداخت + عکس رسید",
                    icon=ft.Icons.ACCOUNT_BALANCE_WALLET,
                    on_click=show_add_payment,
                    width=999,
                ),
                _btn(
                    "لیست / ویرایش / حذف پرداخت‌ها",
                    icon=ft.Icons.EDIT_CALENDAR,
                    on_click=show_payment_list,
                    width=999,
                ),
                _btn(
                    "اسناد (مشاهده و تغییر عکس‌ها)",
                    icon=ft.Icons.PHOTO_LIBRARY,
                    on_click=show_documents,
                    width=999,
                ),
                _btn(
                    "گزارش ماهانه و جامع سالانه (PDF)",
                    icon=ft.Icons.PICTURE_AS_PDF,
                    on_click=show_report,
                    width=999,
                ),
                _btn(
                    "صندوق", icon=ft.Icons.SAVINGS, on_click=show_fund, width=999
                ),
                _btn(
                    "بکاپ / دانلود و بازیابی (با عکس)",
                    icon=ft.Icons.BACKUP,
                    on_click=show_backup,
                    width=999,
                ),
                _btn("راهنما", icon=ft.Icons.HELP, on_click=show_help, width=999),
            ],
            "داشبورد — ساختمان یاس",
            root=True,
            replace=replace,
        )

    def show_help(e=None):
        set_content(
            [
                ft.Text("راهنمای کوتاه", weight=ft.FontWeight.BOLD, size=16),
                ft.Text(
                    "• تعداد واحدها در اولین اجرا ثبت و قفل می‌شود و دیگر قابل تغییر نیست.\n"
                    "• در بخش گزارش‌ها می‌توانید گزارش ماهانه، گزارش سالانه واحدها و «گزارش جامع سالانه» را مشاهده و به‌صورت PDF در پوشه Downloads ذخیره کنید.\n"
                    "• هنگام انتخاب عکس فاکتور یا رسید، گالری گوشی/کامپیوتر باز می‌شود و پس از ثبت نیز می‌توانید در بخش «اسناد» یا «ویرایش هزینه/پرداخت» عکس را تغییر دهید یا حذف کنید.\n"
                    "• در بخش «بکاپ»، برای هر فایل بکاپ دکمه دانلود قرار دارد که فایل ZIP را در پوشه Downloads ذخیره می‌کند.",
                    size=13,
                ),
                ft.TextButton("← بازگشت", on_click=show_dashboard),
            ],
            "راهنما",
        )

    def show_units(e=None):
        units = db.list_units()
        rows = []
        for u in units:
            res_cnt = int(u.get("residents_count") or 0)
            is_empty = res_cnt <= 0
            status_txt = "بدون ساکن (معاف از هزینه آب)" if is_empty else f"نفرات: {res_cnt}"
            rows.append(
                ft.Container(
                    content=ft.Column(
                        [
                            ft.ListTile(
                                leading=ft.CircleAvatar(
                                    content=ft.Text(str(u["number"])),
                                    bgcolor="#d69e2e" if is_empty else "#2b6cb0",
                                    color="white",
                                ),
                                title=ft.Text(f"واحد {u['number']} — {u['owner_name'] or '—'}"),
                                subtitle=ft.Text(
                                    f"مستأجر: {u['tenant_name'] or 'بدون ساکن'} | {status_txt} | "
                                    f"تلفن: {u['phone'] or '—'}"
                                ),
                                on_click=lambda e, uid=u["id"]: show_edit_unit(uid),
                            ),
                            ft.Row(
                                [
                                    ft.OutlinedButton(
                                        "ویرایش واحد",
                                        icon=ft.Icons.EDIT,
                                        on_click=lambda e, uid=u["id"]: show_edit_unit(uid),
                                        expand=True,
                                    ),
                                    _btn(
                                        "هزینه‌ها و پرداخت‌ها (PDF)",
                                        icon=ft.Icons.PICTURE_AS_PDF,
                                        on_click=lambda e, uid=u["id"]: show_unit_history(uid),
                                        bgcolor="#2b6cb0",
                                        color="white",
                                        expand=True,
                                    ),
                                ]
                            ),
                        ],
                        spacing=4,
                    ),
                    bgcolor="white",
                    padding=8,
                    border_radius=10,
                )
            )
        set_content(
            [
                ft.Container(
                    content=ft.Row(
                        [
                            ft.Icon(ft.Icons.LOCK, color="#2b6cb0", size=18),
                            ft.Text(
                                f"تعداد واحدهای ساختمان: {len(units)} واحد (قفل‌شده و غیرقابل تغییر)",
                                size=12,
                                weight=ft.FontWeight.BOLD,
                                color="#2b6cb0",
                            ),
                        ]
                    ),
                    bgcolor="#ebf8ff",
                    padding=10,
                    border_radius=8,
                ),
                ft.Column(rows, spacing=8),
                ft.TextButton("← بازگشت", on_click=show_dashboard),
            ],
            "واحدها",
        )

    def show_unit_history(unit_id: int):
        u = next((x for x in db.list_units() if x["id"] == unit_id), None)
        if not u:
            notify("واحد یافت نشد", error=True)
            show_units()
            return

        jy, jm, jd = today_jalali()
        years = list(range(jy - 3, jy + 2))

        mode_rg = ft.RadioGroup(
            value="all",
            content=ft.Row(
                [
                    ft.Radio(value="all", label="از ابتدا تا امروز"),
                    ft.Radio(value="from_date", label="از تاریخ مشخص"),
                ]
            ),
        )

        sy_dd = ft.Dropdown(
            label="از سال",
            options=[ft.dropdown.Option(key=str(y), text=str(y)) for y in years],
            value=str(jy),
            expand=True,
        )
        sm_dd = ft.Dropdown(
            label="از ماه",
            options=[ft.dropdown.Option(key=str(i), text=MONTH_NAMES[i]) for i in range(1, 13)],
            value=str(jm),
            expand=True,
        )
        sd_dd = ft.Dropdown(
            label="از روز",
            options=[ft.dropdown.Option(key=str(i), text=str(i)) for i in range(1, 32)],
            value="1",
            expand=True,
        )

        use_end_cb = ft.Checkbox(label="محدود کردن تا تاریخ پایان مشخص", value=False)
        ey_dd = ft.Dropdown(
            label="تا سال",
            options=[ft.dropdown.Option(key=str(y), text=str(y)) for y in years],
            value=str(jy),
            expand=True,
        )
        em_dd = ft.Dropdown(
            label="تا ماه",
            options=[ft.dropdown.Option(key=str(i), text=MONTH_NAMES[i]) for i in range(1, 13)],
            value=str(jm),
            expand=True,
        )
        ed_dd = ft.Dropdown(
            label="تا روز",
            options=[ft.dropdown.Option(key=str(i), text=str(i)) for i in range(1, 32)],
            value=str(jd),
            expand=True,
        )

        end_row = ft.Row([ey_dd, em_dd, ed_dd], visible=False)
        date_box = ft.Column(
            [
                ft.Text("تاریخ شروع:", size=12, weight=ft.FontWeight.BOLD, color="#2b6cb0"),
                ft.Row([sy_dd, sm_dd, sd_dd]),
                use_end_cb,
                end_row,
            ],
            visible=False,
            spacing=6,
        )

        def on_mode_change(e):
            date_box.visible = mode_rg.value == "from_date"
            page.update()

        def on_end_cb_change(e):
            end_row.visible = bool(use_end_cb.value)
            page.update()

        mode_rg.on_change = on_mode_change
        use_end_cb.on_change = on_end_cb_change

        result_col = ft.Column(spacing=8)
        last_hist = {"data": None}

        def do_print_unit_history_pdf(e=None):
            hist = last_hist.get("data")
            if not hist:
                notify("ابتدا صورتحساب واحد را نمایش دهید", error=True)
                return
            try:
                reports_dir = db.get_data_dir() / "reports" / "گزارش ساختمان" / "گزارش"
                reports_dir.mkdir(parents=True, exist_ok=True)
                tag = "all" if hist["from_beginning"] else f"{hist['start_iso'] or 'start'}"
                pdf_path = reports_dir / f"soorathesab_vahed_{u['number']}_{tag}.pdf"
                generate_unit_history_pdf(pdf_path, hist)
                exported_pdf, _ = _open_and_export_pdf(pdf_path)
                dest_info = f"\nذخیره در دانلودها/گزارش ساختمان/گزارش: {exported_pdf}" if exported_pdf else f"\nمسیر: {pdf_path}"
                notify(f"فایل PDF صورتحساب واحد {u['number']} ساخته شد{dest_info}")
            except Exception as ex:
                notify(f"خطا در ساخت PDF: {ex}", error=True)

        def load_history(e=None):
            try:
                start_d = None
                end_d = None
                if mode_rg.value == "from_date":
                    start_d = jalali_to_gregorian(
                        int(sy_dd.value), int(sm_dd.value), int(sd_dd.value)
                    )
                    if use_end_cb.value:
                        end_d = jalali_to_gregorian(
                            int(ey_dd.value), int(em_dd.value), int(ed_dd.value)
                        )
                        if end_d < start_d:
                            raise ValueError("تاریخ پایان نمی‌تواند قبل از تاریخ شروع باشد")

                hist = db.get_unit_history(unit_id, start_date=start_d, end_date=end_d)
                last_hist["data"] = hist
                result_col.controls.clear()

                if not hist:
                    result_col.controls.append(ft.Text("اطلاعاتی یافت نشد.", color="#c53030"))
                    page.update()
                    return

                closing = int(hist["closing_balance"] or 0)
                close_color = (
                    "#c53030" if closing > 0 else ("#276749" if closing < 0 else "#2d3748")
                )
                range_txt = (
                    "از ابتدا تا امروز"
                    if hist["from_beginning"]
                    else f"از {iso_to_jalali_str(hist['start_iso'])} تا "
                    f"{iso_to_jalali_str(hist['end_iso']) if hist['end_iso'] else 'امروز'}"
                )

                result_col.controls.append(
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Text(
                                    f"خلاصه حساب واحد {u['number']} ({u.get('owner_name') or '—'}) — {range_txt}",
                                    weight=ft.FontWeight.BOLD,
                                    size=14,
                                ),
                                ft.Text(
                                    f"مانده ابتدای بازه: {fmt_balance_status(hist['balance_before_range'])}",
                                    size=12,
                                ),
                                ft.Text(
                                    f"جمع هزینه‌های واحد در بازه ({len(hist['expenses'])} مورد): {fmt_money(hist['period_charges'])} تومان",
                                    size=12,
                                    color="#c53030",
                                ),
                                ft.Text(
                                    f"جمع پرداختی‌های واحد در بازه ({len(hist['payments'])} مورد): {fmt_money(hist['period_payments'])} تومان",
                                    size=12,
                                    color="#276749",
                                ),
                                ft.Text(
                                    f"مانده نهایی واحد: {fmt_balance_status(closing)}",
                                    size=13,
                                    weight=ft.FontWeight.BOLD,
                                    color=close_color,
                                ),
                            ],
                            spacing=4,
                        ),
                        bgcolor="#e2e8f0",
                        padding=12,
                        border_radius=8,
                    )
                )

                result_col.controls.append(
                    ft.Text(
                        f"۱. سهم هزینه‌های واحد {u['number']} ({len(hist['expenses'])} مورد)",
                        weight=ft.FontWeight.BOLD,
                        color="#c53030",
                    )
                )
                if not hist["expenses"]:
                    result_col.controls.append(
                        ft.Container(
                            content=ft.Text(
                                "هزینه‌ای در این بازه برای این واحد ثبت نشده است.",
                                size=12,
                                color="#718096",
                            ),
                            bgcolor="white",
                            padding=10,
                            border_radius=8,
                        )
                    )
                else:
                    for idx, ex in enumerate(hist["expenses"], 1):
                        sub = [
                            f"تاریخ: {iso_to_jalali_str(ex['date'])} | دسته: {ex.get('category_name') or '—'} | "
                            f"کل هزینه ساختمان: {fmt_money(ex['total_expense_amount'])} تومان"
                        ]
                        if ex.get("description"):
                            sub.append(f"توضیحات: {ex['description']}")
                        result_col.controls.append(
                            ft.Container(
                                content=ft.Column(
                                    [
                                        ft.Row(
                                            [
                                                ft.Text(
                                                    f"{idx}. {ex['title']}", weight=ft.FontWeight.BOLD
                                                ),
                                                ft.Text(
                                                    f"{fmt_money(ex['unit_share'])} تومان",
                                                    weight=ft.FontWeight.BOLD,
                                                    color="#c53030",
                                                ),
                                            ],
                                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                        ),
                                        ft.Text("\n".join(sub), size=11, color="#4a5568"),
                                    ],
                                    spacing=3,
                                ),
                                bgcolor="white",
                                padding=10,
                                border_radius=8,
                            )
                        )

                result_col.controls.append(
                    ft.Text(
                        f"۲. پرداختی‌های واحد {u['number']} ({len(hist['payments'])} مورد)",
                        weight=ft.FontWeight.BOLD,
                        color="#276749",
                    )
                )
                if not hist["payments"]:
                    result_col.controls.append(
                        ft.Container(
                            content=ft.Text(
                                "پرداختی در این بازه برای این واحد ثبت نشده است.",
                                size=12,
                                color="#718096",
                            ),
                            bgcolor="white",
                            padding=10,
                            border_radius=8,
                        )
                    )
                else:
                    for idx, p in enumerate(hist["payments"], 1):
                        desc_line = (
                            f" | توضیحات: {p['description']}" if p.get("description") else ""
                        )
                        result_col.controls.append(
                            ft.Container(
                                content=ft.Column(
                                    [
                                        ft.Row(
                                            [
                                                ft.Text(
                                                    f"{idx}. پرداخت ثبت‌شده", weight=ft.FontWeight.BOLD
                                                ),
                                                ft.Text(
                                                    f"{fmt_money(p['amount'])} تومان",
                                                    weight=ft.FontWeight.BOLD,
                                                    color="#276749",
                                                ),
                                            ],
                                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                        ),
                                        ft.Text(
                                            f"تاریخ: {iso_to_jalali_str(p['date'])}{desc_line}",
                                            size=11,
                                            color="#4a5568",
                                        ),
                                    ],
                                    spacing=3,
                                ),
                                bgcolor="white",
                                padding=10,
                                border_radius=8,
                            )
                        )

                page.update()
            except Exception as ex:
                notify(f"خطا: {ex}", error=True)

        set_content(
            [
                ft.Text(
                    f"سوابق هزینه و پرداخت واحد {u['number']} — {u.get('owner_name') or '—'}",
                    weight=ft.FontWeight.BOLD,
                    size=15,
                ),
                mode_rg,
                date_box,
                ft.Row(
                    [
                        _btn(
                            "نمایش سوابق واحد",
                            icon=ft.Icons.SEARCH,
                            on_click=load_history,
                            bgcolor="#2b6cb0",
                            color="white",
                            expand=True,
                        ),
                        _btn(
                            "پرینت (خروجی PDF)",
                            icon=ft.Icons.PICTURE_AS_PDF,
                            on_click=do_print_unit_history_pdf,
                            bgcolor="#276749",
                            color="white",
                            expand=True,
                        ),
                    ]
                ),
                result_col,
                ft.TextButton("← بازگشت به لیست واحدها", on_click=show_units),
            ],
            f"سوابق واحد {u['number']}",
        )
        load_history()

    def show_edit_unit(unit_id):
        u = next((x for x in db.list_units() if x["id"] == unit_id), None)
        if not u:
            notify("واحد یافت نشد", error=True)
            show_units()
            return

        jy, jm, _ = today_jalali()

        owner = ft.TextField(label="مالک", value=u["owner_name"] or "")
        tenant = ft.TextField(label="مستأجر (خالی = بدون ساکن)", value=u["tenant_name"] or "")
        phone = ft.TextField(
            label="تلفن", value=u["phone"] or "", keyboard_type=ft.KeyboardType.PHONE
        )
        residents = ft.TextField(
            label="تعداد نفرات (۰ = بدون ساکن و بدون سهم آب)",
            value=str(u["residents_count"]),
            keyboard_type=ft.KeyboardType.NUMBER,
        )
        eff_y_dd = ft.Dropdown(
            label="سال شروع اعمال تغییر نفرات",
            options=[ft.dropdown.Option(key=str(y), text=str(y)) for y in range(jy - 2, jy + 2)],
            value=str(jy),
            expand=True,
        )
        eff_m_dd = ft.Dropdown(
            label="ماه شروع اعمال تغییر نفرات",
            options=[ft.dropdown.Option(key=str(i), text=MONTH_NAMES[i]) for i in range(1, 13)],
            value=str(jm),
            expand=True,
        )
        opening = make_money_field(
            label="موجودی اولیه (تومان؛ مثبت=بدهکار، منفی=اضافه‌پرداختی)",
            initial_value=fmt_money(u["opening_balance"]),
            allow_negative=True,
        )
        notes = ft.TextField(label="توضیحات", value=u["notes"] or "", multiline=True)

        def save(e):
            def _do():
                try:
                    res_val = max(0, int(normalize_digits(residents.value or "0") or 0))
                    eff_y = int(eff_y_dd.value or jy)
                    eff_m = int(eff_m_dd.value or jm)
                    db.update_unit(
                        unit_id,
                        effective_year=eff_y,
                        effective_month=eff_m,
                        owner_name=owner.value,
                        tenant_name=tenant.value,
                        phone=phone.value,
                        residents_count=res_val,
                        opening_balance=parse_money(opening.value or "0"),
                        notes=notes.value or "",
                    )
                    notify(
                        f"واحد ذخیره شد (تغییر نفرات از {MONTH_NAMES[eff_m]} {eff_y} به بعد اعمال شد)"
                    )
                    show_units()
                except Exception as ex:
                    notify(f"خطا: {ex}", error=True)

            _run_locked(e, _do)

        set_content(
            [
                ft.Text(f"ویرایش واحد {u['number']}", weight=ft.FontWeight.BOLD),
                ft.OutlinedButton(
                    "مشاهده هزینه‌ها و پرداختی‌های این واحد (PDF)",
                    icon=ft.Icons.PICTURE_AS_PDF,
                    on_click=lambda e: show_unit_history(unit_id),
                    width=999,
                ),
                owner,
                tenant,
                phone,
                residents,
                ft.Text(
                    "اگر تعداد نفرات را تغییر دهید، فقط از ماه و سال زیر به بعد اعمال می‌شود:",
                    size=11,
                    color="#2b6cb0",
                ),
                ft.Row([eff_y_dd, eff_m_dd]),
                opening,
                notes,
                _btn("ذخیره", on_click=save, bgcolor="#276749", color="white"),
                ft.TextButton("انصراف", on_click=show_units),
            ],
            f"واحد {u['number']}",
        )

    def _is_other_category(cat_dict) -> bool:
        if not cat_dict:
            return False
        name = (cat_dict.get("name") or "").strip()
        return name == "سایر" or "سایر" in name

    def _is_water_cat_dict(cat_dict) -> bool:
        if not cat_dict:
            return False
        return int(cat_dict.get("is_water") or 0) == 1 or "آب" in (cat_dict.get("name") or "")

    def show_add_expense(e=None):
        try:
            cats = db.list_categories() or []
            units = db.list_units(active_only=True) or []
            jy, jm, jd = today_jalali()

            default_cat = cats[0] if cats else None
            is_other_init = _is_other_category(default_cat)

            amount = make_money_field(label="مبلغ (تومان)")

            cat_opts = [ft.dropdown.Option(key=str(c["id"]), text=str(c["name"])) for c in cats]
            cat_dd = ft.Dropdown(
                label="دسته",
                options=cat_opts,
                value=str(default_cat["id"]) if default_cat else None,
            )

            unit_opts = [
                ft.dropdown.Option(key=str(u["id"]), text=f"واحد {u['number']}") for u in units
            ]

            state_box = {
                "alloc_val": "water" if _is_water_cat_dict(default_cat) else "equal",
                "unit_val": None,
            }

            def _bind_dropdown_change(dd_ctrl, handler):
                try:
                    dd_ctrl.on_change = handler
                except Exception:
                    pass
                try:
                    if hasattr(dd_ctrl, "on_select"):
                        dd_ctrl.on_select = handler
                except Exception:
                    pass
                return dd_ctrl

            def on_unit_change(e):
                val_u = getattr(getattr(e, "control", None), "value", None)
                state_box["unit_val"] = str(val_u) if val_u else None

            def on_alloc_change(e):
                val_a = getattr(getattr(e, "control", None), "value", None) or (
                    alloc_host.content.value if getattr(alloc_host, "content", None) else "equal"
                )
                sel = next((c for c in cats if str(c["id"]) == str(cat_dd.value)), None)
                if _is_other_category(sel):
                    chosen = str(val_a) if str(val_a) in ("equal", "single") else "equal"
                elif _is_water_cat_dict(sel):
                    chosen = "water"
                else:
                    chosen = "equal"
                state_box["alloc_val"] = chosen
                if chosen != "single":
                    state_box["unit_val"] = None
                unit_host.content = _build_unit_dropdown(sel, chosen, state_box["unit_val"])
                try:
                    unit_host.update()
                except Exception:
                    pass
                try:
                    page.update()
                except Exception:
                    pass

            def _build_alloc_dropdown(cat_dict, cur_alloc_val: str):
                is_w = _is_water_cat_dict(cat_dict)
                is_oth = _is_other_category(cat_dict)
                if is_w:
                    dd = ft.Dropdown(
                        label="تخصیص (قفل روی نفرات آب)",
                        options=[
                            ft.dropdown.Option(
                                key="water", text="بر اساس نفرات همان ماه (آب — بدون ساکن = 0)"
                            )
                        ],
                        value="water",
                        disabled=True,
                    )
                    return _bind_dropdown_change(dd, on_alloc_change)
                if is_oth:
                    chosen = cur_alloc_val if cur_alloc_val in ("equal", "single") else "equal"
                    dd = ft.Dropdown(
                        label="تخصیص (مساوی یا فقط یک واحد)",
                        options=[
                            ft.dropdown.Option(key="equal", text="مساوی بین واحدها"),
                            ft.dropdown.Option(key="single", text="فقط یک واحد"),
                        ],
                        value=chosen,
                        disabled=False,
                    )
                    return _bind_dropdown_change(dd, on_alloc_change)
                dd = ft.Dropdown(
                    label="تخصیص (قفل روی مساوی بین واحدها)",
                    options=[ft.dropdown.Option(key="equal", text="مساوی بین واحدها")],
                    value="equal",
                    disabled=True,
                )
                return _bind_dropdown_change(dd, on_alloc_change)

            def _build_unit_dropdown(cat_dict, cur_alloc_val: str, cur_unit_val):
                is_oth = _is_other_category(cat_dict)
                enable_single = bool(is_oth and cur_alloc_val == "single")
                valid_u = (
                    str(cur_unit_val)
                    if cur_unit_val is not None and any(str(u["id"]) == str(cur_unit_val) for u in units)
                    else None
                )
                dd = ft.Dropdown(
                    label="واحد (برای تخصیص تکی)",
                    options=unit_opts,
                    value=valid_u if enable_single else None,
                    disabled=not enable_single,
                )
                return _bind_dropdown_change(dd, on_unit_change)

            alloc_host = ft.Container(
                content=_build_alloc_dropdown(default_cat, state_box["alloc_val"]),
                padding=0,
            )
            unit_host = ft.Container(
                content=_build_unit_dropdown(default_cat, state_box["alloc_val"], state_box["unit_val"]),
                padding=0,
            )

            desc = ft.TextField(
                label="توضیحات (الزامی برای دسته سایر)" if is_other_init else "توضیحات",
                hint_text="برای دسته «سایر» شرح هزینه را بنویسید" if is_other_init else "",
                text_align=ft.TextAlign.RIGHT,
            )

            status_msg = ft.Text("", size=12, weight=ft.FontWeight.BOLD)

            def set_form_status(text: str, is_error: bool = False):
                status_msg.value = text
                status_msg.color = "#c53030" if is_error else "#276749"
                try:
                    status_msg.update()
                except Exception:
                    pass
                notify(text, error=is_error)

            def on_cat_change(e):
                val_id = getattr(getattr(e, "control", None), "value", None) or cat_dd.value
                if val_id is not None:
                    cat_dd.value = str(val_id)
                selected = next((c for c in cats if str(c["id"]) == str(cat_dd.value)), None)
                is_other = _is_other_category(selected)
                is_water = _is_water_cat_dict(selected)
                desc.label = "توضیحات (الزامی برای دسته سایر)" if is_other else "توضیحات"
                desc.hint_text = "برای دسته «سایر» شرح هزینه را بنویسید" if is_other else ""
                _set_tf_error(desc, None)

                if is_water:
                    state_box["alloc_val"] = "water"
                    state_box["unit_val"] = None
                elif is_other:
                    if state_box["alloc_val"] not in ("equal", "single"):
                        state_box["alloc_val"] = "equal"
                else:
                    state_box["alloc_val"] = "equal"
                    state_box["unit_val"] = None

                alloc_host.content = _build_alloc_dropdown(selected, state_box["alloc_val"])
                unit_host.content = _build_unit_dropdown(
                    selected, state_box["alloc_val"], state_box["unit_val"]
                )
                for ctrl in (desc, alloc_host, unit_host, cat_dd):
                    try:
                        ctrl.update()
                    except Exception:
                        pass
                try:
                    page.update()
                except Exception:
                    pass

            _bind_dropdown_change(cat_dd, on_cat_change)

            pay_date_state = {"y": int(jy), "m": int(jm), "d": int(jd)}

            def _bind_pay_dd(dd_ctrl, key_name: str, default_val: int):
                def _on_sel(ev):
                    raw_v = getattr(getattr(ev, "control", None), "value", None)
                    if raw_v is None or raw_v == "":
                        raw_v = getattr(dd_ctrl, "value", None)
                    try:
                        pay_date_state[key_name] = int(raw_v)
                        dd_ctrl.value = str(int(raw_v))
                    except Exception:
                        pay_date_state[key_name] = int(default_val)
                    try:
                        dd_ctrl.update()
                    except Exception:
                        pass

                try:
                    dd_ctrl.on_change = _on_sel
                except Exception:
                    pass
                try:
                    if hasattr(dd_ctrl, "on_select"):
                        dd_ctrl.on_select = _on_sel
                except Exception:
                    pass
                return dd_ctrl

            y_dd = ft.Dropdown(
                label="سال",
                options=[ft.dropdown.Option(key=str(y), text=str(y)) for y in range(jy - 1, jy + 2)],
                value=str(jy),
            )
            m_dd = ft.Dropdown(
                label="ماه",
                options=[ft.dropdown.Option(key=str(i), text=MONTH_NAMES[i]) for i in range(1, 13)],
                value=str(jm),
            )
            d_dd = ft.Dropdown(
                label="روز",
                options=[ft.dropdown.Option(key=str(i), text=str(i)) for i in range(1, 32)],
                value=str(jd),
            )
            _bind_pay_dd(y_dd, "y", jy)
            _bind_pay_dd(m_dd, "m", jm)
            _bind_pay_dd(d_dd, "d", jd)
            invoice_path = {"value": None}
            invoice_label = ft.Text("فاکتور: انتخاب نشده", size=12, color="#718096")
            invoice_preview = ft.Image(src="", width=140, height=140, visible=False, border_radius=8)

            def on_picked(path, name):
                invoice_path["value"] = path
                invoice_label.value = f"فاکتور انتخاب‌شده: {name}"
                invoice_preview.src = path
                invoice_preview.visible = True
                page.update()

            def on_clear_picked(e):
                invoice_path["value"] = None
                invoice_label.value = "فاکتور: انتخاب نشده"
                invoice_preview.visible = False
                page.update()

            def save(e):
                def _do():
                    try:
                        if not cats or not cat_dd.value:
                            set_form_status("خطا: دسته هزینه وجود ندارد", is_error=True)
                            return
                        cat = next(c for c in cats if str(c["id"]) == str(cat_dd.value))
                        is_other = _is_other_category(cat)
                        is_water = _is_water_cat_dict(cat)

                        desc_val = (desc.value or "").strip()
                        if is_other:
                            if not desc_val:
                                _set_tf_error(
                                    desc,
                                    "وارد کردن توضیحات برای دسته «سایر» الزامی است",
                                )
                                try:
                                    desc.update()
                                except Exception:
                                    pass
                                set_form_status(
                                    "ثبت انجام نشد: توضیحات برای دسته «سایر» الزامی است",
                                    is_error=True,
                                )
                                return
                            _set_tf_error(desc, None)
                            final_title = desc_val
                        else:
                            _set_tf_error(desc, None)
                            final_title = cat["name"]

                        if not (amount.value or "").strip():
                            set_form_status("ثبت انجام نشد: مبلغ را وارد کنید", is_error=True)
                            return
                        am = parse_money(amount.value)
                        if am <= 0:
                            set_form_status("ثبت انجام نشد: مبلغ نامعتبر است", is_error=True)
                            return

                        sel_y = int(y_dd.value or pay_date_state["y"])
                        sel_m = int(m_dd.value or pay_date_state["m"])
                        sel_d = int(d_dd.value or pay_date_state["d"])
                        d = jalali_to_gregorian(sel_y, sel_m, sel_d)

                        cur_alloc_ctrl = getattr(alloc_host, "content", None)
                        raw_alloc = getattr(cur_alloc_ctrl, "value", None) or state_box["alloc_val"]
                        if is_water:
                            allocation = "water"
                        elif is_other:
                            allocation = str(raw_alloc) if str(raw_alloc) in ("equal", "single") else "equal"
                        else:
                            allocation = "equal"

                        cur_unit_ctrl = getattr(unit_host, "content", None)
                        raw_unit = getattr(cur_unit_ctrl, "value", None) or state_box["unit_val"]
                        single = int(raw_unit) if allocation == "single" and raw_unit else None
                        if allocation == "single" and not single:
                            set_form_status(
                                "ثبت انجام نشد: لطفاً واحد مورد نظر برای تخصیص تکی را انتخاب کنید",
                                is_error=True,
                            )
                            return

                        status_msg.value = "در حال ذخیره هزینه..."
                        status_msg.color = "#2b6cb0"
                        try:
                            status_msg.update()
                        except Exception:
                            pass

                        db.add_expense(
                            title=final_title,
                            category_id=cat["id"],
                            amount=am,
                            d=d,
                            description=desc.value or "",
                            allocation=allocation,
                            single_unit_id=single,
                            invoice_src=invoice_path["value"],
                        )
                        amount.value = ""
                        desc.value = ""
                        _set_tf_error(desc, None)
                        invoice_path["value"] = None
                        invoice_label.value = "فاکتور: انتخاب نشده"
                        invoice_preview.visible = False
                        state_box["unit_val"] = None
                        if is_other:
                            state_box["alloc_val"] = "equal"
                        alloc_host.content = _build_alloc_dropdown(cat, state_box["alloc_val"])
                        unit_host.content = _build_unit_dropdown(
                            cat, state_box["alloc_val"], state_box["unit_val"]
                        )
                        for ctrl in (amount, desc, alloc_host, unit_host, invoice_label, invoice_preview):
                            try:
                                ctrl.update()
                            except Exception:
                                pass
                        set_form_status(
                            f"با موفقیت ثبت شد: هزینه «{final_title}» به مبلغ {fmt_money(am)} تومان ذخیره گردید",
                            is_error=False,
                        )
                    except Exception as ex:
                        set_form_status(f"ثبت انجام نشد (خطا): {ex}", is_error=True)

                _run_locked(e, _do)

            set_content(
                [
                    cat_dd,
                    amount,
                    alloc_host,
                    unit_host,
                    y_dd,
                    m_dd,
                    d_dd,
                    desc,
                    invoice_label,
                    invoice_preview,
                    ft.Row(
                        [
                            ft.OutlinedButton(
                                "انتخاب عکس فاکتور از گالری",
                                icon=ft.Icons.PHOTO_LIBRARY,
                                on_click=lambda e: pick_file(on_picked, is_image=True),
                            ),
                            ft.TextButton("پاک کردن عکس", on_click=on_clear_picked),
                        ]
                    ),
                    status_msg,
                    _btn("ثبت هزینه", on_click=save, bgcolor="#2b6cb0", color="white"),
                    ft.TextButton("بازگشت به داشبورد", on_click=show_dashboard),
                ],
                "ثبت هزینه",
            )
        except Exception as ex:
            notify(f"خطا در باز کردن فرم هزینه: {ex}", error=True)
            set_content(
                [
                    ft.Text(f"خطا در باز کردن فرم هزینه: {ex}", color="#c53030", weight=ft.FontWeight.BOLD),
                    _btn("تلاش مجدد", on_click=show_add_expense),
                    ft.TextButton("بازگشت به داشبورد", on_click=show_dashboard),
                ],
                "ثبت هزینه",
            )

    def show_edit_expense(exp_id: int):
        try:
            exp = db.get_expense(exp_id)
            if not exp:
                notify("هزینه یافت نشد", error=True)
                show_expense_list()
                return

            cats = db.list_categories() or []
            units = db.list_units(active_only=True) or []
            jy, jm, jd = iso_to_jalali_tuple(exp["date"])
            cur_jy, _, _ = today_jalali()
            years = sorted(set(list(range(cur_jy - 2, cur_jy + 2)) + [jy]))

            selected_cat = next(
                (c for c in cats if str(c["id"]) == str(exp.get("category_id"))),
                cats[0] if cats else None,
            )
            is_other_init = _is_other_category(selected_cat)

            init_desc_val = (exp.get("description") or "").strip()
            if is_other_init and not init_desc_val:
                init_desc_val = (exp.get("title") or "").strip()

            desc = ft.TextField(
                label="توضیحات (الزامی برای دسته سایر)" if is_other_init else "توضیحات",
                hint_text="برای دسته «سایر» شرح هزینه را بنویسید" if is_other_init else "",
                value=init_desc_val,
                text_align=ft.TextAlign.RIGHT,
            )
            amount = make_money_field(
                label="مبلغ (تومان)",
                initial_value=fmt_money(exp["amount"]),
            )
            cat_opts = [ft.dropdown.Option(key=str(c["id"]), text=str(c["name"])) for c in cats]
            cat_dd = ft.Dropdown(
                label="دسته",
                options=cat_opts,
                value=str(selected_cat["id"]) if selected_cat else None,
            )

            def on_cat_change(e):
                val_id = getattr(getattr(e, "control", None), "value", None) or cat_dd.value
                if val_id is not None:
                    cat_dd.value = str(val_id)
                sel = next((c for c in cats if str(c["id"]) == str(cat_dd.value)), None)
                is_other = _is_other_category(sel)
                desc.label = "توضیحات (الزامی برای دسته سایر)" if is_other else "توضیحات"
                desc.hint_text = "برای دسته «سایر» شرح هزینه را بنویسید" if is_other else ""
                _set_tf_error(desc, None)
                for ctrl in (desc, cat_dd):
                    try:
                        ctrl.update()
                    except Exception:
                        pass
                page.update()

            cat_dd.on_change = on_cat_change

            alloc = ft.Dropdown(
                label="تخصیص",
                options=[
                    ft.dropdown.Option(key="equal", text="مساوی بین واحدها"),
                    ft.dropdown.Option(
                        key="water", text="بر اساس نفرات همان ماه (آب — بدون ساکن = 0)"
                    ),
                    ft.dropdown.Option(key="single", text="فقط یک واحد"),
                ],
                value=exp.get("allocation") or "equal",
            )
            unit_dd = ft.Dropdown(
                label="واحد (برای تخصیص تکی)",
                options=[
                    ft.dropdown.Option(key=str(u["id"]), text=f"واحد {u['number']}") for u in units
                ],
                value=str(exp["single_unit_id"]) if exp.get("single_unit_id") else None,
            )
            edit_pay_date_state = {"y": int(jy), "m": int(jm), "d": int(jd)}

            def _bind_edit_pay_dd(dd_ctrl, key_name: str, default_val: int):
                def _on_sel(ev):
                    raw_v = getattr(getattr(ev, "control", None), "value", None)
                    if raw_v is None or raw_v == "":
                        raw_v = getattr(dd_ctrl, "value", None)
                    try:
                        edit_pay_date_state[key_name] = int(raw_v)
                        dd_ctrl.value = str(int(raw_v))
                    except Exception:
                        edit_pay_date_state[key_name] = int(default_val)
                    try:
                        dd_ctrl.update()
                    except Exception:
                        pass

                try:
                    dd_ctrl.on_change = _on_sel
                except Exception:
                    pass
                try:
                    if hasattr(dd_ctrl, "on_select"):
                        dd_ctrl.on_select = _on_sel
                except Exception:
                    pass
                return dd_ctrl

            y_dd = ft.Dropdown(
                label="سال",
                options=[ft.dropdown.Option(key=str(y), text=str(y)) for y in years],
                value=str(jy),
            )
            m_dd = ft.Dropdown(
                label="ماه",
                options=[ft.dropdown.Option(key=str(i), text=MONTH_NAMES[i]) for i in range(1, 13)],
                value=str(jm),
            )
            d_dd = ft.Dropdown(
                label="روز",
                options=[ft.dropdown.Option(key=str(i), text=str(i)) for i in range(1, 32)],
                value=str(jd),
            )
            _bind_edit_pay_dd(y_dd, "y", jy)
            _bind_edit_pay_dd(m_dd, "m", jm)
            _bind_edit_pay_dd(d_dd, "d", jd)


            existing_inv = exp.get("invoice_path") or ""
            abs_existing = db.media_abs(existing_inv) if existing_inv else Path()
            has_existing_file = bool(existing_inv) and abs_existing.is_file()

            invoice_state = {"new_path": None, "remove": False}
            invoice_label = ft.Text(
                f"فاکتور فعلی: {existing_inv.split('/')[-1]}" if existing_inv else "فاکتور: ندارد",
                size=12,
                color="#2b6cb0" if existing_inv else "#718096",
            )
            invoice_preview = ft.Image(
                src=str(abs_existing) if has_existing_file else "",
                width=150,
                height=150,
                visible=has_existing_file,
                border_radius=8,
            )

            def on_picked(path, name):
                invoice_state["new_path"] = path
                invoice_state["remove"] = False
                invoice_label.value = f"فاکتور جدید: {name}"
                invoice_preview.src = path
                invoice_preview.visible = True
                page.update()

            def on_remove_inv(e):
                invoice_state["new_path"] = None
                invoice_state["remove"] = True
                invoice_label.value = "فاکتور: حذف خواهد شد"
                invoice_preview.visible = False
                page.update()

            def save(e):
                def _do():
                    try:
                        if not cats or not cat_dd.value:
                            raise ValueError("دسته هزینه وجود ندارد")
                        cat = next(c for c in cats if str(c["id"]) == str(cat_dd.value))
                        is_other = _is_other_category(cat)
    
                        desc_val = (desc.value or "").strip()
                        if is_other:
                            if not desc_val:
                                _set_tf_error(desc, "وارد کردن توضیحات برای دسته «سایر» الزامی است")
                                try:
                                    desc.update()
                                except Exception:
                                    pass
                                page.update()
                                notify(
                                    "اخطار: لطفاً توضیحات را برای دسته «سایر» وارد کنید", error=True
                                )
                                return
                            _set_tf_error(desc, None)
                            final_title = desc_val
                        else:
                            _set_tf_error(desc, None)
                            final_title = cat["name"]
    
                        if not (amount.value or "").strip():
                            raise ValueError("مبلغ را وارد کنید")
                        am = parse_money(amount.value)
                        if am <= 0:
                            raise ValueError("مبلغ نامعتبر")
    
                        sel_y = int(y_dd.value or edit_pay_date_state["y"])
                        sel_m = int(m_dd.value or edit_pay_date_state["m"])
                        sel_d = int(d_dd.value or edit_pay_date_state["d"])
                        d = jalali_to_gregorian(sel_y, sel_m, sel_d)
                        allocation = alloc.value or "equal"
                        single = int(unit_dd.value) if allocation == "single" and unit_dd.value else None
                        if allocation == "single" and not single:
                            raise ValueError("واحد را انتخاب کنید")
    
                        res_map = {}
                        for uid_k, tf_ctrl in res_fields.items():
                            raw_r = normalize_digits(tf_ctrl.value or "0").strip()
                            res_map[uid_k] = max(0, int(raw_r)) if raw_r.isdigit() else 0
                        ry_sel = int(res_y_dd.value or jy)
                        rm_sel = int(res_m_dd.value or jm)
                        res_eff_date = jalali_to_gregorian(ry_sel, rm_sel, 1)
                        db.update_period_residents_batch(
                            res_eff_date, res_map, target_year=ry_sel, target_month=rm_sel
                        )
    
                        db.update_expense(
                            exp_id=exp_id,
                            title=final_title,
                            category_id=cat["id"],
                            amount=am,
                            d=d,
                            description=desc.value or "",
                            allocation=allocation,
                            single_unit_id=single,
                            invoice_src=invoice_state["new_path"],
                            remove_invoice=invoice_state["remove"],
                        )
                        notify("هزینه و تعداد نفرات ویرایش و محاسبات به‌روزرسانی شد")
                        show_expense_list(replace_view=True)
                    except Exception as ex:
                        notify(f"خطا: {ex}", error=True)

                _run_locked(e, _do)

            def do_delete(e):
                if _busy_action["lock"]:
                    return
                _busy_action["lock"] = True
                try:
                    db.delete_expense(exp_id)
                    notify("هزینه حذف شد")
                    show_expense_list(replace_view=True)
                except Exception as ex:
                    notify(f"خطا در حذف هزینه: {ex}", error=True)
                finally:
                    _busy_action["lock"] = False

            # انتخاب ماه شروع اعمال تعداد نفرات (از همین ماه به بعد محاسبه می‌شود و کاری به ماه‌های قبل ندارد)
            res_y_dd = ft.Dropdown(
                label="سال اعمال نفرات",
                options=[ft.dropdown.Option(key=str(y), text=str(y)) for y in years],
                value=str(jy),
                expand=True,
            )
            res_m_dd = ft.Dropdown(
                label="ماه اعمال نفرات",
                options=[ft.dropdown.Option(key=str(i), text=MONTH_NAMES[i]) for i in range(1, 13)],
                value=str(jm),
                expand=True,
            )
            res_header_txt = ft.Text("", size=12, weight=ft.FontWeight.BOLD, color="#2b6cb0")
            res_fields = {}
            res_list_col = ft.Column(spacing=4)

            def _load_res_for_selected_month(e=None):
                ry_v = int(res_y_dd.value or jy)
                rm_v = int(res_m_dd.value or jm)
                sample_d = jalali_to_gregorian(ry_v, rm_v, 1)
                _, _, _, p_units = db.get_period_residents_list(sample_d)
                res_header_txt.value = (
                    f"تعداد نفرات در {MONTH_NAMES.get(rm_v, '')} {ry_v} "
                    f"(فقط از این ماه به بعد محاسبه می‌شود؛ ماه‌های قبل تغییر نمی‌کنند):"
                )
                res_fields.clear()
                res_list_col.controls.clear()
                for pu in p_units:
                    tf_r = ft.TextField(
                        value=str(int(pu.get("period_residents") or 0)),
                        width=64,
                        height=40,
                        text_align=ft.TextAlign.CENTER,
                        keyboard_type=ft.KeyboardType.NUMBER,
                        content_padding=6,
                    )
                    res_fields[pu["id"]] = tf_r
                    res_list_col.controls.append(
                        ft.Row(
                            [
                                ft.Text(
                                    f"واحد {pu['number']} ({pu.get('owner_name') or '—'}):",
                                    size=12,
                                    expand=True,
                                ),
                                tf_r,
                                ft.Text("نفر", size=11, color="#718096"),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        )
                    )
                if e is not None:
                    page.update()

            res_y_dd.on_change = _load_res_for_selected_month
            res_m_dd.on_change = _load_res_for_selected_month
            _load_res_for_selected_month(None)

            residents_box = ft.Container(
                bgcolor="#ebf8ff",
                border=_border_all(1, "#90cdf4"),
                border_radius=10,
                padding=10,
                content=ft.Column(
                    [
                        res_header_txt,
                        ft.Row([res_y_dd, res_m_dd]),
                        res_list_col,
                    ],
                    spacing=6,
                ),
            )

            set_content(
                [
                    ft.Text(f"ویرایش هزینه #{exp_id}", weight=ft.FontWeight.BOLD, size=15),
                    cat_dd,
                    amount,
                    alloc,
                    unit_dd,
                    y_dd,
                    m_dd,
                    d_dd,
                    desc,
                    residents_box,
                    invoice_label,
                    invoice_preview,
                    ft.Row(
                        [
                            ft.OutlinedButton(
                                "تغییر عکس از گالری",
                                icon=ft.Icons.PHOTO_LIBRARY,
                                on_click=lambda e: pick_file(on_picked, is_image=True),
                            ),
                            ft.TextButton(
                                "حذف عکس",
                                on_click=on_remove_inv,
                            ),
                        ]
                    ),
                    _btn(
                        "ذخیره تغییرات", on_click=save, bgcolor="#276749", color="white", width=999
                    ),
                    _btn(
                        "حذف کامل این هزینه",
                        icon=ft.Icons.DELETE_FOREVER,
                        on_click=do_delete,
                        bgcolor="#c53030",
                        color="white",
                        width=999,
                    ),
                    ft.TextButton("← بازگشت به لیست هزینه‌ها", on_click=show_expense_list),
                ],
                f"ویرایش هزینه #{exp_id}",
            )
        except Exception as ex:
            notify(f"خطا: {ex}", error=True)
            show_expense_list()

    def show_fixed_charge(e=None):
        jy, jm, jd = today_jalali()
        units = db.list_units(active_only=True)
        title = ft.TextField(
            label="عنوان", value=f"شارژ ثابت {MONTH_NAMES.get(jm, '')} {jy}"
        )
        amount = make_money_field(label="مبلغ هر واحد (تومان)")
        y_dd = ft.Dropdown(
            label="سال",
            options=[ft.dropdown.Option(str(y), str(y)) for y in range(jy - 1, jy + 2)],
            value=str(jy),
            width=100,
        )
        m_dd = ft.Dropdown(
            label="ماه",
            options=[ft.dropdown.Option(str(i), MONTH_NAMES[i]) for i in range(1, 13)],
            value=str(jm),
            width=120,
        )
        d_dd = ft.Dropdown(
            label="روز",
            options=[ft.dropdown.Option(str(i), str(i)) for i in range(1, 32)],
            value=str(jd),
            width=80,
        )

        def save(e):
            def _do():
                try:
                    per = parse_money(amount.value)
                    if per <= 0:
                        raise ValueError("مبلغ نامعتبر")
                    d = jalali_to_gregorian(int(y_dd.value), int(m_dd.value), int(d_dd.value))
                    db.add_fixed_charge_per_unit(title.value or "شارژ ثابت", per, d)
                    notify(f"شارژ ثبت شد: هر واحد {fmt_money(per)}")
                    show_dashboard()
                except Exception as ex:
                    notify(f"خطا: {ex}", error=True)

            _run_locked(e, _do)

        set_content(
            [
                ft.Text(
                    f"مبلغ عیناً برای هر {len(units)} واحد ثبت می‌شود (تقسیم نمی‌شود).",
                    size=12,
                    color="#2b6cb0",
                ),
                title,
                amount,
                ft.Row([y_dd, m_dd, d_dd]),
                _btn("ثبت شارژ ثابت", on_click=save, bgcolor="#276749", color="white"),
                ft.TextButton("انصراف", on_click=show_dashboard),
            ],
            "شارژ ثابت",
        )

    def show_add_payment(e=None):
        try:
            units = db.list_units(active_only=True) or []
            jy, jm, jd = today_jalali()

            _, _, _, cur_fund_val = db.fund_status()
            fund_live_text = ft.Text(
                f"موجودی فعلی صندوق: {fmt_money(cur_fund_val)} تومان",
                size=13,
                weight=ft.FontWeight.BOLD,
                color="#276749",
            )

            pay_state = {"unit_id": None, "y": int(jy), "m": int(jm), "d": int(jd)}

            def _bind_dd_safe(dd_ctrl, on_handler):
                try:
                    dd_ctrl.on_change = on_handler
                except Exception:
                    pass
                try:
                    if hasattr(dd_ctrl, "on_select"):
                        dd_ctrl.on_select = on_handler
                except Exception:
                    pass
                return dd_ctrl

            unit_dd = ft.Dropdown(
                label="واحد",
                options=[
                    ft.dropdown.Option(
                        key=str(u["id"]),
                        text=f"واحد {u['number']} — {u.get('owner_name') or ''}",
                    )
                    for u in units
                ],
            )

            def on_unit_sel(ev):
                rv = getattr(getattr(ev, "control", None), "value", None) or unit_dd.value
                if rv is not None and rv != "":
                    unit_dd.value = str(rv)
                    pay_state["unit_id"] = str(rv)

            _bind_dd_safe(unit_dd, on_unit_sel)

            amount = make_money_field(label="مبلغ (تومان)")

            y_dd = ft.Dropdown(
                label="سال",
                options=[ft.dropdown.Option(key=str(y), text=str(y)) for y in range(jy - 1, jy + 2)],
                value=str(jy),
            )
            m_dd = ft.Dropdown(
                label="ماه",
                options=[ft.dropdown.Option(key=str(i), text=MONTH_NAMES[i]) for i in range(1, 13)],
                value=str(jm),
            )
            d_dd = ft.Dropdown(
                label="روز",
                options=[ft.dropdown.Option(key=str(i), text=str(i)) for i in range(1, 32)],
                value=str(jd),
            )

            def _bind_pay_dd(dd_ctrl, key_name: str, default_val: int):
                def _on_sel(ev):
                    raw_v = getattr(getattr(ev, "control", None), "value", None)
                    if raw_v is None or raw_v == "":
                        raw_v = getattr(dd_ctrl, "value", None)
                    try:
                        iv = int(raw_v)
                        pay_state[key_name] = iv
                        dd_ctrl.value = str(iv)
                    except Exception:
                        pay_state[key_name] = int(default_val)
                    try:
                        dd_ctrl.update()
                    except Exception:
                        pass

                return _bind_dd_safe(dd_ctrl, _on_sel)

            _bind_pay_dd(y_dd, "y", jy)
            _bind_pay_dd(m_dd, "m", jm)
            _bind_pay_dd(d_dd, "d", jd)

            desc = ft.TextField(label="توضیحات", text_align=ft.TextAlign.RIGHT)
            receipt_path = {"value": None}
            receipt_label = ft.Text("رسید: انتخاب نشده", size=12, color="#718096")
            receipt_preview = ft.Image(src="", width=140, height=140, visible=False, border_radius=8)

            status_msg = ft.Text("", size=12, weight=ft.FontWeight.BOLD)

            def set_pay_status(text: str, is_error: bool = False):
                status_msg.value = text
                status_msg.color = "#c53030" if is_error else "#276749"
                try:
                    status_msg.update()
                except Exception:
                    pass
                notify(text, error=is_error)

            def on_picked(path, name):
                receipt_path["value"] = path
                receipt_label.value = f"رسید انتخاب‌شده: {name}"
                receipt_preview.src = path
                receipt_preview.visible = True
                page.update()

            def on_clear_picked(e):
                receipt_path["value"] = None
                receipt_label.value = "رسید: انتخاب نشده"
                receipt_preview.visible = False
                page.update()

            def save(e):
                def _do():
                    try:
                        uid_raw = unit_dd.value or pay_state["unit_id"]
                        if not uid_raw:
                            set_pay_status("ثبت انجام نشد: واحد را انتخاب کنید", is_error=True)
                            return
                        if not (amount.value or "").strip():
                            set_pay_status("ثبت انجام نشد: مبلغ را وارد کنید", is_error=True)
                            return
                        am = parse_money(amount.value)
                        if am <= 0:
                            set_pay_status("ثبت انجام نشد: مبلغ نامعتبر است", is_error=True)
                            return

                        sel_y = int(y_dd.value or pay_state["y"])
                        sel_m = int(m_dd.value or pay_state["m"])
                        sel_d = int(d_dd.value or pay_state["d"])
                        d = jalali_to_gregorian(sel_y, sel_m, sel_d)

                        status_msg.value = "در حال ثبت پرداخت و به‌روزرسانی صندوق..."
                        status_msg.color = "#2b6cb0"
                        try:
                            status_msg.update()
                        except Exception:
                            pass

                        db.add_payment(
                            unit_id=int(uid_raw),
                            amount=am,
                            d=d,
                            description=desc.value or "",
                            receipt_src=receipt_path["value"],
                        )

                        _, _, _, updated_fund = db.fund_status()
                        fund_live_text.value = f"موجودی فعلی صندوق: {fmt_money(updated_fund)} تومان"
                        unit_obj = next((u for u in units if str(u["id"]) == str(uid_raw)), None)
                        u_num = unit_obj["number"] if unit_obj else uid_raw
                        j_saved_str = f"{sel_y:04d}/{sel_m:02d}/{sel_d:02d}"

                        amount.value = ""
                        desc.value = ""
                        receipt_path["value"] = None
                        receipt_label.value = "رسید: انتخاب نشده"
                        receipt_preview.visible = False

                        for ctrl in (fund_live_text, amount, desc, receipt_label, receipt_preview):
                            try:
                                ctrl.update()
                            except Exception:
                                pass

                        set_pay_status(
                            f"با موفقیت ثبت شد: پرداخت واحد {u_num} به مبلغ {fmt_money(am)} تومان در تاریخ {j_saved_str} ذخیره و به صندوق اضافه شد",
                            is_error=False,
                        )
                    except Exception as ex:
                        set_pay_status(f"ثبت انجام نشد (خطا): {ex}", is_error=True)

                _run_locked(e, _do)

            set_content(
                [
                    ft.Container(
                        content=fund_live_text,
                        bgcolor="white",
                        padding=10,
                        border_radius=8,
                    ),
                    unit_dd,
                    amount,
                    y_dd,
                    m_dd,
                    d_dd,
                    desc,
                    receipt_label,
                    receipt_preview,
                    ft.Row(
                        [
                            ft.OutlinedButton(
                                "انتخاب عکس رسید از گالری",
                                icon=ft.Icons.PHOTO_LIBRARY,
                                on_click=lambda e: pick_file(on_picked, is_image=True),
                            ),
                            ft.TextButton("پاک کردن عکس", on_click=on_clear_picked),
                        ]
                    ),
                    status_msg,
                    _btn(
                        "ثبت پرداخت", on_click=save, bgcolor="#276749", color="white"
                    ),
                    ft.TextButton("بازگشت به داشبورد", on_click=lambda ev: show_dashboard(replace=True)),
                ],
                "ثبت پرداخت",
            )
        except Exception as ex:
            notify(f"خطا در باز کردن فرم پرداخت: {ex}", error=True)
            show_dashboard(replace=True)

    def show_edit_payment(pay_id: int):
        try:
            pay = db.get_payment(pay_id)
            if not pay:
                notify("پرداخت یافت نشد", error=True)
                show_payment_list()
                return

            units = db.list_units(active_only=False) or []
            jy, jm, jd = iso_to_jalali_tuple(pay["date"])
            cur_jy, _, _ = today_jalali()
            years = sorted(set(list(range(cur_jy - 2, cur_jy + 2)) + [jy]))

            unit_dd = ft.Dropdown(
                label="واحد",
                options=[
                    ft.dropdown.Option(
                        key=str(u["id"]),
                        text=f"واحد {u['number']} — {u.get('owner_name') or ''}",
                    )
                    for u in units
                ],
                value=str(pay["unit_id"]),
            )
            amount = make_money_field(
                label="مبلغ (تومان)",
                initial_value=fmt_money(pay["amount"]),
            )
            y_dd = ft.Dropdown(
                label="سال",
                options=[ft.dropdown.Option(key=str(y), text=str(y)) for y in years],
                value=str(jy),
            )
            m_dd = ft.Dropdown(
                label="ماه",
                options=[ft.dropdown.Option(key=str(i), text=MONTH_NAMES[i]) for i in range(1, 13)],
                value=str(jm),
            )
            d_dd = ft.Dropdown(
                label="روز",
                options=[ft.dropdown.Option(key=str(i), text=str(i)) for i in range(1, 32)],
                value=str(jd),
            )
            desc = ft.TextField(
                label="توضیحات", value=pay.get("description") or "", text_align=ft.TextAlign.RIGHT
            )

            existing_rcpt = pay.get("receipt_path") or ""
            abs_existing = db.media_abs(existing_rcpt) if existing_rcpt else Path()
            has_existing_file = bool(existing_rcpt) and abs_existing.is_file()

            receipt_state = {"new_path": None, "remove": False}
            receipt_label = ft.Text(
                f"رسید فعلی: {existing_rcpt.split('/')[-1]}" if existing_rcpt else "رسید: ندارد",
                size=12,
                color="#276749" if existing_rcpt else "#718096",
            )
            receipt_preview = ft.Image(
                src=str(abs_existing) if has_existing_file else "",
                width=150,
                height=150,
                visible=has_existing_file,
                border_radius=8,
            )

            def on_picked(path, name):
                receipt_state["new_path"] = path
                receipt_state["remove"] = False
                receipt_label.value = f"رسید جدید: {name}"
                receipt_preview.src = path
                receipt_preview.visible = True
                page.update()

            def on_remove_rcpt(e):
                receipt_state["new_path"] = None
                receipt_state["remove"] = True
                receipt_label.value = "رسید: حذف خواهد شد"
                receipt_preview.visible = False
                page.update()

            def save(e):
                def _do():
                    try:
                        if not unit_dd.value:
                            raise ValueError("واحد را انتخاب کنید")
                        if not (amount.value or "").strip():
                            raise ValueError("مبلغ را وارد کنید")
                        am = parse_money(amount.value)
                        if am <= 0:
                            raise ValueError("مبلغ نامعتبر")
                        d = jalali_to_gregorian(int(y_dd.value), int(m_dd.value), int(d_dd.value))
                        db.update_payment(
                            pay_id=pay_id,
                            unit_id=int(unit_dd.value),
                            amount=am,
                            d=d,
                            description=desc.value or "",
                            receipt_src=receipt_state["new_path"],
                            remove_receipt=receipt_state["remove"],
                        )
                        notify("پرداخت ویرایش و مانده واحدها به ماه‌های بعد منتقل شد")
                        show_payment_list()
                    except Exception as ex:
                        notify(f"خطا: {ex}", error=True)

                _run_locked(e, _do)

            def do_delete(e):
                try:
                    db.delete_payment(pay_id)
                    notify("پرداخت حذف شد")
                    show_payment_list()
                except Exception as ex:
                    notify(f"خطا در حذف: {ex}", error=True)

            set_content(
                [
                    ft.Text(f"ویرایش پرداخت #{pay_id}", weight=ft.FontWeight.BOLD, size=15),
                    unit_dd,
                    amount,
                    y_dd,
                    m_dd,
                    d_dd,
                    desc,
                    receipt_label,
                    receipt_preview,
                    ft.Row(
                        [
                            ft.OutlinedButton(
                                "تغییر عکس از گالری",
                                icon=ft.Icons.PHOTO_LIBRARY,
                                on_click=lambda e: pick_file(on_picked, is_image=True),
                            ),
                            ft.TextButton(
                                "حذف عکس",
                                on_click=on_remove_rcpt,
                            ),
                        ]
                    ),
                    _btn(
                        "ذخیره تغییرات", on_click=save, bgcolor="#276749", color="white", width=999
                    ),
                    _btn(
                        "حذف کامل این پرداخت",
                        icon=ft.Icons.DELETE_FOREVER,
                        on_click=do_delete,
                        bgcolor="#c53030",
                        color="white",
                        width=999,
                    ),
                    ft.TextButton("← بازگشت به لیست پرداخت‌ها", on_click=show_payment_list),
                ],
                f"ویرایش پرداخت #{pay_id}",
            )
        except Exception as ex:
            notify(f"خطا: {ex}", error=True)
            show_payment_list()

    def show_documents(e=None):
        invoices, receipts = db.list_documents()

        def _view_full_image(img_path: Path, title_str: str):
            if not img_path.is_file():
                notify("فایل تصویر یافت نشد", error=True)
                return

            def _close_img(ev):
                dlg.open = False
                page.update()

            dlg = ft.AlertDialog(
                title=ft.Text(title_str, size=14, weight=ft.FontWeight.BOLD),
                content=ft.Image(src=str(img_path), width=320, height=380),
                actions=[ft.TextButton("بستن", on_click=_close_img)],
            )
            _open_dialog(dlg)

        def _change_doc_photo(kind: str, item_id: int):
            def _after_pick(new_path, _name):
                try:
                    db.update_document_image(kind, item_id, new_src_path=new_path)
                    notify("عکس با موفقیت تغییر کرد")
                    show_documents()
                except Exception as ex:
                    notify(f"خطا در تغییر عکس: {ex}", error=True)

            pick_file(_after_pick, is_image=True)

        def _remove_doc_photo(kind: str, item_id: int):
            try:
                db.update_document_image(kind, item_id, remove=True)
                notify("عکس سند حذف شد")
                show_documents()
            except Exception as ex:
                notify(f"خطا در حذف عکس: {ex}", error=True)

        rows = []
        for inv in invoices:
            abs_path = db.media_abs(inv["invoice_path"])
            exists = abs_path.is_file()
            thumb = (
                ft.Image(src=str(abs_path), width=56, height=56, border_radius=6)
                if exists
                else ft.Icon(ft.Icons.BROKEN_IMAGE, size=40, color="#c53030")
            )
            rows.append(
                ft.Container(
                    bgcolor="white",
                    padding=10,
                    border_radius=10,
                    content=ft.Column(
                        [
                            ft.Row(
                                [
                                    thumb,
                                    ft.Column(
                                        [
                                            ft.Text(f"فاکتور: {inv['title']}", weight=ft.FontWeight.BOLD),
                                            ft.Text(
                                                f"{iso_to_jalali_str(inv['date'])} | {fmt_money(inv['amount'])} تومان",
                                                size=12,
                                                color="#4a5568",
                                            ),
                                        ],
                                        expand=True,
                                        spacing=2,
                                    ),
                                ]
                            ),
                            ft.Row(
                                [
                                    ft.OutlinedButton(
                                        "مشاهده",
                                        icon=ft.Icons.VISIBILITY,
                                        disabled=not exists,
                                        on_click=lambda ev, p=abs_path, t=inv["title"]: _view_full_image(p, t),
                                    ),
                                    ft.OutlinedButton(
                                        "تغییر عکس",
                                        icon=ft.Icons.PHOTO_LIBRARY,
                                        on_click=lambda ev, eid=inv["id"]: _change_doc_photo("invoice", eid),
                                    ),
                                    ft.TextButton(
                                        "حذف عکس",
                                        on_click=lambda ev, eid=inv["id"]: _remove_doc_photo("invoice", eid),
                                    ),
                                ],
                                wrap=True,
                            ),
                        ],
                        spacing=6,
                    ),
                )
            )

        for rc in receipts:
            abs_path = db.media_abs(rc["receipt_path"])
            exists = abs_path.is_file()
            thumb = (
                ft.Image(src=str(abs_path), width=56, height=56, border_radius=6)
                if exists
                else ft.Icon(ft.Icons.BROKEN_IMAGE, size=40, color="#c53030")
            )
            title_rc = f"رسید واحد {rc['unit_number']}"
            rows.append(
                ft.Container(
                    bgcolor="white",
                    padding=10,
                    border_radius=10,
                    content=ft.Column(
                        [
                            ft.Row(
                                [
                                    thumb,
                                    ft.Column(
                                        [
                                            ft.Text(title_rc, weight=ft.FontWeight.BOLD),
                                            ft.Text(
                                                f"{iso_to_jalali_str(rc['date'])} | {fmt_money(rc['amount'])} تومان",
                                                size=12,
                                                color="#4a5568",
                                            ),
                                        ],
                                        expand=True,
                                        spacing=2,
                                    ),
                                ]
                            ),
                            ft.Row(
                                [
                                    ft.OutlinedButton(
                                        "مشاهده",
                                        icon=ft.Icons.VISIBILITY,
                                        disabled=not exists,
                                        on_click=lambda ev, p=abs_path, t=title_rc: _view_full_image(p, t),
                                    ),
                                    ft.OutlinedButton(
                                        "تغییر عکس",
                                        icon=ft.Icons.PHOTO_LIBRARY,
                                        on_click=lambda ev, pid=rc["id"]: _change_doc_photo("receipt", pid),
                                    ),
                                    ft.TextButton(
                                        "حذف عکس",
                                        on_click=lambda ev, pid=rc["id"]: _remove_doc_photo("receipt", pid),
                                    ),
                                ],
                                wrap=True,
                            ),
                        ],
                        spacing=6,
                    ),
                )
            )

        set_content(
            [
                ft.Text(f"تعداد فاکتور: {len(invoices)} | تعداد رسید: {len(receipts)}", size=13, weight=ft.FontWeight.BOLD),
                ft.Column(rows or [ft.Text("سندی ثبت نشده است")], spacing=8),
                ft.TextButton("← بازگشت", on_click=show_dashboard),
            ],
            "اسناد و تصاویر",
        )

    def show_report(e=None):
        jy, jm, _ = today_jalali()
        y_dd = ft.Dropdown(
            label="سال",
            options=[ft.dropdown.Option(str(y), str(y)) for y in range(jy - 2, jy + 2)],
            value=str(jy),
            width=110,
        )
        m_dd = ft.Dropdown(
            label="ماه",
            options=[ft.dropdown.Option(str(i), MONTH_NAMES[i]) for i in range(1, 13)],
            value=str(jm),
            width=130,
        )
        result = ft.Column(spacing=8)
        print_status = ft.Text("", size=12, color="#276749")
        last_payload = {"data": None}

        def save_and_open_monthly_pdf(year_val, month_val, bal_rows, exp_rows, pay_rows):
            reports_dir = db.get_data_dir() / "reports" / "گزارش ساختمان" / "گزارش"
            reports_dir.mkdir(parents=True, exist_ok=True)
            pdf_path = reports_dir / f"gozaresh_yas_{year_val:04d}_{month_val:02d}.pdf"
            _, _, _, cur_fund_val = db.fund_status()
            generate_monthly_pdf(
                pdf_path,
                year_val,
                month_val,
                bal_rows,
                exp_rows,
                pay_rows,
                fund_current=cur_fund_val,
            )
            exported_pdf, opened = _open_and_export_pdf(pdf_path)
            return pdf_path, exported_pdf, opened

        def save_and_open_annual_pdf(year_val, unit_histories):
            reports_dir = db.get_data_dir() / "reports" / "گزارش ساختمان" / "گزارش"
            reports_dir.mkdir(parents=True, exist_ok=True)
            pdf_path = reports_dir / f"gozaresh_salane_vahedha_{year_val:04d}.pdf"
            generate_annual_pdf(pdf_path, year_val, unit_histories)
            exported_pdf, opened = _open_and_export_pdf(pdf_path)
            return pdf_path, exported_pdf, opened

        def show_comprehensive_annual_report(e=None):
            y_val = int(y_dd.value or jy)
            start_d = jalali_to_gregorian(y_val, 1, 1)
            end_d = jalali_to_gregorian(y_val + 1, 1, 1) - timedelta(days=1)
            comp = db.get_comprehensive_annual_report(y_val)
            units = comp.get("units") or []
            unit_histories = []
            for u in units:
                h = db.get_unit_history(u["id"], start_date=start_d, end_date=end_d)
                if h:
                    unit_histories.append({"unit": u, "hist": h})

            result.controls.clear()
            print_status.value = ""

            def _export_comp_pdf(ev):
                try:
                    reports_dir = db.get_data_dir() / "reports" / "گزارش ساختمان" / "گزارش"
                    reports_dir.mkdir(parents=True, exist_ok=True)
                    pdf_p = reports_dir / f"gozaresh_jame_salane_{y_val:04d}.pdf"
                    generate_comprehensive_annual_pdf(pdf_p, comp, unit_histories)
                    exp_p, _ = _open_and_export_pdf(pdf_p)
                    notify(
                        f"فایل PDF گزارش جامع سالانه ساخته شد: {pdf_p.name}"
                        + (f"\nدانلودها/گزارش ساختمان/گزارش: {exp_p}" if exp_p else "")
                    )
                except Exception as ex:
                    notify(f"خطا در ساخت PDF جامع سالانه: {ex}", error=True)

            tot_exp = int(comp.get("annual_total_expenses") or 0)
            tot_pay = int(comp.get("annual_total_payments") or 0)
            tot_net = int(comp.get("annual_net_flow") or 0)
            tot_unit_close = sum(int(x["hist"].get("closing_balance") or 0) for x in unit_histories)

            result.controls.append(
                ft.Container(
                    content=ft.Column(
                        [
                            ft.Text(
                                f"گزارش جامع سالانه ساختمان یاس — سال {y_val}",
                                weight=ft.FontWeight.BOLD,
                                size=15,
                                color="#1e3a5f",
                            ),
                            ft.Text(
                                f"جمع کل هزینه‌های سال ({comp.get('annual_expense_count', 0)} مورد): {fmt_money(tot_exp)} تومان",
                                size=12,
                                color="#c53030",
                            ),
                            ft.Text(
                                f"جمع کل پرداختی‌های سال ({comp.get('annual_payment_count', 0)} مورد): {fmt_money(tot_pay)} تومان",
                                size=12,
                                color="#276749",
                            ),
                            ft.Text(
                                f"خالص سالانه (هزینه منهای پرداخت): {fmt_money(tot_net)} تومان  |  "
                                f"مجموع مانده واحدها: {fmt_balance_status(tot_unit_close)}",
                                size=12,
                                weight=ft.FontWeight.BOLD,
                                color="#2b6cb0",
                            ),
                            _btn(
                                f"پرینت گزارش جامع سالانه {y_val} (PDF)",
                                icon=ft.Icons.PICTURE_AS_PDF,
                                on_click=_export_comp_pdf,
                                bgcolor="#276749",
                                color="white",
                                width=999,
                            ),
                        ],
                        spacing=4,
                    ),
                    bgcolor="#e2e8f0",
                    padding=12,
                    border_radius=8,
                )
            )

            result.controls.append(
                ft.Text(
                    f"عملکرد ماه به ماه سال {y_val} (فروردین تا اسفند)",
                    weight=ft.FontWeight.BOLD,
                    size=14,
                    color="#2b6cb0",
                )
            )

            for md in comp.get("months", []):
                m_num = int(md["month"])
                m_name = MONTH_NAMES.get(m_num, str(m_num))
                m_exp = int(md.get("total_expenses") or 0)
                m_pay = int(md.get("total_payments") or 0)
                m_net = int(md.get("net_flow") or 0)
                has_d = bool(md.get("has_data"))
                result.controls.append(
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Row(
                                    [
                                        ft.Text(
                                            f"{m_name} {y_val}" + ("" if has_d else " (بدون تراکنش)"),
                                            weight=ft.FontWeight.BOLD,
                                        ),
                                        ft.Text(
                                            f"اختلاف: {fmt_money(m_net)} تومان",
                                            weight=ft.FontWeight.BOLD,
                                            color="#c53030" if m_net > 0 else "#276749",
                                        ),
                                    ],
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                ),
                                ft.Text(
                                    f"هزینه ({md.get('expense_count', 0)} مورد): {fmt_money(m_exp)} تومان | "
                                    f"پرداخت ({md.get('payment_count', 0)} مورد): {fmt_money(m_pay)} تومان",
                                    size=12,
                                    color="#4a5568",
                                ),
                            ],
                            spacing=2,
                        ),
                        bgcolor="white",
                        padding=10,
                        border_radius=8,
                    )
                )

            result.controls.append(
                ft.Text(
                    f"خلاصه حساب تفکیکی واحدها در سال {y_val}",
                    weight=ft.FontWeight.BOLD,
                    size=14,
                    color="#276749",
                )
            )

            for item in unit_histories:
                hist = item["hist"]
                u = hist["unit"]
                closing = int(hist.get("closing_balance") or 0)
                c_color = "#c53030" if closing > 0 else ("#276749" if closing < 0 else "#2d3748")
                result.controls.append(
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Row(
                                    [
                                        ft.Text(
                                            f"واحد {u['number']} — {u.get('owner_name') or '—'}",
                                            weight=ft.FontWeight.BOLD,
                                        ),
                                        ft.TextButton(
                                            "جزئیات واحد",
                                            on_click=lambda ev, uid=u["id"]: show_unit_history(uid),
                                        ),
                                    ],
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                ),
                                ft.Text(
                                    f"مانده ابتدای سال: {fmt_balance_status(hist['balance_before_range'])}",
                                    size=12,
                                ),
                                ft.Text(
                                    f"هزینه سال: {fmt_money(hist['period_charges'])} تومان | "
                                    f"پرداخت سال: {fmt_money(hist['period_payments'])} تومان",
                                    size=12,
                                ),
                                ft.Text(
                                    f"مانده پایان سال: {fmt_balance_status(closing)}",
                                    weight=ft.FontWeight.BOLD,
                                    color=c_color,
                                ),
                            ],
                            spacing=2,
                        ),
                        bgcolor="white",
                        padding=10,
                        border_radius=8,
                    )
                )

            page.update()

        def show_annual_unit_report(e=None):
            y_val = int(y_dd.value or jy)
            start_d = jalali_to_gregorian(y_val, 1, 1)
            end_d = jalali_to_gregorian(y_val + 1, 1, 1) - timedelta(days=1)
            units = db.list_units(active_only=False) or []
            unit_histories = []
            for u in units:
                h = db.get_unit_history(u["id"], start_date=start_d, end_date=end_d)
                if h:
                    unit_histories.append({"unit": u, "hist": h})

            result.controls.clear()
            print_status.value = ""

            total_open = sum(int(x["hist"].get("balance_before_range") or 0) for x in unit_histories)
            total_chg = sum(int(x["hist"].get("period_charges") or 0) for x in unit_histories)
            total_pay = sum(int(x["hist"].get("period_payments") or 0) for x in unit_histories)
            total_close = sum(int(x["hist"].get("closing_balance") or 0) for x in unit_histories)

            def _export_annual(ev):
                try:
                    pdf_p, exp_p, _ = save_and_open_annual_pdf(y_val, unit_histories)
                    notify(
                        f"فایل PDF گزارش سالانه ساخته شد: {pdf_p.name}"
                        + (f"\nدانلودها/گزارش ساختمان/گزارش: {exp_p}" if exp_p else "")
                    )
                except Exception as ex:
                    notify(f"خطا در ساخت PDF: {ex}", error=True)

            result.controls.append(
                ft.Container(
                    content=ft.Column(
                        [
                            ft.Text(
                                f"گزارش سالانه هر واحد — سال {y_val}",
                                weight=ft.FontWeight.BOLD,
                                size=15,
                            ),
                            ft.Text(
                                f"جمع مانده ابتدای سال: {fmt_balance_status(total_open)}",
                                size=12,
                            ),
                            ft.Text(
                                f"جمع سهم هزینه‌های سال: {fmt_money(total_chg)} تومان  |  "
                                f"جمع پرداختی‌های سال: {fmt_money(total_pay)} تومان",
                                size=12,
                            ),
                            ft.Text(
                                f"جمع مانده پایان سال: {fmt_balance_status(total_close)}",
                                size=12,
                                weight=ft.FontWeight.BOLD,
                                color="#2b6cb0",
                            ),
                            _btn(
                                f"پرینت گزارش سالانه {y_val} (فایل PDF)",
                                icon=ft.Icons.PICTURE_AS_PDF,
                                on_click=_export_annual,
                                bgcolor="#276749",
                                color="white",
                                width=999,
                            ),
                        ],
                        spacing=4,
                    ),
                    bgcolor="#e2e8f0",
                    padding=10,
                    border_radius=8,
                )
            )

            for item in unit_histories:
                hist = item["hist"]
                u = hist["unit"]
                closing = int(hist.get("closing_balance") or 0)
                c_color = "#c53030" if closing > 0 else ("#276749" if closing < 0 else "#2d3748")
                result.controls.append(
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Row(
                                    [
                                        ft.Text(
                                            f"واحد {u['number']} — {u.get('owner_name') or '—'}",
                                            weight=ft.FontWeight.BOLD,
                                        ),
                                        ft.TextButton(
                                            "جزئیات واحد",
                                            on_click=lambda ev, uid=u["id"]: show_unit_history(uid),
                                        ),
                                    ],
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                ),
                                ft.Text(
                                    f"مانده ابتدای سال: {fmt_balance_status(hist['balance_before_range'])}",
                                    size=12,
                                ),
                                ft.Text(
                                    f"هزینه سال ({len(hist['expenses'])} مورد): {fmt_money(hist['period_charges'])} تومان | "
                                    f"پرداخت سال ({len(hist['payments'])} مورد): {fmt_money(hist['period_payments'])} تومان",
                                    size=12,
                                ),
                                ft.Text(
                                    f"مانده پایان سال: {fmt_balance_status(closing)}",
                                    weight=ft.FontWeight.BOLD,
                                    color=c_color,
                                ),
                            ],
                            spacing=2,
                        ),
                        bgcolor="white",
                        padding=10,
                        border_radius=8,
                    )
                )

            page.update()

        def show_printable_pdf(e=None):
            payload = last_payload.get("data")
            if not payload:
                notify("ابتدا گزارش ماه را نمایش دهید", error=True)
                return
            try:
                year_val, month_val, period, bal_rows, exp_rows, pay_rows = payload
                pdf_path, exported_pdf, _ = save_and_open_monthly_pdf(
                    year_val, month_val, bal_rows, exp_rows, pay_rows
                )
                dl_line = f"\nذخیره در دانلودها/گزارش ساختمان/گزارش: {exported_pdf}" if exported_pdf else ""
                msg = f"فایل PDF گزارش ماهانه آماده شد:\n{pdf_path}{dl_line}"
                print_status.value = msg
                notify(f"فایل PDF ساخته شد: {pdf_path.name}")
                page.update()
            except Exception as ex:
                notify(f"خطا در تولید PDF: {ex}", error=True)

        def load(e=None):
            y_val = int(y_dd.value)
            m_val = int(m_dd.value)
            period, bal_rows, exp_rows, pay_rows = db.get_report(y_val, m_val)
            result.controls.clear()
            print_status.value = ""

            if not period:
                last_payload["data"] = None
                result.controls.append(ft.Text("برای این ماه داده‌ای نیست.", color="#c53030"))
                page.update()
                return

            last_payload["data"] = (y_val, m_val, period, bal_rows, exp_rows, pay_rows)
            m_name = MONTH_NAMES.get(m_val, str(m_val))

            sum_exp = sum(int(x.get("amount") or 0) for x in exp_rows)
            sum_pay = sum(int(x.get("amount") or 0) for x in pay_rows)
            total_closing = sum(int(r.get("closing_balance") or 0) for r in bal_rows)

            result.controls.append(
                ft.Container(
                    content=ft.Column(
                        [
                            ft.Text(
                                f"گزارش ماهانه {m_name} {y_val}",
                                weight=ft.FontWeight.BOLD,
                                size=15,
                            ),
                            ft.Text(
                                f"جمع هزینه‌های ماه: {fmt_money(sum_exp)} تومان ({len(exp_rows)} مورد)  |  "
                                f"جمع پرداختی‌های ماه: {fmt_money(sum_pay)} تومان ({len(pay_rows)} مورد)",
                                size=12,
                                color="#2d3748",
                            ),
                            ft.Text(
                                f"جمع مانده منتقل‌شونده به ماه بعد: {fmt_balance_status(total_closing)}",
                                size=12,
                                weight=ft.FontWeight.BOLD,
                                color="#2b6cb0",
                            ),
                        ],
                        spacing=4,
                    ),
                    bgcolor="#e2e8f0",
                    padding=10,
                    border_radius=8,
                )
            )

            result.controls.append(
                ft.Text(
                    f"هزینه‌های ماه {m_name} {y_val} ({len(exp_rows)} مورد)",
                    weight=ft.FontWeight.BOLD,
                    color="#c53030",
                )
            )
            if not exp_rows:
                result.controls.append(
                    ft.Container(
                        content=ft.Text(
                            "هزینه‌ای در این ماه ثبت نشده است.", size=12, color="#718096"
                        ),
                        bgcolor="white",
                        padding=10,
                        border_radius=8,
                    )
                )
            else:
                for idx, ex_item in enumerate(exp_rows, 1):
                    shares_txt = " | ".join(
                        f"و{s['unit_number']}: {fmt_money(s['amount'])}"
                        for s in (ex_item.get("shares") or [])
                    )
                    sub_lines = [
                        f"تاریخ: {iso_to_jalali_str(ex_item['date'])} | دسته: {ex_item.get('category_name') or '—'} | تخصیص: {_alloc_label(ex_item.get('allocation'))}"
                    ]
                    if ex_item.get("description"):
                        sub_lines.append(f"توضیحات: {ex_item['description']}")
                    if shares_txt:
                        sub_lines.append(f"سهم واحدها: {shares_txt}")

                    result.controls.append(
                        ft.Container(
                            content=ft.Column(
                                [
                                    ft.Row(
                                        [
                                            ft.Text(
                                                f"{idx}. {ex_item['title']}", weight=ft.FontWeight.BOLD
                                            ),
                                            ft.Text(
                                                f"{fmt_money(ex_item['amount'])} تومان",
                                                weight=ft.FontWeight.BOLD,
                                                color="#c53030",
                                            ),
                                        ],
                                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    ),
                                    ft.Text("\n".join(sub_lines), size=11, color="#4a5568"),
                                ],
                                spacing=3,
                            ),
                            bgcolor="white",
                            padding=10,
                            border_radius=8,
                        )
                    )

            result.controls.append(
                ft.Text(
                    f"پرداختی‌های ماه {m_name} {y_val} ({len(pay_rows)} مورد)",
                    weight=ft.FontWeight.BOLD,
                    color="#276749",
                )
            )
            if not pay_rows:
                result.controls.append(
                    ft.Container(
                        content=ft.Text(
                            "پرداختی در این ماه ثبت نشده است.", size=12, color="#718096"
                        ),
                        bgcolor="white",
                        padding=10,
                        border_radius=8,
                    )
                )
            else:
                for idx, p_item in enumerate(pay_rows, 1):
                    extra = f" | {p_item['description']}" if p_item.get("description") else ""
                    result.controls.append(
                        ft.Container(
                            content=ft.Column(
                                [
                                    ft.Row(
                                        [
                                            ft.Text(
                                                f"{idx}. واحد {p_item['unit_number']} — {p_item.get('owner_name') or ''}",
                                                weight=ft.FontWeight.BOLD,
                                            ),
                                            ft.Text(
                                                f"{fmt_money(p_item['amount'])} تومان",
                                                weight=ft.FontWeight.BOLD,
                                                color="#276749",
                                            ),
                                        ],
                                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                    ),
                                    ft.Text(
                                        f"تاریخ: {iso_to_jalali_str(p_item['date'])}{extra}",
                                        size=11,
                                        color="#4a5568",
                                    ),
                                ],
                                spacing=3,
                            ),
                            bgcolor="white",
                            padding=10,
                            border_radius=8,
                        )
                    )

            result.controls.append(
                ft.Text(
                    f"مانده حساب و انتقال به ماه بعد در {m_name} {y_val}",
                    weight=ft.FontWeight.BOLD,
                    color="#2b6cb0",
                )
            )
            for r in bal_rows:
                bal = int(r.get("closing_balance") or 0)
                color = "#c53030" if bal > 0 else ("#276749" if bal < 0 else "#2d3748")
                res_cnt = int(r.get("residents_count") or 0)
                vac_str = " (بدون ساکن)" if res_cnt <= 0 else f" (نفرات: {res_cnt})"
                result.controls.append(
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Text(
                                    f"واحد {r['unit_number']}{vac_str} — {r['owner_name']}",
                                    weight=ft.FontWeight.BOLD,
                                ),
                                ft.Text(
                                    f"مانده قبل: {fmt_balance_status(r['previous_balance'])} | "
                                    f"هزینه: {fmt_money(r['total_charges'])} | "
                                    f"پرداخت: {fmt_money(r['total_payments'])}",
                                    size=12,
                                ),
                                ft.Text(
                                    f"مانده پایان (انتقال به ماه بعد): {fmt_balance_status(bal)}",
                                    color=color,
                                    weight=ft.FontWeight.BOLD,
                                ),
                            ],
                            spacing=2,
                        ),
                        bgcolor="white",
                        padding=10,
                        border_radius=8,
                    )
                )

            page.update()

        annual_btn = _btn(
            "گزارش سالانه هر واحد",
            icon=ft.Icons.CALENDAR_MONTH,
            on_click=show_annual_unit_report,
            bgcolor="#2b6cb0",
            color="white",
        )
        comp_annual_btn = _btn(
            "گزارش جامع سالانه",
            icon=ft.Icons.SUMMARIZE,
            on_click=show_comprehensive_annual_report,
            bgcolor="#1e3a5f",
            color="white",
        )
        print_btn = _btn(
            "پرینت (خروجی PDF)",
            icon=ft.Icons.PICTURE_AS_PDF,
            on_click=show_printable_pdf,
            bgcolor="#276749",
            color="white",
        )

        set_content(
            [
                ft.Row(
                    [
                        y_dd,
                        m_dd,
                        _btn("نمایش", on_click=load),
                        print_btn,
                        annual_btn,
                        comp_annual_btn,
                    ],
                    wrap=True,
                ),
                print_status,
                result,
                ft.TextButton("← بازگشت", on_click=show_dashboard),
            ],
            "گزارش ماهانه",
        )
        load()

    def show_fund(e=None):
        fund, payments, expenses, current = db.fund_status()
        opening_tf = make_money_field(
            label="موجودی اولیه صندوق",
            initial_value=fmt_money(fund["opening_balance"]),
            allow_negative=True,
        )

        def save(e):
            def _do():
                try:
                    db.set_fund_opening(
                        parse_money(opening_tf.value or "0"),
                        fund.get("name"),
                        fund.get("notes"),
                    )
                    notify("موجودی اولیه ذخیره شد")
                    show_fund()
                except Exception as ex:
                    notify(f"خطا: {ex}", error=True)

            _run_locked(e, _do)

        set_content(
            [
                ft.Text(
                    f"موجودی فعلی: {fmt_money(current)} تومان",
                    size=18,
                    weight=ft.FontWeight.BOLD,
                    color="#276749",
                ),
                ft.Text(f"پرداختی واحدها: {fmt_money(payments)}", size=13),
                ft.Text(f"هزینه‌های غیرشارژ: {fmt_money(expenses)}", size=13),
                ft.Divider(),
                opening_tf,
                _btn("ذخیره موجودی اولیه", on_click=save),
                ft.TextButton("← بازگشت", on_click=show_dashboard),
            ],
            "صندوق ساختمان",
        )

    def show_backup(e=None):
        status = ft.Text("", size=12)
        list_col = ft.Column(spacing=4)

        def _download_backup_file(b_path: str):
            p = Path(b_path)
            if not p.is_file():
                notify("فایل بکاپ یافت نشد", error=True)
                return
            _share_or_download_file(p, "فایل بکاپ ZIP")

        def _delete_one_backup(b_path: str, b_name: str):
            try:
                if db.delete_backup_zip(b_path):
                    notify(f"بکاپ {b_name} حذف شد")
                else:
                    notify("فایل بکاپ یافت نشد", error=True)
                refresh_list()
            except Exception as ex:
                notify(f"خطا در حذف بکاپ: {ex}", error=True)

        def _delete_all_backups(ev):
            try:
                cnt = db.delete_all_backups()
                notify(f"{cnt} فایل بکاپ حذف شد" if cnt else "بکاپی برای حذف وجود نداشت")
                refresh_list()
            except Exception as ex:
                notify(f"خطا در حذف بکاپ‌ها: {ex}", error=True)

        def refresh_list():
            list_col.controls.clear()
            backups = db.list_saved_backups()
            for b in backups:
                list_col.controls.append(
                    ft.Container(
                        bgcolor="white",
                        padding=8,
                        border_radius=8,
                        content=ft.Row(
                            [
                                ft.Column(
                                    [
                                        ft.Text(b["name"], size=12, weight=ft.FontWeight.BOLD),
                                        ft.Text(f"{b['size']} بایت | {b['mtime']}", size=11, color="#4a5568"),
                                    ],
                                    expand=True,
                                    spacing=2,
                                ),
                                ft.IconButton(
                                    icon=ft.Icons.DOWNLOAD,
                                    icon_color="#2b6cb0",
                                    tooltip="دانلود در پوشه Downloads",
                                    on_click=lambda ev, bp=b["path"]: _download_backup_file(bp),
                                ),
                                ft.IconButton(
                                    icon=ft.Icons.DELETE_OUTLINE,
                                    icon_color="#c53030",
                                    tooltip="حذف بکاپ",
                                    on_click=lambda ev, bp=b["path"], bn=b["name"]: _delete_one_backup(bp, bn),
                                ),
                            ]
                        ),
                    )
                )
            if backups:
                list_col.controls.append(
                    ft.OutlinedButton(
                        "حذف همه بکاپ‌ها",
                        icon=ft.Icons.DELETE_SWEEP,
                        on_click=_delete_all_backups,
                    )
                )
            else:
                list_col.controls.append(ft.Text("هنوز بکاپی نیست", size=12, color="#718096"))
            page.update()

        def do_export(e):
            try:
                path = db.export_backup_zip()
                dl_dest = None
                try:
                    dl_dest = db.copy_file_to_downloads(path)
                except Exception:
                    dl_dest = None
                status.value = (
                    f"بکاپ ساخته شد و در پوشه «گزارش ساختمان / بکاپ» ذخیره شد:\n{dl_dest}"
                    if dl_dest
                    else f"ذخیره شد:\n{path}"
                )
                notify("بکاپ ZIP ساخته و در پوشه Downloads ذخیره شد")
                refresh_list()
            except Exception as ex:
                notify(f"خطا: {ex}", error=True)

        restore_path = {"value": None}
        restore_label = ft.Text("فایل بکاپ ZIP انتخاب نشده", size=12, color="#718096")

        def on_restore_picked(path, name):
            restore_path["value"] = path
            restore_label.value = f"انتخاب: {name}"
            page.update()

        def do_import(e):
            try:
                if not restore_path["value"]:
                    raise ValueError("فایل ZIP بکاپ را انتخاب کنید")
                n = db.import_backup_zip(restore_path["value"])
                notify(f"بازیابی شد — تعداد فایل عکس: {n}")
                show_dashboard()
            except Exception as ex:
                notify(f"خطا در بازیابی: {ex}", error=True)

        set_content(
            [
                ft.Text(
                    "بکاپ کامل به‌صورت ZIP است و شامل تمام اطلاعات + عکس فاکتورها و رسیدها می‌شود و در پوشه «گزارش ساختمان / بکاپ» در دانلودها ذخیره می‌شود.",
                    size=12,
                    color="#4a5568",
                ),
                _btn(
                    "ساخت و دانلود بکاپ ZIP (با عکس)",
                    icon=ft.Icons.DOWNLOAD,
                    on_click=do_export,
                    bgcolor="#2b6cb0",
                    color="white",
                    width=999,
                ),
                status,
                ft.Divider(),
                restore_label,
                ft.OutlinedButton(
                    "انتخاب فایل ZIP برای بازیابی",
                    icon=ft.Icons.UPLOAD_FILE,
                    on_click=lambda e: pick_file(on_restore_picked, allowed_extensions=["zip"], is_image=False),
                ),
                _btn(
                    "بازیابی از ZIP",
                    icon=ft.Icons.RESTORE,
                    on_click=do_import,
                    bgcolor="#c53030",
                    color="white",
                ),
                ft.Text("بکاپ‌های ذخیره‌شده روی دستگاه", weight=ft.FontWeight.BOLD),
                list_col,
                ft.TextButton("← بازگشت", on_click=show_dashboard),
            ],
            "بکاپ / بازیابی",
        )
        refresh_list()

    _busy_action = {"lock": False}

    def show_expense_list(e=None, *, replace_view: bool = False):
        items = db.list_expenses()

        def _quick_delete_expense(ev, exp_id: int, exp_title: str):
            if _busy_action["lock"]:
                return
            _busy_action["lock"] = True
            try:
                if ev and getattr(ev, "control", None):
                    try:
                        ev.control.disabled = True
                        ev.control.update()
                    except Exception:
                        pass
                db.delete_expense(exp_id)
                notify(f"هزینه «{exp_title}» حذف شد")
                show_expense_list(replace_view=True)
            except Exception as ex:
                notify(f"خطا در حذف هزینه: {ex}", error=True)
            finally:
                _busy_action["lock"] = False

        rows = []
        for x in items:
            rows.append(
                ft.Container(
                    bgcolor="white",
                    padding=8,
                    border_radius=8,
                    content=ft.Row(
                        [
                            ft.Icon(ft.Icons.RECEIPT_LONG, color="#2b6cb0"),
                            ft.Column(
                                [
                                    ft.Text(x["title"], weight=ft.FontWeight.BOLD),
                                    ft.Text(
                                        f"{x.get('category_name') or ''} | {iso_to_jalali_str(x['date'])} | "
                                        f"{fmt_money(x['amount'])} تومان | "
                                        f"{'📎 فاکتور' if x.get('invoice_path') else 'بدون فاکتور'}",
                                        size=11,
                                        color="#4a5568",
                                    ),
                                ],
                                expand=True,
                                spacing=2,
                            ),
                            ft.IconButton(
                                icon=ft.Icons.EDIT,
                                icon_color="#2b6cb0",
                                tooltip="ویرایش هزینه",
                                on_click=lambda ev, eid=x["id"]: show_edit_expense(eid),
                            ),
                            ft.IconButton(
                                icon=ft.Icons.DELETE_OUTLINE,
                                icon_color="#c53030",
                                tooltip="حذف هزینه",
                                on_click=lambda ev, eid=x["id"], et=x["title"]: _quick_delete_expense(ev, eid, et),
                            ),
                        ]
                    ),
                )
            )

        set_content(
            [
                ft.Text("برای ویرایش یا حذف هر هزینه از دکمه‌های کنار آن استفاده کنید:", size=12, color="#718096"),
                ft.Column(rows or [ft.Text("هزینه‌ای ثبت نشده است")], spacing=6),
                _btn("ثبت هزینه جدید", icon=ft.Icons.ADD, on_click=show_add_expense),
                ft.TextButton("← بازگشت", on_click=show_dashboard),
            ],
            "لیست هزینه‌ها",
            replace=replace_view,
        )

    def show_payment_list(e=None, *, replace_view: bool = False):
        items = db.list_payments()

        def _quick_delete_payment(ev, pay_id: int):
            if _busy_action["lock"]:
                return
            _busy_action["lock"] = True
            try:
                if ev and getattr(ev, "control", None):
                    try:
                        ev.control.disabled = True
                        ev.control.update()
                    except Exception:
                        pass
                db.delete_payment(pay_id)
                notify("پرداخت حذف شد")
                show_payment_list(replace_view=True)
            except Exception as ex:
                notify(f"خطا در حذف پرداخت: {ex}", error=True)
            finally:
                _busy_action["lock"] = False

        rows = []
        for x in items:
            rows.append(
                ft.Container(
                    bgcolor="white",
                    padding=8,
                    border_radius=8,
                    content=ft.Row(
                        [
                            ft.Icon(ft.Icons.PAYMENTS, color="#276749"),
                            ft.Column(
                                [
                                    ft.Text(
                                        f"واحد {x['unit_number']} — {fmt_money(x['amount'])} تومان",
                                        weight=ft.FontWeight.BOLD,
                                    ),
                                    ft.Text(
                                        f"{iso_to_jalali_str(x['date'])} | {x.get('description') or ''} | "
                                        f"{'📎 رسید' if x.get('receipt_path') else 'بدون رسید'}",
                                        size=11,
                                        color="#4a5568",
                                    ),
                                ],
                                expand=True,
                                spacing=2,
                            ),
                            ft.IconButton(
                                icon=ft.Icons.EDIT,
                                icon_color="#276749",
                                tooltip="ویرایش پرداخت",
                                on_click=lambda ev, pid=x["id"]: show_edit_payment(pid),
                            ),
                            ft.IconButton(
                                icon=ft.Icons.DELETE_OUTLINE,
                                icon_color="#c53030",
                                tooltip="حذف پرداخت",
                                on_click=lambda ev, pid=x["id"]: _quick_delete_payment(ev, pid),
                            ),
                        ]
                    ),
                )
            )

        set_content(
            [
                ft.Text("برای ویرایش یا حذف هر پرداخت از دکمه‌های کنار آن استفاده کنید:", size=12, color="#718096"),
                ft.Column(rows or [ft.Text("پرداختی ثبت نشده است")], spacing=6),
                _btn("ثبت پرداخت جدید", icon=ft.Icons.ADD, on_click=show_add_payment),
                ft.TextButton("← بازگشت", on_click=show_dashboard),
            ],
            "لیست پرداخت‌ها",
            replace=replace_view,
        )

    page.on_view_pop = on_view_pop
    if not db.is_setup_completed():
        show_initial_setup()
    else:
        show_dashboard()


if __name__ == "__main__":
    if hasattr(ft, "run"):
        ft.run(main)
    elif hasattr(ft, "app") and callable(getattr(ft, "app", None)):
        ft.app(target=main)
    else:
        raise SystemExit("Flet نصب نیست یا نسخه پشتیبانی نمی‌شود.")
