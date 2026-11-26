"""Uji email akun: email pegawai dari SiLAKES, pengaturan SMTP dari .env SiLAKES, dan perintah cek-email.

Server SMTP diganti tiruan, sehingga uji tidak mengirim email sungguhan. Kata sandi di sini nilai uji palsu.
"""
import json

import pytest

from app.ekstensi import db
from app.layanan import surel
from app.layanan.sumber_silakes import email_valid, kueri_pegawai, periksa_baca_saja
from app.models import Pengguna
from conftest import token

SANDI_UJI = 'sandi uji palsu'


class SmtpTiruan:
    catatan = []

    def __init__(self, host, port, timeout=None, context=None):
        SmtpTiruan.catatan.append(('buka', type(self).__name__, host, port))

    def starttls(self, context=None):
        SmtpTiruan.catatan.append(('starttls',))

    def login(self, username, password):
        SmtpTiruan.catatan.append(('login', username, password))

    def noop(self):
        SmtpTiruan.catatan.append(('noop',))

    def send_message(self, m):
        SmtpTiruan.catatan.append(('kirim', m['From'], m['To'], m.get_content()))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class SmtpSslTiruan(SmtpTiruan):
    pass


@pytest.fixture
def smtp(monkeypatch):
    SmtpTiruan.catatan = []
    monkeypatch.setattr(surel.smtplib, 'SMTP', SmtpTiruan)
    monkeypatch.setattr(surel.smtplib, 'SMTP_SSL', SmtpSslTiruan)
    return SmtpTiruan.catatan


def env_silakes(app, tmp_path, isi):
    path = tmp_path / 'silakes.env'
    path.write_text(isi, encoding='utf-8')
    app.config.update(SILAKES_ENV=str(path), SILAKES_SSH_HOST='lokal', SMTP_HOST='', EMAIL_MODE='smtp')
    return path


ENV_GMAIL = ('APP_NAME=SiLAKES\nDB_PASSWORD=tidak-dibaca\nMAIL_MAILER=smtp\nMAIL_HOST=smtp.gmail.com\n'
             'MAIL_PORT=587\nMAIL_USERNAME=lab.uji@gmail.com\nMAIL_PASSWORD="%s"\nMAIL_ENCRYPTION=tls\n'
             'MAIL_FROM_ADDRESS="lab.uji@gmail.com"\nMAIL_FROM_NAME="${APP_NAME}"\n' % SANDI_UJI)


def pegawai(tmp_path, data):
    (tmp_path / 'foto_silakes' / 'pegawai.json').write_text(json.dumps(data), encoding='utf-8')


# ---------- email pegawai dari SiLAKES ----------

def test_kueri_pegawai_hanya_membaca_foto_dan_email():
    sql = kueri_pegawai('jazilah@labkesmas')
    periksa_baca_saja(sql)
    assert sql.startswith('SELECT foto, email FROM users ')
    assert email_valid(' Ahda@Contoh.Test ') == 'ahda@contoh.test'
    assert email_valid('NULL') is None and email_valid('a@b') is None and email_valid('x' * 120 + '@a.id') is None


def test_email_akun_diambil_dari_pegawai_silakes(app, klien, tmp_path):
    pegawai(tmp_path, {'pegawai@lab': 'Pegawai.Lab@Contoh.Test', 'tanpafoto@lab': 'tanpafoto@contoh.test',
                       'kembar@lab': 'petugas@uji.test'})
    ha = token(klien, 'admin')
    data = {'nama': 'Pegawai Lab', 'username': 'pegawai', 'peran': 'petugas', 'kata_sandi': 'sandi-awal-1',
            'akun_silakes': 'pegawai@lab'}
    r = klien.post('/api/admin/pengguna', json=data, headers=ha)
    assert r.status_code == 201, r.get_json()
    assert r.get_json()['email'] == 'pegawai.lab@contoh.test' and r.get_json()['ada_foto'] is True

    # pegawai tanpa foto tetap dapat ditautkan bila emailnya ada
    r = klien.post('/api/admin/pengguna', headers=ha, json={**data, 'username': 'tanpafoto',
                                                            'akun_silakes': 'tanpafoto@lab'})
    assert r.status_code == 201 and r.get_json()['email'] == 'tanpafoto@contoh.test'
    assert r.get_json()['ada_foto'] is False

    # email yang diisi admin didahulukan daripada email SiLAKES
    r = klien.post('/api/admin/pengguna', headers=ha, json={**data, 'username': 'manual', 'akun_silakes': 'pegawai@lab',
                                                            'email': 'manual@contoh.test'})
    assert r.status_code == 201 and r.get_json()['email'] == 'manual@contoh.test'

    # email SiLAKES yang sudah dipakai akun lain ditolak, dan akun tidak dibuat
    r = klien.post('/api/admin/pengguna', headers=ha, json={**data, 'username': 'kembar', 'akun_silakes': 'kembar@lab'})
    assert r.status_code == 400 and 'sudah dipakai akun petugas' in r.get_json()['galat']
    r = klien.post('/api/admin/pengguna', headers=ha, json={**data, 'username': 'kembar2', 'email': 'petugas@uji.test'})
    assert r.status_code == 409
    assert klien.post('/api/admin/pengguna', headers=ha,
                      json={**data, 'username': 'salah', 'email': 'bukan-email'}).status_code == 400
    r = klien.post('/api/admin/pengguna', headers=ha, json={**data, 'username': 'tidakada', 'akun_silakes': 'x@lab'})
    assert r.status_code == 400 and 'tidak ditemukan' in r.get_json()['galat']


def test_akun_lama_mendapat_email_saat_tautan_disimpan_ulang(app, klien, tmp_path):
    with app.app_context():
        p = Pengguna.query.filter_by(username='admin').first()
        p.akun_silakes, id_admin = 'pegawai@lab', p.id_pengguna
        db.session.commit()
    pegawai(tmp_path, {'pegawai@lab': 'admin.lab@contoh.test'})
    ha = token(klien, 'admin')
    r = klien.put('/api/admin/pengguna/%d' % id_admin, headers=ha, json={'akun_silakes': 'pegawai@lab'})
    assert r.status_code == 200 and r.get_json()['email'] == 'admin.lab@contoh.test'


def test_segarkan_pegawai_mengisi_email_yang_kosong(app, tmp_path):
    pegawai(tmp_path, {'pegawai@lab': 'admin.lab@contoh.test', 'lain@lab': 'baru@contoh.test'})
    with app.app_context():
        admin = Pengguna.query.filter_by(username='admin').first()
        petugas = Pengguna.query.filter_by(username='petugas').first()
        admin.akun_silakes, petugas.akun_silakes = 'pegawai@lab', 'lain@lab'
        db.session.commit()
    keluaran = app.test_cli_runner().invoke(args=['segarkan-pegawai']).output
    assert '2 akun tertaut diperiksa.' in keluaran
    assert 'admin: foto disalin, email a***@contoh.test.' in keluaran
    with app.app_context():
        assert Pengguna.query.filter_by(username='admin').first().email == 'admin.lab@contoh.test'
        # email petugas sudah ada, sehingga tidak ditimpa email SiLAKES
        assert Pengguna.query.filter_by(username='petugas').first().email == 'petugas@uji.test'


# ---------- SMTP dari .env SiLAKES ----------

def test_pengaturan_smtp_dibaca_dari_env_silakes(app, tmp_path):
    env_silakes(app, tmp_path, ENV_GMAIL)
    atur = surel.pengaturan_smtp(app.config)
    assert (atur['host'], atur['port'], atur['enkripsi'], atur['username'], atur['pengirim']) == \
        ('smtp.gmail.com', 587, 'tls', 'lab.uji@gmail.com', 'lab.uji@gmail.com')
    assert atur['password'] == SANDI_UJI                     # tanda kutip dibuang, spasi dipertahankan

    env_silakes(app, tmp_path, ENV_GMAIL.replace('MAIL_PORT=587', 'MAIL_PORT=465'))
    assert surel.pengaturan_smtp(app.config)['enkripsi'] == 'ssl'
    env_silakes(app, tmp_path, ENV_GMAIL.replace('MAIL_MAILER=smtp', 'MAIL_MAILER=log'))
    with pytest.raises(surel.GalatSurel, match='tidak memakai SMTP'):
        surel.pengaturan_smtp(app.config)
    # di laptop pengembang (.env SiLAKES ada di server lain) pengaturan tidak dibaca lewat SSH
    env_silakes(app, tmp_path, ENV_GMAIL)
    app.config['SILAKES_SSH_HOST'] = 'produli-server'
    with pytest.raises(surel.GalatSurel, match='SMTP belum diatur'):
        surel.pengaturan_smtp(app.config)
    # variabel lingkungan SMTP_* didahulukan
    app.config.update(SMTP_HOST='smtp.lain.test', SMTP_PORT=2525, SMTP_USER='u', SMTP_PASSWORD='p',
                      EMAIL_PENGIRIM='otp@lain.test')
    assert surel.pengaturan_smtp(app.config)['host'] == 'smtp.lain.test'


def test_otp_lupa_sandi_terkirim_lewat_smtp_silakes(app, klien, tmp_path, smtp):
    env_silakes(app, tmp_path, ENV_GMAIL)
    assert klien.post('/api/auth/lupa-sandi', json={'identitas': 'petugas'}).status_code == 202
    assert smtp[0] == ('buka', 'SmtpTiruan', 'smtp.gmail.com', 587)
    assert smtp[1] == ('starttls',)
    assert smtp[2] == ('login', 'lab.uji@gmail.com', SANDI_UJI)
    jenis, dari, ke, isi = smtp[3]
    assert jenis == 'kirim' and dari == 'SiLAKES Analyzer <lab.uji@gmail.com>' and ke == 'petugas@uji.test'
    assert 'Kode OTP untuk mengatur ulang kata sandi' in isi


def test_cek_email_tidak_menampilkan_kata_sandi(app, tmp_path, smtp):
    env_silakes(app, tmp_path, ENV_GMAIL)
    r = app.test_cli_runner().invoke(args=['cek-email', '--kirim-ke', 'tujuan@contoh.test'])
    assert r.exit_code == 0, r.output
    assert 'username   : lab.uji@gmail.com' in r.output and 'password   : terisi' in r.output
    assert 'Gmail      : ya' in r.output and 'Login SMTP : berhasil' in r.output
    assert 'Email uji  : terkirim ke tujuan@contoh.test' in r.output
    assert SANDI_UJI not in r.output
    assert smtp[-1][0] == 'kirim' and smtp[-1][2] == 'tujuan@contoh.test'


def test_cek_email_melaporkan_login_gagal(app, tmp_path, monkeypatch):
    env_silakes(app, tmp_path, ENV_GMAIL)

    class Tolak(SmtpTiruan):
        def login(self, username, password):
            raise surel.smtplib.SMTPAuthenticationError(535, b'Username and Password not accepted')
    monkeypatch.setattr(surel.smtplib, 'SMTP', Tolak)
    r = app.test_cli_runner().invoke(args=['cek-email'])
    assert r.exit_code != 0 and 'Login SMTP gagal: SMTPAuthenticationError' in r.output
    assert SANDI_UJI not in r.output
