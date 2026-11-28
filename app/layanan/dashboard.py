"""Dashboard analitik dan laporan PDF (P2.13).

Semua angka dihitung dari tabel prototipe (profil_hasil, hasil_deteksi, tindak_lanjut). Tidak ada angka perkiraan.

Filter:
- rentang tanggal pemeriksaan `dari` sampai `sampai` (inklusif);
- pola anomali: `tertukar` (indikasi WBIT, sampel tertukar) atau `pengenceran`;
- status deteksi: `perlu_ditinjau` atau `tidak_ada_indikasi`;
- keputusan tindak lanjut terakhir, atau `belum` untuk profil yang belum ditindaklanjuti;
- petugas penangan (pencatat tindak lanjut terakhir).

`diperiksa` hanya mengikuti rentang tanggal: jumlah profil yang diproses model pada rentang itu. Angka lain mengikuti
semua filter. Bila satu profil ditindaklanjuti lebih dari sekali, keputusan terakhir yang dihitung.
"""
from datetime import date, timedelta

from sqlalchemy import func

from ..ekstensi import db
from ..models import KEPUTUSAN, STATUS_DETEKSI, HasilDeteksi, Pengguna, ProfilHasil, TindakLanjut

POLA = {'tertukar': 'Indikasi WBIT (sampel tertukar)', 'pengenceran': 'Indikasi pengenceran'}
LABEL_STATUS = {'perlu_ditinjau': 'Perlu ditinjau', 'tidak_ada_indikasi': 'Tidak ada indikasi'}
LABEL_KEPUTUSAN = {'hasil_sesuai': 'Hasil sesuai', 'verifikasi_identitas_spesimen': 'Verifikasi identitas dan spesimen',
                   'pemeriksaan_ulang': 'Pemeriksaan ulang', 'belum': 'Belum ditindaklanjuti'}
SATUAN = ('hari', 'minggu', 'bulan')
MAKS_PERIODE = 120
MAKS_HARI = 3660
BULAN = ('Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des')


class GalatFilter(Exception):
    pass


def _tanggal(teks, nama):
    try:
        return date.fromisoformat(teks)
    except (TypeError, ValueError):
        raise GalatFilter('Tanggal %s harus berformat TTTT-BB-HH.' % nama)


def rentang_data():
    awal, akhir = db.session.query(func.min(ProfilHasil.tanggal_periksa), func.max(ProfilHasil.tanggal_periksa)).one()
    return awal, akhir


def baca_filter(args):
    """Filter dari parameter URL. Tanpa tanggal: 30 hari yang berakhir pada tanggal pemeriksaan terbaru."""
    _, terbaru = rentang_data()
    sampai = _tanggal(args['sampai'], 'akhir') if args.get('sampai') else (terbaru or date.today())
    dari = _tanggal(args['dari'], 'awal') if args.get('dari') else sampai - timedelta(days=29)
    if dari > sampai:
        raise GalatFilter('Tanggal awal tidak boleh sesudah tanggal akhir.')
    if (sampai - dari).days > MAKS_HARI:
        raise GalatFilter('Rentang tanggal paling panjang 10 tahun.')
    pola = args.get('pola', '')
    if pola not in ('', *POLA):
        raise GalatFilter('Pola harus tertukar, pengenceran, atau kosong untuk semua.')
    status = args.get('status', '')
    if status not in ('', *STATUS_DETEKSI):
        raise GalatFilter('Status harus perlu_ditinjau, tidak_ada_indikasi, atau kosong untuk semua.')
    keputusan = args.get('keputusan', '')
    if keputusan not in ('', 'belum', *KEPUTUSAN):
        raise GalatFilter('Keputusan tidak dikenal.')
    petugas = args.get('petugas', '')
    if petugas and not str(petugas).isdigit():
        raise GalatFilter('Petugas harus berupa id pengguna.')
    satuan = args.get('satuan', '') or ('hari' if (sampai - dari).days < 31 else
                                        'minggu' if (sampai - dari).days < 180 else 'bulan')
    if satuan not in SATUAN:
        raise GalatFilter('Satuan tren harus hari, minggu, atau bulan.')
    return {'dari': dari, 'sampai': sampai, 'pola': pola, 'status': status, 'keputusan': keputusan,
            'petugas': int(petugas) if petugas else None, 'satuan': satuan}


def _kejadian(f):
    """Semua profil pada rentang tanggal, masing-masing dengan tindak lanjut terakhirnya."""
    baris = (db.session.query(HasilDeteksi, ProfilHasil).join(ProfilHasil, HasilDeteksi.id_profil == ProfilHasil.id_profil)
             .filter(ProfilHasil.tanggal_periksa >= f['dari'], ProfilHasil.tanggal_periksa <= f['sampai']).all())
    terakhir = {}
    if baris:
        ids = [h.id_deteksi for h, _ in baris]
        for i in range(0, len(ids), 500):
            for t in (TindakLanjut.query.filter(TindakLanjut.id_deteksi.in_(ids[i:i + 500]))
                      .order_by(TindakLanjut.dicatat_pada, TindakLanjut.id_tindak_lanjut)):
                terakhir[t.id_deteksi] = t
    hasil = []
    for h, p in baris:
        t = terakhir.get(h.id_deteksi)
        hasil.append({
            'id_deteksi': h.id_deteksi, 'tanggal_periksa': p.tanggal_periksa, 'waktu_deteksi': h.waktu_deteksi,
            'id_surat_silakes': p.id_surat_silakes, 'nama_pasien': p.nama_pasien, 'kode_pasien': p.kode_pasien,
            'jenis_kelamin': p.jenis_kelamin, 'umur': p.umur,
            'status_deteksi': h.status_deteksi, 'pola': h.pola_anomali, 'peluang': float(h.peluang_anomali),
            'keputusan': t.keputusan if t else None, 'dicatat_pada': t.dicatat_pada if t else None,
            'petugas': {'id_pengguna': t.pengguna.id_pengguna, 'nama': t.pengguna.nama} if t else None,
        })
    return hasil


def _cocok(k, f):
    if f['status'] and k['status_deteksi'] != f['status']:
        return False
    if f['pola'] and k['pola'] != f['pola']:
        return False
    # Belum ditindaklanjuti hanya berarti profil perlu ditinjau yang belum punya keputusan; profil tanpa indikasi
    # memang tidak perlu ditindaklanjuti.
    if f['keputusan'] == 'belum' and (k['keputusan'] is not None or k['status_deteksi'] != 'perlu_ditinjau'):
        return False
    if f['keputusan'] not in ('', 'belum') and k['keputusan'] != f['keputusan']:
        return False
    if f['petugas'] and (k['petugas'] or {}).get('id_pengguna') != f['petugas']:
        return False
    return True


def _awal_periode(t, satuan):
    if satuan == 'minggu':
        return t - timedelta(days=t.weekday())
    if satuan == 'bulan':
        return t.replace(day=1)
    return t


def _periode_berikut(t, satuan):
    if satuan == 'minggu':
        return t + timedelta(days=7)
    if satuan == 'bulan':
        return (t.replace(day=28) + timedelta(days=4)).replace(day=1)
    return t + timedelta(days=1)


def _label_periode(mulai, selesai, satuan):
    if satuan == 'bulan':
        return '%s %d' % (BULAN[mulai.month - 1], mulai.year)
    if satuan == 'minggu':
        if mulai.month == selesai.month:
            return '%d-%d %s' % (mulai.day, selesai.day, BULAN[mulai.month - 1])
        return '%d %s-%d %s' % (mulai.day, BULAN[mulai.month - 1], selesai.day, BULAN[selesai.month - 1])
    return '%d %s' % (mulai.day, BULAN[mulai.month - 1])


def _tren(semua, terpilih, f):
    periode = []
    t = _awal_periode(f['dari'], f['satuan'])
    while t <= f['sampai']:
        berikut = _periode_berikut(t, f['satuan'])
        # Periode pertama dan terakhir dipotong pada batas rentang filter.
        mulai, selesai = max(t, f['dari']), min(berikut - timedelta(days=1), f['sampai'])
        periode.append({'mulai': mulai, 'selesai': selesai, 'label': _label_periode(mulai, selesai, f['satuan']),
                        'diperiksa': 0, 'kejadian': 0, 'tertukar': 0, 'pengenceran': 0})
        t = berikut
        if len(periode) > MAKS_PERIODE:
            raise GalatFilter('Tren terlalu panjang untuk satuan %s. Pilih satuan yang lebih besar.' % f['satuan'])
    indeks = {p['mulai']: p for p in periode}

    def cari(tanggal):
        return indeks[max(_awal_periode(tanggal, f['satuan']), f['dari'])]

    for k in semua:
        cari(k['tanggal_periksa'])['diperiksa'] += 1
    for k in terpilih:
        p = cari(k['tanggal_periksa'])
        p['kejadian'] += 1
        if k['pola'] in POLA:
            p[k['pola']] += 1
    return [{**p, 'mulai': p['mulai'].isoformat(), 'selesai': p['selesai'].isoformat()} for p in periode]


def hitung(f):
    """Ringkasan, tren, dan daftar kejadian yang cocok dengan filter (urut tanggal terbaru, lalu peluang tertinggi)."""
    semua = _kejadian(f)
    terpilih = [k for k in semua if _cocok(k, f)]
    terpilih.sort(key=lambda k: (k['tanggal_periksa'], k['peluang'], k['id_deteksi']), reverse=True)
    perlu = [k for k in terpilih if k['status_deteksi'] == 'perlu_ditinjau']
    # Angka tindak lanjut dihitung pada profil perlu ditinjau saja.
    per_keputusan = {kp: sum(1 for k in perlu if k['keputusan'] == kp) for kp in KEPUTUSAN}
    belum = sum(1 for k in perlu if k['keputusan'] is None)
    ringkasan = {
        'diperiksa': len(semua),
        'kejadian': len(terpilih),
        'perlu_ditinjau': len(perlu),
        'tidak_ada_indikasi': len(terpilih) - len(perlu),
        'per_pola': {pl: sum(1 for k in perlu if k['pola'] == pl) for pl in POLA},
        'sudah_ditindaklanjuti': len(perlu) - belum,
        'belum_ditindaklanjuti': belum,
        'per_keputusan': {**per_keputusan, 'belum': belum},
    }
    return ringkasan, _tren(semua, terpilih, f), terpilih


def pilihan_petugas():
    """Petugas aktif dan siapa pun yang pernah mencatat tindak lanjut (termasuk akun yang sudah diarsipkan, karena
    riwayatnya tetap ada)."""
    pencatat = {i for (i,) in db.session.query(TindakLanjut.id_pengguna).distinct()}
    daftar = Pengguna.query.filter(db.or_(Pengguna.id_pengguna.in_(pencatat) if pencatat else db.false(),
                                          db.and_(Pengguna.peran == 'petugas', Pengguna.dihapus_pada.is_(None))))
    return [{'id_pengguna': p.id_pengguna, 'nama': p.nama} for p in daftar.order_by(Pengguna.nama)]


def ke_json(k):
    return {**k, 'tanggal_periksa': k['tanggal_periksa'].isoformat(),
            'waktu_deteksi': k['waktu_deteksi'].isoformat(timespec='seconds'),
            'dicatat_pada': k['dicatat_pada'].isoformat(timespec='seconds') if k['dicatat_pada'] else None}


def keterangan_filter(f, petugas_nama=None):
    bagian = ['Periode pemeriksaan: %s sampai %s' % (f['dari'].strftime('%d/%m/%Y'), f['sampai'].strftime('%d/%m/%Y'))]
    bagian.append('Status: %s' % (LABEL_STATUS.get(f['status']) or 'Semua'))
    bagian.append('Pola: %s' % (POLA.get(f['pola']) or 'Semua'))
    bagian.append('Keputusan: %s' % (LABEL_KEPUTUSAN.get(f['keputusan']) or 'Semua'))
    bagian.append('Petugas penangan: %s' % (petugas_nama or 'Semua'))
    return bagian
