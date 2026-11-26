"""Keamanan akun: lupa kata sandi dan ubah kata sandi dengan kode OTP email.

Lupa kata sandi (tanpa masuk):
1. POST /api/auth/lupa-sandi            isi username atau email, kode dikirim ke email akun
2. POST /api/auth/lupa-sandi/kirim-ulang
3. POST /api/auth/lupa-sandi/verifikasi kode benar, aplikasi menerima token_atur
4. POST /api/auth/lupa-sandi/atur       kata sandi baru disimpan

Ubah kata sandi (sudah masuk, tab Akun):
1. POST /api/akun/ubah-sandi            kata sandi saat ini, baru, dan konfirmasi; kode dikirim ke email
2. POST /api/akun/ubah-sandi/kirim-ulang
3. POST /api/akun/ubah-sandi/konfirmasi kode benar, kata sandi baru berlaku, token baru dikirim

POST /api/otp/status mengembalikan sisa waktu permintaan, sehingga halaman OTP yang dibuka ulang
menampilkan hitung mundur yang sama tanpa mengirim kode baru.
"""
from datetime import timedelta

from flask import Blueprint, current_app, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from .auth import buat_token, galat, wajib_masuk
from .ekstensi import db
from .layanan import otp, sandi, surel
from .models import LogKeamanan, PermintaanOtp, Pengguna

bp = Blueprint('akun', __name__, url_prefix='/api')

PESAN_LUPA = ('Bila username atau email tersebut terdaftar dan memiliki email, kode OTP sudah dikirim ke email '
              'akun. Periksa kotak masuk dan folder spam.')


@bp.errorhandler(otp.GalatOtp)
def galat_otp(e):
    return jsonify({'galat': str(e), **e.data}), e.kode


def _ip():
    return (request.remote_addr or '0.0.0.0')[:45]


def _data():
    return request.get_json(silent=True) or {}


def _akun_lupa(identitas):
    """Akun untuk lupa kata sandi, atau None. Akun nonaktif dan arsip diperlakukan seperti tidak ada."""
    kolom = Pengguna.email if '@' in identitas else Pengguna.username
    p = Pengguna.query.filter(kolom == identitas).first()
    return p if p is not None and p.boleh_masuk else None


@bp.post('/auth/lupa-sandi')
def lupa_sandi():
    identitas = str(_data().get('identitas', '')).strip().lower()
    if not 1 <= len(identitas) <= 120:
        return galat('Isi username atau email akun.', 400)
    p = otp.buat('lupa_sandi', otp.kunci_identitas('lupa_sandi', identitas), _akun_lupa(identitas), _ip())
    return jsonify({'pesan': PESAN_LUPA, **otp.info(p)}), 202


def _permintaan(tujuan, id_pengguna=None):
    p = otp.cari(_data().get('token_permintaan'))
    if p is None or p.tujuan != tujuan or (id_pengguna is not None and p.id_pengguna != id_pengguna):
        return None
    return p


@bp.post('/auth/lupa-sandi/kirim-ulang')
def lupa_sandi_kirim_ulang():
    lama = _permintaan('lupa_sandi')
    if lama is None:
        return galat('Permintaan kode tidak ditemukan. Ulangi dari awal.', 404)
    pengguna = db.session.get(Pengguna, lama.id_pengguna) if lama.id_pengguna else None
    if pengguna is not None and not pengguna.boleh_masuk:
        pengguna = None
    p = otp.kirim_ulang(lama, pengguna, _ip())
    return jsonify({'pesan': PESAN_LUPA, **otp.info(p)}), 202


@bp.post('/auth/lupa-sandi/verifikasi')
def lupa_sandi_verifikasi():
    p = _permintaan('lupa_sandi')
    if p is None:
        return galat('Permintaan kode tidak ditemukan. Ulangi dari awal.', 404)
    otp.cocokkan(p, _data().get('kode'), _ip(), 'terverifikasi')
    token_atur = otp.buat_token_atur(p)
    otp.catat('otp_benar', p.id_pengguna, _ip(), 'lupa_sandi')
    db.session.commit()
    return jsonify({'token_atur': token_atur, 'berlaku_dalam': current_app.config['OTP_BERLAKU_DETIK']})


@bp.post('/auth/lupa-sandi/atur')
def lupa_sandi_atur():
    data = _data()
    p = otp.cari_token_atur(data.get('token_atur'))
    habis = galat('Waktu membuat kata sandi baru sudah habis. Minta kode baru.', 410)
    if p is None or p.status != 'terverifikasi' or otp.sekarang() >= p.atur_sampai:
        return habis
    pengguna = db.session.get(Pengguna, p.id_pengguna) if p.id_pengguna else None
    if pengguna is None or not pengguna.boleh_masuk:
        return habis
    pesan = sandi.periksa_baru(data.get('kata_sandi_baru'), data.get('konfirmasi_kata_sandi'), pengguna.kata_sandi)
    if pesan:
        return galat(pesan, 400)
    berubah = (PermintaanOtp.query.filter_by(id_permintaan=p.id_permintaan, status='terverifikasi')
               .update({'status': 'dipakai', 'hash_token_atur': None}, synchronize_session=False))
    if berubah != 1:
        db.session.rollback()
        return habis
    pengguna.kata_sandi = generate_password_hash(data['kata_sandi_baru'])
    pengguna.versi_token = (pengguna.versi_token or 0) + 1
    otp.catat('sandi_direset', pengguna.id_pengguna, _ip())
    db.session.commit()
    return jsonify({'pesan': 'Kata sandi baru tersimpan. Silakan masuk dengan kata sandi baru.'})


@bp.post('/otp/status')
def status_otp():
    p = otp.cari(_data().get('token_permintaan'))
    if p is None:
        return galat('Permintaan kode tidak ditemukan. Ulangi dari awal.', 404)
    return jsonify(otp.info(p))


@bp.post('/akun/ubah-sandi')
@wajib_masuk()
def ubah_sandi():
    data = _data()
    pengguna = g.pengguna
    c = current_app.config
    saat_ini = data.get('kata_sandi_saat_ini')
    if not isinstance(saat_ini, str) or not saat_ini:
        return galat('Kata sandi saat ini wajib diisi.', 400)
    if not pengguna.email:
        return galat('Akun ini belum memiliki email, sehingga kode OTP tidak dapat dikirim. '
                     'Tambahkan email di tab Akun atau minta admin menambahkannya.', 400)
    kini = otp.sekarang()
    salah = LogKeamanan.query.filter(LogKeamanan.id_pengguna == pengguna.id_pengguna,
                                     LogKeamanan.aksi == 'sandi_salah',
                                     LogKeamanan.waktu > kini - timedelta(hours=1)).count()
    if salah >= c['SANDI_MAKS_SALAH_JAM']:
        return galat('Kata sandi saat ini salah %d kali dalam satu jam. Coba lagi nanti atau pakai lupa kata sandi.'
                     % c['SANDI_MAKS_SALAH_JAM'], 429)
    if not check_password_hash(pengguna.kata_sandi, saat_ini):
        otp.catat('sandi_salah', pengguna.id_pengguna, _ip())
        db.session.commit()
        sisa = c['SANDI_MAKS_SALAH_JAM'] - salah - 1
        return jsonify({'galat': 'Kata sandi saat ini salah. Sisa percobaan %d.' % sisa, 'sisa_percobaan': sisa}), 400
    pesan = sandi.periksa_baru(data.get('kata_sandi_baru'), data.get('konfirmasi_kata_sandi'), pengguna.kata_sandi)
    if pesan:
        return galat(pesan, 400)
    p = otp.buat('ubah_sandi', otp.kunci_identitas('ubah_sandi', pengguna.id_pengguna), pengguna, _ip(),
                 sandi_tertunda=generate_password_hash(data['kata_sandi_baru']), wajib_terkirim=True)
    tersamar = surel.samarkan(pengguna.email)
    return jsonify({'pesan': 'Kode OTP dikirim ke %s.' % tersamar, 'email_tersamar': tersamar, **otp.info(p)}), 202


@bp.post('/akun/ubah-sandi/kirim-ulang')
@wajib_masuk()
def ubah_sandi_kirim_ulang():
    lama = _permintaan('ubah_sandi', g.pengguna.id_pengguna)
    if lama is None:
        return galat('Permintaan kode tidak ditemukan. Ulangi dari awal.', 404)
    p = otp.kirim_ulang(lama, g.pengguna, _ip(), wajib_terkirim=True)
    tersamar = surel.samarkan(g.pengguna.email)
    return jsonify({'pesan': 'Kode OTP baru dikirim ke %s.' % tersamar, 'email_tersamar': tersamar,
                    **otp.info(p)}), 202


@bp.post('/akun/ubah-sandi/konfirmasi')
@wajib_masuk()
def ubah_sandi_konfirmasi():
    p = _permintaan('ubah_sandi', g.pengguna.id_pengguna)
    if p is None:
        return galat('Permintaan kode tidak ditemukan. Ulangi dari awal.', 404)
    otp.cocokkan(p, _data().get('kode'), _ip(), 'dipakai')
    if not p.sandi_tertunda:
        db.session.rollback()
        return galat('Permintaan kode tidak lengkap. Ulangi dari awal.', 410)
    pengguna = g.pengguna
    pengguna.kata_sandi = p.sandi_tertunda
    p.sandi_tertunda = None
    pengguna.versi_token = (pengguna.versi_token or 0) + 1
    otp.catat('sandi_diubah', pengguna.id_pengguna, _ip())
    db.session.commit()
    # Perangkat ini tetap masuk dengan token baru; token lama di perangkat lain tertolak.
    return jsonify({'pesan': 'Kata sandi berhasil diubah.', 'token': buat_token(pengguna),
                    'pengguna': pengguna.ke_dict()})
