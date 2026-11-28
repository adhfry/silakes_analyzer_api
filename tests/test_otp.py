"""Uji kode OTP email: lupa kata sandi, ubah kata sandi, dan setiap batas penyalahgunaan (rencana P2.9)."""
import os
import re
import sqlite3
from datetime import datetime, timedelta
from email import policy
from email.parser import BytesParser

import pytest
from sqlalchemy import inspect as sa_inspect

from app import migrasi
from app.ekstensi import db
from app.layanan import otp
from app.models import LogKeamanan, Pengguna, PermintaanOtp
from conftest import KATA_SANDI, token

SANDI_BARU = 'sandibaru2026'


class Jam:
    def __init__(self):
        self.t = datetime(2026, 11, 27, 9, 0, 0)

    def __call__(self):
        return self.t

    def maju(self, detik):
        self.t += timedelta(seconds=detik)


@pytest.fixture
def jam(monkeypatch):
    j = Jam()
    monkeypatch.setattr(otp, 'sekarang', j)
    return j


def surat(app):
    """Semua email di kotak surat berkas, urut waktu tulis: [(penerima, isi)]."""
    folder = app.config['FOLDER_KOTAK_SURAT']
    if not os.path.isdir(folder):
        return []
    hasil = []
    for nama in sorted(os.listdir(folder)):
        with open(os.path.join(folder, nama), 'rb') as f:
            m = BytesParser(policy=policy.default).parse(f)
        hasil.append((m['To'], m.get_content()))
    return hasil


def kode_terakhir(app):
    return re.search(r'^\s+(\d{6})$', surat(app)[-1][1], re.M).group(1)


def kode_salah(kode):
    return '%06d' % ((int(kode) + 1) % 10 ** 6)


def minta(klien, identitas, ip='10.0.0.1'):
    return klien.post('/api/auth/lupa-sandi', json={'identitas': identitas}, environ_base={'REMOTE_ADDR': ip})


def kirim_ulang(klien, tok, ip='10.0.0.1'):
    return klien.post('/api/auth/lupa-sandi/kirim-ulang', json={'token_permintaan': tok},
                      environ_base={'REMOTE_ADDR': ip})


def verifikasi(klien, tok, kode):
    return klien.post('/api/auth/lupa-sandi/verifikasi', json={'token_permintaan': tok, 'kode': kode})


def status(klien, tok):
    return klien.post('/api/otp/status', json={'token_permintaan': tok}).get_json()


def masuk(klien, sandi):
    return klien.post('/api/auth/masuk', json={'username': 'petugas', 'kata_sandi': sandi})


# ---------- lupa kata sandi ----------

def test_lupa_sandi_alur_lengkap(app, klien, jam):
    lama = token(klien, 'petugas')
    r = minta(klien, 'petugas')
    assert r.status_code == 202
    d = r.get_json()
    assert d['berlaku_dalam'] == 600 and d['kirim_ulang_dalam'] == 60 and d['sisa_percobaan'] == 5
    assert [s[0] for s in surat(app)] == ['petugas@uji.test']
    kode = kode_terakhir(app)

    r = verifikasi(klien, d['token_permintaan'], kode_salah(kode))
    assert r.status_code == 400 and r.get_json()['sisa_percobaan'] == 4 and r.get_json()['coba_lagi_dalam'] == 10
    # selama jeda, kode benar pun belum diperiksa
    r = verifikasi(klien, d['token_permintaan'], kode)
    assert r.status_code == 429 and r.get_json()['coba_lagi_dalam'] == 10
    assert status(klien, d['token_permintaan'])['coba_lagi_dalam'] == 10    # halaman dibuka ulang: jeda sama
    jam.maju(10)
    assert verifikasi(klien, d['token_permintaan'], '12a').status_code == 400
    r = verifikasi(klien, d['token_permintaan'], kode)
    assert r.status_code == 200
    atur = r.get_json()['token_atur']
    # kode yang sudah benar tidak dapat dipakai lagi
    assert verifikasi(klien, d['token_permintaan'], kode).status_code == 410

    def atur_sandi(baru, konfirmasi=None):
        return klien.post('/api/auth/lupa-sandi/atur', json={'token_atur': atur, 'kata_sandi_baru': baru,
                                                             'konfirmasi_kata_sandi': konfirmasi or baru})
    assert atur_sandi('pendek1').status_code == 400
    assert atur_sandi('tanpaangka').status_code == 400
    assert atur_sandi(KATA_SANDI).status_code == 400            # sama dengan kata sandi lama
    assert atur_sandi(SANDI_BARU, SANDI_BARU + 'x').status_code == 400
    assert atur_sandi(SANDI_BARU).status_code == 200
    assert atur_sandi('lainlagi2026').status_code == 410        # token atur sekali pakai

    assert masuk(klien, KATA_SANDI).status_code == 401
    assert masuk(klien, SANDI_BARU).status_code == 200
    # sesi lama di perangkat lain berakhir setelah kata sandi diatur ulang
    assert klien.get('/api/auth/saya', headers=lama).status_code == 401


def test_respons_sama_untuk_akun_ada_dan_tidak(app, klien, jam):
    hasil = [minta(klien, x, ip='10.0.0.%d' % i)
             for i, x in enumerate(['petugas', 'tidakada', 'nonaktif', 'admin', 'Petugas@Uji.Test'])]
    assert {r.status_code for r in hasil} == {202}
    isi = [r.get_json() for r in hasil]
    assert len({(d['pesan'], d['berlaku_dalam'], d['kirim_ulang_dalam'], tuple(sorted(d))) for d in isi}) == 1
    # email hanya terkirim untuk akun aktif yang memiliki email (petugas lewat username dan lewat email)
    assert [s[0] for s in surat(app)] == ['petugas@uji.test', 'petugas@uji.test']
    # kode untuk akun yang tidak ada selalu salah, dengan pesan dan sisa percobaan yang sama
    r = verifikasi(klien, isi[1]['token_permintaan'], '000000')
    assert r.status_code == 400 and r.get_json()['sisa_percobaan'] == 4


def test_kode_hangus_setelah_lima_kali_salah(app, klien, jam):
    tok = minta(klien, 'petugas').get_json()['token_permintaan']
    kode = kode_terakhir(app)
    kode_tebakan = kode_salah(kode)
    for sisa, jeda in ((4, 10), (3, 30), (2, 60), (1, 120)):
        r = verifikasi(klien, tok, kode_tebakan)
        assert r.status_code == 400 and r.get_json()['sisa_percobaan'] == sisa
        assert r.get_json()['coba_lagi_dalam'] == jeda                      # jeda bertingkat
        jam.maju(jeda - 1)
        assert verifikasi(klien, tok, kode_tebakan).status_code == 429     # belum boleh, tidak dihitung salah
        jam.maju(1)
    r = verifikasi(klien, tok, kode_tebakan)
    assert r.status_code == 410 and r.get_json()['sisa_percobaan'] == 0
    assert verifikasi(klien, tok, kode).status_code == 410     # kode benar pun tidak berlaku lagi
    assert status(klien, tok)['status'] == 'hangus'
    with app.app_context():
        assert LogKeamanan.query.filter_by(aksi='otp_salah').count() == 5


def test_kode_kedaluwarsa_setelah_sepuluh_menit(app, klien, jam):
    tok = minta(klien, 'petugas').get_json()['token_permintaan']
    kode = kode_terakhir(app)
    jam.maju(599)
    assert status(klien, tok)['berlaku_dalam'] == 1
    jam.maju(1)
    s = status(klien, tok)
    assert s['status'] == 'kedaluwarsa' and s['berlaku_dalam'] == 0
    assert verifikasi(klien, tok, kode).status_code == 410


def test_jeda_kirim_ulang_bertingkat_dan_batas_per_jam(app, klien, jam):
    d = minta(klien, 'petugas').get_json()
    tok_pertama, kode_pertama = d['token_permintaan'], kode_terakhir(app)
    r = kirim_ulang(klien, tok_pertama)
    assert r.status_code == 429 and r.get_json()['kirim_ulang_dalam'] == 60

    jam.maju(60)
    d = kirim_ulang(klien, tok_pertama).get_json()
    assert d['kirim_ulang_dalam'] == 120
    # kode lama diganti kode baru
    assert verifikasi(klien, tok_pertama, kode_pertama).status_code == 410
    jam.maju(119)
    assert kirim_ulang(klien, d['token_permintaan']).get_json()['kirim_ulang_dalam'] == 1
    jam.maju(1)
    d = kirim_ulang(klien, d['token_permintaan']).get_json()
    assert d['kirim_ulang_dalam'] == 300
    jam.maju(300)
    d = kirim_ulang(klien, d['token_permintaan']).get_json()
    assert d['kirim_ulang_dalam'] == 300
    jam.maju(300)
    d = kirim_ulang(klien, d['token_permintaan']).get_json()   # permintaan kelima, menit ke-13
    assert len(surat(app)) == 5
    jam.maju(300)
    r = kirim_ulang(klien, d['token_permintaan'])
    # permintaan pertama terjadi 18 menit lalu, sehingga batas per jam terbuka lagi 42 menit kemudian
    assert r.status_code == 429 and r.get_json()['kirim_ulang_dalam'] == 42 * 60
    assert len(surat(app)) == 5
    # kode kelima (dikirim 5 menit lalu) tetap dapat dipakai selama belum kedaluwarsa
    assert verifikasi(klien, d['token_permintaan'], kode_terakhir(app)).status_code == 200
    jam.maju(42 * 60)
    assert kirim_ulang(klien, d['token_permintaan']).status_code == 202


def test_hitung_mundur_tetap_saat_halaman_dibuka_ulang(app, klien, jam):
    d = minta(klien, 'petugas').get_json()
    jam.maju(25)
    s = status(klien, d['token_permintaan'])
    assert s['kirim_ulang_dalam'] == 35 and s['berlaku_dalam'] == 575 and s['status'] == 'aktif'
    # aplikasi yang tidak sengaja meminta ulang tetap ditolak dan tidak mengirim email baru
    r = minta(klien, 'petugas')
    assert r.status_code == 429 and r.get_json()['kirim_ulang_dalam'] == 35
    assert len(surat(app)) == 1


def test_akun_yang_tidak_ada_mengikuti_jeda_yang_sama(app, klien, jam):
    assert minta(klien, 'tidakada').status_code == 202
    r = minta(klien, 'tidakada')
    assert r.status_code == 429 and r.get_json()['kirim_ulang_dalam'] == 60


def test_batas_dua_puluh_permintaan_per_ip(app, klien, jam):
    for i in range(20):
        assert minta(klien, 'orang%d' % i, ip='10.9.9.9').status_code == 202
    r = minta(klien, 'orang20', ip='10.9.9.9')
    assert r.status_code == 429 and r.get_json()['kirim_ulang_dalam'] == 3600
    assert minta(klien, 'orang20', ip='10.9.9.8').status_code == 202
    jam.maju(3600)
    assert minta(klien, 'orang21', ip='10.9.9.9').status_code == 202


def test_batas_akun_dihitung_gabungan_username_dan_email(app, klien, jam):
    for _ in range(3):
        assert minta(klien, 'petugas').status_code == 202
        assert minta(klien, 'petugas@uji.test').status_code == 202
        jam.maju(180)
    # enam permintaan diterima dengan respons yang sama, tetapi email untuk akun ini berhenti di lima
    assert len(surat(app)) == 5
    with app.app_context():
        assert LogKeamanan.query.filter_by(aksi='otp_dibatasi_akun').count() == 1


def test_akun_arsip_ditolak(app, klien, jam):
    lama = token(klien, 'petugas')
    with app.app_context():
        p = Pengguna.query.filter_by(username='petugas').first()
        p.dihapus_pada, p.alasan_hapus = datetime(2026, 11, 27), 'uji arsip'
        db.session.commit()
    assert masuk(klien, KATA_SANDI).status_code == 401
    assert klien.get('/api/auth/saya', headers=lama).status_code == 401
    assert minta(klien, 'petugas').status_code == 202
    assert surat(app) == []


def test_email_gagal_pada_lupa_sandi_tetap_disamarkan(app, klien, jam):
    app.config['EMAIL_MODE'] = 'smtp'
    app.config['SMTP_HOST'] = ''
    r = minta(klien, 'petugas')
    assert r.status_code == 202
    with app.app_context():
        assert LogKeamanan.query.filter_by(aksi='email_gagal').count() == 1


# ---------- ubah kata sandi dari tab Akun ----------

def ubah(klien, h, saat_ini, baru=SANDI_BARU, konfirmasi=None):
    return klien.post('/api/akun/ubah-sandi', headers=h, json={
        'kata_sandi_saat_ini': saat_ini, 'kata_sandi_baru': baru, 'konfirmasi_kata_sandi': konfirmasi or baru})


def test_ubah_sandi_dengan_otp(app, klien, jam):
    h = token(klien, 'petugas')
    h_lain = token(klien, 'petugas')
    r = ubah(klien, h, 'salah123')
    assert r.status_code == 400 and r.get_json()['sisa_percobaan'] == 4
    assert ubah(klien, h, KATA_SANDI, 'tanpaangka').status_code == 400
    assert ubah(klien, h, KATA_SANDI, SANDI_BARU, 'beda2026').status_code == 400
    assert ubah(klien, h, KATA_SANDI, KATA_SANDI).status_code == 400
    assert surat(app) == []

    r = ubah(klien, h, KATA_SANDI)
    assert r.status_code == 202
    d = r.get_json()
    assert d['email_tersamar'] == 'p***@uji.test' and d['kirim_ulang_dalam'] == 60
    kode = kode_terakhir(app)
    # kata sandi belum berubah sebelum kode dikonfirmasi
    assert masuk(klien, KATA_SANDI).status_code == 200

    def konfirmasi(k, hh=h):
        return klien.post('/api/akun/ubah-sandi/konfirmasi', headers=hh,
                          json={'token_permintaan': d['token_permintaan'], 'kode': k})
    h_admin = token(klien, 'admin')
    assert konfirmasi(kode, h_admin).status_code == 404        # permintaan milik akun lain
    assert konfirmasi(kode_salah(kode)).status_code == 400
    assert konfirmasi(kode).status_code == 429                      # jeda juga berlaku pada ubah kata sandi
    jam.maju(10)
    r = konfirmasi(kode)
    assert r.status_code == 200
    h_baru = {'Authorization': 'Bearer ' + r.get_json()['token']}
    assert konfirmasi(kode, h_baru).status_code == 410

    assert klien.get('/api/auth/saya', headers=h_baru).status_code == 200
    assert klien.get('/api/auth/saya', headers=h_lain).status_code == 401
    assert masuk(klien, SANDI_BARU).status_code == 200
    assert masuk(klien, KATA_SANDI).status_code == 401
    with app.app_context():
        assert LogKeamanan.query.filter_by(aksi='sandi_diubah').count() == 1
        assert PermintaanOtp.query.filter(PermintaanOtp.sandi_tertunda.isnot(None)).count() == 0


def test_ubah_sandi_kirim_ulang_memakai_jeda_yang_sama(app, klien, jam):
    h = token(klien, 'petugas')
    tok = ubah(klien, h, KATA_SANDI).get_json()['token_permintaan']
    r = klien.post('/api/akun/ubah-sandi/kirim-ulang', headers=h, json={'token_permintaan': tok})
    assert r.status_code == 429
    jam.maju(60)
    r = klien.post('/api/akun/ubah-sandi/kirim-ulang', headers=h, json={'token_permintaan': tok})
    assert r.status_code == 202 and r.get_json()['kirim_ulang_dalam'] == 120
    d = r.get_json()
    r = klien.post('/api/akun/ubah-sandi/konfirmasi', headers=h,
                   json={'token_permintaan': d['token_permintaan'], 'kode': kode_terakhir(app)})
    assert r.status_code == 200
    assert masuk(klien, SANDI_BARU).status_code == 200


def test_ubah_sandi_dikunci_setelah_lima_kali_salah(app, klien, jam):
    h = token(klien, 'petugas')
    for _ in range(5):
        assert ubah(klien, h, 'salah123').status_code == 400
    assert ubah(klien, h, KATA_SANDI).status_code == 429       # kata sandi benar pun ditolak sementara
    jam.maju(3601)
    assert ubah(klien, h, KATA_SANDI).status_code == 202


def test_ubah_sandi_tanpa_email_dan_email_gagal(app, klien, jam):
    assert ubah(klien, token(klien, 'admin'), KATA_SANDI).status_code == 400
    app.config['EMAIL_MODE'] = 'smtp'
    app.config['SMTP_HOST'] = ''
    assert ubah(klien, token(klien, 'petugas'), KATA_SANDI).status_code == 502
    with app.app_context():
        # permintaan yang emailnya gagal tidak dihitung sebagai jeda kirim ulang
        assert PermintaanOtp.query.count() == 0


# ---------- migrasi basis data lama ----------

def test_migrasi_menambah_kolom_tanpa_mengubah_data(tmp_path):
    path = tmp_path / 'lama.db'
    kon = sqlite3.connect(path)
    kon.execute('CREATE TABLE pengguna (id_pengguna INTEGER PRIMARY KEY AUTOINCREMENT, nama VARCHAR(100) NOT NULL, '
                'username VARCHAR(50) NOT NULL UNIQUE, kata_sandi VARCHAR(255) NOT NULL, peran VARCHAR(10) NOT NULL, '
                'status_aktif BOOLEAN NOT NULL, dibuat_pada DATETIME NOT NULL)')
    kon.execute("INSERT INTO pengguna VALUES (1, 'Lama', 'lama', 'hash', 'admin', 1, '2026-11-01 08:00:00')")
    kon.commit()
    kon.close()
    from app import create_app
    app_lama = create_app({'SQLALCHEMY_DATABASE_URI': 'sqlite:///' + str(path), 'TESTING': True})
    with app_lama.app_context():
        pesan = []
        migrasi(pesan.append)
        assert len(pesan) == 10
        migrasi(pesan.append)                                 # dijalankan ulang tidak menambah apa pun
        assert len(pesan) == 10
        p = db.session.get(Pengguna, 1)
        assert (p.username, p.kata_sandi, p.versi_token, p.email, p.dihapus_pada) == ('lama', 'hash', 0, None, None)
        assert p.menunggu_aktivasi is False                   # akun lama tidak perlu aktivasi
        assert {'permintaan_otp', 'log_keamanan'} <= set(sa_inspect(db.engine).get_table_names())
        p.email = 'a@b.test'
        db.session.add(Pengguna(nama='Dua', username='dua', kata_sandi='x', peran='petugas', email='a@b.test'))
        with pytest.raises(Exception):
            db.session.commit()                               # email tetap unik pada basis data lama
        db.session.rollback()


# ---------- dua permintaan bersamaan ----------

def _balapan(monkeypatch, nama_fungsi, status_lain):
    """Setelah baris dibaca, permintaan lain sudah memakainya lebih dulu (UPDATE lewat koneksi terpisah)."""
    asli = getattr(otp, nama_fungsi)

    def bungkus(tok):
        p = asli(tok)
        if p is not None:
            with db.engine.begin() as kon:
                kon.execute(PermintaanOtp.__table__.update()
                            .where(PermintaanOtp.id_permintaan == p.id_permintaan).values(status=status_lain))
        return p
    monkeypatch.setattr(otp, nama_fungsi, bungkus)


def test_kode_yang_sama_tidak_dapat_dipakai_dua_permintaan_bersamaan(app, klien, jam, monkeypatch):
    tok = minta(klien, 'petugas').get_json()['token_permintaan']
    _balapan(monkeypatch, 'cari', 'terverifikasi')
    assert verifikasi(klien, tok, kode_terakhir(app)).status_code == 410


def test_token_atur_tidak_dapat_dipakai_dua_permintaan_bersamaan(app, klien, jam, monkeypatch):
    tok = minta(klien, 'petugas').get_json()['token_permintaan']
    atur = verifikasi(klien, tok, kode_terakhir(app)).get_json()['token_atur']
    _balapan(monkeypatch, 'cari_token_atur', 'dipakai')
    r = klien.post('/api/auth/lupa-sandi/atur', json={'token_atur': atur, 'kata_sandi_baru': SANDI_BARU,
                                                      'konfirmasi_kata_sandi': SANDI_BARU})
    assert r.status_code == 410
    assert masuk(klien, KATA_SANDI).status_code == 200      # kata sandi tidak berubah dua kali
