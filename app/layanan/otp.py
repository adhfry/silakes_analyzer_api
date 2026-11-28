"""Kode OTP email untuk lupa kata sandi, ubah kata sandi, dan undangan akun baru.

Aturan:
- kode 6 angka dari `secrets`, disimpan sebagai HMAC, berlaku 10 menit, dan sekali pakai;
- paling banyak 5 kali salah, setelah itu kode hangus;
- setelah kode salah, kode berikutnya baru boleh dicoba setelah jeda 10, 30, 60, 120 detik, lalu 5 menit;
- jeda kirim ulang 60, 120, lalu 300 detik;
- paling banyak 5 permintaan per akun per jam dan 20 per alamat IP per jam.

Kode undangan (tujuan 'aktivasi') dikirim admin, berlaku 72 jam, hangus setelah salah 10 kali (jeda tetap 5 menit
sejak salah ke-5), dan tidak dihitung dalam batas per alamat IP,
agar admin yang mendaftarkan banyak akun tidak menghabiskan jatah lupa kata sandi jaringan kantor.

Semua sisa waktu dikirim ke aplikasi dalam detik, sehingga hitung mundur di aplikasi mengikuti server.
"""
import hashlib
import hmac
import math
import secrets
from datetime import datetime, timedelta

from flask import current_app
from sqlalchemy import func

from ..ekstensi import db
from ..models import LogKeamanan, PermintaanOtp
from . import surel


def sekarang():
    """Jam layanan. Diganti pada pengujian untuk mensimulasikan waktu berjalan."""
    return datetime.now()


class GalatOtp(Exception):
    def __init__(self, pesan, kode, **data):
        super().__init__(pesan)
        self.kode = kode
        self.data = data


KEPERLUAN = {'lupa_sandi': 'mengatur ulang kata sandi', 'ubah_sandi': 'mengubah kata sandi',
             'aktivasi': 'mengaktifkan akun', 'ubah_email': 'mengganti email akun ke alamat ini'}


def _hmac(*bagian):
    kunci = current_app.config['SECRET_KEY'].encode()
    return hmac.new(kunci, '\x1f'.join(str(b) for b in bagian).encode(), hashlib.sha256).hexdigest()


def kunci_identitas(tujuan, identitas):
    return _hmac('identitas', tujuan, str(identitas).strip().lower())


def catat(aksi, id_pengguna=None, ip=None, keterangan=None):
    db.session.add(LogKeamanan(waktu=sekarang(), aksi=aksi, id_pengguna=id_pengguna, alamat_ip=ip,
                               keterangan=keterangan))


def _detik(sampai, kini):
    return max(0, math.ceil((sampai - kini).total_seconds()))


def _jeda_kirim(kunci, kini):
    """Detik sampai kode berikutnya boleh diminta untuk kunci ini (0 = boleh sekarang), dan alasannya."""
    c = current_app.config
    waktu = [w for (w,) in db.session.query(PermintaanOtp.dibuat_pada)
             .filter(PermintaanOtp.kunci_identitas == kunci, PermintaanOtp.dibuat_pada > kini - timedelta(hours=1))
             .order_by(PermintaanOtp.dibuat_pada)]
    if len(waktu) >= c['OTP_MAKS_PER_AKUN_JAM']:
        return _detik(waktu[0] + timedelta(hours=1), kini), 'batas_jam'
    if waktu:
        jeda = c['OTP_JEDA_KIRIM_ULANG'][min(len(waktu), len(c['OTP_JEDA_KIRIM_ULANG'])) - 1]
        return _detik(waktu[-1] + timedelta(seconds=jeda), kini), 'jeda'
    return 0, None


def _periksa_batas(kunci, ip, kini, hitung_ip=True):
    c = current_app.config
    batas_ip = kini - timedelta(hours=1)
    n_ip, tertua = (db.session.query(func.count(), func.min(PermintaanOtp.dibuat_pada))
                    .filter(PermintaanOtp.alamat_ip == ip, PermintaanOtp.dibuat_pada > batas_ip,
                            PermintaanOtp.tujuan != 'aktivasi').one())
    if hitung_ip and n_ip >= c['OTP_MAKS_PER_IP_JAM']:
        tunggu = _detik(tertua + timedelta(hours=1), kini)
        raise GalatOtp('Terlalu banyak permintaan kode dari jaringan ini. Coba lagi dalam %d menit.'
                       % math.ceil(tunggu / 60), 429, kirim_ulang_dalam=tunggu)
    tunggu, alasan = _jeda_kirim(kunci, kini)
    if alasan == 'batas_jam':
        raise GalatOtp('Kode sudah diminta %d kali dalam satu jam. Coba lagi dalam %d menit.'
                       % (c['OTP_MAKS_PER_AKUN_JAM'], math.ceil(tunggu / 60)), 429, kirim_ulang_dalam=tunggu)
    if tunggu:
        raise GalatOtp('Tunggu %d detik sebelum meminta kode baru.' % tunggu, 429, kirim_ulang_dalam=tunggu)


def maks_salah(p):
    c = current_app.config
    return c['UNDANGAN_MAKS_SALAH'] if p.tujuan == 'aktivasi' else c['OTP_MAKS_SALAH']


def info(p, kini=None):
    """Keadaan permintaan untuk aplikasi. Status 'kedaluwarsa' dihitung dari waktu, tidak disimpan."""
    kini = kini or sekarang()
    c = current_app.config
    status = p.status
    if status == 'aktif' and (kini >= p.kedaluwarsa_pada or p.percobaan_salah >= maks_salah(p)):
        status = 'kedaluwarsa'
    return {'token_permintaan': p.token_permintaan, 'status': status,
            'berlaku_dalam': _detik(p.kedaluwarsa_pada, kini) if status == 'aktif' else 0,
            'kirim_ulang_dalam': _jeda_kirim(p.kunci_identitas, kini)[0],
            'coba_lagi_dalam': _detik(p.coba_lagi_pada, kini) if p.coba_lagi_pada and status == 'aktif' else 0,
            'sisa_percobaan': max(0, maks_salah(p) - p.percobaan_salah)}


def _isi_email(pengguna, tujuan, kode, menit):
    return ('Halo %s,\n\n'
            'Kode OTP untuk %s pada SiLAKES Analyzer:\n\n    %s\n\n'
            'Kode berlaku %d menit dan hanya dapat dipakai sekali. Jangan berikan kode ini kepada siapa pun, '
            'termasuk admin.\n\n'
            'Bila Anda tidak meminta kode ini, abaikan email ini. Kata sandi Anda tidak berubah.\n'
            % (pengguna.nama, KEPERLUAN[tujuan], kode, menit))


def _isi_undangan(pengguna, kode, jam):
    return ('Halo %s,\n\n'
            'Admin Labkesmas Sumenep membuat akun SiLAKES Analyzer untuk Anda.\n\n'
            '    Username     : %s\n'
            '    Kode aktivasi: %s\n\n'
            'Cara mengaktifkan akun:\n'
            '1. Buka aplikasi SiLAKES Analyzer.\n'
            '2. Di halaman masuk, ketuk "Aktifkan akun dengan kode undangan".\n'
            '3. Isi username dan kode aktivasi di atas, lalu buat kata sandi Anda sendiri.\n\n'
            'Kode berlaku %d jam dan hanya dapat dipakai sekali. Admin tidak mengetahui kata sandi Anda. '
            'Bila kode sudah tidak berlaku, minta admin mengirim ulang undangan.\n'
            % (pengguna.nama, pengguna.username, kode, jam))


def buat(tujuan, kunci, pengguna, ip, sandi_tertunda=None, wajib_terkirim=False, email_tertunda=None):
    """Catat permintaan baru dan kirim kodenya ke email pengguna.

    `pengguna` boleh None (akun tidak ada pada lupa kata sandi): baris tetap dicatat tanpa kode agar batas dan
    respons sama. Kode juga tidak dikirim bila akun sudah menerima 5 kode dalam satu jam lewat isian lain
    (username dan email dihitung sebagai satu akun). `wajib_terkirim` dipakai pada ubah kata sandi: kegagalan
    email dilaporkan ke pengguna, karena pengguna sudah masuk dan respons tidak perlu disamarkan.
    """
    c = current_app.config
    kini = sekarang()
    undangan = tujuan == 'aktivasi'
    berlaku = c['UNDANGAN_BERLAKU_DETIK'] if undangan else c['OTP_BERLAKU_DETIK']
    _periksa_batas(kunci, ip, kini, hitung_ip=not undangan)
    # Ubah email: kode dikirim ke email baru, sehingga hanya pemilik email baru yang dapat menyelesaikannya.
    kirim_ke = (email_tertunda or pengguna.email) if pengguna is not None else None
    if kirim_ke:
        n_akun = PermintaanOtp.query.filter(PermintaanOtp.id_pengguna == pengguna.id_pengguna,
                                            PermintaanOtp.tujuan == tujuan, PermintaanOtp.hash_kode.isnot(None),
                                            PermintaanOtp.dibuat_pada > kini - timedelta(hours=1)).count()
        if n_akun >= c['OTP_MAKS_PER_AKUN_JAM']:
            kirim_ke = None
            catat('otp_dibatasi_akun', pengguna.id_pengguna, ip, tujuan)
    (PermintaanOtp.query.filter(PermintaanOtp.kunci_identitas == kunci, PermintaanOtp.status == 'aktif')
     .update({'status': 'diganti', 'sandi_tertunda': None, 'email_tertunda': None}, synchronize_session=False))
    token = secrets.token_urlsafe(32)
    kode = '%06d' % secrets.randbelow(10 ** 6)
    p = PermintaanOtp(token_permintaan=token, kunci_identitas=kunci, tujuan=tujuan, alamat_ip=ip,
                      id_pengguna=pengguna.id_pengguna if pengguna is not None else None,
                      hash_kode=_hmac('kode', token, kode) if kirim_ke else None,
                      sandi_tertunda=sandi_tertunda, email_tertunda=email_tertunda, dibuat_pada=kini,
                      kedaluwarsa_pada=kini + timedelta(seconds=berlaku))
    db.session.add(p)
    catat('otp_diminta', p.id_pengguna, ip, tujuan if kirim_ke else tujuan + ' (tanpa email)')
    if kirim_ke:
        try:
            if undangan:
                surel.kirim(c, kirim_ke, 'Undangan akun SiLAKES Analyzer', _isi_undangan(pengguna, kode, berlaku // 3600))
            else:
                surel.kirim(c, kirim_ke, 'Kode OTP SiLAKES Analyzer', _isi_email(pengguna, tujuan, kode, berlaku // 60))
        except surel.GalatSurel as e:
            current_app.logger.error('OTP %s untuk pengguna %s: %s', tujuan, pengguna.id_pengguna, e)
            if wajib_terkirim:
                db.session.rollback()
                raise GalatOtp('Email kode OTP gagal dikirim. Coba lagi beberapa saat lagi atau hubungi admin.', 502)
            catat('email_gagal', p.id_pengguna, ip, str(e)[:255])
    db.session.commit()
    return p


def kirim_ulang(lama, pengguna, ip, wajib_terkirim=False):
    """Kode baru untuk permintaan yang sama. Jeda dan batas tetap dihitung dari kunci permintaan lama."""
    return buat(lama.tujuan, lama.kunci_identitas, pengguna, ip, sandi_tertunda=lama.sandi_tertunda,
                wajib_terkirim=wajib_terkirim, email_tertunda=lama.email_tertunda)


def cari(token):
    if not isinstance(token, str) or not 20 <= len(token) <= 64:
        return None
    return PermintaanOtp.query.filter_by(token_permintaan=token).first()


def cocokkan(p, kode, ip, status_baru):
    """Periksa kode. Bila benar, status berubah dari 'aktif' ke `status_baru` dalam satu UPDATE, sehingga dua
    permintaan bersamaan dengan kode yang sama tidak dapat sama-sama berhasil."""
    c = current_app.config
    kini = sekarang()
    if p.status == 'diganti':
        raise GalatOtp('Kode ini sudah diganti kode yang lebih baru. Pakai kode pada email terakhir.', 410)
    maks = maks_salah(p)
    if p.status != 'aktif' or kini >= p.kedaluwarsa_pada or p.percobaan_salah >= maks:
        raise GalatOtp('Kode sudah tidak berlaku. Minta kode baru.', 410)
    sisa = maks - p.percobaan_salah
    if p.coba_lagi_pada and kini < p.coba_lagi_pada:
        # Jeda dicek sebelum kode dibaca, sehingga tebakan beruntun tidak diperiksa sama sekali.
        tunggu = _detik(p.coba_lagi_pada, kini)
        raise GalatOtp('Tunggu %d detik sebelum mencoba kode lagi.' % tunggu, 429, coba_lagi_dalam=tunggu,
                       sisa_percobaan=sisa)
    kode = str(kode or '').strip()
    if not (len(kode) == 6 and kode.isdigit()):
        raise GalatOtp('Kode OTP berupa 6 angka.', 400, sisa_percobaan=sisa)
    benar = bool(p.hash_kode) and hmac.compare_digest(p.hash_kode, _hmac('kode', p.token_permintaan, kode))
    if not benar:
        (PermintaanOtp.query.filter_by(id_permintaan=p.id_permintaan)
         .update({'percobaan_salah': PermintaanOtp.percobaan_salah + 1}, synchronize_session=False))
        (PermintaanOtp.query.filter(PermintaanOtp.id_permintaan == p.id_permintaan,
                                    PermintaanOtp.percobaan_salah >= maks)
         .update({'status': 'hangus'}, synchronize_session=False))
        catat('otp_salah', p.id_pengguna, ip, p.tujuan)
        db.session.commit()
        db.session.refresh(p)
        sisa = max(0, maks - p.percobaan_salah)
        if sisa == 0:
            raise GalatOtp('Kode salah %d kali dan sudah tidak berlaku. Minta kode baru.' % maks, 410, sisa_percobaan=0)
        # Setelah tahap terakhir, jeda tetap pada nilai terbesar (5 menit).
        jeda = c['OTP_JEDA_SALAH'][min(p.percobaan_salah, len(c['OTP_JEDA_SALAH'])) - 1]
        (PermintaanOtp.query.filter_by(id_permintaan=p.id_permintaan)
         .update({'coba_lagi_pada': kini + timedelta(seconds=jeda)}, synchronize_session=False))
        db.session.commit()
        raise GalatOtp('Kode salah. Sisa percobaan %d. Coba lagi dalam %d detik.' % (sisa, jeda), 400,
                       sisa_percobaan=sisa, coba_lagi_dalam=jeda)
    berubah = (PermintaanOtp.query.filter_by(id_permintaan=p.id_permintaan, status='aktif')
               .update({'status': status_baru, 'dipakai_pada': kini}, synchronize_session=False))
    if berubah != 1:
        db.session.rollback()
        raise GalatOtp('Kode sudah dipakai. Minta kode baru bila perlu.', 410)
    db.session.refresh(p)
    return p


def detik_atur(p):
    c = current_app.config
    return c['UNDANGAN_ATUR_DETIK'] if p.tujuan == 'aktivasi' else c['OTP_BERLAKU_DETIK']


def buat_token_atur(p):
    """Token sekali pakai untuk langkah membuat kata sandi baru setelah kode lupa kata sandi atau undangan benar."""
    token = secrets.token_urlsafe(32)
    p.hash_token_atur = _hmac('atur', token)
    p.atur_sampai = sekarang() + timedelta(seconds=detik_atur(p))
    return token


def cari_token_atur(token):
    if not isinstance(token, str) or not 20 <= len(token) <= 64:
        return None
    return PermintaanOtp.query.filter_by(hash_token_atur=_hmac('atur', token)).first()
