"""Issue pegawai (komentar dan balasan) serta pemberitahuan dan pesan admin (30 November 2026)."""
from werkzeug.security import generate_password_hash

from app.ekstensi import db
from app.models import Notifikasi, Pengguna

from conftest import KATA_SANDI, token


def petugas_kedua(app):
    with app.app_context():
        db.session.add(Pengguna(nama='Petugas Dua', username='petugas2', peran='petugas',
                                kata_sandi=generate_password_hash(KATA_SANDI)))
        db.session.commit()


def notif(app, username):
    with app.app_context():
        p = Pengguna.query.filter_by(username=username).one()
        return [(n.kelompok, n.jenis, n.judul) for n in
                Notifikasi.query.filter_by(id_pengguna=p.id_pengguna).order_by(Notifikasi.id_notifikasi)]


def buat_tiket(klien, h, judul, kategori='saran', isi='Isi pertama issue.'):
    r = klien.post('/api/tiket', headers=h, json={'kategori': kategori, 'judul': judul, 'isi': isi})
    assert r.status_code == 201, r.get_json()
    return r.get_json()['id_tiket']


def test_issue_tampil_untuk_semua_pegawai_dengan_cari_dan_kategori(app, klien):
    petugas_kedua(app)
    h1, h2, ha = token(klien, 'petugas'), token(klien, 'petugas2'), token(klien, 'admin')
    buat_tiket(klien, h1, 'Grafik tren lambat', 'kritik', 'Grafik 90 hari lambat dimuat.')
    buat_tiket(klien, h1, 'Saringan tanggal', 'saran', 'Tambahkan saringan menurut tanggal.')
    d = klien.get('/api/issue', headers=h2).get_json()      # petugas lain melihat issue petugas pertama
    assert d['total'] == 2 and d['jumlah_kategori'] == {'semua': 2, 'saran': 1, 'kritik': 1, 'bug': 0, 'lainnya': 0}
    assert d['data'][0]['judul'] == 'Saringan tanggal' and d['data'][0]['milik_saya'] is False
    assert d['data'][0]['pembuat']['nama'] == 'Petugas Uji'
    assert klien.get('/api/issue?cari=lambat', headers=h2).get_json()['total'] == 1          # judul
    assert klien.get('/api/issue?cari=tanggal', headers=h2).get_json()['total'] == 1         # judul dan isi
    assert klien.get('/api/issue?cari=90 hari', headers=ha).get_json()['total'] == 1         # isi pesan pertama
    assert klien.get('/api/issue?cari=100%', headers=h2).get_json()['total'] == 0            # % bukan wildcard
    assert klien.get('/api/issue?kategori=kritik', headers=h2).get_json()['total'] == 1
    assert klien.get('/api/issue?kategori=x', headers=h2).status_code == 400
    # obrolan tiket tetap pribadi: petugas lain tidak dapat membuka tiketnya
    assert klien.get('/api/tiket/%d' % d['data'][0]['id_tiket'], headers=h2).status_code == 404


def test_komentar_balasan_hapus_dan_notifikasi(app, klien):
    petugas_kedua(app)
    h1, h2 = token(klien, 'petugas'), token(klien, 'petugas2')
    t = buat_tiket(klien, h1, 'Notifikasi terlambat', 'bug')
    r = klien.post('/api/issue/%d/komentar' % t, headers=h2, json={'isi': 'Saya juga mengalaminya.'})
    assert r.status_code == 201
    k1 = r.get_json()['id_komentar']
    assert notif(app, 'petugas')[-1][:2] == ('informasi', 'komentar_issue')                 # pembuat issue diberi tahu
    # pembuat membalas komentar, lalu petugas2 membalas balasan itu (tetap satu tingkat di bawah komentar utama)
    b1 = klien.post('/api/issue/%d/komentar' % t, headers=h1, json={'isi': 'Ponsel apa?', 'id_induk': k1}).get_json()
    assert b1['id_induk'] == k1
    assert notif(app, 'petugas2')[-1][:2] == ('informasi', 'balasan_komentar')              # pengirim komentar diberi tahu
    b2 = klien.post('/api/issue/%d/komentar' % t, headers=h2, json={'isi': 'Android 14.', 'id_induk': b1['id_komentar']})
    assert b2.get_json()['id_induk'] == k1
    # petugas2 membalas komentarnya sendiri
    assert klien.post('/api/issue/%d/komentar' % t, headers=h2,
                      json={'isi': 'Tambahan dari saya.', 'id_induk': k1}).status_code == 201
    assert klien.post('/api/issue/%d/komentar' % t, headers=h2, json={'isi': '  '}).status_code == 400
    assert klien.post('/api/issue/%d/komentar' % t, headers=h2, json={'isi': 'x', 'id_induk': 999}).status_code == 404
    d = klien.get('/api/issue/%d' % t, headers=h1).get_json()
    assert d['issue']['jumlah_komentar'] == 4 and d['issue']['isi'] == 'Isi pertama issue.'
    assert len(d['komentar']) == 1 and len(d['komentar'][0]['balasan']) == 3
    assert d['komentar'][0]['dapat_dihapus'] is False                                         # milik petugas2
    # hanya pengirim yang dapat menghapus
    assert klien.delete('/api/issue/%d/komentar/%d' % (t, k1), headers=h1).status_code == 403
    assert klien.delete('/api/issue/%d/komentar/%d' % (t, k1), headers=h2).status_code == 200
    d = klien.get('/api/issue/%d' % t, headers=h1).get_json()
    assert d['komentar'][0]['dihapus'] is True and d['komentar'][0]['isi'] == ''               # tetap tampil, ada balasan
    assert d['issue']['jumlah_komentar'] == 3
    assert klien.post('/api/issue/%d/komentar' % t, headers=h1, json={'isi': 'x', 'id_induk': k1}).status_code == 404
    # komentar tanpa balasan yang dihapus hilang dari daftar
    k2 = klien.post('/api/issue/%d/komentar' % t, headers=h1, json={'isi': 'Sementara.'}).get_json()['id_komentar']
    klien.delete('/api/issue/%d/komentar/%d' % (t, k2), headers=h1)
    assert len(klien.get('/api/issue/%d' % t, headers=h1).get_json()['komentar']) == 1


def test_pemberitahuan_ke_semua_petugas_dan_balasan(app, klien):
    petugas_kedua(app)
    ha, h1, h2 = token(klien, 'admin'), token(klien, 'petugas'), token(klien, 'petugas2')
    kirim = {'jenis': 'pemberitahuan', 'judul': 'Hasil rapat', 'isi': 'Pemeriksaan harap dilakukan secara teliti.'}
    assert klien.post('/api/pesan-admin', headers=h1, json=kirim).status_code == 403          # khusus admin
    assert klien.post('/api/pesan-admin', headers=ha, json={**kirim, 'judul': ''}).status_code == 400
    r = klien.post('/api/pesan-admin', headers=ha, json=kirim)
    assert r.status_code == 201 and r.get_json()['jumlah_penerima'] == 2                      # petugas nonaktif tidak
    assert r.get_json()['pesan'] == 'Pemberitahuan terkirim ke 2 petugas.'
    pid = r.get_json()['id_pesan_admin']
    assert notif(app, 'petugas')[-1] == ('informasi', 'pesan_admin', 'Pemberitahuan: Hasil rapat')
    d = klien.get('/api/pesan-admin', headers=h1).get_json()
    assert d['belum_dibaca'] == 1 and d['data'][0]['judul'] == 'Hasil rapat'
    assert klien.get('/api/pesan-admin/%d' % pid, headers=h1).get_json()['pesan']['dibaca'] is True
    assert klien.get('/api/pesan-admin', headers=h1).get_json()['belum_dibaca'] == 0
    # petugas membalas; admin diberi tahu dan melihat percakapan per petugas
    assert klien.post('/api/pesan-admin/%d/balasan' % pid, headers=h1, json={'isi': 'Baik, dimengerti.'}).status_code == 201
    assert notif(app, 'admin')[-1][:2] == ('tindakan', 'balasan_pesan_admin')
    rinci = klien.get('/api/pesan-admin/%d' % pid, headers=ha).get_json()
    jumlah = {p['nama']: p['jumlah_balasan'] for p in rinci['penerima']}
    assert jumlah == {'Petugas Uji': 1, 'Petugas Dua': 0}
    # balasan petugas lain tidak terlihat oleh petugas2
    assert klien.get('/api/pesan-admin/%d' % pid, headers=h2).get_json()['balasan'] == []
    with app.app_context():
        id1 = Pengguna.query.filter_by(username='petugas').one().id_pengguna
    assert klien.post('/api/pesan-admin/%d/balasan' % pid, headers=ha, json={'isi': 'Terima kasih.'}).status_code == 400
    assert klien.post('/api/pesan-admin/%d/balasan' % pid, headers=ha,
                      json={'isi': 'Terima kasih.', 'id_petugas': id1}).status_code == 201
    assert notif(app, 'petugas')[-1][:2] == ('informasi', 'balasan_pesan_admin')
    utas = klien.get('/api/pesan-admin/%d?petugas=%d' % (pid, id1), headers=ha).get_json()['balasan']
    assert [b['isi'] for b in utas] == ['Baik, dimengerti.', 'Terima kasih.']
    assert [b['isi'] for b in klien.get('/api/pesan-admin/%d' % pid, headers=h1).get_json()['balasan']] == \
        ['Baik, dimengerti.', 'Terima kasih.']


def test_pesan_ke_satu_petugas(app, klien):
    petugas_kedua(app)
    ha, h1, h2 = token(klien, 'admin'), token(klien, 'petugas'), token(klien, 'petugas2')
    with app.app_context():
        id1 = Pengguna.query.filter_by(username='petugas').one().id_pengguna
        nonaktif = Pengguna.query.filter_by(username='nonaktif').one().id_pengguna
        id_admin = Pengguna.query.filter_by(username='admin').one().id_pengguna
    data = {'jenis': 'pesan', 'judul': 'Teguran', 'isi': 'Mohon periksa ulang catatan tindak lanjut.'}
    assert klien.post('/api/pesan-admin', headers=ha, json=data).status_code == 400            # penerima wajib
    for salah in (nonaktif, id_admin, 999):
        assert klien.post('/api/pesan-admin', headers=ha, json={**data, 'id_penerima': salah}).status_code == 400
    r = klien.post('/api/pesan-admin', headers=ha, json={**data, 'id_penerima': id1})
    assert r.status_code == 201 and r.get_json()['penerima'][0]['nama'] == 'Petugas Uji'
    pid = r.get_json()['id_pesan_admin']
    assert notif(app, 'petugas')[-1] == ('tindakan', 'pesan_admin', 'Pesan dari admin: Teguran')
    assert klien.get('/api/pesan-admin', headers=h2).get_json()['data'] == []
    assert klien.get('/api/pesan-admin/%d' % pid, headers=h2).status_code == 404
    assert klien.post('/api/pesan-admin/%d/balasan' % pid, headers=h2, json={'isi': 'x'}).status_code == 404
    assert klien.get('/api/pesan-admin', headers=ha).get_json()['data'][0]['jumlah_penerima'] == 1


def test_perintah_isi_contoh_issue(app, klien):
    jalankan = app.test_cli_runner()
    r = jalankan.invoke(args=['isi-contoh-issue'])
    assert '5 issue contoh dibuat' in r.output
    assert '0 issue contoh dibuat' in jalankan.invoke(args=['isi-contoh-issue']).output       # tidak berulang
    h = token(klien, 'petugas')
    d = klien.get('/api/issue', headers=h).get_json()
    assert d['total'] == 5 and all('(contoh)' in i['pembuat']['nama'] for i in d['data'])
    with app.app_context():
        assert all(not p.boleh_masuk for p in Pengguna.query.filter(Pengguna.username.like('contoh%')))


def test_ubah_dan_hapus_balasan_kapan_saja(app, klien):
    petugas_kedua(app)
    ha, h1, h2 = token(klien, 'admin'), token(klien, 'petugas'), token(klien, 'petugas2')
    with app.app_context():
        id1 = Pengguna.query.filter_by(username='petugas').one().id_pengguna
    pid = klien.post('/api/pesan-admin', headers=ha, json={'jenis': 'pemberitahuan', 'judul': 'Rapat',
                                                           'isi': 'Harap teliti.'}).get_json()['id_pesan_admin']
    b = klien.post('/api/pesan-admin/%d/balasan' % pid, headers=h1, json={'isi': 'Baik.'}).get_json()
    assert b['dapat_diubah'] is True and b['diubah'] is False
    # balasan tetap dapat diubah walau admin sudah membuka percakapannya
    klien.get('/api/pesan-admin/%d?petugas=%d' % (pid, id1), headers=ha)
    url = '/api/pesan-admin/%d/balasan/%d' % (pid, b['id_balasan'])
    r = klien.put(url, headers=h1, json={'isi': 'Baik, segera kami laksanakan.'})
    assert r.status_code == 200 and r.get_json()['diubah'] is True
    with app.app_context():
        n = Notifikasi.query.filter_by(jenis='balasan_pesan_admin').one()
        assert n.isi == 'Petugas Uji: Baik, segera kami laksanakan.'        # notifikasi belum dibaca ikut diperbarui
    assert klien.put(url, headers=h1, json={'isi': ' '}).status_code == 400
    assert klien.put(url, headers=ha, json={'isi': 'x'}).status_code == 403             # bukan pengirim
    assert klien.delete(url, headers=h2).status_code == 403
    assert klien.put('/api/pesan-admin/%d/balasan/999' % pid, headers=h1, json={'isi': 'x'}).status_code == 404
    # admin membalas lalu mengubah dan menghapus balasannya sendiri
    ba = klien.post('/api/pesan-admin/%d/balasan' % pid, headers=ha,
                    json={'isi': 'Terima kasih.', 'id_petugas': id1}).get_json()
    url_a = '/api/pesan-admin/%d/balasan/%d' % (pid, ba['id_balasan'])
    assert klien.put(url_a, headers=ha, json={'isi': 'Terima kasih, Bu.'}).status_code == 200
    assert klien.delete(url_a, headers=ha).get_json()['pesan'] == 'Balasan dihapus.'
    with app.app_context():
        assert Notifikasi.query.filter_by(jenis='balasan_pesan_admin').count() == 1    # notifikasi petugas ikut hilang
    assert klien.delete(url_a, headers=ha).status_code == 409
    utas = klien.get('/api/pesan-admin/%d' % pid, headers=h1).get_json()['balasan']
    assert [(x['isi'], x['dihapus'], x['diubah']) for x in utas] == \
        [('Baik, segera kami laksanakan.', False, True), ('', True, True)]
    assert utas[1]['dapat_diubah'] is False
    # balasan yang dihapus tidak dihitung
    assert klien.get('/api/pesan-admin', headers=h1).get_json()['data'][0]['jumlah_balasan'] == 1
    assert klien.get('/api/pesan-admin', headers=ha).get_json()['data'][0]['jumlah_balasan'] == 1
    assert klien.delete(url, headers=h1).status_code == 200
    rinci = klien.get('/api/pesan-admin/%d' % pid, headers=ha).get_json()
    assert {p['nama']: (p['jumlah_balasan'], p['balasan_terakhir']) for p in rinci['penerima']}['Petugas Uji'] == (0, None)
