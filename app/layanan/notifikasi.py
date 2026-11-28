"""Lonceng notifikasi (P2.12): disimpan per pengguna, lalu disampaikan lewat WebSocket bila penerima sedang membuka
aplikasi, atau lewat FCM bila tidak.

Kelompok:
- `tindakan`: ada yang perlu dikerjakan penerima (tiket baru dan pesan petugas bagi admin, profil baru yang perlu
  ditinjau bagi petugas);
- `informasi`: kabar yang cukup dibaca (balasan dan status tiket bagi petugas, keamanan akun, akun undangan aktif).
"""
import json
import logging
import threading

from flask import current_app

from ..ekstensi import db
from ..models import Notifikasi, Pengguna, PerangkatFcm
from . import fcm, realtime

_log = logging.getLogger(__name__)


def admin_aktif():
    return [p.id_pengguna for p in Pengguna.query.filter(Pengguna.peran == 'admin', Pengguna.status_aktif.is_(True),
                                                         Pengguna.dihapus_pada.is_(None),
                                                         Pengguna.menunggu_aktivasi.is_(False))]


def petugas_aktif():
    return [p.id_pengguna for p in Pengguna.query.filter(Pengguna.peran == 'petugas', Pengguna.status_aktif.is_(True),
                                                         Pengguna.dihapus_pada.is_(None),
                                                         Pengguna.menunggu_aktivasi.is_(False))]


def buat(penerima, kelompok, jenis, judul, isi, tautan=None):
    """Tambah notifikasi ke sesi basis data. Pemanggil melakukan commit, lalu memanggil `sebarkan`."""
    baru = []
    for i in dict.fromkeys(penerima):
        n = Notifikasi(id_pengguna=i, kelompok=kelompok, jenis=jenis, judul=judul[:120], isi=isi[:255],
                       tautan=json.dumps(tautan) if tautan else None)
        db.session.add(n)
        baru.append(n)
    return baru


def ke_dict(n):
    return {'id_notifikasi': n.id_notifikasi, 'kelompok': n.kelompok, 'jenis': n.jenis, 'judul': n.judul,
            'isi': n.isi, 'tautan': json.loads(n.tautan) if n.tautan else None,
            'dibuat_pada': n.dibuat_pada.isoformat(timespec='seconds'),
            'dibaca_pada': n.dibaca_pada.isoformat(timespec='seconds') if n.dibaca_pada else None}


def sebarkan(daftar):
    """Sampaikan notifikasi yang sudah di-commit. Penerima yang terhubung WebSocket mendapat peristiwa
    'notifikasi'; penerima lain mendapat notifikasi FCM di semua perangkatnya."""
    app = current_app._get_current_object()
    lewat_fcm = []
    for n in daftar:
        sampai = realtime.kirim([n.id_pengguna], {'jenis': 'notifikasi', 'kelompok': n.kelompok,
                                                  'id_notifikasi': n.id_notifikasi})
        if n.id_pengguna not in sampai:
            token = [p.token for p in PerangkatFcm.query.filter_by(id_pengguna=n.id_pengguna)]
            if token:
                lewat_fcm.append((token, n.judul, n.isi,
                                  {'jenis': n.jenis, 'id_notifikasi': n.id_notifikasi, 'tautan': n.tautan or ''}))
    if not lewat_fcm:
        return
    if app.config.get('FCM_SINKRON'):
        _kirim_fcm(app, lewat_fcm)
    else:
        # FCM dikirim di utas terpisah agar jawaban API tidak menunggu server Google.
        threading.Thread(target=_kirim_fcm, args=(app, lewat_fcm), daemon=True).start()


def _kirim_fcm(app, daftar):
    with app.app_context():
        ditolak = []
        for token_list, judul, isi, data in daftar:
            for token in token_list:
                hasil = fcm.kirim(app.config, token, judul, isi, data)
                if hasil == 'token_tidak_berlaku':
                    ditolak.append(token)
        if ditolak:
            PerangkatFcm.query.filter(PerangkatFcm.token.in_(ditolak)).delete(synchronize_session=False)
            db.session.commit()
            _log.info('%d token FCM yang tidak berlaku dihapus.', len(ditolak))


def beri(penerima, kelompok, jenis, judul, isi, tautan=None):
    """Buat, commit, lalu sebarkan. Dipakai di tempat yang tidak sedang memegang transaksi lain."""
    daftar = buat(penerima, kelompok, jenis, judul, isi, tautan)
    db.session.commit()
    sebarkan(daftar)
    return daftar
