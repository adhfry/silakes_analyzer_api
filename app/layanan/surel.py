"""Pengiriman email OTP.

Mode 'smtp' dipakai di server. Pengaturan SMTP diambil dari variabel lingkungan SMTP_* bila SMTP_HOST diisi.
Bila tidak, layanan memakai akun email SiLAKES: kunci MAIL_* dibaca dari berkas .env SiLAKES di server yang
sama (SILAKES_ENV, hanya bila SILAKES_SSH_HOST=lokal) setiap kali email dikirim. Kata sandi email tidak
disalin ke repositori, konfigurasi supervisor, atau basis data prototipe.

Mode 'berkas' menulis email sebagai berkas .eml ke folder kotak surat sehingga pengujian lokal dapat membaca
kode tanpa akun SMTP.
"""
import os
import smtplib
import ssl
import uuid
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr, make_msgid


class GalatSurel(Exception):
    pass


def _baca_env(path):
    """Kunci MAIL_* dari berkas .env Laravel. Nilai 'null' atau kosong menjadi None."""
    hasil = {}
    with open(path, encoding='utf-8') as f:
        for baris in f:
            baris = baris.strip()
            if not baris.startswith('MAIL_') or '=' not in baris:
                continue
            kunci, nilai = baris.split('=', 1)
            nilai = nilai.strip()
            if len(nilai) >= 2 and nilai[0] == nilai[-1] and nilai[0] in '"\'':
                nilai = nilai[1:-1]
            hasil[kunci.strip()] = None if nilai.lower() in ('', 'null') else nilai
    return hasil


def pengaturan_smtp(c):
    """Pengaturan SMTP yang berlaku: {sumber, host, port, enkripsi, username, password, pengirim}."""
    if c['SMTP_HOST']:
        return {'sumber': 'variabel lingkungan SMTP_*', 'host': c['SMTP_HOST'], 'port': c['SMTP_PORT'],
                'enkripsi': 'ssl' if c['SMTP_PORT'] == 465 else 'tls', 'username': c['SMTP_USER'] or None,
                'password': c['SMTP_PASSWORD'] or None, 'pengirim': c['EMAIL_PENGIRIM'] or c['SMTP_USER']}
    path = c.get('SILAKES_ENV') or ''
    if (c.get('SILAKES_SSH_HOST') or 'lokal') != 'lokal' or not os.path.isfile(path):
        raise GalatSurel('SMTP belum diatur: SMTP_HOST kosong dan .env SiLAKES tidak tersedia di server ini.')
    try:
        m = _baca_env(path)
    except OSError as e:
        raise GalatSurel('.env SiLAKES tidak dapat dibaca: %s' % e.__class__.__name__) from e
    if (m.get('MAIL_MAILER') or '').lower() != 'smtp':
        raise GalatSurel('SiLAKES tidak memakai SMTP (MAIL_MAILER=%s).' % m.get('MAIL_MAILER'))
    if not m.get('MAIL_HOST'):
        raise GalatSurel('MAIL_HOST pada .env SiLAKES kosong.')
    try:
        port = int(m.get('MAIL_PORT') or 587)
    except ValueError:
        raise GalatSurel('MAIL_PORT pada .env SiLAKES bukan angka.')
    skema = (m.get('MAIL_ENCRYPTION') or m.get('MAIL_SCHEME') or '').lower()
    return {'sumber': '.env SiLAKES (%s)' % path, 'host': m['MAIL_HOST'], 'port': port,
            'enkripsi': 'ssl' if port == 465 or skema in ('ssl', 'smtps') else 'tls',
            'username': m.get('MAIL_USERNAME'), 'password': m.get('MAIL_PASSWORD'),
            'pengirim': m.get('MAIL_FROM_ADDRESS') or m.get('MAIL_USERNAME')}


def buka_smtp(atur):
    """Sambungan SMTP yang sudah TLS dan sudah login. Pemanggil menutupnya dengan `with`."""
    konteks = ssl.create_default_context()
    if atur['enkripsi'] == 'ssl':
        server = smtplib.SMTP_SSL(atur['host'], atur['port'], timeout=20, context=konteks)
    else:
        server = smtplib.SMTP(atur['host'], atur['port'], timeout=20)
        server.starttls(context=konteks)
    if atur['username']:
        server.login(atur['username'], atur['password'] or '')
    return server


def _pesan(pengirim, kepada, subjek, isi):
    m = EmailMessage()
    m['From'] = formataddr(('SiLAKES Analyzer', pengirim or 'tanpa-balasan@localhost'))
    m['To'] = kepada
    m['Subject'] = subjek
    m['Message-ID'] = make_msgid(domain='silakes-analyzer')
    m.set_content(isi)
    return m


def kirim(c, kepada, subjek, isi):
    """Kirim satu email teks. `c` adalah konfigurasi aplikasi. Melempar GalatSurel bila gagal."""
    if c['EMAIL_MODE'] == 'berkas':
        m = _pesan(c['EMAIL_PENGIRIM'], kepada, subjek, isi)
        os.makedirs(c['FOLDER_KOTAK_SURAT'], exist_ok=True)
        nama = '%s_%s.eml' % (datetime.now().strftime('%Y%m%d-%H%M%S-%f'), uuid.uuid4().hex[:6])
        with open(os.path.join(c['FOLDER_KOTAK_SURAT'], nama), 'wb') as f:
            f.write(bytes(m))
        return
    if c['EMAIL_MODE'] != 'smtp':
        raise GalatSurel('EMAIL_MODE tidak dikenal: %s' % c['EMAIL_MODE'])
    atur = pengaturan_smtp(c)
    if not atur['pengirim']:
        raise GalatSurel('Alamat pengirim email belum diatur.')
    try:
        with buka_smtp(atur) as server:
            server.send_message(_pesan(atur['pengirim'], kepada, subjek, isi))
    except (OSError, smtplib.SMTPException) as e:
        raise GalatSurel('Email gagal dikirim: %s' % e.__class__.__name__) from e


def samarkan(email):
    """a***@gmail.com: cukup untuk mengenali alamat sendiri tanpa menampilkan seluruhnya."""
    nama, _, domain = (email or '').partition('@')
    if not domain:
        return None
    return (nama[:1] or '*') + '***@' + domain
