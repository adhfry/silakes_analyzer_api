"""Uji manajemen pengguna T10: undangan email dan aktivasi, admin tanpa kata sandi, arsip dengan alasan, filter peran,
paginasi, unduh Excel dan PDF, dan foto akun oleh admin."""
import io
import os
import re

from openpyxl import load_workbook

from app.ekstensi import db
from app.models import LogKeamanan, Pengguna, PermintaanOtp, TindakLanjut
from conftest import KATA_SANDI, token
from test_email import pegawai
from test_foto import gambar
from test_otp import jam, kode_salah, kode_terakhir, minta, surat, verifikasi  # noqa: F401  (jam: fixture)

SANDI_SENDIRI = 'sandisendiri77'


def kode_undangan(app):
    return re.search(r'Kode aktivasi: (\d{6})', surat(app)[-1][1]).group(1)


def undang(klien, h, username='siti', email='siti@contoh.test', ip='10.0.0.9', **lain):
    data = {'nama': 'Siti Aminah', 'username': username, 'peran': 'petugas', 'email': email, **lain}
    return klien.post('/api/admin/pengguna', headers=h, json=data, environ_base={'REMOTE_ADDR': ip})


def aktivasi(klien, username, kode):
    return klien.post('/api/auth/aktivasi/verifikasi', json={'username': username, 'kode': kode})


def atur(klien, token_atur, baru=SANDI_SENDIRI, konfirmasi=None):
    return klien.post('/api/auth/aktivasi/atur', json={'token_atur': token_atur, 'kata_sandi_baru': baru,
                                                       'konfirmasi_kata_sandi': konfirmasi or baru})


def masuk(klien, username, sandi):
    return klien.post('/api/auth/masuk', json={'username': username, 'kata_sandi': sandi})


def id_dari(app, username):
    with app.app_context():
        return Pengguna.query.filter_by(username=username).first().id_pengguna


# ---------- undangan dan aktivasi ----------

def test_akun_baru_diundang_lewat_email_dan_membuat_sandi_sendiri(app, klien, jam):
    ha = token(klien, 'admin')
    r = undang(klien, ha)
    assert r.status_code == 201, r.get_json()
    d = r.get_json()
    assert d['menunggu_aktivasi'] is True and d['undangan']['terkirim'] is True
    assert d['undangan']['berlaku_dalam'] == 72 * 3600 and 'kata_sandi' not in d
    ke, isi = surat(app)[-1]
    assert ke == 'siti@contoh.test' and 'Username     : siti' in isi and 'berlaku 72 jam' in isi
    kode = kode_undangan(app)
    # belum ada kata sandi yang diketahui siapa pun, termasuk admin
    assert masuk(klien, 'siti', KATA_SANDI).status_code == 401

    r = aktivasi(klien, 'siti', kode_salah(kode))
    assert r.status_code == 400 and r.get_json()['sisa_percobaan'] == 9 and r.get_json()['coba_lagi_dalam'] == 10
    r = aktivasi(klien, 'siti', kode)
    assert r.status_code == 429 and 'Tunggu 10 detik' in r.get_json()['galat']
    jam.maju(10)
    r = aktivasi(klien, 'SITI', kode)
    assert r.status_code == 200 and r.get_json()['nama'] == 'Siti Aminah'
    assert r.get_json()['berlaku_dalam'] == 3600                       # waktu longgar untuk membuat kata sandi
    tok = r.get_json()['token_atur']
    assert atur(klien, tok, 'pendek1').status_code == 400                # aturan kata sandi tetap berlaku
    assert atur(klien, tok, SANDI_SENDIRI, 'berbeda123').status_code == 400
    r = atur(klien, tok)
    assert r.status_code == 200 and 'Akun aktif' in r.get_json()['pesan']
    assert atur(klien, tok).status_code == 410                           # token atur sekali pakai
    assert aktivasi(klien, 'siti', kode).status_code == 410              # kode undangan sekali pakai
    r = masuk(klien, 'siti', SANDI_SENDIRI)
    assert r.status_code == 200 and r.get_json()['pengguna']['menunggu_aktivasi'] is False
    with app.app_context():
        assert LogKeamanan.query.filter_by(aksi='akun_diaktifkan').count() == 1
        assert LogKeamanan.query.filter_by(aksi='akun_dibuat').count() == 1


def test_jawaban_aktivasi_sama_untuk_username_tidak_ada_dan_akun_aktif(app, klien, jam):
    undang(klien, token(klien, 'admin'))
    kode = kode_undangan(app)
    tidak_ada = aktivasi(klien, 'tidakada', kode)
    akun_aktif = aktivasi(klien, 'petugas', kode)
    assert tidak_ada.status_code == akun_aktif.status_code == 410
    assert tidak_ada.get_json() == akun_aktif.get_json()
    assert aktivasi(klien, '', kode).status_code == 400
    # kode milik akun lain tidak dapat dipakai, dan kode yang benar tetap berlaku untuk pemiliknya
    assert aktivasi(klien, 'siti', kode).status_code == 200


def test_kode_undangan_kedaluwarsa_72_jam_dan_sepuluh_kali_salah(app, klien, jam):
    ha = token(klien, 'admin')
    undang(klien, ha)
    kode = kode_undangan(app)
    jam.maju(72 * 3600)
    r = aktivasi(klien, 'siti', kode)
    assert r.status_code == 410 and 'mengirim ulang undangan' in r.get_json()['galat']

    undang(klien, ha, username='budi', email='budi@contoh.test')
    kode = kode_undangan(app)
    # jeda naik 10, 30, 60, 120 detik, lalu tetap 5 menit; percobaan selama jeda tidak dihitung
    for sisa, jeda in ((9, 10), (8, 30), (7, 60), (6, 120), (5, 300), (4, 300), (3, 300), (2, 300), (1, 300)):
        r = aktivasi(klien, 'budi', kode_salah(kode))
        assert r.status_code == 400 and (r.get_json()['sisa_percobaan'], r.get_json()['coba_lagi_dalam']) == (sisa, jeda)
        jam.maju(jeda - 1)
        assert aktivasi(klien, 'budi', kode).status_code == 429
        jam.maju(1)
    r = aktivasi(klien, 'budi', kode_salah(kode))
    assert r.status_code == 410 and 'salah 10 kali' in r.get_json()['galat']
    assert aktivasi(klien, 'budi', kode).status_code == 410              # kode benar pun sudah hangus


def test_kirim_ulang_undangan_dengan_jeda_dan_kode_lama_tidak_berlaku(app, klien, jam):
    ha = token(klien, 'admin')
    id_siti = undang(klien, ha).get_json()['id_pengguna']
    kode_lama = kode_undangan(app)
    r = klien.post('/api/admin/pengguna/%d/undangan' % id_siti, headers=ha)
    assert r.status_code == 429 and r.get_json()['kirim_ulang_dalam'] == 60 and 'Tunggu 60 detik' in r.get_json()['galat']
    jam.maju(60)
    r = klien.post('/api/admin/pengguna/%d/undangan' % id_siti, headers=ha)
    assert r.status_code == 202 and r.get_json()['terkirim'] is True and r.get_json()['kirim_ulang_dalam'] == 120
    kode_baru = kode_undangan(app)
    if kode_baru != kode_lama:                                           # peluang sama satu banding sejuta
        assert aktivasi(klien, 'siti', kode_lama).status_code == 400
        jam.maju(10)
    assert aktivasi(klien, 'siti', kode_baru).status_code == 200
    # akun yang sudah aktif tidak menerima undangan
    id_petugas = id_dari(app, 'petugas')
    assert klien.post('/api/admin/pengguna/%d/undangan' % id_petugas, headers=ha).status_code == 409
    assert klien.post('/api/admin/pengguna/9999/undangan', headers=ha).status_code == 404
    assert klien.post('/api/admin/pengguna/%d/undangan' % id_siti, headers=token(klien, 'petugas')).status_code == 403


def test_lupa_sandi_juga_mengaktifkan_akun_undangan(app, klien, jam):
    undang(klien, token(klien, 'admin'))
    jam.maju(72 * 3600)                                                  # undangan sudah kedaluwarsa
    tok = minta(klien, 'siti').get_json()['token_permintaan']
    r = verifikasi(klien, tok, kode_terakhir(app))
    assert r.status_code == 200
    r = klien.post('/api/auth/lupa-sandi/atur', json={'token_atur': r.get_json()['token_atur'],
                                                      'kata_sandi_baru': SANDI_SENDIRI,
                                                      'konfirmasi_kata_sandi': SANDI_SENDIRI})
    assert r.status_code == 200
    r = masuk(klien, 'siti', SANDI_SENDIRI)
    assert r.status_code == 200 and r.get_json()['pengguna']['menunggu_aktivasi'] is False


def test_kode_undangan_tidak_berlaku_setelah_akun_aktif_lewat_lupa_sandi(app, klien, jam):
    undang(klien, token(klien, 'admin'))
    kode = kode_undangan(app)
    tok = minta(klien, 'siti').get_json()['token_permintaan']
    token_atur = verifikasi(klien, tok, kode_terakhir(app)).get_json()['token_atur']
    klien.post('/api/auth/lupa-sandi/atur', json={'token_atur': token_atur, 'kata_sandi_baru': SANDI_SENDIRI,
                                                  'konfirmasi_kata_sandi': SANDI_SENDIRI})
    assert aktivasi(klien, 'siti', kode).status_code == 410             # kode undangan masih aktif, tetapi akun sudah
    assert masuk(klien, 'siti', SANDI_SENDIRI).status_code == 200


def test_token_atur_lupa_sandi_tidak_dapat_dipakai_untuk_aktivasi(app, klien, jam):
    tok = minta(klien, 'petugas').get_json()['token_permintaan']
    token_atur = verifikasi(klien, tok, kode_terakhir(app)).get_json()['token_atur']
    assert atur(klien, token_atur).status_code == 410


def test_email_wajib_untuk_undangan(app, klien, tmp_path, jam):
    ha = token(klien, 'admin')
    r = undang(klien, ha, email='')
    assert r.status_code == 400 and 'Email wajib' in r.get_json()['galat']
    # pegawai SiLAKES tanpa email: ditolak, dan foto yang sempat disalin tidak tertinggal
    pegawai(tmp_path, {'pegawai@lab': None})
    r = undang(klien, ha, email='', akun_silakes='pegawai@lab')
    assert r.status_code == 400 and 'belum memiliki email' in r.get_json()['galat']
    assert not os.listdir(app.config['FOLDER_FOTO'])
    with app.app_context():
        assert Pengguna.query.filter_by(username='siti').first() is None
    # email dari SiLAKES cukup untuk undangan
    pegawai(tmp_path, {'pegawai@lab': 'siti.lab@contoh.test'})
    r = undang(klien, ha, email='', akun_silakes='pegawai@lab')
    assert r.status_code == 201 and surat(app)[-1][0] == 'siti.lab@contoh.test'
    # email akun tidak boleh dikosongkan
    r = klien.put('/api/admin/pengguna/%d' % r.get_json()['id_pengguna'], headers=ha, json={'email': ''})
    assert r.status_code == 400
    r = klien.put('/api/admin/pengguna/%d' % id_dari(app, 'admin'), headers=ha, json={'nama': 'Admin Baru'})
    assert r.status_code == 400 and 'Email wajib' in r.get_json()['galat']     # akun lama tanpa email harus dilengkapi


def test_email_terverifikasi_saat_aktivasi_tidak_dapat_diubah_admin(app, klien, jam):
    ha = token(klien, 'admin')
    id_siti = undang(klien, ha).get_json()['id_pengguna']
    # sebelum aktivasi: email boleh dikoreksi, dan undangan ke email lama dibatalkan
    kode_lama = kode_undangan(app)
    r = klien.put('/api/admin/pengguna/%d' % id_siti, headers=ha, json={'email': 'siti.benar@contoh.test'})
    assert r.status_code == 200 and r.get_json()['undangan_dibatalkan'] is True
    assert r.get_json()['email_terverifikasi'] is False
    assert aktivasi(klien, 'siti', kode_lama).status_code == 410
    jam.maju(60)
    klien.post('/api/admin/pengguna/%d/undangan' % id_siti, headers=ha)
    assert surat(app)[-1][0] == 'siti.benar@contoh.test'
    tok = aktivasi(klien, 'siti', kode_undangan(app)).get_json()['token_atur']
    assert atur(klien, tok).status_code == 200

    r = klien.get('/api/admin/pengguna?q=siti', headers=ha).get_json()['data'][0]
    assert r['email_terverifikasi'] is True and r['email'] == 'siti.benar@contoh.test'
    r = klien.put('/api/admin/pengguna/%d' % id_siti, headers=ha, json={'email': 'lain@contoh.test'})
    assert r.status_code == 400 and 'terverifikasi' in r.get_json()['galat']
    # email yang sama tetap boleh dikirim bersama perubahan data lain
    r = klien.put('/api/admin/pengguna/%d' % id_siti, headers=ha,
                  json={'email': 'siti.benar@contoh.test', 'nama': 'Siti Aminah, A.Md.AK.'})
    assert r.status_code == 200 and r.get_json()['undangan_dibatalkan'] is False


def test_email_terverifikasi_tidak_ditimpa_email_silakes(app, klien, tmp_path, jam):
    ha = token(klien, 'admin')
    id_siti = undang(klien, ha).get_json()['id_pengguna']
    tok = aktivasi(klien, 'siti', kode_undangan(app)).get_json()['token_atur']
    atur(klien, tok)
    pegawai(tmp_path, {'pegawai@lab': 'pegawai.lain@contoh.test'})
    r = klien.put('/api/admin/pengguna/%d' % id_siti, headers=ha, json={'akun_silakes': 'pegawai@lab'})
    assert r.status_code == 200 and r.get_json()['email'] == 'siti@contoh.test'


def test_cari_pegawai_silakes_untuk_isi_email_otomatis(app, klien, tmp_path):
    ha = token(klien, 'admin')
    pegawai(tmp_path, {'pegawai@lab': 'Pegawai.Lab@Contoh.Test', 'kembar@lab': 'petugas@uji.test',
                       'tanpaemail@lab': None})
    r = klien.get('/api/admin/pegawai-silakes?akun=Pegawai@Lab', headers=ha)
    assert r.status_code == 200
    assert r.get_json() == {'akun_silakes': 'pegawai@lab', 'email': 'pegawai.lab@contoh.test', 'ada_foto': True,
                            'email_dipakai': None}
    r = klien.get('/api/admin/pegawai-silakes?akun=kembar@lab', headers=ha).get_json()
    assert r['email_dipakai'] == 'Email sudah dipakai akun lain.'
    # email milik akun yang sedang diubah sendiri tidak dihitung dipakai
    r = klien.get('/api/admin/pegawai-silakes?akun=kembar@lab&id_pengguna=%d' % id_dari(app, 'petugas'),
                  headers=ha).get_json()
    assert r['email_dipakai'] is None
    r = klien.get('/api/admin/pegawai-silakes?akun=tanpaemail@lab', headers=ha)
    assert r.status_code == 404                                     # tanpa foto dan email: dianggap tidak ada
    assert klien.get('/api/admin/pegawai-silakes?akun=tidakada@lab', headers=ha).status_code == 404
    assert klien.get('/api/admin/pegawai-silakes?akun=a;b', headers=ha).status_code == 400
    assert klien.get('/api/admin/pegawai-silakes?akun=pegawai@lab',
                     headers=token(klien, 'petugas')).status_code == 403


def test_lupa_sandi_pada_akun_aktif_tidak_menandai_email_terverifikasi(app, klien, jam):
    tok = minta(klien, 'petugas').get_json()['token_permintaan']
    token_atur = verifikasi(klien, tok, kode_terakhir(app)).get_json()['token_atur']
    klien.post('/api/auth/lupa-sandi/atur', json={'token_atur': token_atur, 'kata_sandi_baru': SANDI_SENDIRI,
                                                  'konfirmasi_kata_sandi': SANDI_SENDIRI})
    r = klien.get('/api/admin/pengguna?q=petugas', headers=token(klien, 'admin')).get_json()['data']
    assert [p['email_terverifikasi'] for p in r if p['username'] == 'petugas'] == [False]


def test_email_undangan_gagal_akun_tetap_dibuat(app, klien, jam):
    ha = token(klien, 'admin')
    app.config['EMAIL_MODE'] = 'smtp'
    app.config['SMTP_HOST'] = ''
    r = undang(klien, ha)
    assert r.status_code == 201
    u = r.get_json()['undangan']
    assert u['terkirim'] is False and 'gagal dikirim' in u['pesan']
    app.config['EMAIL_MODE'] = 'berkas'
    # undangan yang gagal tidak dihitung sebagai jeda, sehingga admin dapat langsung mengirim ulang
    r = klien.post('/api/admin/pengguna/%d/undangan' % r.get_json()['id_pengguna'], headers=ha)
    assert r.status_code == 202


def test_undangan_tidak_menghabiskan_batas_ip_lupa_sandi(app, klien, jam):
    ha = token(klien, 'admin')
    for i in range(app.config['OTP_MAKS_PER_IP_JAM'] + 1):
        assert undang(klien, ha, username='akun%02d' % i, email='akun%02d@contoh.test' % i).status_code == 201
    assert minta(klien, 'petugas', ip='10.0.0.9').status_code == 202
    assert surat(app)[-1][0] == 'petugas@uji.test'


def test_undangan_tetap_terkirim_walau_batas_ip_lupa_sandi_habis(app, klien, jam):
    ha = token(klien, 'admin')
    for i in range(app.config['OTP_MAKS_PER_IP_JAM']):
        minta(klien, 'orang%02d' % i, ip='10.0.0.9')
    assert minta(klien, 'petugas', ip='10.0.0.9').status_code == 429
    r = undang(klien, ha, ip='10.0.0.9')
    assert r.status_code == 201 and r.get_json()['undangan']['terkirim'] is True


# ---------- admin tidak menyentuh kata sandi ----------

def test_admin_tidak_dapat_mengisi_atau_mereset_kata_sandi(app, klien):
    ha = token(klien, 'admin')
    r = undang(klien, ha, kata_sandi='sandiadmin123')
    assert r.status_code == 400 and 'tidak dapat mengisi atau mereset kata sandi' in r.get_json()['galat']
    id_petugas = id_dari(app, 'petugas')
    for nilai in ('sandi-baru-22', ''):
        r = klien.put('/api/admin/pengguna/%d' % id_petugas, headers=ha, json={'kata_sandi': nilai})
        assert r.status_code == 400
    assert masuk(klien, 'petugas', KATA_SANDI).status_code == 200
    assert masuk(klien, 'petugas', 'sandi-baru-22').status_code == 401
    daftar = klien.get('/api/admin/pengguna', headers=ha).get_json()['data']
    assert all('kata_sandi' not in p for p in daftar)


# ---------- arsip dengan alasan ----------

def test_hapus_akun_diarsipkan_dengan_alasan(app, klien):
    from test_api import sinkron
    sinkron(klien)
    hp = token(klien, 'petugas')
    ha = token(klien, 'admin')
    id_deteksi = klien.get('/api/deteksi', headers=hp).get_json()['data'][0]['id_deteksi']
    klien.post('/api/deteksi/%d/tindak-lanjut' % id_deteksi, headers=hp, json={'keputusan': 'hasil_sesuai'})
    id_petugas = id_dari(app, 'petugas')
    tok_otp = minta(klien, 'petugas').get_json()['token_permintaan']

    for alasan in (None, '', '   ', 'abc', 'x' * 501):
        r = klien.delete('/api/admin/pengguna/%d' % id_petugas, headers=ha, json={'alasan': alasan})
        assert r.status_code == 400
    r = klien.delete('/api/admin/pengguna/%d' % id_petugas, headers=ha, json={'alasan': '  Pindah tugas ke dinas.  '})
    assert r.status_code == 200 and 'diarsipkan' in r.get_json()['pesan']

    assert klien.get('/api/ringkasan', headers=hp).status_code == 401        # token lama langsung ditolak
    assert masuk(klien, 'petugas', KATA_SANDI).status_code == 401
    assert verifikasi(klien, tok_otp, kode_terakhir(app)).status_code == 410  # kode OTP lama tidak berlaku
    daftar = klien.get('/api/admin/pengguna', headers=ha).get_json()
    assert all(p['username'] != 'petugas' for p in daftar['data']) and daftar['jumlah_peran']['petugas'] == 1
    assert klien.put('/api/admin/pengguna/%d' % id_petugas, headers=ha, json={'nama': 'X'}).status_code == 404
    assert klien.delete('/api/admin/pengguna/%d' % id_petugas, headers=ha,
                        json={'alasan': 'Dihapus dua kali.'}).status_code == 404
    with app.app_context():
        p = db.session.get(Pengguna, id_petugas)
        assert p.alasan_hapus == 'Pindah tugas ke dinas.' and p.dihapus_oleh == id_dari(app, 'admin')
        assert p.dihapus_pada is not None
        # riwayat tindak lanjut tetap menyebut nama petugas
        t = TindakLanjut.query.filter_by(id_pengguna=id_petugas).one()
        assert t.ke_dict()['pengguna']['nama'] == 'Petugas Uji'
        assert LogKeamanan.query.filter_by(aksi='akun_diarsipkan', id_pengguna=id_petugas).count() == 1
        assert PermintaanOtp.query.filter_by(id_pengguna=id_petugas, status='aktif').count() == 0
    # username dan email akun arsip tidak dipakai ulang diam-diam
    r = undang(klien, ha, username='petugas', email='baru@contoh.test')
    assert r.status_code == 409 and 'diarsipkan' in r.get_json()['galat']
    r = undang(klien, ha, username='petugasbaru', email='petugas@uji.test')
    assert r.status_code == 409 and 'diarsipkan' in r.get_json()['galat']
    assert klien.get('/api/admin/ringkasan', headers=ha).get_json()['pengguna_aktif'] == 1


def test_admin_tidak_dapat_menghapus_dirinya_sendiri(app, klien):
    ha = token(klien, 'admin')
    with app.app_context():
        # admin aktif kedua, sehingga yang menolak adalah aturan hapus diri sendiri, bukan aturan admin terakhir
        db.session.add(Pengguna(nama='Admin Dua', username='admin2', kata_sandi='x', peran='admin'))
        db.session.commit()
    r = klien.delete('/api/admin/pengguna/%d' % id_dari(app, 'admin'), headers=ha, json={'alasan': 'Coba hapus.'})
    assert r.status_code == 400 and 'akunnya sendiri' in r.get_json()['galat']
    assert klien.delete('/api/admin/pengguna/%d' % id_dari(app, 'petugas'), headers=token(klien, 'petugas'),
                        json={'alasan': 'Bukan admin.'}).status_code == 403


def test_admin_lain_dapat_dihapus_selama_masih_ada_admin_aktif(app, klien):
    ha = token(klien, 'admin')
    id_kedua = undang(klien, ha, username='admin2', email='admin2@contoh.test', peran='admin').get_json()['id_pengguna']
    assert klien.put('/api/admin/pengguna/%d' % id_kedua, headers=ha, json={'peran': 'petugas'}).status_code == 200
    r = klien.delete('/api/admin/pengguna/%d' % id_kedua, headers=ha, json={'alasan': 'Akun ganda.'})
    assert r.status_code == 200


# ---------- filter peran, pencarian, dan paginasi ----------

def test_filter_peran_pencarian_dan_paginasi(app, klien):
    ha = token(klien, 'admin')
    with app.app_context():
        for i in range(12):
            db.session.add(Pengguna(nama='Analis %02d' % i, username='analis%02d' % i, kata_sandi='x',
                                    peran='petugas'))
        db.session.add(Pengguna(nama='Diskon 100% Lab', username='persen', kata_sandi='x', peran='petugas'))
        db.session.commit()

    def daftar(**q):
        return klien.get('/api/admin/pengguna', headers=ha, query_string=q)

    d = daftar().get_json()
    assert (d['total'], d['halaman'], d['per_halaman'], d['total_halaman']) == (16, 1, 10, 2)
    assert d['jumlah_peran'] == {'semua': 16, 'admin': 1, 'petugas': 15} and len(d['data']) == 10
    d2 = daftar(halaman=2).get_json()
    assert len(d2['data']) == 6
    assert not {p['id_pengguna'] for p in d['data']} & {p['id_pengguna'] for p in d2['data']}   # tidak ada yang ganda
    assert daftar(halaman=99).get_json()['halaman'] == 2                                         # dibatasi halaman akhir
    d = daftar(peran='admin').get_json()
    assert d['total'] == 1 and d['data'][0]['peran'] == 'admin'
    assert daftar(peran='petugas', per_halaman=5).get_json()['total_halaman'] == 3
    assert daftar(per_halaman=1000).get_json()['per_halaman'] == 50
    d = daftar(q='analis 0').get_json()
    assert d['total'] == 10 and d['jumlah_peran']['admin'] == 0
    assert daftar(q='100%').get_json()['total'] == 1                                             # % bukan wildcard
    assert daftar(q='_').get_json()['total'] == 0
    for salah in ({'peran': 'tamu'}, {'halaman': 0}, {'halaman': 'a'}, {'per_halaman': -1}):
        assert daftar(**salah).status_code == 400
    kosong = daftar(q='tidak ada yang cocok').get_json()
    assert (kosong['total'], kosong['total_halaman'], kosong['data']) == (0, 1, [])


# ---------- unduh Excel dan PDF ----------

def test_unduh_excel_sesuai_filter_dan_aman_dari_rumus(app, klien):
    ha = token(klien, 'admin')
    with app.app_context():
        db.session.add(Pengguna(nama='=HYPERLINK("http://contoh.test","klik")', username='rumus', kata_sandi='x',
                                peran='petugas'))
        db.session.commit()
    r = klien.get('/api/admin/pengguna/unduh?format=xlsx&peran=petugas', headers=ha)
    assert r.status_code == 200
    assert r.mimetype == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    assert 'attachment; filename="pengguna_petugas_' in r.headers['Content-Disposition']
    ws = load_workbook(io.BytesIO(r.data)).active
    nilai = [[c.value for c in baris] for baris in ws.iter_rows()]
    assert nilai[0][0] == 'Daftar Akun Pengguna SiLAKES Analyzer'
    assert ['Filter peran: Petugas Saja'] == [v for v in nilai[1] if v]
    kepala = nilai.index(['No', 'Nama', 'Username', 'Peran', 'Email', 'Username SiLAKES', 'Status', 'Dibuat'])
    isi = nilai[kepala + 1:]
    # urut nama, sama dengan daftar di aplikasi
    assert [b[2] for b in isi] == ['rumus', 'nonaktif', 'petugas'] and {b[3] for b in isi} == {'Petugas'}
    assert [b[6] for b in isi] == ['Aktif', 'Nonaktif', 'Aktif'] and [b[0] for b in isi] == [1, 2, 3]
    sel = ws.cell(row=kepala + 2, column=2)
    assert sel.data_type == 's' and sel.value.startswith('=HYPERLINK')                 # teks, bukan rumus
    teks = str(nilai)
    assert 'pbkdf2' not in teks and 'scrypt' not in teks and 'kata_sandi' not in teks
    with app.app_context():
        assert LogKeamanan.query.filter_by(aksi='unduh_pengguna').count() == 1


def test_unduh_pdf_dan_validasi(app, klien):
    ha = token(klien, 'admin')
    r = klien.get('/api/admin/pengguna/unduh?format=pdf', headers=ha)
    assert r.status_code == 200 and r.mimetype == 'application/pdf' and r.data.startswith(b'%PDF')
    assert 'pengguna_semua_' in r.headers['Content-Disposition']
    r = klien.get('/api/admin/pengguna/unduh?format=pdf&q=tidak-ada', headers=ha)
    assert r.status_code == 200 and r.data.startswith(b'%PDF')                      # filter kosong tetap berkas sah
    assert klien.get('/api/admin/pengguna/unduh?format=csv', headers=ha).status_code == 400
    assert klien.get('/api/admin/pengguna/unduh?format=pdf&peran=tamu', headers=ha).status_code == 400
    assert klien.get('/api/admin/pengguna/unduh?format=pdf', headers=token(klien, 'petugas')).status_code == 403


def test_pdf_memuat_semua_baris_lintas_halaman(app):
    from app.layanan import ekspor
    baris = [[i, 'Nama %03d' % i, 'user%03d' % i, 'Petugas', '-', '-', 'Aktif', '01/11/2026'] for i in range(1, 121)]
    isi = ekspor.pdf('Judul', ['Filter peran: Semua Peran'], ['No', 'Nama', 'Username', 'Peran', 'Email',
                                                              'Username SiLAKES', 'Status', 'Dibuat'], baris)
    assert isi.startswith(b'%PDF') and isi.count(b'/Type /Page\n') + isi.count(b'/Type /Page ') >= 2


# ---------- foto akun oleh admin ----------

def test_admin_mengunggah_dan_menghapus_foto_akun_lain(app, klien):
    ha = token(klien, 'admin')
    id_petugas = id_dari(app, 'petugas')
    jalur = '/api/admin/pengguna/%d/foto' % id_petugas
    r = klien.post(jalur, headers=ha, data={'foto': (io.BytesIO(gambar()), 'foto.png')},
                   content_type='multipart/form-data')
    assert r.status_code == 200 and r.get_json()['ada_foto'] is True and r.get_json()['foto_sumber'] == 'unggah'
    r.close()
    r = klien.post(jalur, headers=ha, data={'foto': (io.BytesIO(b'bukan gambar'), 'foto.jpg')},
                   content_type='multipart/form-data')
    assert r.status_code == 400
    assert klien.post(jalur, headers=ha, data={}, content_type='multipart/form-data').status_code == 400
    hp = token(klien, 'petugas')
    assert klien.post(jalur, headers=hp, data={'foto': (io.BytesIO(gambar()), 'foto.png')},
                      content_type='multipart/form-data').status_code == 403
    r = klien.delete(jalur, headers=ha)
    assert r.status_code == 200 and r.get_json()['ada_foto'] is False and r.get_json()['foto_sumber'] == 'dihapus'
    assert klien.delete(jalur, headers=ha).status_code == 404
    assert klien.delete('/api/admin/pengguna/9999/foto', headers=ha).status_code == 404
