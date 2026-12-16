"""Reporting queries and CSV, Excel (.xlsx), and PDF export helpers."""

import csv
from datetime import date, datetime
import io

from app.db import query_all
from app.services.donation_service import list_external_donations, list_income_records
from app.services.expense_service import list_expenses_filtered
from app.services.finance_service import (
    get_all_pending_dues,
    get_financial_summary,
    get_member_pending_dues,
    list_contributions_filtered,
)
from app.services.member_service import get_member_by_id


def _csv_safe(val):
    """Neutralize spreadsheet formula injection on text cells."""
    if val is None:
        return ""
    text = str(val)
    if text and text[0] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def build_csv_bytes(headers, rows):
    """Build UTF-8 BOM CSV bytes so Excel opens Hindi and Rupee symbols cleanly."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    for row in rows:
        writer.writerow([
            row_val if isinstance(row_val, (int, float)) else _csv_safe(row_val)
            for row_val in row
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def build_excel_bytes(title, headers, rows, summary_items=None):
    """Build a formatted Excel (.xlsx) workbook in memory (lazy-importing openpyxl)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Report"

    title_font = Font(bold=True, size=14, color="14532D")
    ws["A1"] = title
    ws["A1"].font = title_font
    ws["A2"] = f"Generated: {date.today().strftime('%d-%m-%Y')}"
    ws["A2"].font = Font(italic=True, size=10, color="555555")

    start_row = 4
    if summary_items:
        for idx, (label, val) in enumerate(summary_items):
            r = start_row + idx
            ws.cell(row=r, column=1, value=str(label)).font = Font(bold=True)
            ws.cell(row=r, column=2, value=str(val))
        start_row += len(summary_items) + 1

    header_fill = PatternFill(start_color="14532D", end_color="14532D", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    for col_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=str(h))
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r_offset, row in enumerate(rows, start=1):
        r_num = start_row + r_offset
        for c_idx, val in enumerate(row, start=1):
            safe_val = val if isinstance(val, (int, float)) else _csv_safe(val)
            ws.cell(row=r_num, column=c_idx, value=safe_val)

    for col in ws.columns:
        max_len = 0
        col_letter = col[0].column_letter
        for cell in col:
            txt = str(cell.value or "")
            if len(txt) > max_len:
                max_len = len(txt)
        ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 45)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _ascii_safe(text):
    """Normalize Rupee symbol and non-latin-1 characters for built-in PDF core fonts."""
    s = str(text or "").replace("₹", "Rs.")
    return s.encode("latin-1", "replace").decode("latin-1")


def build_pdf_bytes(title, subtitle, headers, rows, summary_items=None):
    """Build a clean landscape A4 PDF report using fpdf2 (lazy-imported)."""
    from fpdf import FPDF

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 15)
    pdf.set_text_color(20, 83, 45)
    pdf.cell(0, 8, _ascii_safe(title), new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(90, 90, 90)
    pdf.cell(0, 6, _ascii_safe(f"{subtitle} | Generated on {date.today().strftime('%d-%m-%Y')}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    if summary_items:
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_text_color(30, 41, 59)
        summary_line = "  |  ".join(f"{k}: {v}" for k, v in summary_items)
        pdf.multi_cell(0, 6, _ascii_safe(summary_line))
        pdf.ln(2)

    usable_w = pdf.w - pdf.l_margin - pdf.r_margin
    col_count = max(1, len(headers))
    col_w = usable_w / col_count

    pdf.set_fill_color(20, 83, 45)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 8)
    for h in headers:
        pdf.cell(col_w, 7, _ascii_safe(h)[:28], border=1, fill=True, align="C")
    pdf.ln()

    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(30, 41, 59)
    for idx, row in enumerate(rows):
        if idx % 2 == 1:
            pdf.set_fill_color(244, 247, 245)
            fill = True
        else:
            fill = False
        for val in row:
            pdf.cell(col_w, 6, _ascii_safe(val)[:32], border=1, fill=fill)
        pdf.ln()

    return bytes(pdf.output())


def get_monthly_summary(year=None):
    """Monthly breakdown of contributions, fines, external donations, other income, expenses, and net cashflow."""
    rows = query_all(
        """
        SELECT 'contrib' AS kind, for_month AS ym, members_paid AS cnt, amount_collected AS amt FROM v_monthly_collection
        UNION ALL
        SELECT 'fine' AS kind, for_month AS ym, fine_count AS cnt, fines_collected AS amt FROM v_monthly_fines
        UNION ALL
        SELECT 'expense' AS kind, expense_month AS ym, expense_count AS cnt, total_spent AS amt FROM v_monthly_expenses
        UNION ALL
        SELECT 'ext' AS kind, DATE_FORMAT(donation_date, '%%Y-%%m-01') AS ym, COUNT(*) AS cnt, SUM(amount) AS amt
        FROM external_donations
        WHERE status = 'VERIFIED'
        GROUP BY DATE_FORMAT(donation_date, '%%Y-%%m-01')
        UNION ALL
        SELECT 'inc' AS kind, DATE_FORMAT(payment_date, '%%Y-%%m-01') AS ym, COUNT(*) AS cnt, SUM(amount) AS amt
        FROM income_records
        WHERE status = 'ACTIVE' AND external_donation_id IS NULL
        GROUP BY DATE_FORMAT(payment_date, '%%Y-%%m-01')
        """
    )

    def _ym(v):
        return v.strftime("%Y-%m-01") if hasattr(v, "strftime") else str(v)[:10]

    c_map = {}
    f_map = {}
    e_map = {}
    d_map = {}
    i_map = {}
    for r in rows:
        k = _ym(r["ym"])
        amt = float(r["amt"] or 0)
        kind = r["kind"]
        if kind == "contrib":
            c_map[k] = (int(r["cnt"] or 0), amt)
        elif kind == "fine":
            f_map[k] = amt
        elif kind == "expense":
            e_map[k] = amt
        elif kind == "ext":
            d_map[k] = amt
        elif kind == "inc":
            i_map[k] = amt

    months = sorted(
        set(c_map.keys()) | set(f_map.keys()) | set(e_map.keys()) | set(d_map.keys()) | set(i_map.keys()),
        reverse=True,
    )
    if year:
        prefix = f"{int(year):04d}-"
        months = [m for m in months if m.startswith(prefix)]

    result = []
    for m in months:
        paid_cnt, c_amt = c_map.get(m, (0, 0.0))
        f_amt = f_map.get(m, 0.0)
        d_amt = d_map.get(m, 0.0)
        i_amt = i_map.get(m, 0.0)
        e_amt = e_map.get(m, 0.0)
        result.append(
            {
                "month_date": datetime.strptime(m, "%Y-%m-%d").date(),
                "members_paid": paid_cnt,
                "contributions": round(c_amt, 2),
                "fines": round(f_amt, 2),
                "external_donations": round(d_amt, 2),
                "other_income": round(i_amt, 2),
                "expenses": round(e_amt, 2),
                "net_flow": round(c_amt + f_amt + d_amt + i_amt - e_amt, 2),
            }
        )
    return result


def get_yearly_summary():
    """Yearly totals of all income streams, expenses, and net surplus."""
    monthly = get_monthly_summary()
    by_year = {}
    for row in monthly:
        yr = row["month_date"].year
        entry = by_year.setdefault(
            yr,
            {
                "year": yr,
                "contributions": 0.0,
                "fines": 0.0,
                "external_donations": 0.0,
                "other_income": 0.0,
                "expenses": 0.0,
                "net_flow": 0.0,
            },
        )
        entry["contributions"] = round(entry["contributions"] + row["contributions"], 2)
        entry["fines"] = round(entry["fines"] + row["fines"], 2)
        entry["external_donations"] = round(entry["external_donations"] + row["external_donations"], 2)
        entry["other_income"] = round(entry["other_income"] + row["other_income"], 2)
        entry["expenses"] = round(entry["expenses"] + row["expenses"], 2)
        entry["net_flow"] = round(entry["net_flow"] + row["net_flow"], 2)

    return [by_year[y] for y in sorted(by_year.keys(), reverse=True)]


def get_member_statement(member_id):
    """Return member details, payment history, totals, and calculated pending dues."""
    member = get_member_by_id(member_id)
    if not member:
        return None
    history = list_contributions_filtered(member_id=member_id, limit=500)
    dues = get_member_pending_dues(member)
    total_paid = sum(float(r["amount"]) for r in history if r["status"] == "PAID")
    total_fines = sum(float(r["fine_amount"]) for r in history if r["status"] == "PAID")
    return {
        "member": member,
        "history": history,
        "dues": dues,
        "total_paid": round(total_paid, 2),
        "total_fines": round(total_fines, 2),
    }


def get_expense_register_report(year=None, category_id=None, status=""):
    """Return filtered expense register rows for report view and export."""
    return list_expenses_filtered(category_id=category_id, status=status, year=year, limit=500)


def get_external_donations_report(year=None, status="VERIFIED"):
    """Return external donations for independent reporting and export."""
    return list_external_donations(status=status, year=year, limit=500)


def get_income_register_report(year=None, status="ACTIVE"):
    """Return other income records for reporting and export."""
    return list_income_records(status=status, year=year, limit=500)


def get_available_years():
    """List distinct years appearing in contributions, donations, income, or expenses."""
    rows = query_all(
        """
        SELECT DISTINCT YEAR(for_month) AS yr FROM contributions
        UNION
        SELECT DISTINCT YEAR(expense_date) AS yr FROM expenses
        UNION
        SELECT DISTINCT YEAR(donation_date) AS yr FROM external_donations
        UNION
        SELECT DISTINCT YEAR(payment_date) AS yr FROM income_records
        ORDER BY yr DESC
        """
    )
    years = [int(r["yr"]) for r in rows if r.get("yr")]
    if date.today().year not in years:
        years.insert(0, date.today().year)
    return sorted(set(years), reverse=True)
