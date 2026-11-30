"""Issue pegawai dan pesan admin (permintaan penulis, 30 November 2026).

Issue pegawai: setiap tiket layanan pelanggan juga tampil sebagai issue yang dapat dibaca dan dikomentari seluruh
pegawai. Yang tampil hanya judul, kategori, status, pembuat, dan pesan pertama; obrolan tiket tetap pribadi.
- GET    /api/issue?cari=&kategori=&halaman=      daftar issue, terbaru dahulu; cari pada judul dan isi
- GET    /api/issue/<id>                          issue beserta komentar dan balasannya
- POST   /api/issue/<id>/komentar                 {isi, id_induk?}; id_induk = komentar yang dibalas (satu tingkat)
- DELETE /api/issue/<id>/komentar/<id_komentar>   hapus komentar sendiri

Pesan admin: pemberitahuan ke seluruh petugas aktif, atau pesan ke satu petugas. Penerima dapat membalas, dan
percakapan balasan disimpan per petugas.
- POST   /api/pesan-admin                          admin: {jenis: pemberitahuan|pesan, judul, isi, id_penerima?}
- GET    /api/pesan-admin                          petugas: pesan yang diterima; admin: pesan yang dikirim
- GET    /api/pesan-admin/<id>?petugas=<id>        petugas: pesan dan percakapannya (ditandai dibaca);
                                                   admin: daftar penerima, atau percakapan satu petugas bila
                                                   parameter petugas diberikan
- POST   /api/pesan-admin/<id>/balasan             {isi, id_petugas (admin)}
- PUT    /api/pesan-admin/<id>/balasan/<id_balasan> {isi}  ubah balasan sendiri, kapan saja
- DELETE /api/pesan-admin/<id>/balasan/<id_balasan>         hapus balasan sendiri, kapan saja
"""
import json
import math
from datetime import datetime

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import or_

from .auth import galat, wajib_masuk
from .ekstensi import db
from .layanan import notifikasi, realtime
from .models import (JENIS_PESAN_ADMIN, KATEGORI_TIKET, BalasanPesanAdmin, KomentarIssue, Notifikasi,
                     PenerimaPesanAdmin, Pengguna, PesanAdmin, PesanTiket, Tiket)

bp = Blueprint('komunikasi', __name__, url_prefix='/api')
PER_HALAMAN = 20
LABEL_KATEGORI = {'saran': 'Saran', 'kritik': 'Kritik', 'bug': 'Laporan bug', 'lainnya': 'Lainnya'}


def _data():
    return request.get_json(silent=True) or {}


def _waktu(w):
    return w.isoformat(timespec='seconds') if w else None


def _pratinjau(isi, n=90):
    isi = ' '.join(isi.split())
    return isi if len(isi) <= n else isi[:n - 1].rstrip() + '…'


def _isi(data, nama='Komentar'):
    isi = str(data.get('isi') or '').strip()
    if not isi:
        return None, '%s wajib diisi.' % nama
    if len(isi) > current_app.config['PESAN_MAKS']:
        return None, '%s paling banyak %d karakter.' % (nama, current_app.config['PESAN_MAKS'])
    return isi, None


def _orang(p):
    return {'id_pengguna': p.id_pengguna, 'nama': p.nama, 'peran': p.peran}


# ---------- issue pegawai ----------

def _pesan_pertama(t):
    return next((m for m in t.pesan if m.ditarik_pada is None), None)


def _jumlah_komentar(id_tiket):
    return KomentarIssue.query.filter_by(id_tiket=id_tiket, dihapus_pada=None).count()


def _issue_dict(t, lengkap=False):
    pertama = _pesan_pertama(t)
    isi = pertama.isi if pertama else ''
    return {'id_tiket': t.id_tiket, 'judul': t.judul, 'kategori': t.kategori, 'status': t.status,
            'dibuat_pada': _waktu(t.dibuat_pada), 'pembuat': _orang(t.pembuat),
            'milik_saya': t.id_pembuat == g.pengguna.id_pengguna,
            'isi': isi if lengkap else _pratinjau(isi, 140), 'jumlah_komentar': _jumlah_komentar(t.id_tiket)}


def _komentar_dict(k):
    dihapus = k.dihapus_pada is not None
    return {'id_komentar': k.id_komentar, 'id_induk': k.id_induk, 'isi': '' if dihapus else k.isi,
            'dihapus': dihapus, 'dibuat_pada': _waktu(k.dibuat_pada), 'pengirim': _orang(k.pengirim),
            'milik_saya': k.id_pengirim == g.pengguna.id_pengguna,
            'dapat_dihapus': not dihapus and k.id_pengirim == g.pengguna.id_pengguna}


@bp.get('/issue')
@wajib_masuk()
def daftar_issue():
    kategori = request.args.get('kategori', '')
    if kategori not in ('', *KATEGORI_TIKET):
        return galat('Kategori harus saran, kritik, bug, lainnya, atau kosong untuk semua.', 400)
    halaman = request.args.get('halaman', '1')
    if not halaman.isdigit() or int(halaman) < 1:
        return galat('Halaman berupa bilangan bulat mulai 1.', 400)
    cari = ' '.join(str(request.args.get('cari') or '').split())[:100]
    kueri = Tiket.query
    if cari:
        pola = '%' + cari.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        ada_isi = PesanTiket.query.filter(PesanTiket.id_tiket == Tiket.id_tiket,
                                          PesanTiket.isi.ilike(pola, escape='\\')).exists()
        kueri = kueri.filter(or_(Tiket.judul.ilike(pola, escape='\\'), ada_isi))
    jumlah = {k: kueri.filter(Tiket.kategori == k).count() for k in KATEGORI_TIKET}
    if kategori:
        kueri = kueri.filter(Tiket.kategori == kategori)
    total = kueri.count()
    total_halaman = max(1, math.ceil(total / PER_HALAMAN))
    halaman = min(int(halaman), total_halaman)
    isi = kueri.order_by(Tiket.dibuat_pada.desc(), Tiket.id_tiket.desc()) \
        .offset((halaman - 1) * PER_HALAMAN).limit(PER_HALAMAN).all()
    return jsonify({'data': [_issue_dict(t) for t in isi], 'halaman': halaman, 'total': total,
                    'total_halaman': total_halaman, 'jumlah_kategori': {'semua': sum(jumlah.values()), **jumlah}})


@bp.get('/issue/<int:id_tiket>')
@wajib_masuk()
def lihat_issue(id_tiket):
    t = db.session.get(Tiket, id_tiket)
    if t is None:
        return galat('Issue tidak ditemukan.', 404)
    semua = KomentarIssue.query.filter_by(id_tiket=id_tiket).order_by(KomentarIssue.id_komentar).all()
    balasan = {}
    for k in semua:
        if k.id_induk:
            balasan.setdefault(k.id_induk, []).append(k)
    komentar = []
    for k in semua:
        if k.id_induk:
            continue
        anak = [_komentar_dict(b) for b in balasan.get(k.id_komentar, []) if b.dihapus_pada is None]
        # komentar yang dihapus hanya tetap tampil bila masih memiliki balasan
        if k.dihapus_pada is not None and not anak:
            continue
        komentar.append({**_komentar_dict(k), 'balasan': anak})
    return jsonify({'issue': _issue_dict(t, lengkap=True), 'komentar': komentar})


@bp.post('/issue/<int:id_tiket>/komentar')
@wajib_masuk()
def buat_komentar(id_tiket):
    t = db.session.get(Tiket, id_tiket)
    if t is None:
        return galat('Issue tidak ditemukan.', 404)
    data = _data()
    isi, pesan = _isi(data)
    if pesan:
        return galat(pesan, 400)
    induk = None
    if data.get('id_induk') is not None:
        induk = db.session.get(KomentarIssue, data.get('id_induk')) if str(data.get('id_induk')).isdigit() else None
        if induk is None or induk.id_tiket != id_tiket or induk.dihapus_pada is not None:
            return galat('Komentar yang dibalas tidak ditemukan.', 404)
        if induk.id_induk:   # balasan atas balasan tetap masuk ke komentar utamanya (satu tingkat)
            induk = db.session.get(KomentarIssue, induk.id_induk)
    k = KomentarIssue(id_tiket=id_tiket, id_induk=induk.id_komentar if induk else None,
                      id_pengirim=g.pengguna.id_pengguna, isi=isi, dibuat_pada=datetime.now())
    db.session.add(k)
    db.session.flush()
    saya = g.pengguna.id_pengguna
    tautan = {'issue': id_tiket, 'komentar': k.id_komentar}
    daftar = []
    if t.id_pembuat != saya:
        daftar += notifikasi.buat([t.id_pembuat], 'informasi', 'komentar_issue', 'Komentar baru: %s' % t.judul,
                                  '%s: %s' % (g.pengguna.nama, _pratinjau(isi)), tautan)
    if induk and induk.id_pengirim not in (saya, t.id_pembuat):
        daftar += notifikasi.buat([induk.id_pengirim], 'informasi', 'balasan_komentar',
                                  'Balasan komentar: %s' % t.judul, '%s: %s' % (g.pengguna.nama, _pratinjau(isi)),
                                  tautan)
    db.session.commit()
    notifikasi.sebarkan(daftar)
    return jsonify(_komentar_dict(k)), 201


@bp.delete('/issue/<int:id_tiket>/komentar/<int:id_komentar>')
@wajib_masuk()
def hapus_komentar(id_tiket, id_komentar):
    k = db.session.get(KomentarIssue, id_komentar)
    if k is None or k.id_tiket != id_tiket or k.dihapus_pada is not None:
        return galat('Komentar tidak ditemukan.', 404)
    if k.id_pengirim != g.pengguna.id_pengguna:
        return galat('Hanya pengirim yang dapat menghapus komentar ini.', 403)
    k.dihapus_pada = datetime.now()
    db.session.commit()
    return jsonify({'pesan': 'Komentar dihapus.'})


# ---------- pesan admin ----------

def _balasan_dict(b):
    milik = b.id_pengirim == g.pengguna.id_pengguna
    dihapus = b.dihapus_pada is not None
    return {'id_balasan': b.id_balasan, 'isi': '' if dihapus else b.isi, 'dikirim_pada': _waktu(b.dikirim_pada),
            'diubah': b.diubah_pada is not None, 'diubah_pada': _waktu(b.diubah_pada), 'dihapus': dihapus,
            'pengirim': _orang(b.pengirim), 'milik_saya': milik, 'dapat_diubah': milik and not dihapus}


def _percakapan(id_pesan, id_petugas):
    return BalasanPesanAdmin.query.filter_by(id_pesan_admin=id_pesan, id_petugas=id_petugas) \
        .order_by(BalasanPesanAdmin.id_balasan).all()


def _aktif(balasan):
    return [b for b in balasan if b.dihapus_pada is None]


def _tautan_balasan(b):
    """Tautan notifikasi satu balasan. Balasan admin menuju petugas; balasan petugas menuju percakapan di sisi admin."""
    if b.id_pengirim != b.id_petugas:
        return {'pesan_admin': b.id_pesan_admin, 'balasan': b.id_balasan}
    return {'pesan_admin': b.id_pesan_admin, 'petugas': b.id_petugas, 'balasan': b.id_balasan}


def _notifikasi_belum_dibaca(b):
    return Notifikasi.query.filter(Notifikasi.dibaca_pada.is_(None),
                                   Notifikasi.tautan == json.dumps(_tautan_balasan(b)))


def _pesan_dict(p, penerima=None):
    d = {'id_pesan_admin': p.id_pesan_admin, 'jenis': p.jenis, 'judul': p.judul, 'isi': p.isi,
         'dibuat_pada': _waktu(p.dibuat_pada), 'pengirim': _orang(p.pengirim)}
    if penerima is not None:   # sisi petugas
        balasan = _percakapan(p.id_pesan_admin, penerima.id_penerima)
        d.update({'dibaca': penerima.dibaca_pada is not None, 'jumlah_balasan': len(_aktif(balasan)),
                  'diperbarui_pada': _waktu(penerima.diperbarui_pada)})
    else:   # sisi admin
        d.update({'jumlah_penerima': len(p.penerima),
                  'jumlah_balasan': BalasanPesanAdmin.query.filter_by(id_pesan_admin=p.id_pesan_admin,
                                                                      dihapus_pada=None).count(),
                  'penerima': [_orang(x.pengguna) for x in p.penerima] if p.jenis == 'pesan' else []})
    return d


@bp.post('/pesan-admin')
@wajib_masuk('admin')
def kirim_pesan_admin():
    data = _data()
    jenis = data.get('jenis')
    if jenis not in JENIS_PESAN_ADMIN:
        return galat('Jenis harus pemberitahuan atau pesan.', 400)
    judul = ' '.join(str(data.get('judul') or '').split())
    if not judul:
        return galat('Judul wajib diisi.', 400)
    if len(judul) > 120:
        return galat('Judul paling banyak 120 karakter.', 400)
    isi, pesan = _isi(data, 'Isi pesan')
    if pesan:
        return galat(pesan, 400)
    if jenis == 'pemberitahuan':
        penerima = notifikasi.petugas_aktif()
        if not penerima:
            return galat('Belum ada petugas aktif yang dapat menerima pemberitahuan.', 409)
    else:
        p = db.session.get(Pengguna, data.get('id_penerima')) if str(data.get('id_penerima') or '').isdigit() else None
        if p is None or p.peran != 'petugas' or not p.boleh_masuk:
            return galat('Pilih petugas aktif sebagai penerima pesan.', 400)
        penerima = [p.id_pengguna]
    kini = datetime.now()
    pa = PesanAdmin(id_pengirim=g.pengguna.id_pengguna, jenis=jenis, judul=judul, isi=isi, dibuat_pada=kini)
    db.session.add(pa)
    db.session.flush()
    for i in penerima:
        db.session.add(PenerimaPesanAdmin(id_pesan_admin=pa.id_pesan_admin, id_penerima=i, diperbarui_pada=kini))
    awalan = 'Pemberitahuan' if jenis == 'pemberitahuan' else 'Pesan dari admin'
    daftar = notifikasi.buat(penerima, 'tindakan' if jenis == 'pesan' else 'informasi', 'pesan_admin',
                             '%s: %s' % (awalan, judul), '%s: %s' % (g.pengguna.nama, _pratinjau(isi)),
                             {'pesan_admin': pa.id_pesan_admin})
    db.session.commit()
    notifikasi.sebarkan(daftar)
    return jsonify({**_pesan_dict(pa), 'pesan': '%s terkirim ke %d petugas.' % (awalan, len(penerima))}), 201


@bp.get('/pesan-admin')
@wajib_masuk()
def daftar_pesan_admin():
    if g.pengguna.peran == 'admin':
        semua = PesanAdmin.query.order_by(PesanAdmin.dibuat_pada.desc(), PesanAdmin.id_pesan_admin.desc()).all()
        return jsonify({'data': [_pesan_dict(p) for p in semua]})
    milik = PenerimaPesanAdmin.query.filter_by(id_penerima=g.pengguna.id_pengguna) \
        .order_by(PenerimaPesanAdmin.diperbarui_pada.desc(), PenerimaPesanAdmin.id_penerima_pesan.desc()).all()
    data = [_pesan_dict(x.pesan, x) for x in milik]
    return jsonify({'data': data, 'belum_dibaca': sum(1 for d in data if not d['dibaca'])})


@bp.get('/pesan-admin/<int:id_pesan>')
@wajib_masuk()
def lihat_pesan_admin(id_pesan):
    p = db.session.get(PesanAdmin, id_pesan)
    if p is None:
        return galat('Pesan tidak ditemukan.', 404)
    if g.pengguna.peran == 'admin':
        petugas = request.args.get('petugas', '')
        if petugas.isdigit():
            if not any(x.id_penerima == int(petugas) for x in p.penerima):
                return galat('Petugas ini bukan penerima pesan.', 404)
            orang = db.session.get(Pengguna, int(petugas))
            return jsonify({'pesan': _pesan_dict(p), 'petugas': _orang(orang),
                            'balasan': [_balasan_dict(b) for b in _percakapan(id_pesan, int(petugas))]})
        penerima = []
        for x in sorted(p.penerima, key=lambda x: x.diperbarui_pada, reverse=True):
            bal = _aktif(_percakapan(id_pesan, x.id_penerima))
            penerima.append({**_orang(x.pengguna), 'dibaca': x.dibaca_pada is not None, 'jumlah_balasan': len(bal),
                             'balasan_terakhir': _balasan_dict(bal[-1]) if bal else None})
        return jsonify({'pesan': _pesan_dict(p), 'penerima': penerima})
    x = PenerimaPesanAdmin.query.filter_by(id_pesan_admin=id_pesan, id_penerima=g.pengguna.id_pengguna).first()
    if x is None:
        return galat('Pesan tidak ditemukan.', 404)
    if x.dibaca_pada is None:
        x.dibaca_pada = datetime.now()
        db.session.commit()
    return jsonify({'pesan': _pesan_dict(p, x),
                    'balasan': [_balasan_dict(b) for b in _percakapan(id_pesan, g.pengguna.id_pengguna)]})


@bp.post('/pesan-admin/<int:id_pesan>/balasan')
@wajib_masuk()
def balas_pesan_admin(id_pesan):
    p = db.session.get(PesanAdmin, id_pesan)
    if p is None:
        return galat('Pesan tidak ditemukan.', 404)
    data = _data()
    isi, pesan = _isi(data, 'Balasan')
    if pesan:
        return galat(pesan, 400)
    admin = g.pengguna.peran == 'admin'
    id_petugas = int(data['id_petugas']) if admin and str(data.get('id_petugas') or '').isdigit() \
        else g.pengguna.id_pengguna
    x = PenerimaPesanAdmin.query.filter_by(id_pesan_admin=id_pesan, id_penerima=id_petugas).first()
    if x is None:
        return galat('Pilih petugas penerima pesan ini.' if admin else 'Pesan tidak ditemukan.', 400 if admin else 404)
    kini = datetime.now()
    b = BalasanPesanAdmin(id_pesan_admin=id_pesan, id_petugas=id_petugas, id_pengirim=g.pengguna.id_pengguna,
                          isi=isi, dikirim_pada=kini)
    db.session.add(b)
    x.diperbarui_pada = kini
    db.session.flush()
    if admin:
        daftar = notifikasi.buat([id_petugas], 'informasi', 'balasan_pesan_admin', 'Balasan admin: %s' % p.judul,
                                 '%s: %s' % (g.pengguna.nama, _pratinjau(isi)), _tautan_balasan(b))
    else:
        daftar = notifikasi.buat(notifikasi.admin_aktif(), 'tindakan', 'balasan_pesan_admin',
                                 'Balasan petugas: %s' % p.judul, '%s: %s' % (g.pengguna.nama, _pratinjau(isi)),
                                 _tautan_balasan(b))
    db.session.commit()
    notifikasi.sebarkan(daftar)
    return jsonify(_balasan_dict(b)), 201


def _balasan_milik(id_pesan, id_balasan):
    b = db.session.get(BalasanPesanAdmin, id_balasan)
    if b is None or b.id_pesan_admin != id_pesan:
        return None, galat('Balasan tidak ditemukan.', 404)
    if b.id_pengirim != g.pengguna.id_pengguna:
        return None, galat('Hanya pengirim yang dapat mengubah atau menghapus balasan.', 403)
    if b.dihapus_pada is not None:
        return None, galat('Balasan sudah dihapus.', 409)
    return b, None


def _kabari(b):
    """Lonceng pihak lain dimuat ulang setelah notifikasi balasan diubah atau dihapus."""
    tujuan = notifikasi.admin_aktif() if b.id_pengirim == b.id_petugas else [b.id_petugas]
    realtime.kirim(tujuan, {'jenis': 'notifikasi'})


@bp.put('/pesan-admin/<int:id_pesan>/balasan/<int:id_balasan>')
@wajib_masuk()
def ubah_balasan_pesan_admin(id_pesan, id_balasan):
    b, salah = _balasan_milik(id_pesan, id_balasan)
    if salah:
        return salah
    isi, pesan = _isi(_data(), 'Balasan')
    if pesan:
        return galat(pesan, 400)
    b.isi = isi
    b.diubah_pada = datetime.now()
    # Notifikasi yang belum dibaca ikut menampilkan isi terbaru.
    _notifikasi_belum_dibaca(b).update({'isi': ('%s: %s' % (g.pengguna.nama, _pratinjau(isi)))[:255]},
                                       synchronize_session=False)
    db.session.commit()
    _kabari(b)
    return jsonify(_balasan_dict(b))


@bp.delete('/pesan-admin/<int:id_pesan>/balasan/<int:id_balasan>')
@wajib_masuk()
def hapus_balasan_pesan_admin(id_pesan, id_balasan):
    b, salah = _balasan_milik(id_pesan, id_balasan)
    if salah:
        return salah
    b.dihapus_pada = datetime.now()
    _notifikasi_belum_dibaca(b).delete(synchronize_session=False)
    db.session.commit()
    _kabari(b)
    return jsonify({**_balasan_dict(b), 'pesan': 'Balasan dihapus.'})
