"""Daftar koneksi WebSocket aktif per pengguna, untuk pesan tiket dan notifikasi yang tampil tanpa muat ulang.

Layanan berjalan sebagai satu proses gunicorn berutas (deploy/silakes-analyzer.conf), sehingga daftar ini cukup
disimpan di memori proses. Aplikasi membuka koneksi saat berada di depan layar dan menutupnya saat ke latar belakang,
sehingga pengguna yang terhubung dianggap sedang membuka aplikasi; yang tidak terhubung dikirimi notifikasi FCM.

Peristiwa yang dikirim berupa JSON kecil, misalnya {"jenis": "pesan_baru", "id_tiket": 3}. Isi pesan tidak ikut
dikirim; aplikasi mengambil data terbaru lewat REST API dengan token miliknya, sehingga aturan akses tetap satu.
"""
import json
import logging
import threading

_kunci = threading.Lock()
_koneksi = {}  # id_pengguna -> set(ws)
_log = logging.getLogger(__name__)


def daftar(id_pengguna, ws):
    with _kunci:
        _koneksi.setdefault(id_pengguna, set()).add(ws)


def lepas(id_pengguna, ws):
    with _kunci:
        kumpulan = _koneksi.get(id_pengguna)
        if kumpulan:
            kumpulan.discard(ws)
            if not kumpulan:
                _koneksi.pop(id_pengguna, None)


def terhubung(id_pengguna):
    with _kunci:
        return bool(_koneksi.get(id_pengguna))


def kirim(id_penerima, peristiwa):
    """Kirim peristiwa ke semua koneksi milik penerima. Mengembalikan himpunan id yang menerimanya."""
    teks = json.dumps(peristiwa)
    sampai = set()
    for i in set(id_penerima):
        with _kunci:
            daftar_ws = list(_koneksi.get(i, ()))
        for ws in daftar_ws:
            try:
                ws.send(teks)
                sampai.add(i)
            except Exception as e:  # koneksi putus di tengah jalan: buang dari daftar
                _log.info('WebSocket pengguna %s terputus: %s', i, e)
                lepas(i, ws)
    return sampai


def kosongkan():
    """Dipakai pengujian."""
    with _kunci:
        _koneksi.clear()
