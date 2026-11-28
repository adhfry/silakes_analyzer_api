"""Foto akun yang diunggah dari aplikasi (tab Akun, dan form akun admin).

Hanya JPG atau PNG, paling besar 2 MB. Gambar dibuka dengan Pillow, sehingga berkas yang bukan gambar ditolak
walaupun namanya berakhiran .jpg. Gambar diputar sesuai EXIF, diperkecil ke sisi terpanjang 512 piksel, lalu
disimpan ulang sebagai JPEG tanpa metadata (lokasi GPS dan data kamera tidak ikut tersimpan).
"""
import io
import logging
import os
import secrets

from PIL import Image, ImageOps, UnidentifiedImageError

MAKS_BYTE = 2 * 1024 * 1024
SISI_MAKS = 512
# Batas piksel sebelum gambar dibuka penuh, untuk menolak gambar raksasa yang membebani memori server.
MAKS_PIKSEL = 40_000_000
FORMAT_DITERIMA = {'JPEG', 'PNG'}


class GalatFoto(Exception):
    pass


def baca_gambar(isi):
    """Periksa dan perkecil isi berkas unggahan. Mengembalikan byte JPEG siap simpan."""
    if not isi:
        raise GalatFoto('Pilih foto terlebih dahulu.')
    if len(isi) > MAKS_BYTE:
        raise GalatFoto('Ukuran foto paling besar 2 MB.')
    try:
        with Image.open(io.BytesIO(isi)) as g:
            if g.format not in FORMAT_DITERIMA:
                raise GalatFoto('Format foto harus JPG atau PNG.')
            if g.width * g.height > MAKS_PIKSEL:
                raise GalatFoto('Resolusi foto terlalu besar.')
            g = ImageOps.exif_transpose(g)
            g.thumbnail((SISI_MAKS, SISI_MAKS))
            if g.mode != 'RGB':
                latar = Image.new('RGB', g.size, (255, 255, 255))
                latar.paste(g, mask=g.convert('RGBA').split()[-1])
                g = latar
            keluar = io.BytesIO()
            g.save(keluar, 'JPEG', quality=85, optimize=True)
            return keluar.getvalue()
    except GalatFoto:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise GalatFoto('Berkas bukan foto JPG atau PNG yang dapat dibaca.')


def hapus_berkas(folder, nama):
    """Berkas lama yang gagal dihapus (misalnya sedang dibaca) hanya dicatat; foto akun sudah menunjuk berkas baru."""
    if nama and os.path.isfile(os.path.join(folder, nama)):
        try:
            os.remove(os.path.join(folder, nama))
        except OSError as e:
            logging.getLogger(__name__).warning('Foto lama %s tidak dapat dihapus: %s', nama, e)


def simpan_unggahan(pengguna, isi, folder):
    """Ganti foto akun dengan foto unggahan. Nama berkas memakai akhiran acak, sehingga alamat foto berubah dan
    aplikasi tidak menampilkan foto lama dari cache."""
    jpeg = baca_gambar(isi)
    os.makedirs(folder, exist_ok=True)
    nama = '%s-%s.jpg' % (pengguna.username, secrets.token_hex(4))
    with open(os.path.join(folder, nama), 'wb') as f:
        f.write(jpeg)
    lama = pengguna.foto
    pengguna.foto = nama
    pengguna.foto_sumber = 'unggah'
    if lama != nama:
        hapus_berkas(folder, lama)
    return len(jpeg)


def hapus(pengguna, folder):
    """Foto dihapus pengguna: ditandai 'dihapus' agar foto SiLAKES tidak diambil kembali secara otomatis."""
    hapus_berkas(folder, pengguna.foto)
    pengguna.foto = None
    pengguna.foto_sumber = 'dihapus'


def diatur_pengguna(pengguna):
    """Foto yang diunggah atau dihapus sendiri tidak ditimpa saat data pegawai SiLAKES dibaca ulang."""
    return pengguna.foto_sumber in ('unggah', 'dihapus')
