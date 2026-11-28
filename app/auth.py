from datetime import datetime, timedelta, timezone
from functools import wraps

import jwt
from flask import current_app, g, jsonify, request

from .ekstensi import db
from .models import Pengguna


def galat(pesan, kode):
    return jsonify({'galat': pesan}), kode


def buat_token(pengguna):
    sekarang = datetime.now(timezone.utc)
    isi = {'sub': str(pengguna.id_pengguna), 'peran': pengguna.peran, 'ver': pengguna.versi_token or 0,
           'iat': sekarang,
           'exp': sekarang + timedelta(hours=current_app.config['JWT_MASA_BERLAKU_JAM'])}
    return jwt.encode(isi, current_app.config['SECRET_KEY'], algorithm='HS256')


def pengguna_dari_token(token):
    """Akun pemilik token JWT, atau (None, pesan) bila token tidak sah. Dipakai REST API dan WebSocket."""
    try:
        isi = jwt.decode(token, current_app.config['SECRET_KEY'], algorithms=['HS256'])
    except jwt.ExpiredSignatureError:
        return None, 'Sesi sudah berakhir. Silakan masuk kembali.'
    except jwt.InvalidTokenError:
        return None, 'Token tidak sah. Silakan masuk kembali.'
    pengguna = db.session.get(Pengguna, int(isi['sub']))
    # Status akun diperiksa pada setiap permintaan agar akun yang dinonaktifkan atau diarsipkan admin
    # langsung tertolak.
    if pengguna is None or not pengguna.boleh_masuk:
        return None, 'Akun tidak aktif. Hubungi admin.'
    # Token yang dibuat sebelum kata sandi diubah tidak berlaku lagi.
    if isi.get('ver', 0) != (pengguna.versi_token or 0):
        return None, 'Kata sandi akun ini sudah diubah. Silakan masuk kembali.'
    return pengguna, None


def wajib_masuk(*peran):
    """Dekorator: token JWT harus sah, akun masih aktif, dan (bila diberikan) peran akun termasuk `peran`."""
    def bungkus(fungsi):
        @wraps(fungsi)
        def dalam(*args, **kwargs):
            kepala = request.headers.get('Authorization', '')
            if not kepala.startswith('Bearer '):
                return galat('Token tidak ada. Silakan masuk kembali.', 401)
            pengguna, pesan = pengguna_dari_token(kepala[7:])
            if pengguna is None:
                return galat(pesan, 401)
            if peran and pengguna.peran not in peran:
                return galat('Menu ini hanya untuk peran ' + ', '.join(peran) + '.', 403)
            g.pengguna = pengguna
            return fungsi(*args, **kwargs)
        return dalam
    return bungkus
