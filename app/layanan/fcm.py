"""Notifikasi Firebase Cloud Messaging lewat HTTP v1.

Kunci service account disimpan di server (`FCM_KREDENSIAL`, bawaan instance/firebase-service-account.json) dan tidak
pernah masuk repositori. Token akses OAuth dibuat dari kunci itu oleh google-auth dan diperbarui otomatis.

Mode (`FCM_MODE`):
- `otomatis` (bawaan): aktif bila berkas kunci ada, selain itu tidak mengirim apa pun;
- `nonaktif`: tidak mengirim;
- `tiruan`: tidak menghubungi Google, pesan disimpan di `TERKIRIM` (pengujian).
"""
import json
import logging
import os
import threading

_log = logging.getLogger(__name__)
CAKUPAN = ['https://www.googleapis.com/auth/firebase.messaging']
TERKIRIM = []          # mode tiruan: [(token, judul, isi, data)]
TOKEN_DITOLAK = set()  # mode tiruan: token yang dianggap tidak berlaku lagi
_kred = {}
_kunci = threading.Lock()


def mode(c):
    m = c.get('FCM_MODE', 'otomatis')
    if m == 'otomatis':
        return 'aktif' if os.path.isfile(c['FCM_KREDENSIAL']) else 'nonaktif'
    return m


def _kredensial(path):
    from google.oauth2 import service_account
    with _kunci:
        if path not in _kred:
            _kred[path] = service_account.Credentials.from_service_account_file(path, scopes=CAKUPAN)
        return _kred[path]


def kirim(c, token, judul, isi, data=None):
    """Kirim satu notifikasi. Mengembalikan 'terkirim', 'token_tidak_berlaku', 'nonaktif', atau 'galat'."""
    m = mode(c)
    data = {k: str(v) for k, v in (data or {}).items()}
    if m == 'nonaktif':
        return 'nonaktif'
    if m == 'tiruan':
        if token in TOKEN_DITOLAK:
            return 'token_tidak_berlaku'
        TERKIRIM.append((token, judul, isi, data))
        return 'terkirim'
    import google.auth.transport.requests
    import requests
    kred = _kredensial(c['FCM_KREDENSIAL'])
    try:
        with _kunci:
            if not kred.valid:
                kred.refresh(google.auth.transport.requests.Request())
            akses = kred.token
        with open(c['FCM_KREDENSIAL'], encoding='utf-8') as f:
            project = json.load(f)['project_id']
        r = requests.post(
            'https://fcm.googleapis.com/v1/projects/%s/messages:send' % project,
            headers={'Authorization': 'Bearer ' + akses, 'Content-Type': 'application/json'},
            json={'message': {
                'token': token,
                'notification': {'title': judul, 'body': isi},
                'data': data,
                'android': {'priority': 'high', 'notification': {'channel_id': 'silakes_analyzer'}},
            }},
            timeout=15)
    except Exception as e:
        _log.error('FCM gagal dihubungi: %s', e)
        return 'galat'
    if r.status_code == 200:
        return 'terkirim'
    # Token aplikasi yang sudah dihapus (404 UNREGISTERED) atau token rusak (400 tentang registration token).
    if (r.status_code == 404 and 'UNREGISTERED' in r.text) or (r.status_code == 400 and 'registration token' in r.text):
        return 'token_tidak_berlaku'
    _log.error('FCM menolak pesan (%s): %s', r.status_code, r.text[:300])
    return 'galat'
