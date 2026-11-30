import json
import os
import shutil
from datetime import date, datetime

import click
from flask import Flask, jsonify
from sqlalchemy import inspect as sa_inspect, text
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash

from .config import Config
from .ekstensi import db, sock


def create_app(konfigurasi=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if konfigurasi:
        app.config.update(konfigurasi)
    os.makedirs(app.config['FOLDER_MODEL'], exist_ok=True)
    os.makedirs(os.path.dirname(app.config['BERKAS_MASTER']), exist_ok=True)
    db.init_app(app)
    if app.config['PROXY_TERPERCAYA']:
        n = app.config['PROXY_TERPERCAYA']
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n)

    from . import api, api_admin, api_akun, api_dashboard, api_komunikasi, api_tiket
    app.register_blueprint(api.bp)
    app.register_blueprint(api_admin.bp)
    app.register_blueprint(api_akun.bp)
    app.register_blueprint(api_dashboard.bp)
    app.register_blueprint(api_tiket.bp)
    app.register_blueprint(api_komunikasi.bp)
    sock.init_app(app)

    @app.errorhandler(413)
    def terlalu_besar(e):
        return jsonify({'galat': 'Ukuran berkas terlalu besar. Foto paling besar 2 MB.'}), 413

    @app.errorhandler(HTTPException)
    def galat_http(e):
        return jsonify({'galat': e.description}), e.code

    @app.errorhandler(Exception)
    def galat_lain(e):
        app.logger.exception(e)
        return jsonify({'galat': 'Terjadi kesalahan pada server. Coba lagi atau hubungi admin.'}), 500

    daftar_perintah(app)
    return app


# Kolom yang ditambahkan sesudah basis data pertama dibuat. Hanya ditambah, tidak pernah diubah atau dihapus,
# sehingga data lama tetap utuh.
KOLOM_TAMBAHAN = {
    'pengguna': [('akun_silakes', 'VARCHAR(60)'), ('foto', 'VARCHAR(100)'), ('email', 'VARCHAR(120)'),
                 ('versi_token', 'INTEGER NOT NULL DEFAULT 0'), ('dihapus_pada', 'DATETIME'),
                 ('dihapus_oleh', 'INTEGER REFERENCES pengguna (id_pengguna)'), ('alasan_hapus', 'TEXT'),
                 ('foto_sumber', 'VARCHAR(10)'), ('menunggu_aktivasi', 'BOOLEAN NOT NULL DEFAULT 0'),
                 ('email_terverifikasi_pada', 'DATETIME')],
    'permintaan_otp': [('coba_lagi_pada', 'DATETIME'), ('email_tertunda', 'VARCHAR(120)')],
    'profil_hasil': [('nama_pasien', 'VARCHAR(255)')],
    'hasil_deteksi': [('pola_anomali', 'VARCHAR(15)')],
    'balasan_pesan_admin': [('diubah_pada', 'DATETIME'), ('dihapus_pada', 'DATETIME')],
}
# SQLite tidak dapat menambah kolom UNIQUE lewat ALTER TABLE, sehingga keunikan email dijaga indeks.
INDEKS_TAMBAHAN = ['CREATE UNIQUE INDEX IF NOT EXISTS ux_pengguna_email ON pengguna (email)',
                   'CREATE INDEX IF NOT EXISTS ix_hasil_deteksi_pola_anomali ON hasil_deteksi (pola_anomali)']


def isi_pola_lama(echo=print):
    """Hasil deteksi perlu ditinjau dari sinkronisasi sebelum T11 belum menyimpan pola. Pola dihitung dari nilai
    SHAP yang sudah tersimpan, dengan aturan yang sama seperti halaman detail (app/layanan/petunjuk.py)."""
    from .layanan.petunjuk import petunjuk_pola
    from .models import HasilDeteksi
    lama = HasilDeteksi.query.filter(HasilDeteksi.status_deteksi == 'perlu_ditinjau',
                                     HasilDeteksi.pola_anomali.is_(None)).all()
    for h in lama:
        h.pola_anomali = petunjuk_pola([k.ke_dict() for k in h.kontribusi])['pola']
    if lama:
        db.session.commit()
        echo('Pola anomali diisi untuk %d hasil deteksi lama.' % len(lama))


def migrasi(echo=print):
    """Buat tabel yang belum ada dan tambahkan kolom baru pada tabel lama. Aman dijalankan berulang."""
    db.create_all()
    for tabel, daftar in KOLOM_TAMBAHAN.items():
        ada = {k['name'] for k in sa_inspect(db.engine).get_columns(tabel)}
        for nama, tipe in daftar:
            if nama not in ada:
                with db.engine.begin() as kon:
                    kon.execute(text('ALTER TABLE %s ADD COLUMN %s %s' % (tabel, nama, tipe)))
                echo('Kolom %s.%s ditambahkan.' % (tabel, nama))
    with db.engine.begin() as kon:
        for perintah in INDEKS_TAMBAHAN:
            kon.execute(text(perintah))
    isi_pola_lama(echo)


def daftar_perintah(app):
    from .models import ModelDeteksi, Pengguna

    @app.cli.command('init-db')
    def init_db():
        """Buat tabel basis data prototipe sesuai PDM. Aman dijalankan ulang pada basis data lama."""
        migrasi(click.echo)
        click.echo('Tabel: ' + ', '.join(sorted(db.metadata.tables)))

    @app.cli.command('foto-silakes')
    @click.option('--username', required=True, help='Username akun pada prototipe.')
    @click.option('--akun-silakes', required=True, help='Username pegawai yang sama pada SiLAKES.')
    def foto_silakes(username, akun_silakes):
        """Tautkan akun prototipe dengan data pegawai SiLAKES, lalu salin foto dan emailnya (baca saja).
        Dipakai untuk admin pertama; akun lain ditautkan admin dari form akun pada aplikasi."""
        from .api_admin import buat_sumber
        from .layanan.pegawai import tautkan_pegawai
        from .layanan.sumber_silakes import GalatSumber
        p = Pengguna.query.filter_by(username=username.lower()).first()
        if p is None:
            raise click.ClickException('Akun %s tidak ada pada basis data prototipe.' % username)
        try:
            info = tautkan_pegawai(p, akun_silakes.lower(), buat_sumber(), app.config['FOLDER_FOTO'])
        except GalatSumber as e:
            raise click.ClickException(str(e))
        db.session.commit()
        click.echo('Akun %s ditautkan ke pegawai SiLAKES %s; %s.' % (p.username, akun_silakes.lower(), _ringkas(p, info)))

    @app.cli.command('segarkan-pegawai')
    def segarkan_pegawai():
        """Baca ulang foto dan email semua akun yang ditautkan ke pegawai SiLAKES (baca saja).
        Email yang sudah diisi dan foto yang diunggah dari aplikasi tidak ditimpa."""
        from .api_admin import buat_sumber
        from .layanan import foto
        from .layanan.pegawai import tautkan_pegawai
        from .layanan.sumber_silakes import GalatSumber
        sumber = buat_sumber()
        daftar = Pengguna.query.filter(Pengguna.akun_silakes.isnot(None), Pengguna.dihapus_pada.is_(None)).all()
        for p in daftar:
            try:
                info = tautkan_pegawai(p, p.akun_silakes, sumber, app.config['FOLDER_FOTO'], ambil_email=not p.email,
                                       ambil_foto=not foto.diatur_pengguna(p))
            except GalatSumber as e:
                db.session.rollback()
                click.echo('%s: %s' % (p.username, e))
                continue
            db.session.commit()
            click.echo('%s: %s.' % (p.username, _ringkas(p, info)))
        click.echo('%d akun tertaut diperiksa.' % len(daftar))

    @app.cli.command('segarkan-nama-pasien')
    def segarkan_nama_pasien():
        """Baca nama pasien dari SiLAKES (baca saja) untuk profil yang tersinkron sebelum nama ikut dibaca.
        Hanya nama yang kosong yang diisi; dipakai dashboard analitik dan laporan PDF."""
        from .api_admin import buat_sumber
        from .layanan.sinkronisasi import nama_pasien
        from .layanan.sumber_silakes import GalatSumber
        from .models import ProfilHasil
        sumber = buat_sumber()
        kosong = ProfilHasil.query.filter(ProfilHasil.nama_pasien.is_(None)).order_by(ProfilHasil.id_surat_silakes).all()
        terisi = 0
        for i in range(0, len(kosong), 500):
            potongan = kosong[i:i + 500]
            try:
                nama = sumber.ambil_nama_pasien([p.id_surat_silakes for p in potongan])
            except GalatSumber as e:
                db.session.rollback()
                raise click.ClickException(str(e))
            for p in potongan:
                p.nama_pasien = nama_pasien(nama.get(p.id_surat_silakes))
                terisi += p.nama_pasien is not None
            db.session.commit()
        click.echo('%d profil tanpa nama diperiksa, %d nama diisi.' % (len(kosong), terisi))

    @app.cli.command('cek-email')
    @click.option('--kirim-ke', default=None, help='Alamat tujuan email uji. Tanpa opsi ini hanya login SMTP yang diuji.')
    def cek_email(kirim_ke):
        """Tampilkan akun SMTP yang dipakai (kata sandi tidak ditampilkan), uji login, dan bila diminta kirim
        satu email uji."""
        import smtplib
        from .layanan import surel
        c = app.config
        click.echo('EMAIL_MODE : %s' % c['EMAIL_MODE'])
        try:
            atur = surel.pengaturan_smtp(c)
        except surel.GalatSurel as e:
            raise click.ClickException(str(e))
        for k in ('sumber', 'host', 'port', 'enkripsi', 'username', 'pengirim'):
            click.echo('%-11s: %s' % (k, atur[k]))
        click.echo('password   : %s' % ('terisi' if atur['password'] else 'kosong'))
        click.echo('Gmail      : %s' % ('ya' if atur['host'].lower() == 'smtp.gmail.com' else 'tidak'))
        try:
            with surel.buka_smtp(atur) as server:
                server.noop()
        except (OSError, smtplib.SMTPException) as e:
            raise click.ClickException('Login SMTP gagal: %s' % e.__class__.__name__)
        click.echo('Login SMTP : berhasil')
        if kirim_ke:
            try:
                surel.kirim(dict(c, EMAIL_MODE='smtp'), kirim_ke, 'Uji email SiLAKES Analyzer',
                            'Email ini dikirim perintah flask cek-email untuk memastikan email OTP dapat terkirim.\n')
            except surel.GalatSurel as e:
                raise click.ClickException(str(e))
            click.echo('Email uji  : terkirim ke %s' % kirim_ke)

    @app.cli.command('buat-admin')
    @click.option('--username', required=True)
    @click.option('--nama', required=True)
    @click.option('--kata-sandi', envvar='KATA_SANDI_ADMIN', prompt=True, hide_input=True, confirmation_prompt=True)
    def buat_admin(username, nama, kata_sandi):
        """Buat akun admin pertama. Akun berikutnya dibuat dari aplikasi."""
        if len(kata_sandi) < 8:
            raise click.ClickException('Kata sandi paling sedikit 8 karakter.')
        if Pengguna.query.filter_by(username=username.lower()).first():
            raise click.ClickException('Username sudah dipakai.')
        db.session.add(Pengguna(username=username.lower(), nama=nama, peran='admin',
                                kata_sandi=generate_password_hash(kata_sandi)))
        db.session.commit()
        click.echo('Admin %s dibuat.' % username.lower())

    @app.cli.command('isi-contoh-issue')
    def isi_contoh_issue():
        """Data contoh untuk daftar issue pegawai: tiga akun pegawai contoh (nonaktif, tidak dapat masuk) beserta
        issue dan komentarnya. Aman dijalankan ulang; issue yang sudah ada tidak dibuat ulang."""
        import secrets
        from datetime import timedelta
        from .models import KomentarIssue, PesanTiket, Tiket
        orang = {}
        for u, nama in (('contoh1', 'Rina Pegawai (contoh)'), ('contoh2', 'Bayu Pegawai (contoh)'),
                        ('contoh3', 'Sari Pegawai (contoh)')):
            p = Pengguna.query.filter_by(username=u).first()
            if p is None:
                p = Pengguna(username=u, nama=nama, peran='petugas', status_aktif=False,
                             kata_sandi=generate_password_hash(secrets.token_urlsafe(24)))
                db.session.add(p)
                db.session.flush()
            orang[u] = p
        admin = Pengguna.query.filter_by(peran='admin', status_aktif=True).first()
        contoh = [
            ('contoh1', 'kritik', 'Grafik tren lambat dimuat untuk periode 90 hari',
             'Saat periode 90 hari dipilih, grafik tren butuh beberapa detik sebelum tampil dan layar sempat kosong.',
             [('contoh2', 'Saya juga mengalami hal yang sama di ponsel saya.', [('contoh1', 'Terima kasih, berarti bukan hanya di ponsel saya.')]),
              ('contoh3', 'Periode 30 hari masih cepat dimuat.', [])]),
            ('contoh2', 'saran', 'Saringan tanggal pemeriksaan pada daftar hasil',
             'Akan membantu bila daftar hasil deteksi dapat disaring menurut tanggal pemeriksaan, tidak hanya status.',
             [('contoh1', 'Setuju, terutama saat meninjau ulang hasil minggu lalu.', [])]),
            ('contoh3', 'bug', 'Notifikasi terlambat saat mode hemat baterai',
             'Saat mode hemat baterai aktif, notifikasi profil baru baru muncul setelah aplikasi dibuka.',
             [('contoh2', 'Coba keluarkan SiLAKES Analyzer dari daftar optimasi baterai di pengaturan ponsel.',
               [('contoh3', 'Sudah saya coba, notifikasi sekarang langsung masuk.')])]),
            ('contoh1', 'lainnya', 'Panduan singkat membaca penjelasan SHAP',
             'Mohon ada panduan singkat bagi pegawai baru tentang cara membaca grafik kontribusi fitur.', []),
            ('contoh2', 'saran', 'Laporan PDF dashboard per petugas',
             'Laporan PDF dashboard sebaiknya dapat disaring menurut petugas yang mencatat tindak lanjut.',
             [('contoh3', 'Ini akan memudahkan rekap mingguan.', [])]),
        ]
        kini = datetime.now()
        dibuat = 0
        for i, (u, kategori, judul, isi, komentar) in enumerate(contoh):
            if Tiket.query.filter_by(judul=judul, id_pembuat=orang[u].id_pengguna).first():
                continue
            waktu = kini - timedelta(days=len(contoh) - i, hours=3)
            t = Tiket(id_pembuat=orang[u].id_pengguna, kategori=kategori, judul=judul,
                      status='diproses' if admin and i % 2 == 0 else 'baru', dibuat_pada=waktu, diperbarui_pada=waktu)
            db.session.add(t)
            db.session.flush()
            db.session.add(PesanTiket(id_tiket=t.id_tiket, id_pengirim=orang[u].id_pengguna, isi=isi, dikirim_pada=waktu))
            for j, (uk, teks, balasan) in enumerate(komentar):
                k = KomentarIssue(id_tiket=t.id_tiket, id_pengirim=orang[uk].id_pengguna, isi=teks,
                                  dibuat_pada=waktu + timedelta(hours=1 + j))
                db.session.add(k)
                db.session.flush()
                for m, (ub, tb) in enumerate(balasan):
                    db.session.add(KomentarIssue(id_tiket=t.id_tiket, id_induk=k.id_komentar, id_pengirim=orang[ub].id_pengguna,
                                                 isi=tb, dibuat_pada=waktu + timedelta(hours=2 + j, minutes=10 + m)))
            dibuat += 1
        db.session.commit()
        click.echo('%d issue contoh dibuat; akun contoh: %s.' % (dibuat, ', '.join(sorted(orang))))

    @app.cli.command('impor-model')
    @click.option('--ringkasan', 'path_ringkasan', required=True, type=click.Path(exists=True),
                  help='penelitian/hasil/ringkasan.json')
    @click.option('--skenario', default=None, help='S1, S2, atau S3. Bawaan: skenario_model_akhir pada ringkasan.')
    @click.option('--versi', default=None, help='Paling banyak 20 karakter.')
    def impor_model(path_ringkasan, skenario, versi):
        """Salin model hasil penelitian ke folder model dan jadikan model aktif."""
        with open(path_ringkasan, encoding='utf-8') as f:
            r = json.load(f)
        skenario = skenario or r.get('skenario_model_akhir')
        if skenario not in r.get('skenario', {}):
            raise click.ClickException('Skenario %s tidak ada pada ringkasan.' % skenario)
        sumber = os.path.join(os.path.dirname(os.path.abspath(path_ringkasan)), skenario, 'model.json')
        tanggal = date.fromtimestamp(os.path.getmtime(sumber))
        versi = versi or '%s-%s' % (skenario, tanggal.isoformat())
        if len(versi) > 20:
            raise click.ClickException('Versi paling banyak 20 karakter.')
        shutil.copyfile(sumber, os.path.join(app.config['FOLDER_MODEL'], versi + '.json'))
        m = ModelDeteksi.query.filter_by(versi=versi).first() or ModelDeteksi(versi=versi, ambang=0.5)
        m.tanggal_latih = tanggal
        m.roc_auc_validasi = round(r['skenario'][skenario]['roc_auc_validasi_terbaik'], 4)
        ModelDeteksi.query.update({'status_aktif': False})
        m.status_aktif = True
        db.session.add(m)
        db.session.commit()
        click.echo('Model %s aktif (ROC-AUC validasi %.4f, ambang %.3f).' % (versi, m.roc_auc_validasi, m.ambang))

def _ringkas(p, info):
    from .layanan.surel import samarkan
    return 'foto %s, email %s' % ('disalin' if info['foto'] else 'tidak ada di SiLAKES',
                                  samarkan(p.email) if info['email'] else
                                  ('tetap %s' % samarkan(p.email) if p.email else 'tidak ada di SiLAKES'))
