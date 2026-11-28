"""Uji foto akun dari tab Akun: unggah, ganti, hapus, batas berkas, dan foto unggahan yang tidak ditimpa SiLAKES."""
import io
import json
import os

from PIL import Image

from app.ekstensi import db
from app.models import Pengguna
from conftest import token


def gambar(fmt='PNG', ukuran=(1000, 600), mode='RGBA', exif=None):
    b = io.BytesIO()
    g = Image.new(mode, ukuran, (200, 30, 60, 255) if mode == 'RGBA' else (200, 30, 60))
    if exif is not None:
        g.save(b, fmt, exif=exif)
    else:
        g.save(b, fmt)
    return b.getvalue()


def unggah(klien, h, isi, nama='foto.png'):
    return klien.post('/api/akun/foto', headers=h, data={'foto': (io.BytesIO(isi), nama)},
                      content_type='multipart/form-data')


def berkas_foto(app):
    folder = app.config['FOLDER_FOTO']
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def test_unggah_diperkecil_jpeg_tanpa_metadata(app, klien):
    h = token(klien, 'petugas')
    r = unggah(klien, h, gambar())
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d['ada_foto'] is True and d['foto_sumber'] == 'unggah'
    r = klien.get('/api/pengguna/%d/foto' % d['id_pengguna'], headers=h)
    isi = r.data
    r.close()
    with Image.open(io.BytesIO(isi)) as g:
        assert g.format == 'JPEG' and max(g.size) == 512 and g.size == (512, 307)
        assert not g.getexif()

    # EXIF (misalnya lokasi GPS) tidak ikut tersimpan
    exif = Image.Exif()
    exif[0x010F] = 'KameraUji'
    exif[0x8825] = {1: 'S', 2: (7.0, 1.0, 0.0)}
    r = unggah(klien, h, gambar('JPEG', (300, 300), 'RGB', exif=exif), 'kamera.jpg')
    assert r.status_code == 200
    r = klien.get('/api/pengguna/%d/foto' % d['id_pengguna'], headers=h)
    isi = r.data
    r.close()
    with Image.open(io.BytesIO(isi)) as g:
        assert not g.getexif()
    assert berkas_foto(app) == [r_versi(klien, h)]


def r_versi(klien, h):
    return klien.get('/api/auth/saya', headers=h).get_json()['foto_versi']


def test_ganti_foto_menghapus_berkas_lama_dan_mengubah_versi(app, klien):
    h = token(klien, 'petugas')
    v1 = unggah(klien, h, gambar()).get_json()['foto_versi']
    v2 = unggah(klien, h, gambar('JPEG', (200, 200), 'RGB'), 'b.jpg').get_json()['foto_versi']
    assert v1 != v2
    assert berkas_foto(app) == [v2]


def test_hapus_foto(app, klien):
    h = token(klien, 'petugas')
    d = unggah(klien, h, gambar()).get_json()
    r = klien.delete('/api/akun/foto', headers=h)
    assert r.status_code == 200 and r.get_json()['ada_foto'] is False
    assert berkas_foto(app) == []
    assert klien.get('/api/pengguna/%d/foto' % d['id_pengguna'], headers=h).status_code == 404
    assert klien.delete('/api/akun/foto', headers=h).status_code == 404


def test_berkas_yang_ditolak(app, klien):
    h = token(klien, 'petugas')
    r = unggah(klien, h, b'bukan gambar sama sekali', 'palsu.jpg')
    assert r.status_code == 400 and 'bukan foto' in r.get_json()['galat']
    r = unggah(klien, h, gambar('GIF', (50, 50), 'RGB'), 'animasi.gif')
    assert r.status_code == 400 and 'JPG atau PNG' in r.get_json()['galat']
    r = unggah(klien, h, b'\x89PNG' + b'0' * (2 * 1024 * 1024), 'besar.png')
    assert r.status_code == 400 and '2 MB' in r.get_json()['galat']
    r = unggah(klien, h, b'0' * (4 * 1024 * 1024), 'sangat_besar.png')
    assert r.status_code == 413 and '2 MB' in r.get_json()['galat']
    assert klien.post('/api/akun/foto', headers=h).status_code == 400            # tanpa berkas
    assert unggah(klien, {}, gambar()).status_code == 401                        # tanpa masuk
    assert berkas_foto(app) == []


def test_foto_unggahan_tidak_ditimpa_foto_silakes(app, klien, tmp_path):
    h = token(klien, 'petugas')
    versi = unggah(klien, h, gambar()).get_json()['foto_versi']
    with app.app_context():
        p = Pengguna.query.filter_by(username='petugas').first()
        p.akun_silakes = 'pegawai@lab'
        a = Pengguna.query.filter_by(username='admin').first()
        a.akun_silakes = 'pegawai@lab'
        db.session.commit()
        id_petugas = p.id_pengguna
    (tmp_path / 'foto_silakes' / 'pegawai.json').write_text(json.dumps({}), encoding='utf-8')
    keluaran = app.test_cli_runner().invoke(args=['segarkan-pegawai']).output
    assert 'admin: foto disalin' in keluaran
    with app.app_context():
        assert Pengguna.query.filter_by(username='petugas').first().foto == versi
        assert Pengguna.query.filter_by(username='admin').first().foto_sumber == 'silakes'
    # admin menyimpan ulang tautan yang sama: foto unggahan tetap
    ha = token(klien, 'admin')
    r = klien.put('/api/admin/pengguna/%d' % id_petugas, headers=ha, json={'akun_silakes': 'pegawai@lab', 'email': 'petugas@uji.test'})
    assert r.status_code == 200 and r.get_json()['foto_versi'] == versi


def test_foto_silakes_yang_dihapus_pengguna_tidak_diambil_kembali(app, klien, tmp_path):
    with app.app_context():
        p = Pengguna.query.filter_by(username='petugas').first()
        p.akun_silakes = 'pegawai@lab'
        db.session.commit()
    app.test_cli_runner().invoke(args=['segarkan-pegawai'])
    h = token(klien, 'petugas')
    assert klien.get('/api/auth/saya', headers=h).get_json()['foto_sumber'] == 'silakes'
    r = klien.delete('/api/akun/foto', headers=h)
    assert r.status_code == 200 and r.get_json()['foto_sumber'] == 'dihapus'
    app.test_cli_runner().invoke(args=['segarkan-pegawai'])
    assert klien.get('/api/auth/saya', headers=h).get_json()['ada_foto'] is False
