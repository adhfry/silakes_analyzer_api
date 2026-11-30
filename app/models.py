"""Tabel basis data prototipe. Nama tabel, kolom, dan tipe data mengikuti PDM pada BAB III (Gambar PDM)."""
from datetime import datetime

from .ekstensi import db

PANEL = ['kolesterol_total', 'hdl', 'ldl', 'trigliserida', 'urea', 'kreatinin']
FITUR = PANEL + ['jenis_kelamin', 'umur']

PERAN = ('petugas', 'admin')
STATUS_DETEKSI = ('perlu_ditinjau', 'tidak_ada_indikasi')
KEPUTUSAN = ('hasil_sesuai', 'verifikasi_identitas_spesimen', 'pemeriksaan_ulang')


def _waktu(w):
    return w.isoformat(timespec='seconds') if w else None


class Pengguna(db.Model):
    __tablename__ = 'pengguna'
    id_pengguna = db.Column(db.Integer, primary_key=True, autoincrement=True)
    nama = db.Column(db.String(100), nullable=False)
    username = db.Column(db.String(50), nullable=False, unique=True)
    kata_sandi = db.Column(db.String(255), nullable=False)
    peran = db.Column(db.String(10), nullable=False)
    status_aktif = db.Column(db.Boolean, nullable=False, default=True)
    dibuat_pada = db.Column(db.DateTime, nullable=False, default=datetime.now)
    # Username pegawai yang sama pada SiLAKES; dipakai untuk mengambil foto pegawai (baca saja).
    akun_silakes = db.Column(db.String(60))
    # Nama berkas foto akun di folder instance/foto: disalin dari data pegawai SiLAKES atau diunggah dari aplikasi.
    foto = db.Column(db.String(100))
    # 'silakes', 'unggah', atau 'dihapus'. Foto yang diunggah atau dihapus pengguna tidak ditimpa saat data pegawai
    # SiLAKES dibaca ulang.
    foto_sumber = db.Column(db.String(10))
    # Tujuan email OTP dan undangan akun.
    email = db.Column(db.String(120), unique=True)
    # Naik setiap kali kata sandi berubah, sehingga token JWT lama di perangkat lain tertolak.
    versi_token = db.Column(db.Integer, nullable=False, default=0)
    # Akun yang dihapus admin diarsipkan, tidak dibuang, agar riwayat tindak lanjutnya tetap utuh.
    dihapus_pada = db.Column(db.DateTime)
    dihapus_oleh = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'))
    alasan_hapus = db.Column(db.Text)
    # Akun baru dari admin menunggu pengguna membuat kata sandinya sendiri lewat kode undangan di email.
    menunggu_aktivasi = db.Column(db.Boolean, nullable=False, default=False)
    # Diisi saat akun diaktifkan dengan kode yang dikirim ke email ini. Email yang sudah terverifikasi tidak dapat
    # diubah admin, agar akun tidak dapat dialihkan ke email lain.
    email_terverifikasi_pada = db.Column(db.DateTime)

    @property
    def boleh_masuk(self):
        return self.status_aktif and self.dihapus_pada is None

    def ke_dict(self):
        return {'id_pengguna': self.id_pengguna, 'nama': self.nama, 'username': self.username,
                'email': self.email, 'peran': self.peran, 'status_aktif': self.status_aktif,
                'menunggu_aktivasi': bool(self.menunggu_aktivasi),
                'email_terverifikasi': self.email_terverifikasi_pada is not None,
                'dibuat_pada': _waktu(self.dibuat_pada), 'akun_silakes': self.akun_silakes,
                'ada_foto': bool(self.foto), 'foto_versi': self.foto, 'foto_sumber': self.foto_sumber}


TUJUAN_OTP = ('lupa_sandi', 'ubah_sandi', 'aktivasi', 'ubah_email')
STATUS_OTP = ('aktif', 'terverifikasi', 'dipakai', 'hangus', 'diganti')


class PermintaanOtp(db.Model):
    """Satu baris untuk setiap kode OTP yang dikirim (termasuk kirim ulang).

    Permintaan lupa kata sandi untuk akun yang tidak ada tetap dicatat dengan id_pengguna dan hash_kode
    kosong, agar jeda kirim ulang dan batas per jam berlaku sama dan respons tidak membedakan akun.
    """
    __tablename__ = 'permintaan_otp'
    id_permintaan = db.Column(db.Integer, primary_key=True, autoincrement=True)
    token_permintaan = db.Column(db.String(64), nullable=False, unique=True)
    # HMAC dari tujuan dan username atau email yang diketik, sehingga isian aslinya tidak disimpan.
    kunci_identitas = db.Column(db.String(64), nullable=False, index=True)
    id_pengguna = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), index=True)
    tujuan = db.Column(db.String(20), nullable=False)
    hash_kode = db.Column(db.String(64))
    # Hash kata sandi baru yang menunggu konfirmasi OTP (ubah kata sandi dari tab Akun).
    sandi_tertunda = db.Column(db.String(255))
    # Email baru yang menunggu konfirmasi OTP (ubah email dari tab Akun); kodenya dikirim ke email baru ini.
    email_tertunda = db.Column(db.String(120))
    hash_token_atur = db.Column(db.String(64))
    atur_sampai = db.Column(db.DateTime)
    alamat_ip = db.Column(db.String(45), nullable=False, index=True)
    percobaan_salah = db.Column(db.Integer, nullable=False, default=0)
    # Kode baru boleh dicoba lagi setelah waktu ini; jedanya bertambah setiap kali kode salah.
    coba_lagi_pada = db.Column(db.DateTime)
    status = db.Column(db.String(15), nullable=False, default='aktif')
    dibuat_pada = db.Column(db.DateTime, nullable=False, index=True)
    kedaluwarsa_pada = db.Column(db.DateTime, nullable=False)
    dipakai_pada = db.Column(db.DateTime)


class LogKeamanan(db.Model):
    """Catatan permintaan OTP, kode salah, dan perubahan kata sandi untuk penelusuran penyalahgunaan."""
    __tablename__ = 'log_keamanan'
    id_log = db.Column(db.Integer, primary_key=True, autoincrement=True)
    waktu = db.Column(db.DateTime, nullable=False, default=datetime.now, index=True)
    aksi = db.Column(db.String(30), nullable=False, index=True)
    id_pengguna = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), index=True)
    alamat_ip = db.Column(db.String(45))
    keterangan = db.Column(db.String(255))


class LogSinkronisasi(db.Model):
    __tablename__ = 'log_sinkronisasi'
    id_sinkronisasi = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_pengguna = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), nullable=False, index=True)
    waktu_mulai = db.Column(db.DateTime, nullable=False)
    waktu_selesai = db.Column(db.DateTime)
    jumlah_profil = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(db.String(20), nullable=False)

    def ke_dict(self):
        return {'id_sinkronisasi': self.id_sinkronisasi, 'id_pengguna': self.id_pengguna,
                'waktu_mulai': _waktu(self.waktu_mulai), 'waktu_selesai': _waktu(self.waktu_selesai),
                'jumlah_profil': self.jumlah_profil, 'status': self.status}


class ModelDeteksi(db.Model):
    __tablename__ = 'model_deteksi'
    id_model = db.Column(db.Integer, primary_key=True, autoincrement=True)
    versi = db.Column(db.String(20), nullable=False, unique=True)
    ambang = db.Column(db.Numeric(4, 3), nullable=False, default=0.5)
    tanggal_latih = db.Column(db.Date, nullable=False)
    roc_auc_validasi = db.Column(db.Numeric(5, 4), nullable=False)
    status_aktif = db.Column(db.Boolean, nullable=False, default=False)

    def ke_dict(self):
        return {'id_model': self.id_model, 'versi': self.versi, 'ambang': float(self.ambang),
                'tanggal_latih': self.tanggal_latih.isoformat(), 'roc_auc_validasi': float(self.roc_auc_validasi),
                'status_aktif': self.status_aktif}


class ProfilHasil(db.Model):
    __tablename__ = 'profil_hasil'
    id_profil = db.Column(db.Integer, primary_key=True, autoincrement=True)
    # Nomor surat hasil di SiLAKES. Bukan kunci asing karena berada pada basis data yang berbeda.
    id_surat_silakes = db.Column(db.Integer, nullable=False, unique=True)
    kode_pasien = db.Column(db.String(64), nullable=False, index=True)
    tanggal_periksa = db.Column(db.Date, nullable=False)
    jenis_kelamin = db.Column(db.String(1), nullable=False)
    umur = db.Column(db.Integer, nullable=False)
    kolesterol_total = db.Column(db.Numeric(8, 2), nullable=False)
    hdl = db.Column(db.Numeric(8, 2), nullable=False)
    ldl = db.Column(db.Numeric(8, 2), nullable=False)
    trigliserida = db.Column(db.Numeric(8, 2), nullable=False)
    urea = db.Column(db.Numeric(8, 2), nullable=False)
    kreatinin = db.Column(db.Numeric(8, 2), nullable=False)
    diambil_pada = db.Column(db.DateTime, nullable=False, default=datetime.now)
    # Nama pasien dari SiLAKES (baca saja), hanya untuk dashboard analitik dan laporan PDF (keputusan penulis 3).
    nama_pasien = db.Column(db.String(255))

    def ke_dict(self):
        d = {'id_profil': self.id_profil, 'id_surat_silakes': self.id_surat_silakes, 'kode_pasien': self.kode_pasien,
             'tanggal_periksa': self.tanggal_periksa.isoformat(), 'jenis_kelamin': self.jenis_kelamin,
             'umur': self.umur, 'diambil_pada': _waktu(self.diambil_pada)}
        d.update({p: float(getattr(self, p)) for p in PANEL})
        return d


class HasilDeteksi(db.Model):
    __tablename__ = 'hasil_deteksi'
    id_deteksi = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_profil = db.Column(db.Integer, db.ForeignKey('profil_hasil.id_profil'), nullable=False, index=True)
    id_model = db.Column(db.Integer, db.ForeignKey('model_deteksi.id_model'), nullable=False, index=True)
    peluang_anomali = db.Column(db.Numeric(5, 4), nullable=False)
    status_deteksi = db.Column(db.String(20), nullable=False, index=True)
    waktu_deteksi = db.Column(db.DateTime, nullable=False, default=datetime.now)
    # Petunjuk pola dari nilai SHAP (app/layanan/petunjuk.py) untuk profil perlu ditinjau: 'tertukar' (indikasi WBIT)
    # atau 'pengenceran'. Disimpan agar dashboard dapat menyaring dan menghitung per pola.
    pola_anomali = db.Column(db.String(15), index=True)

    profil = db.relationship('ProfilHasil')
    model = db.relationship('ModelDeteksi')
    kontribusi = db.relationship('KontribusiFitur', order_by='KontribusiFitur.peringkat', cascade='all, delete-orphan')
    tindak_lanjut = db.relationship('TindakLanjut', order_by='TindakLanjut.dicatat_pada.desc()')


class KontribusiFitur(db.Model):
    __tablename__ = 'kontribusi_fitur'
    id_kontribusi = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_deteksi = db.Column(db.Integer, db.ForeignKey('hasil_deteksi.id_deteksi'), nullable=False, index=True)
    nama_fitur = db.Column(db.String(30), nullable=False)
    nilai_fitur = db.Column(db.Numeric(8, 2), nullable=False)
    nilai_shap = db.Column(db.Numeric(8, 4), nullable=False)
    peringkat = db.Column(db.Integer, nullable=False)

    def ke_dict(self):
        return {'nama_fitur': self.nama_fitur, 'nilai_fitur': float(self.nilai_fitur),
                'nilai_shap': float(self.nilai_shap), 'peringkat': self.peringkat}


class TindakLanjut(db.Model):
    __tablename__ = 'tindak_lanjut'
    id_tindak_lanjut = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_deteksi = db.Column(db.Integer, db.ForeignKey('hasil_deteksi.id_deteksi'), nullable=False, index=True)
    id_pengguna = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), nullable=False, index=True)
    keputusan = db.Column(db.String(30), nullable=False)
    catatan = db.Column(db.Text)
    dicatat_pada = db.Column(db.DateTime, nullable=False, default=datetime.now)

    pengguna = db.relationship('Pengguna')

    def ke_dict(self):
        return {'id_tindak_lanjut': self.id_tindak_lanjut, 'id_deteksi': self.id_deteksi,
                'keputusan': self.keputusan, 'catatan': self.catatan, 'dicatat_pada': _waktu(self.dicatat_pada),
                'pengguna': {'id_pengguna': self.pengguna.id_pengguna, 'nama': self.pengguna.nama}}


KATEGORI_TIKET = ('saran', 'kritik', 'bug', 'lainnya')
STATUS_TIKET = ('baru', 'diproses', 'selesai')


class Tiket(db.Model):
    """Tiket layanan pelanggan dari petugas ke admin (P2.12)."""
    __tablename__ = 'tiket'
    id_tiket = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_pembuat = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), nullable=False, index=True)
    kategori = db.Column(db.String(10), nullable=False)
    judul = db.Column(db.String(100), nullable=False)
    status = db.Column(db.String(10), nullable=False, default='baru', index=True)
    dibuat_pada = db.Column(db.DateTime, nullable=False, default=datetime.now)
    # Waktu pesan atau perubahan status terakhir; daftar tiket diurutkan dari yang terbaru.
    diperbarui_pada = db.Column(db.DateTime, nullable=False, default=datetime.now, index=True)

    pembuat = db.relationship('Pengguna')
    pesan = db.relationship('PesanTiket', order_by='PesanTiket.id_pesan', back_populates='tiket')


class PesanTiket(db.Model):
    """Satu pesan obrolan di dalam tiket. Pesan dapat diubah atau ditarik selama belum dilihat penerima."""
    __tablename__ = 'pesan_tiket'
    id_pesan = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_tiket = db.Column(db.Integer, db.ForeignKey('tiket.id_tiket'), nullable=False, index=True)
    id_pengirim = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), nullable=False)
    isi = db.Column(db.Text, nullable=False)
    dikirim_pada = db.Column(db.DateTime, nullable=False, default=datetime.now)
    diubah_pada = db.Column(db.DateTime)
    ditarik_pada = db.Column(db.DateTime)
    # Diisi saat pihak penerima (petugas pembuat tiket, atau admin mana pun) pertama kali membuka tiket.
    dilihat_pada = db.Column(db.DateTime)

    tiket = db.relationship('Tiket', back_populates='pesan')
    pengirim = db.relationship('Pengguna')


KELOMPOK_NOTIFIKASI = ('tindakan', 'informasi')


class Notifikasi(db.Model):
    """Isi lonceng notifikasi per pengguna. Kelompok 'tindakan' berarti ada yang perlu dikerjakan penerima."""
    __tablename__ = 'notifikasi'
    id_notifikasi = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_pengguna = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), nullable=False, index=True)
    kelompok = db.Column(db.String(10), nullable=False)
    jenis = db.Column(db.String(30), nullable=False)
    judul = db.Column(db.String(120), nullable=False)
    isi = db.Column(db.String(255), nullable=False)
    # Tujuan saat notifikasi diketuk, misalnya {"tiket": 3} atau {"halaman": "hasil_deteksi"} (JSON).
    tautan = db.Column(db.String(120))
    dibuat_pada = db.Column(db.DateTime, nullable=False, default=datetime.now, index=True)
    dibaca_pada = db.Column(db.DateTime)


class PerangkatFcm(db.Model):
    """Token Firebase Cloud Messaging perangkat yang sedang masuk. Dihapus saat keluar atau bila ditolak FCM."""
    __tablename__ = 'perangkat_fcm'
    id_perangkat = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_pengguna = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), nullable=False, index=True)
    token = db.Column(db.String(255), nullable=False, unique=True)
    diperbarui_pada = db.Column(db.DateTime, nullable=False, default=datetime.now)


class KomentarIssue(db.Model):
    """Komentar pegawai pada issue (tiket yang tampil di daftar issue pegawai). Komentar dapat dibalas satu tingkat
    (id_induk), dan pengirim dapat menghapus komentarnya sendiri. Komentar yang dihapus dan masih memiliki balasan
    tetap tampil sebagai 'Komentar dihapus' agar balasannya tidak kehilangan konteks."""
    __tablename__ = 'komentar_issue'
    id_komentar = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_tiket = db.Column(db.Integer, db.ForeignKey('tiket.id_tiket'), nullable=False, index=True)
    id_induk = db.Column(db.Integer, db.ForeignKey('komentar_issue.id_komentar'), index=True)
    id_pengirim = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), nullable=False)
    isi = db.Column(db.Text, nullable=False)
    dibuat_pada = db.Column(db.DateTime, nullable=False, default=datetime.now)
    dihapus_pada = db.Column(db.DateTime)

    pengirim = db.relationship('Pengguna')


JENIS_PESAN_ADMIN = ('pemberitahuan', 'pesan')


class PesanAdmin(db.Model):
    """Pemberitahuan admin ke seluruh petugas, atau pesan admin ke satu petugas (misalnya teguran). Setiap
    penerima dapat membalas; balasan disimpan per petugas sehingga percakapannya hanya antara petugas itu dan admin."""
    __tablename__ = 'pesan_admin'
    id_pesan_admin = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_pengirim = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), nullable=False)
    jenis = db.Column(db.String(15), nullable=False)
    judul = db.Column(db.String(120), nullable=False)
    isi = db.Column(db.Text, nullable=False)
    dibuat_pada = db.Column(db.DateTime, nullable=False, default=datetime.now, index=True)

    pengirim = db.relationship('Pengguna')
    penerima = db.relationship('PenerimaPesanAdmin', back_populates='pesan')


class PenerimaPesanAdmin(db.Model):
    __tablename__ = 'penerima_pesan_admin'
    id_penerima_pesan = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_pesan_admin = db.Column(db.Integer, db.ForeignKey('pesan_admin.id_pesan_admin'), nullable=False, index=True)
    id_penerima = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), nullable=False, index=True)
    dibaca_pada = db.Column(db.DateTime)
    # Waktu balasan terakhir di percakapan ini; daftar diurutkan dari yang terbaru.
    diperbarui_pada = db.Column(db.DateTime, nullable=False, default=datetime.now)

    pesan = db.relationship('PesanAdmin', back_populates='penerima')
    pengguna = db.relationship('Pengguna')


class BalasanPesanAdmin(db.Model):
    """Satu balasan pada percakapan pesan admin dengan satu petugas (dari petugas itu atau dari admin)."""
    __tablename__ = 'balasan_pesan_admin'
    id_balasan = db.Column(db.Integer, primary_key=True, autoincrement=True)
    id_pesan_admin = db.Column(db.Integer, db.ForeignKey('pesan_admin.id_pesan_admin'), nullable=False, index=True)
    # Petugas pemilik percakapan; balasan admin juga dicatat dengan petugas yang dibalas.
    id_petugas = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), nullable=False, index=True)
    id_pengirim = db.Column(db.Integer, db.ForeignKey('pengguna.id_pengguna'), nullable=False)
    isi = db.Column(db.Text, nullable=False)
    dikirim_pada = db.Column(db.DateTime, nullable=False, default=datetime.now)
    # Pengirim dapat mengubah dan menghapus balasannya kapan saja; yang dihapus tampil sebagai "Balasan dihapus".
    diubah_pada = db.Column(db.DateTime)
    dihapus_pada = db.Column(db.DateTime)

    pengirim = db.relationship('Pengguna', foreign_keys=[id_pengirim])
