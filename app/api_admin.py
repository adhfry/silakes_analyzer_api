"""Endpoint admin sesuai use case admin pada BAB III: melihat dashboard, mengelola akun pengguna,
mengatur ambang deteksi, dan menjalankan sinkronisasi data (yang mencakup deteksi anomali).

Kelola akun pengguna:
- GET    /api/admin/pengguna                  filter peran, pencarian, dan paginasi di server
- GET    /api/admin/pengguna/unduh            daftar sesuai filter sebagai Excel (.xlsx) atau PDF
- POST   /api/admin/pengguna                  akun baru dan email undangan; admin tidak mengisi kata sandi
- PUT    /api/admin/pengguna/<id>             ubah data akun; kata sandi tidak dapat diubah admin
- POST   /api/admin/pengguna/<id>/undangan    kirim ulang undangan untuk akun yang belum diaktifkan
- DELETE /api/admin/pengguna/<id>             arsipkan akun dengan alasan wajib
- POST   /api/admin/pengguna/<id>/foto        unggah atau ganti foto akun
- DELETE /api/admin/pengguna/<id>/foto        hapus foto akun
"""
import math
import re
import secrets
from datetime import datetime

from flask import Blueprint, Response, current_app, g, jsonify, request
from werkzeug.security import generate_password_hash

from .api import sinkronisasi_terakhir
from .auth import galat, wajib_masuk
from .ekstensi import db
from .layanan import ekspor, foto, notifikasi, otp, sinkronisasi, surel
from .layanan.pegawai import tautkan_pegawai
from .layanan.sumber_silakes import GalatSumber, SumberBerkas, SumberSsh, email_valid
from .models import PERAN, ModelDeteksi, PermintaanOtp, Pengguna

bp = Blueprint('admin', __name__, url_prefix='/api/admin')
_USERNAME = re.compile(r'^[a-z0-9._]{3,50}$')
_AKUN_SILAKES = re.compile(r'^[a-z0-9._@-]{3,60}$')
PER_HALAMAN = 10
PER_HALAMAN_MAKS = 50
ALASAN_MIN, ALASAN_MAKS = 5, 500
LABEL_PERAN = {'': 'Semua Peran', 'admin': 'Admin Saja', 'petugas': 'Petugas Saja'}
PESAN_SANDI = ('Admin tidak dapat mengisi atau mereset kata sandi pengguna. Akun baru membuat kata sandinya sendiri '
               'lewat email undangan, dan pengguna yang lupa memakai Lupa kata sandi.')


def _ip():
    return (request.remote_addr or '0.0.0.0')[:45]


@bp.get('/ringkasan')
@wajib_masuk('admin')
def ringkasan():
    model = ModelDeteksi.query.filter_by(status_aktif=True).first()
    return jsonify({'model_aktif': model.ke_dict() if model else None,
                    'sinkronisasi_terakhir': sinkronisasi_terakhir(),
                    'pengguna_aktif': Pengguna.query.filter(Pengguna.status_aktif.is_(True),
                                                            Pengguna.dihapus_pada.is_(None)).count()})


def _filter():
    """Peran dan kata pencarian dari parameter URL. Akun yang diarsipkan tidak pernah ikut."""
    peran = request.args.get('peran', '').strip().lower()
    if peran not in LABEL_PERAN:
        return None, (None, None, None), 'Filter peran harus admin, petugas, atau kosong untuk semua peran.'
    q = request.args.get('q', '').strip()[:100]
    kueri = Pengguna.query.filter(Pengguna.dihapus_pada.is_(None))
    if q:
        kueri = kueri.filter(db.or_(Pengguna.nama.icontains(q, autoescape=True),
                                    Pengguna.username.icontains(q, autoescape=True)))
    dasar = kueri
    if peran:
        kueri = kueri.filter(Pengguna.peran == peran)
    return kueri.order_by(Pengguna.peran, Pengguna.nama, Pengguna.id_pengguna), (peran, q, dasar), None


def _bilangan(nama, bawaan, maks=None):
    nilai = request.args.get(nama, str(bawaan))
    if not nilai.isdigit() or int(nilai) < 1:
        return None
    return min(int(nilai), maks) if maks else int(nilai)


@bp.get('/pengguna')
@wajib_masuk('admin')
def daftar_pengguna():
    kueri, (peran, q, dasar), pesan = _filter()
    if pesan:
        return galat(pesan, 400)
    halaman = _bilangan('halaman', 1)
    per_halaman = _bilangan('per_halaman', PER_HALAMAN, PER_HALAMAN_MAKS)
    if halaman is None or per_halaman is None:
        return galat('Halaman dan jumlah per halaman berupa bilangan bulat mulai 1.', 400)
    total = kueri.count()
    total_halaman = max(1, math.ceil(total / per_halaman))
    # Halaman di luar jangkauan (misalnya setelah akun terakhir di halaman itu diarsipkan) diganti halaman terakhir.
    halaman = min(halaman, total_halaman)
    isi = kueri.offset((halaman - 1) * per_halaman).limit(per_halaman).all()
    # Angka pada pil filter: jumlah akun per peran untuk pencarian yang sama.
    jumlah = {r: dasar.filter(Pengguna.peran == r).count() for r in PERAN}
    return jsonify({'data': [p.ke_dict() for p in isi], 'halaman': halaman, 'per_halaman': per_halaman,
                    'total': total, 'total_halaman': total_halaman, 'peran': peran, 'q': q,
                    'jumlah_peran': {'semua': sum(jumlah.values()), **jumlah}})


def _status(p):
    if p.menunggu_aktivasi:
        return 'Menunggu aktivasi'
    return 'Aktif' if p.status_aktif else 'Nonaktif'


@bp.get('/pengguna/unduh')
@wajib_masuk('admin')
def unduh_pengguna():
    """Seluruh akun yang cocok dengan filter (tanpa paginasi). Kata sandi dan hash-nya tidak pernah ikut."""
    format_ = request.args.get('format', '').strip().lower()
    if format_ not in ('xlsx', 'pdf'):
        return galat('Format unduhan harus xlsx atau pdf.', 400)
    kueri, (peran, q, _), pesan = _filter()
    if pesan:
        return galat(pesan, 400)
    daftar = kueri.all()
    kini = datetime.now()
    kolom = ['No', 'Nama', 'Username', 'Peran', 'Email', 'Username SiLAKES', 'Status', 'Dibuat']
    baris = [[i, p.nama, p.username, 'Admin' if p.peran == 'admin' else 'Petugas', p.email or '-',
              p.akun_silakes or '-', _status(p), p.dibuat_pada.strftime('%d/%m/%Y') if p.dibuat_pada else '-']
             for i, p in enumerate(daftar, 1)]
    keterangan = ['Filter peran: %s' % LABEL_PERAN[peran],
                  *(['Pencarian: %s' % q] if q else []),
                  'Jumlah akun: %d' % len(daftar),
                  'Diunduh: %s oleh %s' % (kini.strftime('%d/%m/%Y %H:%M'), g.pengguna.username)]
    judul = 'Daftar Akun Pengguna SiLAKES Analyzer'
    nama = 'pengguna_%s_%s.%s' % ({'': 'semua', 'admin': 'admin', 'petugas': 'petugas'}[peran],
                                  kini.strftime('%Y%m%d_%H%M'), format_)
    if format_ == 'xlsx':
        isi = ekspor.excel(judul, keterangan, kolom, baris, lebar=[5, 30, 18, 10, 30, 22, 18, 12])
        jenis = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    else:
        isi = ekspor.pdf(judul, keterangan, kolom, baris, lebar=[8, 50, 32, 18, 55, 40, 30, 22])
        jenis = 'application/pdf'
    otp.catat('unduh_pengguna', g.pengguna.id_pengguna, _ip(), '%s %s %d akun' % (format_, peran or 'semua',
                                                                                     len(daftar)))
    db.session.commit()
    return Response(isi, mimetype=jenis, headers={'Content-Disposition': 'attachment; filename="%s"' % nama})


def _periksa(data, baru):
    """Kembalikan pesan galat pertama, atau None bila data akun valid."""
    if 'kata_sandi' in data:
        return PESAN_SANDI
    if baru or 'nama' in data:
        nama = str(data.get('nama', '')).strip()
        if not 1 <= len(nama) <= 100:
            return 'Nama wajib diisi, paling banyak 100 karakter.'
    if baru or 'username' in data:
        if not _USERNAME.match(str(data.get('username', '')).strip().lower()):
            return 'Username 3 sampai 50 karakter: huruf kecil, angka, titik, atau garis bawah.'
    if baru or 'peran' in data:
        if data.get('peran') not in PERAN:
            return 'Peran harus petugas atau admin.'
    if 'status_aktif' in data and not isinstance(data['status_aktif'], bool):
        return 'Status aktif harus true atau false.'
    if data.get('email') and not email_valid(str(data['email'])):
        return 'Format email tidak valid.'
    akun = str(data.get('akun_silakes') or '').strip().lower()
    if akun and not _AKUN_SILAKES.match(akun):
        return 'Username SiLAKES 3 sampai 60 karakter: huruf kecil, angka, titik, garis bawah, minus, atau @.'
    return None


def _tautkan(p, akun, ambil_email=True):
    """Ambil foto dan email pegawai SiLAKES untuk akun p. Mengembalikan pesan galat, atau None bila berhasil.
    Foto unggahan pengguna hanya diganti bila akun ditautkan ke pegawai lain."""
    ambil_foto = not foto.diatur_pengguna(p) or akun != p.akun_silakes
    try:
        tautkan_pegawai(p, akun, buat_sumber(), current_app.config['FOLDER_FOTO'], ambil_email, ambil_foto)
    except GalatSumber as e:
        return str(e)
    return None


def _email_dipakai(email, id_pengguna=None):
    """Pesan bila email sudah dipakai akun lain (termasuk akun yang diarsipkan), atau None."""
    lain = Pengguna.query.filter(Pengguna.email == email).first()
    if lain is None or lain.id_pengguna == id_pengguna:
        return None
    if lain.dihapus_pada is not None:
        return 'Email sudah dipakai akun yang diarsipkan.'
    return 'Email sudah dipakai akun lain.'


def _username_dipakai(username, id_pengguna=None):
    lain = Pengguna.query.filter_by(username=username).first()
    if lain is None or lain.id_pengguna == id_pengguna:
        return None
    if lain.dihapus_pada is not None:
        return 'Username sudah dipakai akun yang diarsipkan. Pilih username lain.'
    return 'Username sudah dipakai.'


def _admin_aktif_lain(p):
    """Jumlah admin lain yang dapat masuk (akun undangan yang belum diaktifkan tidak dihitung). Dipakai agar admin
    aktif terakhir tidak hilang."""
    return Pengguna.query.filter(Pengguna.peran == 'admin', Pengguna.status_aktif.is_(True),
                                 Pengguna.dihapus_pada.is_(None), Pengguna.menunggu_aktivasi.is_(False),
                                 Pengguna.id_pengguna != p.id_pengguna).count()


def _kirim_undangan(p):
    """Kirim kode aktivasi ke email akun. Mengembalikan keterangan untuk aplikasi; tidak pernah melempar galat."""
    tersamar = surel.samarkan(p.email)
    try:
        r = otp.buat('aktivasi', otp.kunci_identitas('aktivasi', p.id_pengguna), p, _ip(), wajib_terkirim=True)
    except otp.GalatOtp as e:
        pesan = ('Email undangan gagal dikirim ke %s. Coba kirim ulang undangan beberapa saat lagi.' % tersamar
                 if e.kode == 502 else str(e))
        return {'terkirim': False, 'pesan': pesan, 'kirim_ulang_dalam': e.data.get('kirim_ulang_dalam', 0)}
    return {'terkirim': True, 'pesan': 'Undangan aktivasi dikirim ke %s.' % tersamar, 'email_tersamar': tersamar,
            'berlaku_dalam': otp.info(r)['berlaku_dalam'], 'kirim_ulang_dalam': otp.info(r)['kirim_ulang_dalam']}


@bp.post('/pengguna')
@wajib_masuk('admin')
def tambah_pengguna():
    data = request.get_json(silent=True) or {}
    pesan = _periksa(data, baru=True)
    if pesan:
        return galat(pesan, 400)
    username = data['username'].strip().lower()
    pesan = _username_dipakai(username)
    if pesan:
        return galat(pesan, 409)
    # Kata sandi acak yang tidak diketahui siapa pun sampai pengguna membuat kata sandinya sendiri.
    p = Pengguna(nama=data['nama'].strip(), username=username, peran=data['peran'],
                 kata_sandi=generate_password_hash(secrets.token_urlsafe(32)),
                 status_aktif=data.get('status_aktif', True), menunggu_aktivasi=True)
    # Email yang diisi admin dipakai apa adanya; bila kosong, email diambil dari data pegawai SiLAKES.
    email = email_valid(str(data.get('email') or ''))
    if email:
        pesan = _email_dipakai(email)
        if pesan:
            return galat(pesan, 409)
        p.email = email
    akun = str(data.get('akun_silakes') or '').strip().lower()
    if akun:
        pesan = _tautkan(p, akun, ambil_email=not email)
        if pesan:
            return galat(pesan, 400)
    if not p.email:
        foto.hapus_berkas(current_app.config['FOLDER_FOTO'], p.foto)
        return galat('Email wajib diisi karena undangan aktivasi dikirim ke email. Pegawai SiLAKES ini belum '
                     'memiliki email, jadi isi email secara manual.' if akun else
                     'Email wajib diisi karena undangan aktivasi dikirim ke email, atau isi username pegawai '
                     'SiLAKES yang memiliki email.', 400)
    db.session.add(p)
    db.session.commit()
    otp.catat('akun_dibuat', p.id_pengguna, _ip(), 'oleh %s' % g.pengguna.username)
    db.session.commit()
    return jsonify({**p.ke_dict(), 'undangan': _kirim_undangan(p)}), 201


def _akun(id_pengguna):
    p = db.session.get(Pengguna, id_pengguna)
    return p if p is not None and p.dihapus_pada is None else None


@bp.get('/pegawai-silakes')
@wajib_masuk('admin')
def cari_pegawai_silakes():
    """Email pegawai SiLAKES untuk mengisi otomatis isian Email pada form akun (baca saja, tanpa foto)."""
    akun = request.args.get('akun', '').strip().lower()
    if not _AKUN_SILAKES.match(akun):
        return galat('Username SiLAKES 3 sampai 60 karakter: huruf kecil, angka, titik, garis bawah, minus, atau @.', 400)
    try:
        data = buat_sumber().ambil_pegawai(akun, dengan_foto=False)
    except GalatSumber as e:
        return galat(str(e), 404 if 'tidak ditemukan' in str(e) else 502)
    id_pengguna = request.args.get('id_pengguna', '')
    pesan = _email_dipakai(data['email'], int(id_pengguna) if id_pengguna.isdigit() else None) if data['email'] else None
    return jsonify({'akun_silakes': akun, 'email': data['email'], 'ada_foto': data['ada_foto'],
                    'email_dipakai': pesan})


@bp.put('/pengguna/<int:id_pengguna>')
@wajib_masuk('admin')
def ubah_pengguna(id_pengguna):
    p = _akun(id_pengguna)
    if p is None:
        return galat('Pengguna tidak ditemukan.', 404)
    data = request.get_json(silent=True) or {}
    pesan = _periksa(data, baru=False)
    if pesan:
        return galat(pesan, 400)
    # Admin tidak boleh mengunci dirinya sendiri dari menu admin.
    menonaktifkan = data.get('status_aktif') is False or data.get('peran', p.peran) != 'admin'
    if p.id_pengguna == g.pengguna.id_pengguna and menonaktifkan:
        return galat('Admin tidak dapat menonaktifkan atau menurunkan peran akunnya sendiri.', 400)
    if p.peran == 'admin' and p.boleh_masuk and menonaktifkan and not _admin_aktif_lain(p):
        return galat('Akun ini admin aktif terakhir dan tidak dapat dinonaktifkan atau diturunkan perannya.', 400)
    if 'username' in data:
        username = data['username'].strip().lower()
        pesan = _username_dipakai(username, p.id_pengguna)
        if pesan:
            return galat(pesan, 409)
        p.username = username
    if 'nama' in data:
        p.nama = data['nama'].strip()
    if 'peran' in data:
        p.peran = data['peran']
    if 'status_aktif' in data:
        p.status_aktif = data['status_aktif']
    email_lama = p.email
    terverifikasi = p.email_terverifikasi_pada is not None
    email = None
    if 'email' in data:
        email = email_valid(str(data.get('email') or ''))
        if terverifikasi and email != email_lama:
            db.session.rollback()
            return galat('Email sudah terverifikasi saat aktivasi akun dan tidak dapat diubah admin.', 400)
        pesan = _email_dipakai(email, p.id_pengguna) if email else None
        if pesan:
            db.session.rollback()
            return galat(pesan, 409)
        p.email = email
    if 'akun_silakes' in data:
        akun = str(data.get('akun_silakes') or '').strip().lower()
        if not akun:
            p.akun_silakes = None
        elif akun != p.akun_silakes or not p.foto or not p.email:
            # Email terverifikasi tidak ditimpa email pegawai SiLAKES.
            pesan = _tautkan(p, akun, ambil_email=not email and not terverifikasi)
            if pesan:
                db.session.rollback()
                return galat(pesan, 400)
    if not p.email:
        db.session.rollback()
        return galat('Email wajib diisi karena undangan aktivasi dan kode OTP dikirim ke email, atau isi username '
                     'pegawai SiLAKES yang memiliki email.', 400)
    undangan_dibatalkan = False
    if p.email != email_lama:
        # Kode yang sudah terkirim ke email lama tidak boleh memverifikasi email baru.
        undangan_dibatalkan = p.menunggu_aktivasi
        (PermintaanOtp.query.filter(PermintaanOtp.id_pengguna == p.id_pengguna,
                                    PermintaanOtp.status.in_(('aktif', 'terverifikasi')))
         .update({'status': 'diganti', 'sandi_tertunda': None, 'hash_token_atur': None}, synchronize_session=False))
    db.session.commit()
    return jsonify({**p.ke_dict(), 'undangan_dibatalkan': undangan_dibatalkan})


@bp.post('/pengguna/<int:id_pengguna>/undangan')
@wajib_masuk('admin')
def kirim_ulang_undangan(id_pengguna):
    p = _akun(id_pengguna)
    if p is None:
        return galat('Pengguna tidak ditemukan.', 404)
    if not p.menunggu_aktivasi:
        return galat('Akun ini sudah aktif. Pengguna yang lupa kata sandi memakai Lupa kata sandi.', 409)
    if not p.email:
        return galat('Akun ini belum memiliki email. Isi email akun terlebih dahulu.', 400)
    hasil = _kirim_undangan(p)
    if hasil['terkirim']:
        return jsonify(hasil), 202
    # Isian 'galat' dibaca aplikasi sebagai pesan kegagalan, sama dengan endpoint lain.
    return jsonify({'galat': hasil['pesan'], **hasil}), 429 if hasil['kirim_ulang_dalam'] else 502


@bp.delete('/pengguna/<int:id_pengguna>')
@wajib_masuk('admin')
def arsipkan_pengguna(id_pengguna):
    """Hapus akun dari daftar dengan alasan. Baris akun tetap ada, sehingga riwayat tindak lanjut tetap menyebut
    namanya; akun tidak dapat dipakai masuk dan semua token serta kode OTP-nya tidak berlaku lagi."""
    p = _akun(id_pengguna)
    if p is None:
        return galat('Pengguna tidak ditemukan atau sudah dihapus.', 404)
    if p.id_pengguna == g.pengguna.id_pengguna:
        return galat('Admin tidak dapat menghapus akunnya sendiri.', 400)
    if p.peran == 'admin' and p.boleh_masuk and not _admin_aktif_lain(p):
        return galat('Akun ini admin aktif terakhir dan tidak dapat dihapus.', 400)
    alasan = str((request.get_json(silent=True) or {}).get('alasan') or '').strip()
    if not ALASAN_MIN <= len(alasan) <= ALASAN_MAKS:
        return galat('Alasan menghapus akun wajib diisi, %d sampai %d karakter.' % (ALASAN_MIN, ALASAN_MAKS), 400)
    p.dihapus_pada = otp.sekarang()
    p.dihapus_oleh = g.pengguna.id_pengguna
    p.alasan_hapus = alasan
    p.versi_token = (p.versi_token or 0) + 1
    (PermintaanOtp.query.filter(PermintaanOtp.id_pengguna == p.id_pengguna,
                                PermintaanOtp.status.in_(('aktif', 'terverifikasi')))
     .update({'status': 'diganti', 'sandi_tertunda': None, 'hash_token_atur': None}, synchronize_session=False))
    otp.catat('akun_diarsipkan', p.id_pengguna, _ip(), ('oleh %s: %s' % (g.pengguna.username, alasan))[:255])
    db.session.commit()
    return jsonify({'pesan': 'Akun %s dihapus dari daftar dan diarsipkan.' % p.username})


@bp.post('/pengguna/<int:id_pengguna>/foto')
@wajib_masuk('admin')
def unggah_foto_pengguna(id_pengguna):
    p = _akun(id_pengguna)
    if p is None:
        return galat('Pengguna tidak ditemukan.', 404)
    berkas = request.files.get('foto')
    if berkas is None:
        return galat('Pilih foto terlebih dahulu.', 400)
    try:
        foto.simpan_unggahan(p, berkas.read(foto.MAKS_BYTE + 1), current_app.config['FOLDER_FOTO'])
    except foto.GalatFoto as e:
        return galat(str(e), 400)
    db.session.commit()
    return jsonify(p.ke_dict())


@bp.delete('/pengguna/<int:id_pengguna>/foto')
@wajib_masuk('admin')
def hapus_foto_pengguna(id_pengguna):
    p = _akun(id_pengguna)
    if p is None:
        return galat('Pengguna tidak ditemukan.', 404)
    if not p.foto:
        return galat('Akun ini belum memiliki foto.', 404)
    foto.hapus(p, current_app.config['FOLDER_FOTO'])
    db.session.commit()
    return jsonify(p.ke_dict())


@bp.get('/ambang')
@wajib_masuk('admin')
def lihat_ambang():
    model = ModelDeteksi.query.filter_by(status_aktif=True).first()
    if model is None:
        return galat('Belum ada model aktif.', 404)
    return jsonify(model.ke_dict())


@bp.put('/ambang')
@wajib_masuk('admin')
def ubah_ambang():
    model = ModelDeteksi.query.filter_by(status_aktif=True).first()
    if model is None:
        return galat('Belum ada model aktif.', 404)
    nilai = (request.get_json(silent=True) or {}).get('ambang')
    if isinstance(nilai, bool) or not isinstance(nilai, (int, float)) or not 0 <= nilai <= 1:
        return galat('Ambang harus angka antara 0,00 dan 1,00.', 400)
    model.ambang = round(float(nilai), 3)
    db.session.commit()
    return jsonify(model.ke_dict())


def buat_sumber():
    c = current_app.config
    if c['SUMBER_SINKRON'] == 'berkas':
        return SumberBerkas(c['BERKAS_SINKRON'], c.get('FOLDER_FOTO_UJI'))
    return SumberSsh(c['SILAKES_SSH_HOST'], c['SILAKES_ENV'], c['GARAM_PASIEN'])


@bp.post('/sinkronisasi')
@wajib_masuk('admin')
def jalankan_sinkronisasi():
    c = current_app.config
    try:
        hasil = sinkronisasi.jalankan(buat_sumber(), g.pengguna, c['FOLDER_MODEL'], c['SINKRON_SEJAK'],
                                      c['BERKAS_MASTER'])
    except sinkronisasi.GalatSinkronisasi as e:
        return galat(str(e), e.kode)
    if hasil['perlu_ditinjau']:
        # Petugas diberi tahu lewat lonceng (dan FCM bila aplikasinya tertutup) bahwa ada profil baru untuk ditinjau.
        notifikasi.beri(notifikasi.petugas_aktif(), 'tindakan', 'profil_perlu_ditinjau',
                        '%d profil baru perlu ditinjau' % hasil['perlu_ditinjau'],
                        'Sinkronisasi oleh %s: %d dari %d profil baru perlu ditinjau.'
                        % (g.pengguna.nama, hasil['perlu_ditinjau'], hasil['profil_diproses']),
                        {'halaman': 'hasil_deteksi'})
    return jsonify(hasil)
