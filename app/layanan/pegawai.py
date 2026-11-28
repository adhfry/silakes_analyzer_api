"""Menautkan akun prototipe dengan data pegawai SiLAKES (baca saja).

Foto pegawai disimpan di folder instance/foto dengan nama <username prototipe>.<ekstensi>, dan email pegawai
menjadi email akun, yaitu tujuan kode OTP.
"""
import os

from ..models import Pengguna
from .sumber_silakes import GalatSumber


def tautkan_pegawai(pengguna, akun_silakes, sumber, folder, ambil_email=True, ambil_foto=True):
    """Ambil foto dan email pegawai SiLAKES untuk `pengguna`.

    Melempar GalatSumber bila akun SiLAKES tidak ditemukan atau emailnya sudah dipakai akun prototipe lain.
    `ambil_email=False` dipakai bila admin mengisi email sendiri, dan `ambil_foto=False` bila foto akun diunggah dari
    aplikasi. Data yang tidak ada di SiLAKES tidak
    menghapus data akun yang sudah ada, kecuali foto milik pegawai lain saat tautan diganti.
    Mengembalikan {'foto': bool, 'email': bool}: data apa yang berhasil diambil.
    """
    data = sumber.ambil_pegawai(akun_silakes)
    email = data['email'] if ambil_email else None
    if email:
        lain = Pengguna.query.filter(Pengguna.email == email, Pengguna.id_pengguna != pengguna.id_pengguna).first()
        if lain is not None:
            raise GalatSumber('Email pegawai SiLAKES %s sudah dipakai akun %s.' % (email, lain.username))
    ganti_pegawai = pengguna.akun_silakes not in (None, akun_silakes)
    os.makedirs(folder, exist_ok=True)
    lama = pengguna.foto
    if ambil_foto and data['foto'] is not None:
        isi, ext = data['foto']
        nama = '%s.%s' % (pengguna.username, ext)
        with open(os.path.join(folder, nama), 'wb') as f:
            f.write(isi)
        pengguna.foto = nama
        pengguna.foto_sumber = 'silakes'
    elif ambil_foto and ganti_pegawai:
        pengguna.foto = None
        pengguna.foto_sumber = None
    if lama and lama != pengguna.foto and os.path.isfile(os.path.join(folder, lama)):
        os.remove(os.path.join(folder, lama))
    if email:
        pengguna.email = email
    pengguna.akun_silakes = akun_silakes
    return {'foto': ambil_foto and data['foto'] is not None, 'email': bool(email)}
