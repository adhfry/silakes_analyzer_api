from flask_sock import Sock
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()
# WebSocket untuk pesan tiket dan notifikasi realtime (app/api_tiket.py).
sock = Sock()
