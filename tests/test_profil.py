"""Ubah profil sendiri dari tab Akun: nama, dan email baru yang diverifikasi dengan kode OTP ke email baru."""
from app.ekstensi import db
from app.models import LogKeamanan, Notifikasi, Pengguna
from conftest import KATA_SANDI, token
from test_otp import jam, kode_salah, kode_terakhir, surat  # noqa: F401  (fixture jam dipakai lewat nama)

EMAIL_BARU = 'petugas.baru@uji.test'


def pengguna(app, username='petugas'):
    with app.app_context():
        p = Pengguna.query.filter_by(username=username).first()
        return p.nama, p.email, p.email_terverifikasi_pada


def minta_email(klien, h, email=EMAIL_BARU, sandi=KATA_SANDI):
    return klien.post('/api/akun/email', headers=h, json={'email': email, 'kata_sandi_saat_ini': sandi})


def test_ubah_nama_sendiri(app, klien):
    h = token(klien, 'petugas')
    assert klien.put('/api/akun/profil', json={'nama': 'Nama Baru'}).status_code == 401
    assert klien.put('/api/akun/profil', headers=h, json={'nama': '   '}).status_code == 400
    assert klien.put('/api/akun/profil', headers=h, json={'nama': 'x' * 101}).status_code == 400
    # username, peran, dan email tidak dapat diubah lewat endpoint ini
    for lain in ({'username': 'baru'}, {'peran': 'admin'}, {'email': EMAIL_BARU}):
        assert klien.put('/api/akun/profil', headers=h, json={'nama': 'Nama Baru', **lain}).status_code == 400
    r = klien.put('/api/akun/profil', headers=h, json={'nama': '  Nama   Petugas  Baru '})
    assert r.status_code == 200 and r.get_json()['pengguna']['nama'] == 'Nama Petugas Baru'
    assert pengguna(app)[0] == 'Nama Petugas Baru'
    with app.app_context():
        assert LogKeamanan.query.filter_by(aksi='profil_diubah').count() == 1


def test_ubah_email_dengan_kode_ke_email_baru(app, klien, jam):
    h = token(klien, 'petugas')
    _, lama, _ = pengguna(app)
    assert minta_email(klien, h, 'bukan-email').status_code == 400
    assert minta_email(klien, h, lama).status_code == 400                 # sama dengan email sekarang
    with app.app_context():
        email_admin = Pengguna.query.filter_by(username='admin').first().email
    if email_admin:
        assert minta_email(klien, h, email_admin).status_code == 409      # dipakai akun lain
    r = minta_email(klien, h, sandi='salah123')
    assert r.status_code == 400 and r.get_json()['sisa_percobaan'] == 4
    assert surat(app) == []

    r = minta_email(klien, h)
    assert r.status_code == 202
    d = r.get_json()
    assert d['email_tersamar'] == 'p***@uji.test'
    penerima, _ = surat(app)[-1]
    assert EMAIL_BARU in penerima                                        # kode dikirim ke email baru
    assert pengguna(app)[1] == lama                                      # belum berubah sebelum kode benar
    kode = kode_terakhir(app)

    def konfirmasi(k, hh=h):
        return klien.post('/api/akun/email/konfirmasi', headers=hh, json={'token_permintaan': d['token_permintaan'],
                                                                         'kode': k})
    assert konfirmasi(kode, token(klien, 'admin')).status_code == 404    # permintaan milik akun lain
    assert konfirmasi(kode_salah(kode)).status_code == 400
    jam.maju(10)
    r = konfirmasi(kode)
    assert r.status_code == 200 and r.get_json()['pengguna']['email'] == EMAIL_BARU
    nama, email, terverifikasi = pengguna(app)
    assert email == EMAIL_BARU and terverifikasi is not None
    assert konfirmasi(kode).status_code == 410                           # kode sekali pakai
    with app.app_context():
        assert Notifikasi.query.filter_by(jenis='keamanan_akun', judul='Email akun diubah').count() == 1
        assert LogKeamanan.query.filter_by(aksi='email_diubah').count() == 1


def test_kirim_ulang_kode_email_ke_email_baru(app, klien, jam):
    h = token(klien, 'petugas')
    tok = minta_email(klien, h).get_json()['token_permintaan']
    r = klien.post('/api/akun/email/kirim-ulang', headers=h, json={'token_permintaan': tok})
    assert r.status_code == 429
    jam.maju(60)
    r = klien.post('/api/akun/email/kirim-ulang', headers=h, json={'token_permintaan': tok})
    assert r.status_code == 202
    assert EMAIL_BARU in surat(app)[-1][0]
    d = r.get_json()
    r = klien.post('/api/akun/email/konfirmasi', headers=h,
                   json={'token_permintaan': d['token_permintaan'], 'kode': kode_terakhir(app)})
    assert r.status_code == 200 and pengguna(app)[1] == EMAIL_BARU


def test_email_diambil_akun_lain_sebelum_konfirmasi(app, klien, jam):
    h = token(klien, 'petugas')
    d = minta_email(klien, h).get_json()
    kode = kode_terakhir(app)
    with app.app_context():
        admin = Pengguna.query.filter_by(username='admin').first()
        admin.email = EMAIL_BARU
        db.session.commit()
    r = klien.post('/api/akun/email/konfirmasi', headers=h, json={'token_permintaan': d['token_permintaan'],
                                                                  'kode': kode})
    assert r.status_code == 409
    assert pengguna(app)[1] != EMAIL_BARU
