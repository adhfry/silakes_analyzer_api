"""Uji dashboard analitik dan laporan PDF (T11, P2.13). Angka dashboard dibandingkan dengan kueri SQL langsung ke
basis data uji, dan data uji dibuat dengan tanggal, status, pola, dan tindak lanjut yang diketahui."""
import csv
import sqlite3
from datetime import date, datetime

import pytest

from app import migrasi
from app.ekstensi import db
from app.layanan import dashboard
from app.layanan.petunjuk import petunjuk_pola
from app.layanan.sumber_silakes import KOLOM, kueri_nama_pasien, kueri_profil, periksa_baca_saja
from app.models import (FITUR, HasilDeteksi, KontribusiFitur, LogKeamanan, ModelDeteksi, Pengguna, ProfilHasil,
                        TindakLanjut)
from conftest import token

# (tanggal, status, pola, nama) untuk 12 profil; tindak lanjut diatur terpisah.
PROFIL = [
    ('2026-11-01', 'perlu_ditinjau', 'tertukar', 'Ani Lestari'),
    ('2026-11-01', 'tidak_ada_indikasi', None, 'Budi Santoso'),
    ('2026-11-02', 'perlu_ditinjau', 'pengenceran', 'Citra Dewi'),
    ('2026-11-03', 'perlu_ditinjau', 'pengenceran', None),
    ('2026-11-03', 'tidak_ada_indikasi', None, 'Dodi'),
    ('2026-11-08', 'perlu_ditinjau', 'tertukar', 'Eka'),
    ('2026-11-09', 'tidak_ada_indikasi', None, 'Fajar'),
    ('2026-11-10', 'perlu_ditinjau', 'pengenceran', 'Gita'),
    ('2026-11-15', 'tidak_ada_indikasi', None, 'Hadi'),
    ('2026-11-30', 'perlu_ditinjau', 'tertukar', 'Indah'),
    ('2026-12-01', 'perlu_ditinjau', 'pengenceran', 'Joko'),
    ('2026-10-31', 'perlu_ditinjau', 'tertukar', 'Kartika'),
]


@pytest.fixture
def data(app):
    """Isi basis data uji. Profil ke-0 ditindaklanjuti dua kali (keputusan terakhir yang dihitung)."""
    with app.app_context():
        model = ModelDeteksi.query.filter_by(status_aktif=True).first()
        petugas = Pengguna.query.filter_by(username='petugas').first()
        lain = Pengguna(nama='Petugas Kedua', username='petugas2', kata_sandi='x', peran='petugas')
        db.session.add(lain)
        hasil = []
        for i, (tgl, status, pola, nama) in enumerate(PROFIL):
            p = ProfilHasil(id_surat_silakes=5000 + i, kode_pasien='%016x' % (0xabc000 + i),
                            tanggal_periksa=date.fromisoformat(tgl), jenis_kelamin='P', umur=40 + i,
                            kolesterol_total=200, hdl=50, ldl=120, trigliserida=150, urea=30, kreatinin=0.9,
                            nama_pasien=nama)
            h = HasilDeteksi(profil=p, id_model=model.id_model, peluang_anomali=0.5 + i / 100, status_deteksi=status,
                             pola_anomali=pola, waktu_deteksi=datetime(2026, 12, 2, 8, 0))
            db.session.add(h)
            hasil.append(h)
        db.session.flush()
        tl = [(0, petugas, 'hasil_sesuai', datetime(2026, 12, 2, 9)),
              (0, lain, 'pemeriksaan_ulang', datetime(2026, 12, 2, 10)),       # keputusan terakhir profil 0
              (2, petugas, 'verifikasi_identitas_spesimen', datetime(2026, 12, 2, 9)),
              (5, lain, 'hasil_sesuai', datetime(2026, 12, 3, 9)),
              (1, petugas, 'hasil_sesuai', datetime(2026, 12, 3, 9))]          # profil tanpa indikasi
        for i, pg, kp, w in tl:
            db.session.add(TindakLanjut(id_deteksi=hasil[i].id_deteksi, id_pengguna=pg.id_pengguna, keputusan=kp,
                                        dicatat_pada=w))
        db.session.commit()
        return {'petugas': petugas.id_pengguna, 'lain': lain.id_pengguna}


def sql(app, kueri, *param):
    path = app.config['SQLALCHEMY_DATABASE_URI'].replace('sqlite:///', '')
    with sqlite3.connect(path) as k:
        return k.execute(kueri, param).fetchone()[0]


def dasbor(klien, h, **q):
    return klien.get('/api/dashboard', headers=h, query_string=q)


TERAKHIR = """(SELECT t.keputusan FROM tindak_lanjut t WHERE t.id_deteksi = h.id_deteksi
               ORDER BY t.dicatat_pada DESC, t.id_tindak_lanjut DESC LIMIT 1)"""


def test_ringkasan_cocok_dengan_kueri_langsung(app, klien, data):
    h = token(klien, 'petugas')
    r = dasbor(klien, h, dari='2026-11-01', sampai='2026-11-30')
    assert r.status_code == 200
    d = r.get_json()
    rentang = "FROM hasil_deteksi h JOIN profil_hasil p ON p.id_profil = h.id_profil " \
              "WHERE p.tanggal_periksa BETWEEN '2026-11-01' AND '2026-11-30'"
    s = d['ringkasan']
    assert s['diperiksa'] == sql(app, 'SELECT COUNT(*) ' + rentang) == 10
    assert s['perlu_ditinjau'] == sql(app, "SELECT COUNT(*) %s AND h.status_deteksi = 'perlu_ditinjau'" % rentang) == 6
    for pola in ('tertukar', 'pengenceran'):
        assert s['per_pola'][pola] == sql(app, "SELECT COUNT(*) %s AND h.pola_anomali = ?" % rentang, pola)
    for kp in ('hasil_sesuai', 'verifikasi_identitas_spesimen', 'pemeriksaan_ulang'):
        langsung = sql(app, "SELECT COUNT(*) %s AND h.status_deteksi = 'perlu_ditinjau' AND %s = ?"
                       % (rentang, TERAKHIR), kp)
        assert s['per_keputusan'][kp] == langsung
    # keputusan terakhir yang dihitung; profil tanpa indikasi tidak masuk angka tindak lanjut
    assert s['per_keputusan'] == {'hasil_sesuai': 1, 'verifikasi_identitas_spesimen': 1, 'pemeriksaan_ulang': 1,
                                  'belum': 3}
    assert (s['sudah_ditindaklanjuti'], s['belum_ditindaklanjuti']) == (3, 3)
    assert d['rentang_data'] == ['2026-10-31', '2026-12-01']


def test_filter_pola_status_keputusan_dan_petugas(app, klien, data):
    h = token(klien, 'admin')
    rentang = {'dari': '2026-10-01', 'sampai': '2026-12-31'}

    def jumlah(**q):
        return dasbor(klien, h, **rentang, **q).get_json()['ringkasan']

    assert jumlah()['kejadian'] == 12
    assert jumlah(status='perlu_ditinjau')['kejadian'] == 8
    assert jumlah(status='tidak_ada_indikasi')['kejadian'] == 4
    assert jumlah(pola='tertukar')['kejadian'] == 4
    assert jumlah(pola='pengenceran')['kejadian'] == 4
    assert jumlah(keputusan='belum')['kejadian'] == 5               # hanya perlu ditinjau tanpa keputusan
    assert jumlah(keputusan='hasil_sesuai')['kejadian'] == 2        # profil 5 dan profil tanpa indikasi
    assert jumlah(keputusan='hasil_sesuai', status='perlu_ditinjau')['kejadian'] == 1
    assert jumlah(petugas=data['lain'])['kejadian'] == 2           # pencatat terakhir profil 0 dan 5
    assert jumlah(petugas=data['petugas'])['kejadian'] == 2        # profil 2 dan profil tanpa indikasi
    # diperiksa hanya mengikuti rentang tanggal
    assert jumlah(pola='tertukar')['diperiksa'] == 12
    pilihan = dasbor(klien, h, **rentang).get_json()['pilihan']
    assert {'id_pengguna': data['lain'], 'nama': 'Petugas Kedua'} in pilihan['petugas']
    assert all(p['nama'] != 'Admin Uji' for p in pilihan['petugas'])


def test_tren_per_hari_minggu_dan_bulan(app, klien, data):
    h = token(klien, 'petugas')
    d = dasbor(klien, h, dari='2026-11-01', sampai='2026-11-10', satuan='hari', status='perlu_ditinjau').get_json()
    tren = d['tren']
    assert [t['mulai'] for t in tren][:3] == ['2026-11-01', '2026-11-02', '2026-11-03'] and len(tren) == 10
    assert sum(t['kejadian'] for t in tren) == d['ringkasan']['kejadian'] == 5
    assert sum(t['diperiksa'] for t in tren) == d['ringkasan']['diperiksa'] == 8
    assert tren[0] == {'mulai': '2026-11-01', 'selesai': '2026-11-01', 'label': '1 Nov', 'diperiksa': 2,
                       'kejadian': 1, 'tertukar': 1, 'pengenceran': 0}
    assert tren[4]['kejadian'] == 0                                 # hari tanpa data tetap tampil sebagai 0

    # minggu mulai Senin; minggu pertama dan terakhir dipotong pada batas rentang
    d = dasbor(klien, h, dari='2026-11-01', sampai='2026-11-30', satuan='minggu').get_json()
    assert [(t['mulai'], t['selesai']) for t in d['tren']][:2] == [('2026-11-01', '2026-11-01'),
                                                                   ('2026-11-02', '2026-11-08')]
    assert d['tren'][1]['label'] == '2-8 Nov' and d['tren'][-1]['selesai'] == '2026-11-30'
    assert sum(t['diperiksa'] for t in d['tren']) == 10

    d = dasbor(klien, h, dari='2026-10-01', sampai='2026-12-31', satuan='bulan').get_json()
    assert [(t['label'], t['diperiksa']) for t in d['tren']] == [('Okt 2026', 1), ('Nov 2026', 10), ('Des 2026', 1)]
    # satuan otomatis mengikuti panjang rentang
    assert dasbor(klien, h, dari='2026-01-01', sampai='2026-12-31').get_json()['filter']['satuan'] == 'bulan'
    assert dasbor(klien, h, dari='2026-01-01', sampai='2026-12-31', satuan='hari').status_code == 400


def test_rentang_bawaan_30_hari_sampai_tanggal_terbaru(app, klien, data):
    f = dasbor(klien, token(klien, 'petugas')).get_json()['filter']
    assert (f['dari'], f['sampai']) == ('2026-11-02', '2026-12-01')


def test_filter_tidak_valid_ditolak(app, klien, data):
    h = token(klien, 'petugas')
    for q in ({'dari': '2026-13-01'}, {'dari': '2026-11-10', 'sampai': '2026-11-01'}, {'pola': 'lain'},
              {'status': 'x'}, {'keputusan': 'x'}, {'petugas': 'abc'}, {'satuan': 'tahun'}, {'halaman': '0'},
              {'dari': '2000-01-01', 'sampai': '2026-01-01'}):
        assert dasbor(klien, h, **q).status_code == 400, q
    assert klien.get('/api/dashboard').status_code == 401


def test_riwayat_berurutan_dan_berhalaman_dengan_nama_pasien(app, klien, data):
    h = token(klien, 'admin')
    d = dasbor(klien, h, dari='2026-10-01', sampai='2026-12-31', status='perlu_ditinjau', per_halaman=3).get_json()
    rw = d['riwayat']
    assert (rw['total'], rw['total_halaman'], len(rw['data'])) == (8, 3, 3)
    assert [k['tanggal_periksa'] for k in rw['data']] == ['2026-12-01', '2026-11-30', '2026-11-10']
    k = rw['data'][0]
    assert k['nama_pasien'] == 'Joko' and k['pola'] == 'pengenceran' and k['keputusan'] is None
    d = dasbor(klien, h, dari='2026-11-01', sampai='2026-11-01', status='perlu_ditinjau').get_json()
    k = d['riwayat']['data'][0]
    assert k['keputusan'] == 'pemeriksaan_ulang' and k['petugas']['nama'] == 'Petugas Kedua'
    assert k['dicatat_pada'] == '2026-12-02T10:00:00'
    akhir = dasbor(klien, h, dari='2026-10-01', sampai='2026-12-31', per_halaman=5, halaman=99).get_json()['riwayat']
    assert akhir['halaman'] == 3 and len(akhir['data']) == 2


def test_laporan_pdf_mengikuti_filter(app, klien, data):
    h = token(klien, 'petugas')
    r = klien.get('/api/dashboard/unduh', headers=h, query_string={'dari': '2026-11-01', 'sampai': '2026-11-30'})
    assert r.status_code == 200 and r.mimetype == 'application/pdf' and r.data.startswith(b'%PDF')
    assert 'laporan_deteksi_20261101_20261130.pdf' in r.headers['Content-Disposition']
    r = klien.get('/api/dashboard/unduh', headers=h, query_string={'dari': '2020-01-01', 'sampai': '2020-01-31'})
    assert r.status_code == 200 and r.data.startswith(b'%PDF')     # periode kosong tetap berkas sah
    assert klien.get('/api/dashboard/unduh?pola=x', headers=h).status_code == 400
    with app.app_context():
        assert LogKeamanan.query.filter_by(aksi='unduh_laporan').count() == 2


def test_isi_laporan_memuat_nama_pasien_dan_keputusan(app, data, monkeypatch):
    tertangkap = {}

    def pdf_tiruan(judul, keterangan, kolom, baris, **lain):
        tertangkap.update(judul=judul, keterangan=keterangan, kolom=kolom, baris=baris, **lain)
        return b'%PDF-tiruan'

    monkeypatch.setattr('app.api_dashboard.ekspor.pdf', pdf_tiruan)
    klien = app.test_client()
    h = token(klien, 'admin')
    klien.get('/api/dashboard/unduh', headers=h,
              query_string={'dari': '2026-11-01', 'sampai': '2026-11-01', 'status': 'perlu_ditinjau'})
    assert tertangkap['kolom'][4] == 'Nama pasien'
    baris = tertangkap['baris'][0]
    assert baris[4] == 'Ani Lestari' and baris[3] == 5000 and baris[7] == '0,50'
    assert baris[6] == 'Perlu ditinjau: Indikasi WBIT (sampel tertukar)'
    assert baris[8] == 'Pemeriksaan ulang' and baris[9] == 'Petugas Kedua' and baris[10] == '02/12/2026 10:00'
    assert 'Periode pemeriksaan: 01/11/2026 sampai 01/11/2026' in tertangkap['keterangan']
    assert ('Indikasi WBIT', 1) in tertangkap['ringkasan']
    # nama yang belum dibaca dari SiLAKES ditulis tanda strip, bukan dikarang
    klien.get('/api/dashboard/unduh', headers=h, query_string={'dari': '2026-11-03', 'sampai': '2026-11-03',
                                                               'status': 'perlu_ditinjau'})
    assert tertangkap['baris'][0][4] == '-'


def test_sinkronisasi_menyimpan_nama_pasien_dan_pola(app, klien, tmp_path):
    berkas = app.config['BERKAS_SINKRON']
    with open(berkas, encoding='utf-8', newline='') as f:
        baris = list(csv.reader(f, delimiter='\t'))
    assert baris[0] == KOLOM
    for i, b in enumerate(baris[1:], 1):
        b.append('  Pasien   Uji %d ' % i)
    with open(berkas, 'w', encoding='utf-8', newline='') as f:
        csv.writer(f, delimiter='\t').writerows(baris)
    ha = token(klien, 'admin')
    klien.put('/api/admin/ambang', headers=ha, json={'ambang': 0})        # semua profil perlu ditinjau
    assert klien.post('/api/admin/sinkronisasi', headers=ha).status_code == 200
    with app.app_context():
        semua = HasilDeteksi.query.all()
        assert semua and all(h.pola_anomali in ('tertukar', 'pengenceran') for h in semua)
        assert ProfilHasil.query.filter_by(id_surat_silakes=1000).one().nama_pasien == 'Pasien Uji 1'
        contoh = semua[0].id_deteksi
    detail = klien.get('/api/deteksi/%d' % contoh, headers=ha).get_json()
    with app.app_context():
        assert db.session.get(HasilDeteksi, contoh).pola_anomali == detail['petunjuk']['pola']


def test_migrasi_mengisi_pola_hasil_lama(app):
    with app.app_context():
        model = ModelDeteksi.query.filter_by(status_aktif=True).first()
        p = ProfilHasil(id_surat_silakes=9000, kode_pasien='f' * 16, tanggal_periksa=date(2026, 11, 1),
                        jenis_kelamin='L', umur=50, kolesterol_total=120, hdl=30, ldl=60, trigliserida=80, urea=10,
                        kreatinin=0.4)
        h = HasilDeteksi(profil=p, id_model=model.id_model, peluang_anomali=0.9, status_deteksi='perlu_ditinjau')
        for i, f in enumerate(FITUR):
            nilai = {'jenis_kelamin': 1, 'umur': 50}.get(f, getattr(p, f, 0))
            h.kontribusi.append(KontribusiFitur(nama_fitur=f, nilai_fitur=nilai, nilai_shap=0.3 - i * 0.05,
                                                peringkat=i + 1))
        db.session.add(h)
        db.session.commit()
        pesan = []
        migrasi(pesan.append)
        h = HasilDeteksi.query.filter_by(id_profil=p.id_profil).one()
        assert h.pola_anomali == petunjuk_pola([k.ke_dict() for k in h.kontribusi])['pola'] == 'pengenceran'
        assert 'Pola anomali diisi untuk 1 hasil deteksi lama.' in pesan


def test_segarkan_nama_pasien_hanya_mengisi_yang_kosong(app, klien):
    berkas = app.config['BERKAS_SINKRON']
    ha = token(klien, 'admin')
    klien.post('/api/admin/sinkronisasi', headers=ha)                     # TSV awal tanpa kolom nama
    with app.app_context():
        assert ProfilHasil.query.filter(ProfilHasil.nama_pasien.isnot(None)).count() == 0
        ProfilHasil.query.filter_by(id_surat_silakes=1001).one().nama_pasien = 'Sudah Ada'
        db.session.commit()
    with open(berkas, encoding='utf-8', newline='') as f:
        baris = list(csv.reader(f, delimiter='\t'))
    for b in baris[1:]:
        b.append('Nama %s' % b[0])
    with open(berkas, 'w', encoding='utf-8', newline='') as f:
        csv.writer(f, delimiter='\t').writerows(baris)
    keluaran = app.test_cli_runner().invoke(args=['segarkan-nama-pasien']).output
    assert '4 profil tanpa nama diperiksa, 4 nama diisi.' in keluaran
    with app.app_context():
        assert ProfilHasil.query.filter_by(id_surat_silakes=1000).one().nama_pasien == 'Nama 1000'
        assert ProfilHasil.query.filter_by(id_surat_silakes=1001).one().nama_pasien == 'Sudah Ada'


def test_kueri_nama_pasien_hanya_membaca():
    sql_nama = kueri_nama_pasien([1, 2, 3])
    periksa_baca_saja(sql_nama)
    assert sql_nama.startswith('SELECT s.id AS id_surat_silakes, pt.name AS nama_pasien FROM')
    assert 'nik' not in sql_nama.lower() and 'phone' not in sql_nama.lower() and 'alamat' not in sql_nama.lower()
    sql_profil = kueri_profil('ab' * 16, '2026-11-01')
    periksa_baca_saja(sql_profil)
    assert 'pt.name AS nama_pasien' in sql_profil
    with pytest.raises(ValueError):
        kueri_nama_pasien(['1; DROP TABLE x'])
    assert dashboard.POLA['tertukar'].startswith('Indikasi WBIT')
