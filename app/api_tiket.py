"""Layanan pelanggan dengan tiket, lonceng notifikasi, token perangkat FCM, dan WebSocket (P2.12).

Tiket (petugas membuat, admin membalas; obrolan dua arah):
- GET    /api/tiket?status=&halaman=          petugas: tiketnya sendiri; admin: semua tiket
- POST   /api/tiket                           petugas: {kategori, judul, isi}
- GET    /api/tiket/<id>                      tiket dan pesannya; pesan dari pihak lain ditandai dilihat
- POST   /api/tiket/<id>/pesan                {isi}
- PUT    /api/tiket/<id>/pesan/<id_pesan>     {isi}; hanya pesan sendiri yang belum dilihat penerima
- DELETE /api/tiket/<id>/pesan/<id_pesan>     tarik pesan; aturan sama dengan ubah
- PUT    /api/tiket/<id>/status               admin: {status} baru, diproses, atau selesai

Lonceng: GET /api/notifikasi, GET /api/notifikasi/jumlah, POST /api/notifikasi/<id>/baca, POST /api/notifikasi/baca-semua
Perangkat: POST dan DELETE /api/perangkat {token}
WebSocket: /api/ws dengan header Authorization: Bearer <token>. Pesan "ping" dijawab "pong".

Pihak dalam tiket: pembuat (petugas) dan admin. Pesan petugas dianggap dilihat saat admin mana pun membuka tiket,
dan pesan admin dianggap dilihat saat pembuat membukanya.
"""
import json
import math
from datetime import datetime

from flask import Blueprint, current_app, g, jsonify, request
from simple_websocket import ConnectionClosed

from .auth import galat, pengguna_dari_token, wajib_masuk
from .ekstensi import db, sock
from .layanan import notifikasi, realtime
from .models import KATEGORI_TIKET, STATUS_TIKET, KELOMPOK_NOTIFIKASI, Notifikasi, PerangkatFcm, PesanTiket, Tiket

bp = Blueprint('tiket', __name__, url_prefix='/api')

LABEL_KATEGORI = {'saran': 'Saran', 'kritik': 'Kritik', 'bug': 'Laporan bug', 'lainnya': 'Lainnya'}
LABEL_STATUS = {'baru': 'Baru', 'diproses': 'Diproses', 'selesai': 'Selesai'}
PER_HALAMAN = 20


def _data():
    return request.get_json(silent=True) or {}


def _waktu(w):
    return w.isoformat(timespec='seconds') if w else None


def _sisi(t, id_pengguna):
    return 'pembuat' if id_pengguna == t.id_pembuat else 'admin'


def _peserta(t):
    """Semua penerima peristiwa realtime tiket: pembuat dan admin aktif."""
    return [t.id_pembuat, *notifikasi.admin_aktif()]


def _pratinjau(isi, n=90):
    isi = ' '.join(isi.split())
    return isi if len(isi) <= n else isi[:n - 1].rstrip() + '…'


def _pesan_dict(t, m, saya):
    milik = m.id_pengirim == saya.id_pengguna
    return {'id_pesan': m.id_pesan, 'isi': '' if m.ditarik_pada else m.isi, 'ditarik': m.ditarik_pada is not None,
            'diubah': m.diubah_pada is not None, 'dikirim_pada': _waktu(m.dikirim_pada),
            'diubah_pada': _waktu(m.diubah_pada), 'dilihat_pada': _waktu(m.dilihat_pada), 'milik_saya': milik,
            'dapat_diubah': milik and m.dilihat_pada is None and m.ditarik_pada is None and t.status != 'selesai',
            'pengirim': {'id_pengguna': m.pengirim.id_pengguna, 'nama': m.pengirim.nama, 'peran': m.pengirim.peran,
                         'sisi': _sisi(t, m.id_pengirim)}}


def _belum_dibaca(t, saya):
    sisi = _sisi(t, saya.id_pengguna)
    return sum(1 for m in t.pesan if m.dilihat_pada is None and m.ditarik_pada is None and _sisi(t, m.id_pengirim) != sisi)


def _tiket_dict(t, saya):
    terakhir = next((m for m in reversed(t.pesan) if m.ditarik_pada is None), None)
    return {'id_tiket': t.id_tiket, 'kategori': t.kategori, 'judul': t.judul, 'status': t.status,
            'dibuat_pada': _waktu(t.dibuat_pada), 'diperbarui_pada': _waktu(t.diperbarui_pada),
            'pembuat': {'id_pengguna': t.pembuat.id_pengguna, 'nama': t.pembuat.nama},
            'pesan_terakhir': None if terakhir is None else {
                'isi': _pratinjau(terakhir.isi), 'dari_saya': terakhir.id_pengirim == saya.id_pengguna,
                'dikirim_pada': _waktu(terakhir.dikirim_pada)},
            'belum_dibaca': _belum_dibaca(t, saya)}


def _tiket(id_tiket):
    """Tiket yang boleh dibuka pengguna ini, atau None. Petugas hanya tiketnya sendiri."""
    t = db.session.get(Tiket, id_tiket)
    if t is None or (g.pengguna.peran != 'admin' and t.id_pembuat != g.pengguna.id_pengguna):
        return None
    return t


def _isi_pesan(data):
    isi = str(data.get('isi') or '').strip()
    if not isi:
        return None, 'Pesan wajib diisi.'
    if len(isi) > current_app.config['PESAN_MAKS']:
        return None, 'Pesan paling banyak %d karakter.' % current_app.config['PESAN_MAKS']
    return isi, None


def _siarkan(t, jenis, **lain):
    realtime.kirim(_peserta(t), {'jenis': jenis, 'id_tiket': t.id_tiket, **lain})


# ---------- tiket ----------

@bp.get('/tiket')
@wajib_masuk()
def daftar_tiket():
    status = request.args.get('status', '')
    if status not in ('', *STATUS_TIKET):
        return galat('Status harus baru, diproses, selesai, atau kosong untuk semua.', 400)
    halaman = request.args.get('halaman', '1')
    if not halaman.isdigit() or int(halaman) < 1:
        return galat('Halaman berupa bilangan bulat mulai 1.', 400)
    dasar = Tiket.query
    if g.pengguna.peran != 'admin':
        dasar = dasar.filter(Tiket.id_pembuat == g.pengguna.id_pengguna)
    jumlah = {s: dasar.filter(Tiket.status == s).count() for s in STATUS_TIKET}
    kueri = dasar.filter(Tiket.status == status) if status else dasar
    total = kueri.count()
    total_halaman = max(1, math.ceil(total / PER_HALAMAN))
    halaman = min(int(halaman), total_halaman)
    isi = kueri.order_by(Tiket.diperbarui_pada.desc(), Tiket.id_tiket.desc()) \
        .offset((halaman - 1) * PER_HALAMAN).limit(PER_HALAMAN).all()
    return jsonify({'data': [_tiket_dict(t, g.pengguna) for t in isi], 'halaman': halaman, 'total': total,
                    'total_halaman': total_halaman, 'jumlah_status': {'semua': sum(jumlah.values()), **jumlah}})


@bp.post('/tiket')
@wajib_masuk('petugas')
def buat_tiket():
    data = _data()
    kategori = data.get('kategori')
    if kategori not in KATEGORI_TIKET:
        return galat('Pilih kategori: saran, kritik, laporan bug, atau lainnya.', 400)
    judul = ' '.join(str(data.get('judul') or '').split())
    if not 3 <= len(judul) <= 100:
        return galat('Judul tiket 3 sampai 100 karakter.', 400)
    isi, pesan = _isi_pesan(data)
    if pesan:
        return galat(pesan, 400)
    kini = datetime.now()
    t = Tiket(id_pembuat=g.pengguna.id_pengguna, kategori=kategori, judul=judul, status='baru', dibuat_pada=kini,
              diperbarui_pada=kini)
    db.session.add(t)
    db.session.add(PesanTiket(tiket=t, id_pengirim=g.pengguna.id_pengguna, isi=isi, dikirim_pada=kini))
    db.session.flush()
    daftar = notifikasi.buat(notifikasi.admin_aktif(), 'tindakan', 'tiket_baru', 'Tiket baru: %s' % judul,
                             '%s, %s: %s' % (g.pengguna.nama, LABEL_KATEGORI[kategori].lower(), _pratinjau(isi)),
                             {'tiket': t.id_tiket})
    db.session.commit()
    notifikasi.sebarkan(daftar)
    _siarkan(t, 'tiket')
    return jsonify(_tiket_dict(t, g.pengguna)), 201


@bp.get('/tiket/<int:id_tiket>')
@wajib_masuk()
def lihat_tiket(id_tiket):
    t = _tiket(id_tiket)
    if t is None:
        return galat('Tiket tidak ditemukan.', 404)
    sisi = _sisi(t, g.pengguna.id_pengguna)
    kini = datetime.now()
    dilihat = [m for m in t.pesan if m.dilihat_pada is None and m.ditarik_pada is None and _sisi(t, m.id_pengirim) != sisi]
    for m in dilihat:
        m.dilihat_pada = kini
    # Notifikasi tiket ini di lonceng pembuka ikut terbaca.
    # Tautan berbentuk {"tiket": 5} atau {"tiket": 5, "pesan": 9}; pola dibuat persis agar tiket 50 tidak ikut.
    (Notifikasi.query.filter(Notifikasi.id_pengguna == g.pengguna.id_pengguna, Notifikasi.dibaca_pada.is_(None),
                             db.or_(Notifikasi.tautan == json.dumps({'tiket': t.id_tiket}),
                                    Notifikasi.tautan.like('{"tiket": %d, %%' % t.id_tiket)))
     .update({'dibaca_pada': kini}, synchronize_session=False))
    db.session.commit()
    if dilihat:
        _siarkan(t, 'pesan_dilihat')
    return jsonify({'tiket': _tiket_dict(t, g.pengguna), 'pesan': [_pesan_dict(t, m, g.pengguna) for m in t.pesan],
                    'sisi_saya': sisi})


@bp.post('/tiket/<int:id_tiket>/pesan')
@wajib_masuk()
def kirim_pesan(id_tiket):
    t = _tiket(id_tiket)
    if t is None:
        return galat('Tiket tidak ditemukan.', 404)
    if t.status == 'selesai':
        return galat('Tiket sudah selesai. Buat tiket baru untuk hal lain.', 409)
    isi, pesan = _isi_pesan(_data())
    if pesan:
        return galat(pesan, 400)
    kini = datetime.now()
    m = PesanTiket(tiket=t, id_pengirim=g.pengguna.id_pengguna, isi=isi, dikirim_pada=kini)
    db.session.add(m)
    t.diperbarui_pada = kini
    status_berubah = False
    if g.pengguna.peran == 'admin' and t.status == 'baru':
        t.status = 'diproses'           # balasan pertama admin berarti tiket mulai diproses
        status_berubah = True
    db.session.flush()
    tautan = {'tiket': t.id_tiket, 'pesan': m.id_pesan}
    if _sisi(t, g.pengguna.id_pengguna) == 'pembuat':
        daftar = notifikasi.buat(notifikasi.admin_aktif(), 'tindakan', 'pesan_tiket', 'Pesan baru: %s' % t.judul,
                                 '%s: %s' % (g.pengguna.nama, _pratinjau(isi)), tautan)
    else:
        daftar = notifikasi.buat([t.id_pembuat], 'informasi', 'pesan_tiket', 'Balasan admin: %s' % t.judul,
                                 '%s: %s' % (g.pengguna.nama, _pratinjau(isi)), tautan)
    db.session.commit()
    notifikasi.sebarkan(daftar)
    _siarkan(t, 'pesan_baru', id_pesan=m.id_pesan)
    if status_berubah:
        _siarkan(t, 'status_tiket', status=t.status)
    return jsonify(_pesan_dict(t, m, g.pengguna)), 201


def _pesan_milik(id_tiket, id_pesan):
    t = _tiket(id_tiket)
    if t is None:
        return None, None, galat('Tiket tidak ditemukan.', 404)
    m = db.session.get(PesanTiket, id_pesan)
    if m is None or m.id_tiket != t.id_tiket:
        return None, None, galat('Pesan tidak ditemukan.', 404)
    if m.id_pengirim != g.pengguna.id_pengguna:
        return None, None, galat('Hanya pengirim yang dapat mengubah atau menarik pesan.', 403)
    if m.ditarik_pada is not None:
        return None, None, galat('Pesan sudah ditarik.', 409)
    if m.dilihat_pada is not None:
        return None, None, galat('Pesan sudah dilihat penerima, sehingga tidak dapat diubah atau ditarik.', 409)
    if t.status == 'selesai':
        return None, None, galat('Tiket sudah selesai.', 409)
    return t, m, None


def _hapus_notifikasi_pesan(t, m):
    """Notifikasi pesan yang belum dibaca penerima ikut dihapus saat pesan diubah atau ditarik."""
    (Notifikasi.query.filter(Notifikasi.dibaca_pada.is_(None),
                             Notifikasi.tautan == json.dumps({'tiket': t.id_tiket, 'pesan': m.id_pesan}))
     .delete(synchronize_session=False))


@bp.put('/tiket/<int:id_tiket>/pesan/<int:id_pesan>')
@wajib_masuk()
def ubah_pesan(id_tiket, id_pesan):
    t, m, salah = _pesan_milik(id_tiket, id_pesan)
    if salah:
        return salah
    isi, pesan = _isi_pesan(_data())
    if pesan:
        return galat(pesan, 400)
    # Pemeriksaan "belum dilihat" diulang di dalam UPDATE, sehingga pesan yang dilihat tepat sebelumnya tidak berubah.
    berubah = (PesanTiket.query.filter(PesanTiket.id_pesan == m.id_pesan, PesanTiket.dilihat_pada.is_(None),
                                       PesanTiket.ditarik_pada.is_(None))
               .update({'isi': isi, 'diubah_pada': datetime.now()}, synchronize_session=False))
    if berubah != 1:
        db.session.rollback()
        return galat('Pesan sudah dilihat penerima, sehingga tidak dapat diubah atau ditarik.', 409)
    db.session.commit()
    db.session.refresh(m)
    _siarkan(t, 'pesan_diubah', id_pesan=m.id_pesan)
    return jsonify(_pesan_dict(t, m, g.pengguna))


@bp.delete('/tiket/<int:id_tiket>/pesan/<int:id_pesan>')
@wajib_masuk()
def tarik_pesan(id_tiket, id_pesan):
    t, m, salah = _pesan_milik(id_tiket, id_pesan)
    if salah:
        return salah
    berubah = (PesanTiket.query.filter(PesanTiket.id_pesan == m.id_pesan, PesanTiket.dilihat_pada.is_(None),
                                       PesanTiket.ditarik_pada.is_(None))
               .update({'isi': '', 'ditarik_pada': datetime.now()}, synchronize_session=False))
    if berubah != 1:
        db.session.rollback()
        return galat('Pesan sudah dilihat penerima, sehingga tidak dapat diubah atau ditarik.', 409)
    _hapus_notifikasi_pesan(t, m)
    db.session.commit()
    db.session.refresh(m)
    _siarkan(t, 'pesan_ditarik', id_pesan=m.id_pesan)
    realtime.kirim(_peserta(t), {'jenis': 'notifikasi'})
    return jsonify(_pesan_dict(t, m, g.pengguna))


@bp.put('/tiket/<int:id_tiket>/status')
@wajib_masuk('admin')
def ubah_status(id_tiket):
    t = _tiket(id_tiket)
    if t is None:
        return galat('Tiket tidak ditemukan.', 404)
    status = _data().get('status')
    if status not in STATUS_TIKET:
        return galat('Status harus baru, diproses, atau selesai.', 400)
    if status == t.status:
        return jsonify(_tiket_dict(t, g.pengguna))
    t.status = status
    t.diperbarui_pada = datetime.now()
    daftar = notifikasi.buat([t.id_pembuat], 'informasi', 'status_tiket',
                             'Tiket %s: %s' % (LABEL_STATUS[status].lower(), t.judul),
                             'Status tiket diubah %s menjadi %s.' % (g.pengguna.nama, LABEL_STATUS[status]),
                             {'tiket': t.id_tiket})
    db.session.commit()
    notifikasi.sebarkan(daftar)
    _siarkan(t, 'status_tiket', status=status)
    return jsonify(_tiket_dict(t, g.pengguna))


# ---------- lonceng notifikasi ----------

def _jumlah_belum_dibaca(id_pengguna):
    hasil = {k: Notifikasi.query.filter_by(id_pengguna=id_pengguna, kelompok=k, dibaca_pada=None).count()
             for k in KELOMPOK_NOTIFIKASI}
    # Tiket milik pengguna yang sedang diproses admin (sesi obrolan berjalan): titik merah pada tombol Butuh Bantuan.
    aktif = Tiket.query.filter_by(id_pembuat=id_pengguna, status='diproses').count()
    return {**hasil, 'total': sum(hasil.values()), 'tiket_aktif': aktif}


@bp.get('/notifikasi')
@wajib_masuk()
def daftar_notifikasi():
    kelompok = request.args.get('kelompok', '')
    if kelompok not in ('', *KELOMPOK_NOTIFIKASI):
        return galat('Kelompok harus tindakan, informasi, atau kosong untuk semua.', 400)
    kueri = Notifikasi.query.filter_by(id_pengguna=g.pengguna.id_pengguna)
    if kelompok:
        kueri = kueri.filter_by(kelompok=kelompok)
    isi = kueri.order_by(Notifikasi.dibuat_pada.desc(), Notifikasi.id_notifikasi.desc()).limit(100).all()
    return jsonify({'data': [notifikasi.ke_dict(n) for n in isi],
                    'belum_dibaca': _jumlah_belum_dibaca(g.pengguna.id_pengguna)})


@bp.get('/notifikasi/jumlah')
@wajib_masuk()
def jumlah_notifikasi():
    return jsonify(_jumlah_belum_dibaca(g.pengguna.id_pengguna))


@bp.post('/notifikasi/<int:id_notifikasi>/baca')
@wajib_masuk()
def baca_notifikasi(id_notifikasi):
    n = db.session.get(Notifikasi, id_notifikasi)
    if n is None or n.id_pengguna != g.pengguna.id_pengguna:
        return galat('Notifikasi tidak ditemukan.', 404)
    if n.dibaca_pada is None:
        n.dibaca_pada = datetime.now()
        db.session.commit()
    return jsonify({**notifikasi.ke_dict(n), 'belum_dibaca': _jumlah_belum_dibaca(g.pengguna.id_pengguna)})


@bp.post('/notifikasi/baca-semua')
@wajib_masuk()
def baca_semua_notifikasi():
    kelompok = _data().get('kelompok', '')
    if kelompok not in ('', *KELOMPOK_NOTIFIKASI):
        return galat('Kelompok harus tindakan, informasi, atau kosong untuk semua.', 400)
    kueri = Notifikasi.query.filter_by(id_pengguna=g.pengguna.id_pengguna, dibaca_pada=None)
    if kelompok:
        kueri = kueri.filter_by(kelompok=kelompok)
    n = kueri.update({'dibaca_pada': datetime.now()}, synchronize_session=False)
    db.session.commit()
    return jsonify({'ditandai': n, 'belum_dibaca': _jumlah_belum_dibaca(g.pengguna.id_pengguna)})


# ---------- token perangkat FCM ----------

def _token_fcm():
    token = str(_data().get('token') or '').strip()
    return token if 20 <= len(token) <= 255 else None


@bp.post('/perangkat')
@wajib_masuk()
def daftar_perangkat():
    token = _token_fcm()
    if token is None:
        return galat('Token perangkat tidak valid.', 400)
    # Satu token hanya milik satu akun: bila ponsel dipakai akun lain, token berpindah ke akun yang masuk sekarang.
    p = PerangkatFcm.query.filter_by(token=token).first() or PerangkatFcm(token=token)
    p.id_pengguna = g.pengguna.id_pengguna
    p.diperbarui_pada = datetime.now()
    db.session.add(p)
    db.session.commit()
    return jsonify({'terdaftar': True})


@bp.delete('/perangkat')
@wajib_masuk()
def hapus_perangkat():
    token = _token_fcm()
    if token is None:
        return galat('Token perangkat tidak valid.', 400)
    n = PerangkatFcm.query.filter_by(token=token, id_pengguna=g.pengguna.id_pengguna).delete()
    db.session.commit()
    return jsonify({'dihapus': n})


# ---------- WebSocket ----------

@sock.route('/api/ws')
def websocket(ws):
    kepala = request.headers.get('Authorization', '')
    pengguna, pesan = pengguna_dari_token(kepala[7:]) if kepala.startswith('Bearer ') else (None, 'Token tidak ada.')
    if pengguna is None:
        ws.send(json.dumps({'jenis': 'galat', 'pesan': pesan}))
        ws.close(reason=1008, message=pesan[:100])
        return
    id_pengguna = pengguna.id_pengguna
    db.session.remove()            # koneksi basis data tidak ditahan selama WebSocket terbuka
    realtime.daftar(id_pengguna, ws)
    try:
        ws.send(json.dumps({'jenis': 'terhubung'}))
        while True:
            masuk = ws.receive(timeout=60)
            if masuk == 'ping':
                ws.send('pong')
    except ConnectionClosed:
        pass
    finally:
        realtime.lepas(id_pengguna, ws)
