"""Dashboard analitik dan laporan PDF untuk admin dan petugas (P2.13).

- GET /api/dashboard           ringkasan, tren, dan satu halaman riwayat kejadian sesuai filter
- GET /api/dashboard/unduh     laporan PDF seluruh kejadian sesuai filter, termasuk nama pasien

Parameter filter: dari, sampai (TTTT-BB-HH), pola, status, keputusan, petugas, satuan (hari, minggu, bulan).
Riwayat: halaman, per_halaman (bawaan 20, paling banyak 50).
"""
import math
from datetime import datetime

from flask import Blueprint, Response, g, jsonify, request

from .auth import galat, wajib_masuk
from .ekstensi import db
from .layanan import dashboard, ekspor, otp

bp = Blueprint('dashboard', __name__, url_prefix='/api/dashboard')


def _filter():
    try:
        return dashboard.baca_filter(request.args), None
    except dashboard.GalatFilter as e:
        return None, galat(str(e), 400)


def _nama_petugas(f):
    if not f['petugas']:
        return None
    return next((p['nama'] for p in dashboard.pilihan_petugas() if p['id_pengguna'] == f['petugas']), None)


@bp.get('')
@wajib_masuk()
def lihat():
    f, salah = _filter()
    if salah:
        return salah
    halaman = request.args.get('halaman', '1')
    per_halaman = request.args.get('per_halaman', '20')
    if not (halaman.isdigit() and per_halaman.isdigit() and int(halaman) >= 1 and int(per_halaman) >= 1):
        return galat('Halaman dan jumlah per halaman berupa bilangan bulat mulai 1.', 400)
    per_halaman = min(int(per_halaman), 50)
    try:
        ringkasan, tren, kejadian = dashboard.hitung(f)
    except dashboard.GalatFilter as e:
        return galat(str(e), 400)
    total_halaman = max(1, math.ceil(len(kejadian) / per_halaman))
    halaman = min(int(halaman), total_halaman)
    awal, akhir = dashboard.rentang_data()
    return jsonify({
        'filter': {**f, 'dari': f['dari'].isoformat(), 'sampai': f['sampai'].isoformat()},
        'rentang_data': [awal.isoformat() if awal else None, akhir.isoformat() if akhir else None],
        'ringkasan': ringkasan,
        'tren': tren,
        'riwayat': {'data': [dashboard.ke_json(k) for k in kejadian[(halaman - 1) * per_halaman:halaman * per_halaman]],
                    'halaman': halaman, 'per_halaman': per_halaman, 'total': len(kejadian),
                    'total_halaman': total_halaman},
        'pilihan': {'petugas': dashboard.pilihan_petugas(), 'pola': dashboard.POLA,
                    'keputusan': dashboard.LABEL_KEPUTUSAN, 'status': dashboard.LABEL_STATUS},
    })


def _tgl(t):
    return t.strftime('%d/%m/%Y') if t else '-'


@bp.get('/unduh')
@wajib_masuk()
def unduh():
    f, salah = _filter()
    if salah:
        return salah
    try:
        r, _, kejadian = dashboard.hitung(f)
    except dashboard.GalatFilter as e:
        return galat(str(e), 400)
    kini = datetime.now()
    kolom = ['No', 'Tgl periksa', 'Tgl deteksi', 'No. surat', 'Nama pasien', 'Kode pasien', 'Status dan pola',
             'Peluang', 'Keputusan', 'Petugas penangan', 'Waktu tindak lanjut']
    baris = []
    for i, k in enumerate(kejadian, 1):
        status = dashboard.LABEL_STATUS[k['status_deteksi']]
        if k['pola']:
            status += ': ' + dashboard.POLA[k['pola']]
        baris.append([i, _tgl(k['tanggal_periksa']), _tgl(k['waktu_deteksi']), k['id_surat_silakes'],
                      k['nama_pasien'] or '-', k['kode_pasien'].upper(), status,
                      ('%.2f' % k['peluang']).replace('.', ','),
                      dashboard.LABEL_KEPUTUSAN[k['keputusan'] or 'belum'],
                      (k['petugas'] or {}).get('nama') or '-',
                      k['dicatat_pada'].strftime('%d/%m/%Y %H:%M') if k['dicatat_pada'] else '-'])
    keterangan = dashboard.keterangan_filter(f, _nama_petugas(f))
    keterangan.append('Diunduh: %s oleh %s. Data pasien bersifat rahasia; jangan dibagikan di luar laboratorium.'
                      % (kini.strftime('%d/%m/%Y %H:%M'), g.pengguna.nama))
    ringkasan = [('Profil diperiksa', r['diperiksa']), ('Kejadian sesuai filter', r['kejadian']),
                 ('Indikasi WBIT', r['per_pola']['tertukar']), ('Indikasi pengenceran', r['per_pola']['pengenceran']),
                 ('Sudah ditindaklanjuti', r['sudah_ditindaklanjuti']),
                 ('Belum ditindaklanjuti', r['belum_ditindaklanjuti'])]
    isi = ekspor.pdf('Laporan Indikasi Kesalahan Pra-Analitik', keterangan, kolom, baris,
                     # bobot kolom dipilih agar tanggal, kode pasien 16 karakter, dan judul kolom tidak terpotong
                     lebar=[6, 15, 15, 10, 20, 24, 23, 11, 20, 17, 18], ringkasan=ringkasan,
                     kosong='Tidak ada kejadian yang cocok dengan filter pada periode ini.')
    nama = 'laporan_deteksi_%s_%s.pdf' % (f['dari'].strftime('%Y%m%d'), f['sampai'].strftime('%Y%m%d'))
    otp.catat('unduh_laporan', g.pengguna.id_pengguna, (request.remote_addr or '')[:45],
              '%s sampai %s, %d kejadian' % (f['dari'], f['sampai'], len(kejadian)))
    db.session.commit()
    return Response(isi, mimetype='application/pdf', headers={'Content-Disposition': 'attachment; filename="%s"' % nama})
