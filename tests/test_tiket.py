"""Uji layanan pelanggan T12 (P2.12): tiket, obrolan dua arah, ubah dan tarik pesan sebelum dilihat, status dilihat,
status tiket, lonceng notifikasi, token FCM, notifikasi otomatis, dan WebSocket. FCM memakai mode tiruan (conftest)."""
import json
import threading
import time

import pytest
from simple_websocket import Client, ConnectionClosed
from werkzeug.serving import make_server

from app.ekstensi import db
from app.layanan import fcm, realtime
from app.models import Notifikasi, PerangkatFcm, PesanTiket, Pengguna
from conftest import KATA_SANDI, token

TOKEN_HP = 'token-fcm-petugas-' + 'x' * 40
TOKEN_ADMIN = 'token-fcm-admin-' + 'y' * 40


class WsTiruan:
    def __init__(self):
        self.terima = []

    def send(self, teks):
        self.terima.append(json.loads(teks))


@pytest.fixture(autouse=True)
def bersih():
    fcm.TERKIRIM.clear()
    fcm.TOKEN_DITOLAK.clear()
    realtime.kosongkan()
    yield
    realtime.kosongkan()


def id_dari(app, username):
    with app.app_context():
        return Pengguna.query.filter_by(username=username).one().id_pengguna


def buat(klien, h, judul='Grafik tren tidak muncul', kategori='bug', isi='Grafik kosong setelah filter diubah.'):
    return klien.post('/api/tiket', headers=h, json={'kategori': kategori, 'judul': judul, 'isi': isi})


def notif(app, username, **f):
    with app.app_context():
        return [(n.kelompok, n.jenis, n.judul, json.loads(n.tautan) if n.tautan else None)
                for n in Notifikasi.query.filter_by(id_pengguna=id_dari(app, username), **f)
                .order_by(Notifikasi.id_notifikasi)]


# ---------- tiket ----------

def test_petugas_membuat_tiket_dan_admin_diberi_tahu(app, klien):
    hp, ha = token(klien, 'petugas'), token(klien, 'admin')
    klien.post('/api/perangkat', headers=ha, json={'token': TOKEN_ADMIN})
    for salah in ({'kategori': 'lain', 'judul': 'Judul cukup', 'isi': 'x'}, {'kategori': 'bug', 'judul': 'ab', 'isi': 'x'},
                  {'kategori': 'bug', 'judul': 'Judul cukup', 'isi': '  '},
                  {'kategori': 'bug', 'judul': 'Judul cukup', 'isi': 'x' * 2001}):
        assert klien.post('/api/tiket', headers=hp, json=salah).status_code == 400
    assert buat(klien, ha).status_code == 403                       # hanya petugas yang membuat tiket
    r = buat(klien, hp, judul='  Grafik   tren tidak muncul ')
    assert r.status_code == 201
    t = r.get_json()
    assert (t['judul'], t['status'], t['kategori']) == ('Grafik tren tidak muncul', 'baru', 'bug')
    assert t['pesan_terakhir']['dari_saya'] is True
    assert notif(app, 'admin') == [('tindakan', 'tiket_baru', 'Tiket baru: Grafik tren tidak muncul',
                                    {'tiket': t['id_tiket']})]
    # admin tidak sedang membuka aplikasi: notifikasi dikirim lewat FCM
    assert [(tk, j) for tk, j, _, _ in fcm.TERKIRIM] == [(TOKEN_ADMIN, 'Tiket baru: Grafik tren tidak muncul')]
    assert fcm.TERKIRIM[0][3]['jenis'] == 'tiket_baru'


def test_petugas_hanya_melihat_tiket_sendiri(app, klien):
    with app.app_context():
        db.session.add(Pengguna(nama='Petugas Lain', username='lain', kata_sandi=Pengguna.query.filter_by(
            username='petugas').one().kata_sandi, peran='petugas'))
        db.session.commit()
    hp, hl, ha = token(klien, 'petugas'), token(klien, 'lain'), token(klien, 'admin')
    t1 = buat(klien, hp, judul='Tiket pertama').get_json()['id_tiket']
    buat(klien, hl, judul='Tiket orang lain')
    assert [t['judul'] for t in klien.get('/api/tiket', headers=hp).get_json()['data']] == ['Tiket pertama']
    assert klien.get('/api/tiket/%d' % t1, headers=hl).status_code == 404
    assert klien.post('/api/tiket/%d/pesan' % t1, headers=hl, json={'isi': 'menyusup'}).status_code == 404
    semua = klien.get('/api/tiket', headers=ha).get_json()
    assert semua['total'] == 2 and semua['jumlah_status'] == {'semua': 2, 'baru': 2, 'diproses': 0, 'selesai': 0}
    assert semua['data'][0]['judul'] == 'Tiket orang lain'         # urut dari yang terbaru
    assert klien.get('/api/tiket?status=x', headers=ha).status_code == 400


def test_obrolan_dua_arah_status_dilihat_dan_status_otomatis(app, klien):
    hp, ha = token(klien, 'petugas'), token(klien, 'admin')
    t = buat(klien, hp).get_json()['id_tiket']
    assert klien.get('/api/tiket', headers=ha).get_json()['data'][0]['belum_dibaca'] == 1
    d = klien.get('/api/tiket/%d' % t, headers=ha).get_json()        # admin membuka: pesan petugas dilihat
    assert d['sisi_saya'] == 'admin' and d['pesan'][0]['dilihat_pada'] is not None
    assert notif(app, 'admin', dibaca_pada=None) == []               # notifikasi tiket ini ikut terbaca
    r = klien.post('/api/tiket/%d/pesan' % t, headers=ha, json={'isi': 'Sedang kami periksa.'})
    assert r.status_code == 201 and r.get_json()['dapat_diubah'] is True
    d = klien.get('/api/tiket/%d' % t, headers=ha).get_json()
    assert d['tiket']['status'] == 'diproses'                        # balasan pertama admin
    assert d['pesan'][1]['dilihat_pada'] is None                     # admin membuka ulang: pesannya sendiri belum dilihat
    assert notif(app, 'petugas')[-1][:2] == ('informasi', 'pesan_tiket')
    assert klien.get('/api/tiket', headers=hp).get_json()['data'][0]['belum_dibaca'] == 1
    d = klien.get('/api/tiket/%d' % t, headers=hp).get_json()
    assert d['pesan'][1]['dilihat_pada'] is not None and d['pesan'][1]['milik_saya'] is False
    # setelah dilihat, pengirim tidak dapat mengubah atau menarik pesannya
    id_pesan = d['pesan'][1]['id_pesan']
    assert klien.put('/api/tiket/%d/pesan/%d' % (t, id_pesan), headers=ha, json={'isi': 'ubah'}).status_code == 409
    assert klien.delete('/api/tiket/%d/pesan/%d' % (t, id_pesan), headers=ha).status_code == 409


def test_ubah_dan_tarik_pesan_sebelum_dilihat(app, klien):
    hp, ha = token(klien, 'petugas'), token(klien, 'admin')
    t = buat(klien, hp).get_json()['id_tiket']
    m = klien.post('/api/tiket/%d/pesan' % t, headers=hp, json={'isi': 'Tambahan: terjadi di HP Samsung.'}).get_json()
    jalur = '/api/tiket/%d/pesan/%d' % (t, m['id_pesan'])
    assert klien.put(jalur, headers=ha, json={'isi': 'x'}).status_code == 403      # bukan pengirim
    assert klien.put(jalur, headers=hp, json={'isi': ' '}).status_code == 400
    r = klien.put(jalur, headers=hp, json={'isi': 'Tambahan: terjadi di HP Xiaomi.'})
    assert r.status_code == 200 and r.get_json()['diubah'] is True and r.get_json()['isi'].endswith('Xiaomi.')
    # notifikasi pesan ini di lonceng admin hilang saat pesan ditarik sebelum dibaca
    assert any(n[3] == {'tiket': t, 'pesan': m['id_pesan']} for n in notif(app, 'admin'))
    r = klien.delete(jalur, headers=hp)
    assert r.status_code == 200 and r.get_json()['ditarik'] is True and r.get_json()['isi'] == ''
    assert not any(n[3] == {'tiket': t, 'pesan': m['id_pesan']} for n in notif(app, 'admin'))
    assert klien.delete(jalur, headers=hp).status_code == 409
    with app.app_context():
        assert db.session.get(PesanTiket, m['id_pesan']).isi == ''     # isi pesan yang ditarik tidak disimpan
    d = klien.get('/api/tiket/%d' % t, headers=ha).get_json()
    tarikan = next(p for p in d['pesan'] if p['id_pesan'] == m['id_pesan'])
    assert tarikan['ditarik'] is True and tarikan['dilihat_pada'] is None   # pesan ditarik tidak ditandai dilihat
    assert klien.get('/api/tiket/999/pesan', headers=hp).status_code == 405


def test_status_tiket_oleh_admin(app, klien):
    hp, ha = token(klien, 'petugas'), token(klien, 'admin')
    t = buat(klien, hp).get_json()['id_tiket']
    m = klien.post('/api/tiket/%d/pesan' % t, headers=hp, json={'isi': 'Masih terjadi.'}).get_json()
    assert klien.put('/api/tiket/%d/status' % t, headers=hp, json={'status': 'selesai'}).status_code == 403
    assert klien.put('/api/tiket/%d/status' % t, headers=ha, json={'status': 'tutup'}).status_code == 400
    r = klien.put('/api/tiket/%d/status' % t, headers=ha, json={'status': 'selesai'})
    assert r.status_code == 200 and r.get_json()['status'] == 'selesai'
    assert notif(app, 'petugas')[-1][:3] == ('informasi', 'status_tiket', 'Tiket selesai: Grafik tren tidak muncul')
    assert klien.post('/api/tiket/%d/pesan' % t, headers=hp, json={'isi': 'lagi'}).status_code == 409
    assert klien.put('/api/tiket/%d/pesan/%d' % (t, m['id_pesan']), headers=hp, json={'isi': 'x'}).status_code == 409
    assert klien.get('/api/notifikasi/jumlah', headers=hp).get_json()['tiket_aktif'] == 0     # selesai: sesi berakhir
    assert klien.put('/api/tiket/%d/status' % t, headers=ha, json={'status': 'diproses'}).status_code == 200
    assert klien.get('/api/notifikasi/jumlah', headers=hp).get_json()['tiket_aktif'] == 1     # diproses: sesi berjalan
    assert klien.get('/api/notifikasi/jumlah', headers=ha).get_json()['tiket_aktif'] == 0     # admin bukan pembuat
    assert klien.post('/api/tiket/%d/pesan' % t, headers=hp, json={'isi': 'lagi'}).status_code == 201


# ---------- lonceng ----------

def test_lonceng_kelompok_jumlah_dan_tanda_baca(app, klien):
    hp, ha = token(klien, 'petugas'), token(klien, 'admin')
    tiket = [buat(klien, hp, judul='Tiket nomor %02d' % i).get_json()['id_tiket'] for i in range(1, 12)]
    d = klien.get('/api/notifikasi', headers=ha).get_json()
    assert d['belum_dibaca'] == {'tindakan': 11, 'informasi': 0, 'total': 11, 'tiket_aktif': 0}
    assert d['data'][0]['judul'] == 'Tiket baru: Tiket nomor 11' and d['data'][0]['dibaca_pada'] is None
    # membuka tiket 1 hanya menandai notifikasi tiket 1, bukan tiket 10 atau 11
    klien.get('/api/tiket/%d' % tiket[0], headers=ha)
    belum = [n['tautan']['tiket'] for n in klien.get('/api/notifikasi', headers=ha).get_json()['data']
             if n['dibaca_pada'] is None]
    assert tiket[0] not in belum and tiket[9] in belum and tiket[10] in belum and len(belum) == 10
    satu = klien.get('/api/notifikasi', headers=ha).get_json()['data'][0]['id_notifikasi']
    r = klien.post('/api/notifikasi/%d/baca' % satu, headers=ha)
    assert r.status_code == 200 and r.get_json()['belum_dibaca']['total'] == 9
    assert klien.post('/api/notifikasi/%d/baca' % satu, headers=hp).status_code == 404   # milik akun lain
    assert klien.get('/api/notifikasi?kelompok=informasi', headers=ha).get_json()['data'] == []
    assert klien.get('/api/notifikasi?kelompok=x', headers=ha).status_code == 400
    r = klien.post('/api/notifikasi/baca-semua', headers=ha, json={'kelompok': 'tindakan'})
    assert r.get_json()['ditandai'] == 9 and r.get_json()['belum_dibaca']['total'] == 0
    assert klien.get('/api/notifikasi/jumlah', headers=ha).get_json() == {'tindakan': 0, 'informasi': 0, 'total': 0, 'tiket_aktif': 0}


def test_notifikasi_otomatis_sinkronisasi_kata_sandi_dan_aktivasi(app, klien):
    ha = token(klien, 'admin')
    klien.put('/api/admin/ambang', headers=ha, json={'ambang': 0})
    klien.post('/api/admin/sinkronisasi', headers=ha)
    assert notif(app, 'petugas')[-1] == ('tindakan', 'profil_perlu_ditinjau', '5 profil baru perlu ditinjau',
                                         {'halaman': 'hasil_deteksi'})
    assert notif(app, 'nonaktif') == []                              # akun nonaktif tidak diberi tahu
    # ubah kata sandi dengan OTP: pemilik akun diberi tahu
    from test_otp import kode_terakhir
    hp = token(klien, 'petugas')
    d = klien.post('/api/akun/ubah-sandi', headers=hp, json={'kata_sandi_saat_ini': KATA_SANDI,
                                                            'kata_sandi_baru': 'sandibaru2026',
                                                            'konfirmasi_kata_sandi': 'sandibaru2026'}).get_json()
    klien.post('/api/akun/ubah-sandi/konfirmasi', headers=hp,
               json={'token_permintaan': d['token_permintaan'], 'kode': kode_terakhir(app)})
    assert notif(app, 'petugas')[-1][:3] == ('informasi', 'keamanan_akun', 'Kata sandi diubah')
    # akun undangan diaktifkan: admin diberi tahu
    from test_pengguna import aktivasi, atur, kode_undangan, undang
    undang(klien, ha)
    tok = aktivasi(klien, 'siti', kode_undangan(app)).get_json()['token_atur']
    atur(klien, tok)
    assert notif(app, 'admin')[-1][:3] == ('informasi', 'akun_aktif', 'Akun baru aktif: siti')


# ---------- realtime dan FCM ----------

def test_peristiwa_realtime_dan_fcm_hanya_bila_tidak_terhubung(app, klien):
    hp, ha = token(klien, 'petugas'), token(klien, 'admin')
    id_p, id_a = id_dari(app, 'petugas'), id_dari(app, 'admin')
    klien.post('/api/perangkat', headers=hp, json={'token': TOKEN_HP})
    klien.post('/api/perangkat', headers=ha, json={'token': TOKEN_ADMIN})
    ws_admin = WsTiruan()
    realtime.daftar(id_a, ws_admin)                                  # admin sedang membuka aplikasi
    t = buat(klien, hp).get_json()['id_tiket']
    assert {'jenis': 'notifikasi', 'kelompok': 'tindakan'}.items() <= ws_admin.terima[0].items()
    assert {'jenis': 'tiket', 'id_tiket': t} in ws_admin.terima
    assert fcm.TERKIRIM == []                                        # tidak ada FCM untuk penerima yang terhubung
    klien.post('/api/tiket/%d/pesan' % t, headers=ha, json={'isi': 'Baik, kami cek.'})
    assert [tk for tk, *_ in fcm.TERKIRIM] == [TOKEN_HP]             # petugas tidak terhubung: lewat FCM
    assert json.loads(fcm.TERKIRIM[0][3]['tautan'])['tiket'] == t     # ketuk notifikasi membuka tiket ini
    ws_admin.terima.clear()
    klien.get('/api/tiket/%d' % t, headers=hp)                       # petugas membuka: admin tahu pesannya dilihat
    assert {'jenis': 'pesan_dilihat', 'id_tiket': t} in ws_admin.terima
    # koneksi yang putus dibuang dari daftar, lalu penerima kembali mendapat FCM
    class WsPutus:
        def send(self, teks):
            raise OSError('putus')
    realtime.kosongkan()
    realtime.daftar(id_a, WsPutus())
    fcm.TERKIRIM.clear()
    klien.post('/api/tiket/%d/pesan' % t, headers=hp, json={'isi': 'Terima kasih.'})
    assert not realtime.terhubung(id_a) and [tk for tk, *_ in fcm.TERKIRIM] == [TOKEN_ADMIN]


def test_token_perangkat_didaftarkan_dipindah_dan_dihapus(app, klien):
    hp, ha = token(klien, 'petugas'), token(klien, 'admin')
    assert klien.post('/api/perangkat', headers=hp, json={'token': 'pendek'}).status_code == 400
    assert klien.post('/api/perangkat', headers=hp, json={'token': TOKEN_HP}).status_code == 200
    assert klien.post('/api/perangkat', headers=hp, json={'token': TOKEN_HP}).status_code == 200   # tidak ganda
    with app.app_context():
        assert PerangkatFcm.query.count() == 1
    # ponsel yang sama dipakai admin: token berpindah ke akun admin
    klien.post('/api/perangkat', headers=ha, json={'token': TOKEN_HP})
    with app.app_context():
        assert PerangkatFcm.query.one().id_pengguna == id_dari(app, 'admin')
    assert klien.delete('/api/perangkat', headers=hp, json={'token': TOKEN_HP}).get_json()['dihapus'] == 0
    assert klien.delete('/api/perangkat', headers=ha, json={'token': TOKEN_HP}).get_json()['dihapus'] == 1


def test_token_yang_ditolak_fcm_dihapus(app, klien):
    hp, ha = token(klien, 'petugas'), token(klien, 'admin')
    klien.post('/api/perangkat', headers=ha, json={'token': TOKEN_ADMIN})
    fcm.TOKEN_DITOLAK.add(TOKEN_ADMIN)
    buat(klien, hp)
    with app.app_context():
        assert PerangkatFcm.query.count() == 0


def test_fcm_nonaktif_tanpa_kunci(app):
    assert fcm.mode({'FCM_MODE': 'otomatis', 'FCM_KREDENSIAL': '/tidak/ada.json'}) == 'nonaktif'
    assert fcm.kirim({'FCM_MODE': 'nonaktif'}, TOKEN_HP, 'a', 'b') == 'nonaktif'


def test_websocket_sungguhan(app):
    """Server lokal berutas dan klien WebSocket sungguhan: koneksi tanpa token ditolak, ping dijawab, dan pesan tiket
    yang dikirim lewat REST API langsung sampai ke admin yang terhubung."""
    server = make_server('127.0.0.1', 0, app, threaded=True)
    port = server.server_port
    utas = threading.Thread(target=server.serve_forever, daemon=True)
    utas.start()
    try:
        klien = app.test_client()
        hp, ha = token(klien, 'petugas'), token(klien, 'admin')
        tanpa = Client.connect('ws://127.0.0.1:%d/api/ws' % port)
        assert json.loads(tanpa.receive(timeout=5))['jenis'] == 'galat'
        with pytest.raises(ConnectionClosed):
            for _ in range(3):
                tanpa.receive(timeout=5)
        ws = Client.connect('ws://127.0.0.1:%d/api/ws' % port, headers={'Authorization': ha['Authorization']})
        assert json.loads(ws.receive(timeout=5)) == {'jenis': 'terhubung'}
        ws.send('ping')
        assert ws.receive(timeout=5) == 'pong'
        for _ in range(50):                                          # tunggu sampai koneksi terdaftar
            if realtime.terhubung(id_dari(app, 'admin')):
                break
            time.sleep(0.05)
        t = buat(klien, hp).get_json()['id_tiket']
        diterima = [json.loads(ws.receive(timeout=5)) for _ in range(2)]
        assert {'jenis': 'tiket', 'id_tiket': t} in diterima
        assert any(p['jenis'] == 'notifikasi' for p in diterima)
        assert fcm.TERKIRIM == []
        ws.close()
        for _ in range(50):
            if not realtime.terhubung(id_dari(app, 'admin')):
                break
            time.sleep(0.05)
        assert not realtime.terhubung(id_dari(app, 'admin'))
    finally:
        server.shutdown()
