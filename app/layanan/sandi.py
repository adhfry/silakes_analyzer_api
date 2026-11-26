"""Aturan kata sandi baru, dipakai pada lupa kata sandi dan ubah kata sandi."""
import re

from werkzeug.security import check_password_hash

MIN = 8
MAKS = 128


def periksa_baru(baru, konfirmasi, hash_lama=None):
    """Kembalikan pesan galat pertama, atau None bila kata sandi baru memenuhi aturan."""
    if not isinstance(baru, str) or not isinstance(konfirmasi, str):
        return 'Kata sandi baru dan konfirmasinya wajib diisi.'
    if len(baru) < MIN:
        return 'Kata sandi baru paling sedikit %d karakter.' % MIN
    if len(baru) > MAKS:
        return 'Kata sandi baru paling banyak %d karakter.' % MAKS
    if not (re.search(r'[A-Za-z]', baru) and re.search(r'[0-9]', baru)):
        return 'Kata sandi baru harus memuat huruf dan angka.'
    if baru != konfirmasi:
        return 'Konfirmasi kata sandi tidak sama dengan kata sandi baru.'
    if hash_lama and check_password_hash(hash_lama, baru):
        return 'Kata sandi baru tidak boleh sama dengan kata sandi saat ini.'
    return None
