"""Keamanan akun: lupa kata sandi dan ubah kata sandi dengan kode OTP email.

Lupa kata sandi (tanpa masuk):
1. POST /api/auth/lupa-sandi            isi username atau email, kode dikirim ke email akun
2. POST /api/auth/lupa-sandi/kirim-ulang
3. POST /api/auth/lupa-sandi/verifikasi kode benar, aplikasi menerima token_atur
4. POST /api/auth/lupa-sandi/atur       kata sandi baru disimpan

Aktivasi akun undangan (tanpa masuk):
1. POST /api/auth/aktivasi/verifikasi  username dan kode dari email undangan, aplikasi menerima token_atur
2. POST /api/auth/aktivasi/atur        pengguna membuat kata sandinya sendiri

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
from .layanan import foto, notifikasi, otp, sandi, surel
from .layanan.sumber_silakes import email_valid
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
    return _atur_sandi('lupa_sandi', 'Waktu membuat kata sandi baru sudah habis. Minta kode baru.',
                       'Kata sandi baru tersimpan. Silakan masuk dengan kata sandi baru.')


PESAN_UNDANGAN_HABIS = ('Kode undangan tidak berlaku. Periksa username dan kode pada email undangan terakhir. '
                        'Bila kode sudah dipakai atau lewat 72 jam, minta admin mengirim ulang undangan, atau pakai '
                        'Lupa kata sandi.')


@bp.post('/auth/aktivasi/verifikasi')
def aktivasi_verifikasi():
    """Langkah 1 aktivasi akun undangan: username dan kode aktivasi dari email undangan."""
    data = _data()
    username = str(data.get('username', '')).strip().lower()
    if not username:
        return galat('Isi username pada email undangan.', 400)
    pengguna = Pengguna.query.filter_by(username=username).first()
    p = None
    if pengguna is not None and pengguna.boleh_masuk and pengguna.menunggu_aktivasi:
        p = (PermintaanOtp.query.filter_by(id_pengguna=pengguna.id_pengguna, tujuan='aktivasi')
             .order_by(PermintaanOtp.id_permintaan.desc()).first())
    # Username yang tidak ada dan akun yang sudah aktif dijawab sama dengan undangan yang sudah dipakai atau habis.
    if p is None:
        otp.catat('aktivasi_gagal', pengguna.id_pengguna if pengguna else None, _ip())
        db.session.commit()
        return galat(PESAN_UNDANGAN_HABIS, 410)
    try:
        otp.cocokkan(p, data.get('kode'), _ip(), 'terverifikasi')
    except otp.GalatOtp as e:
        if e.kode == 410 and e.data.get('sisa_percobaan') == 0:
            return jsonify({'galat': 'Kode salah %d kali dan sudah tidak berlaku. Minta admin mengirim ulang '
                                      'undangan, atau pakai Lupa kata sandi.' % otp.maks_salah(p),
                            **e.data}), 410
        if e.kode == 410:
            return galat(PESAN_UNDANGAN_HABIS, 410)
        raise
    token_atur = otp.buat_token_atur(p)
    otp.catat('otp_benar', p.id_pengguna, _ip(), 'aktivasi')
    db.session.commit()
    return jsonify({'token_atur': token_atur, 'berlaku_dalam': otp.detik_atur(p),
                    'nama': pengguna.nama})


@bp.post('/auth/aktivasi/atur')
def aktivasi_atur():
    """Langkah 2 aktivasi: pengguna membuat kata sandinya sendiri, lalu akun dapat dipakai masuk."""
    return _atur_sandi('aktivasi', 'Waktu membuat kata sandi sudah habis. Ulangi aktivasi dengan kode undangan.',
                       'Akun aktif. Silakan masuk dengan username dan kata sandi yang baru dibuat.')


def _atur_sandi(tujuan, pesan_habis, pesan_berhasil):
    """Simpan kata sandi baru setelah kode lupa kata sandi atau kode undangan benar."""
    data = _data()
    p = otp.cari_token_atur(data.get('token_atur'))
    habis = galat(pesan_habis, 410)
    if p is None or p.tujuan != tujuan or p.status != 'terverifikasi' or otp.sekarang() >= p.atur_sampai:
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
    # Email akun sudah terbukti milik pengguna, sehingga lupa kata sandi juga mengaktifkan akun undangan. Aktivasi
    # menandai email terverifikasi; sejak itu email tidak dapat diubah admin.
    baru_aktif = tujuan == 'aktivasi' or pengguna.menunggu_aktivasi
    if baru_aktif:
        pengguna.email_terverifikasi_pada = otp.sekarang()
    pengguna.menunggu_aktivasi = False
    otp.catat('akun_diaktifkan' if tujuan == 'aktivasi' else 'sandi_direset', pengguna.id_pengguna, _ip())
    if baru_aktif:
        daftar = notifikasi.buat(notifikasi.admin_aktif(), 'informasi', 'akun_aktif',
                                 'Akun baru aktif: %s' % pengguna.username,
                                 '%s mengaktifkan akun dan membuat kata sandinya sendiri.' % pengguna.nama,
                                 {'halaman': 'pengguna'})
    else:
        daftar = notifikasi.buat([pengguna.id_pengguna], 'informasi', 'keamanan_akun', 'Kata sandi diatur ulang',
                                 'Kata sandi akun Anda diatur ulang lewat Lupa kata sandi pada %s. Bila bukan Anda, '
                                 'segera hubungi admin.' % otp.sekarang().strftime('%d/%m/%Y %H.%M'),
                                 {'halaman': 'akun'})
    db.session.commit()
    notifikasi.sebarkan(daftar)
    return jsonify({'pesan': pesan_berhasil})


@bp.post('/otp/status')
def status_otp():
    p = otp.cari(_data().get('token_permintaan'))
    if p is None:
        return galat('Permintaan kode tidak ditemukan. Ulangi dari awal.', 404)
    return jsonify(otp.info(p))


def _periksa_sandi_saat_ini(pengguna, saat_ini):
    """Respons galat bila kata sandi saat ini kosong, salah, atau sudah terlalu sering salah; None bila benar.
    Dipakai ubah kata sandi dan ubah email, dengan batas salah per jam yang sama."""
    c = current_app.config
    if not isinstance(saat_ini, str) or not saat_ini:
        return galat('Kata sandi saat ini wajib diisi.', 400)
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
    return None


@bp.post('/akun/ubah-sandi')
@wajib_masuk()
def ubah_sandi():
    data = _data()
    pengguna = g.pengguna
    if not isinstance(data.get('kata_sandi_saat_ini'), str) or not data.get('kata_sandi_saat_ini'):
        return galat('Kata sandi saat ini wajib diisi.', 400)
    if not pengguna.email:
        return galat('Akun ini belum memiliki email, sehingga kode OTP tidak dapat dikirim. Minta admin menambahkan '
                     'email akun atau menautkan akun ke data pegawai SiLAKES.', 400)
    tolak = _periksa_sandi_saat_ini(pengguna, data.get('kata_sandi_saat_ini'))
    if tolak is not None:
        return tolak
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
    daftar = notifikasi.buat([pengguna.id_pengguna], 'informasi', 'keamanan_akun', 'Kata sandi diubah',
                             'Kata sandi akun Anda diubah pada %s. Perangkat lain perlu masuk ulang. Bila bukan '
                             'Anda, segera hubungi admin.' % otp.sekarang().strftime('%d/%m/%Y %H.%M'),
                             {'halaman': 'akun'})
    db.session.commit()
    notifikasi.sebarkan(daftar)
    # Perangkat ini tetap masuk dengan token baru; token lama di perangkat lain tertolak.
    return jsonify({'pesan': 'Kata sandi berhasil diubah.', 'token': buat_token(pengguna),
                    'pengguna': pengguna.ke_dict()})


@bp.post('/akun/foto')
@wajib_masuk()
def unggah_foto():
    """Foto akun sendiri dari kamera atau galeri (multipart, isian `foto`)."""
    berkas = request.files.get('foto')
    if berkas is None:
        return galat('Pilih foto terlebih dahulu.', 400)
    try:
        foto.simpan_unggahan(g.pengguna, berkas.read(foto.MAKS_BYTE + 1), current_app.config['FOLDER_FOTO'])
    except foto.GalatFoto as e:
        return galat(str(e), 400)
    db.session.commit()
    return jsonify(g.pengguna.ke_dict())


@bp.delete('/akun/foto')
@wajib_masuk()
def hapus_foto():
    if not g.pengguna.foto:
        return galat('Akun ini belum memiliki foto.', 404)
    foto.hapus(g.pengguna, current_app.config['FOLDER_FOTO'])
    db.session.commit()
    return jsonify(g.pengguna.ke_dict())


@bp.put('/akun/profil')
@wajib_masuk()
def ubah_profil():
    """Ubah nama akun sendiri. Username dan peran tidak dapat diubah sendiri; email lewat /akun/email dengan OTP."""
    data = _data()
    if set(data) - {'nama'}:
        return galat('Hanya nama yang dapat diubah di sini. Email diubah dengan kode OTP ke email baru.', 400)
    nama = ' '.join(str(data.get('nama', '')).split())
    if not 1 <= len(nama) <= 100:
        return galat('Nama wajib diisi, paling banyak 100 karakter.', 400)
    pengguna = g.pengguna
    if nama != pengguna.nama:
        otp.catat('profil_diubah', pengguna.id_pengguna, _ip(), 'nama')
        pengguna.nama = nama
        db.session.commit()
    return jsonify({'pesan': 'Profil disimpan.', 'pengguna': pengguna.ke_dict()})


def _email_baru(pengguna, data):
    """(email, None) bila email baru boleh dipakai, atau (None, respons galat)."""
    email = email_valid(str(data.get('email') or ''))
    if email is None:
        return None, galat('Format email tidak valid.', 400)
    if email == pengguna.email:
        return None, galat('Email baru sama dengan email akun saat ini.', 400)
    lain = Pengguna.query.filter(Pengguna.email == email, Pengguna.id_pengguna != pengguna.id_pengguna).first()
    if lain is not None:
        return None, galat('Email sudah dipakai akun lain.', 409)
    return email, None


@bp.post('/akun/email')
@wajib_masuk()
def ubah_email():
    """Langkah 1 ubah email: kata sandi saat ini dan email baru; kode OTP dikirim ke email baru."""
    data = _data()
    pengguna = g.pengguna
    email, tolak = _email_baru(pengguna, data)
    if tolak is not None:
        return tolak
    tolak = _periksa_sandi_saat_ini(pengguna, data.get('kata_sandi_saat_ini'))
    if tolak is not None:
        return tolak
    p = otp.buat('ubah_email', otp.kunci_identitas('ubah_email', pengguna.id_pengguna), pengguna, _ip(),
                 email_tertunda=email, wajib_terkirim=True)
    tersamar = surel.samarkan(email)
    return jsonify({'pesan': 'Kode OTP dikirim ke email baru %s.' % tersamar, 'email_tersamar': tersamar,
                    **otp.info(p)}), 202


@bp.post('/akun/email/kirim-ulang')
@wajib_masuk()
def ubah_email_kirim_ulang():
    lama = _permintaan('ubah_email', g.pengguna.id_pengguna)
    if lama is None or not lama.email_tertunda:
        return galat('Permintaan kode tidak ditemukan. Ulangi dari awal.', 404)
    p = otp.kirim_ulang(lama, g.pengguna, _ip(), wajib_terkirim=True)
    tersamar = surel.samarkan(p.email_tertunda)
    return jsonify({'pesan': 'Kode OTP baru dikirim ke email baru %s.' % tersamar, 'email_tersamar': tersamar,
                    **otp.info(p)}), 202


@bp.post('/akun/email/konfirmasi')
@wajib_masuk()
def ubah_email_konfirmasi():
    """Langkah 2 ubah email: kode dari email baru. Email akun diganti dan ditandai terverifikasi."""
    p = _permintaan('ubah_email', g.pengguna.id_pengguna)
    if p is None:
        return galat('Permintaan kode tidak ditemukan. Ulangi dari awal.', 404)
    otp.cocokkan(p, _data().get('kode'), _ip(), 'dipakai')
    email = p.email_tertunda
    pengguna = g.pengguna
    lain = (Pengguna.query.filter(Pengguna.email == email, Pengguna.id_pengguna != pengguna.id_pengguna).first()
            if email else None)
    if not email or lain is not None:
        db.session.rollback()
        return galat('Email baru sudah dipakai akun lain atau permintaan tidak lengkap. Ulangi dari awal.', 409)
    lama = pengguna.email
    pengguna.email = email
    pengguna.email_terverifikasi_pada = otp.sekarang()
    p.email_tertunda = None
    otp.catat('email_diubah', pengguna.id_pengguna, _ip(),
              '%s -> %s' % (surel.samarkan(lama) or 'tanpa email', surel.samarkan(email)))
    daftar = notifikasi.buat([pengguna.id_pengguna], 'informasi', 'keamanan_akun', 'Email akun diubah',
                             'Email akun Anda diganti menjadi %s pada %s. Bila bukan Anda, segera hubungi admin.'
                             % (surel.samarkan(email), otp.sekarang().strftime('%d/%m/%Y %H.%M')), {'halaman': 'akun'})
    db.session.commit()
    notifikasi.sebarkan(daftar)
    return jsonify({'pesan': 'Email akun berhasil diubah.', 'pengguna': pengguna.ke_dict()})
