"""Berkas unduhan berbentuk tabel: Excel (.xlsx) dengan openpyxl dan PDF dengan reportlab.

Dipakai untuk unduh daftar akun pengguna. Isi sel teks selalu disimpan sebagai teks, sehingga nama yang diawali
tanda sama dengan (misalnya "=SUM(...)") tidak dijalankan sebagai rumus saat berkas dibuka di Excel.
"""
import io
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

# Warna dari DESIGN.md aplikasi: brand-700 untuk kepala tabel, garis netral, dan latar baris selang-seling.
BRAND = '224097'
GARIS = 'CBD5E1'
SELANG = 'F1F5F9'


def excel(judul, keterangan, kolom, baris, lebar=None):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Data'
    ws.append([judul])
    ws['A1'].font = Font(bold=True, size=14)
    for k in keterangan:
        ws.append([k])
    ws.append([])
    awal = ws.max_row + 1
    ws.append(kolom)
    tipis = Side(style='thin', color=GARIS)
    tepi = Border(left=tipis, right=tipis, top=tipis, bottom=tipis)
    for sel in ws[awal]:
        sel.font = Font(bold=True, color='FFFFFF')
        sel.fill = PatternFill('solid', fgColor=BRAND)
        sel.alignment = Alignment(vertical='center', wrap_text=True)
        sel.border = tepi
    for b in baris:
        ws.append(b)
        for sel in ws[ws.max_row]:
            if isinstance(sel.value, str):
                sel.data_type = 's'
            sel.border = tepi
            sel.alignment = Alignment(vertical='top', wrap_text=True)
    for i, w in enumerate(lebar or [], 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = ws.cell(row=awal + 1, column=1)
    if baris:
        ws.auto_filter.ref = '%s:%s' % (ws.cell(row=awal, column=1).coordinate,
                                        ws.cell(row=ws.max_row, column=len(kolom)).coordinate)
    keluar = io.BytesIO()
    wb.save(keluar)
    return keluar.getvalue()


def _nomor_halaman(kanvas, dok):
    kanvas.saveState()
    kanvas.setFont('Helvetica', 8)
    kanvas.setFillColor(colors.HexColor('#475569'))
    kanvas.drawRightString(dok.pagesize[0] - dok.rightMargin, 8 * mm, 'Halaman %d' % kanvas.getPageNumber())
    kanvas.restoreState()


def _kotak_ringkasan(ringkasan, lebar_total):
    """Baris kotak angka di atas tabel: [(label, nilai)], angka besar di atas dan label kecil di bawahnya."""
    gaya_angka = ParagraphStyle('angka', fontName='Helvetica-Bold', fontSize=15, leading=18,
                                textColor=colors.HexColor('#1E3A8A'))
    gaya_label = ParagraphStyle('label', fontName='Helvetica', fontSize=8, leading=10, textColor=colors.HexColor('#334155'))
    sel = [[Paragraph(escape(str(nilai)), gaya_angka), Paragraph(escape(label), gaya_label)] for label, nilai in ringkasan]
    tabel = Table([sel], colWidths=[lebar_total / len(ringkasan)] * len(ringkasan))
    tabel.setStyle(TableStyle([('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#' + GARIS)),
                               ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#' + GARIS)),
                               ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#' + SELANG)),
                               ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                               ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]))
    return tabel


def pdf(judul, keterangan, kolom, baris, lebar=None, ringkasan=None,
        kosong='Tidak ada akun yang cocok dengan filter.'):
    """Tabel PDF A4 mendatar. `lebar` berupa bobot relatif kolom; kepala tabel diulang di setiap halaman.
    `ringkasan` (opsional) berupa [(label, nilai)] yang tampil sebagai baris kotak angka di atas tabel."""
    keluar = io.BytesIO()
    dok = SimpleDocTemplate(keluar, pagesize=landscape(A4), leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=15 * mm, bottomMargin=15 * mm, title=judul, author='SiLAKES Analyzer')
    gaya_judul = ParagraphStyle('judul', fontName='Helvetica-Bold', fontSize=14, leading=18, spaceAfter=4)
    gaya_ket = ParagraphStyle('ket', fontName='Helvetica', fontSize=9, leading=12, textColor=colors.HexColor('#334155'))
    gaya_sel = ParagraphStyle('sel', fontName='Helvetica', fontSize=8.5, leading=11)
    gaya_kepala = ParagraphStyle('kepala', parent=gaya_sel, fontName='Helvetica-Bold', textColor=colors.white)
    isi = [Paragraph(escape(judul), gaya_judul)]
    isi += [Paragraph(escape(k), gaya_ket) for k in keterangan]
    isi.append(Spacer(1, 6 * mm))
    if ringkasan:
        isi.append(_kotak_ringkasan(ringkasan, dok.width))
        isi.append(Spacer(1, 6 * mm))
    data = [[Paragraph(escape(str(k)), gaya_kepala) for k in kolom]]
    data += [[Paragraph(escape(str(v)), gaya_sel) for v in b] for b in baris]
    if not baris:
        data.append([Paragraph(escape(kosong), gaya_sel)] + [''] * (len(kolom) - 1))
    bobot = lebar or [1] * len(kolom)
    tersedia = dok.width
    tabel = Table(data, colWidths=[tersedia * w / sum(bobot) for w in bobot], repeatRows=1)
    gaya = [('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#' + BRAND)),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#' + GARIS)),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 4), ('RIGHTPADDING', (0, 0), (-1, -1), 4)]
    gaya += [('BACKGROUND', (0, i), (-1, i), colors.HexColor('#' + SELANG)) for i in range(2, len(data), 2)]
    if not baris:
        gaya.append(('SPAN', (0, 1), (-1, 1)))
    tabel.setStyle(TableStyle(gaya))
    isi.append(tabel)
    dok.build(isi, onFirstPage=_nomor_halaman, onLaterPages=_nomor_halaman)
    return keluar.getvalue()
