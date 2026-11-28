# Layanan REST API SiLAKES Analyzer (Flask)

Layanan ini menyimpan hasil deteksi pada basis data prototipe, yaitu tujuh tabel PDM BAB III (`pengguna`, `log_sinkronisasi`, `model_deteksi`, `profil_hasil`, `hasil_deteksi`, `kontribusi_fitur`, `tindak_lanjut`). Data dibaca dari SiLAKES dengan akses **baca saja**, lalu dilayani ke aplikasi Android di `sistem/mobile`.

## Menyiapkan

```bash
cd sistem/api
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
export FLASK_APP=wsgi.py
.venv/Scripts/python.exe -m flask init-db
.venv/Scripts/python.exe -m flask impor-model --ringkasan ../../penelitian/hasil/ringkasan.json
.venv/Scripts/python.exe -m flask buat-admin --username ahda --nama "Ahda Firly Barori"
.venv/Scripts/python.exe -m flask foto-silakes --username ahda --akun-silakes ahda@labkesmas
.venv/Scripts/python.exe wsgi.py          # http://0.0.0.0:5000
```

Langkah-langkah di atas:

- `impor-model` menyalin `penelitian/hasil/<skenario>/model.json` dari skenario yang tercatat sebagai `skenario_model_akhir` (S2, 80:10:10), lalu menjadikannya model aktif dengan ambang 0,50.
- Pada saat pertama kali layanan dijalankan, kunci JWT dan garam kode pasien dibuat acak. Keduanya disimpan di `instance/rahasia.json`. Berkas ini jangan dibagikan. Bila garam berubah, kode pasien yang baru tidak akan cocok dengan kode lama.
- `buat-admin` membuat admin pertama, karena belum ada admin yang dapat membuatnya dari aplikasi. `foto-silakes` menautkan akun itu ke data pegawai SiLAKES dan menyalin foto serta emailnya (baca saja). Akun berikutnya dibuat admin dari aplikasi: form tambah akun memiliki isian *username* pegawai SiLAKES, dan layanan mengambil foto serta emailnya saat akun disimpan. `segarkan-pegawai` membaca ulang foto dan email semua akun tertaut; email yang sudah ada tidak ditimpa, begitu pula foto yang diunggah atau dihapus sendiri oleh pengguna (`pengguna.foto_sumber` bernilai `unggah` atau `dihapus`).
- `init-db` aman dijalankan ulang pada basis data lama. Tabel yang belum ada dibuat, dan kolom baru pada `KOLOM_TAMBAHAN` (`app/__init__.py`) ditambahkan bila belum ada. Kolom lama tidak pernah diubah atau dihapus.
- Aplikasi Android menerima alamat layanan saat dibangun (`--dart-define=API_URL=...`). Emulator memakai `http://10.0.2.2:5000`, yaitu alamat laptop dari dalam emulator.

## Sumber sinkronisasi

| Variabel | Bawaan | Arti |
|---|---|---|
| `SUMBER_SINKRON` | `ssh` | `ssh`: membaca SiLAKES produksi melalui host SSH. `berkas`: membaca TSV lokal (dipakai pytest). |
| `SILAKES_SSH_HOST` | `produli-server` | Nama host pada `~/.ssh/config`, memakai kunci SSH. Kata sandi server tidak disimpan di mana pun. Isi `lokal` bila layanan berjalan di server SiLAKES sendiri (produksi): perintah baca yang sama dijalankan tanpa SSH. |
| `SINKRON_SEJAK` | `2026-11-01` | Data sampai 31 Oktober 2026 dipakai untuk melatih model, sehingga basis data prototipe hanya memproses surat sesudah tanggal itu. Basis data uji black box memakai `2026-10-01`. |
| `DATABASE_URL` | SQLite `instance/prototipe.db` | Basis data uji: `sqlite:///D:/SKRIPSI_AHDA/sistem/api/instance/pengujian.db`. |

Pengamanan akses baca saja ada dua lapis:

1. Setiap sesi MySQL dibuka dengan `SET SESSION TRANSACTION READ ONLY`, sehingga server basis data menolak semua perintah tulis.
2. Sebelum dikirim, kueri diperiksa oleh `periksa_baca_saja`. Kueri yang memuat kata perintah tulis ditolak.

Bukti kedua lapis ada di `bukti_pengujian/bukti_akses_baca_saja.txt`.

Data yang diambil hanya:

- nomor surat;
- kode pasien hasil SHA-256 dengan garam (NIK, alamat, telepon, dan tanggal lahir tidak dibaca);
- nama pasien (`patients.name`), sejak T11 dan sesuai keputusan penulis, hanya untuk dashboard analitik dan laporan PDF; nama tidak menjadi fitur model;
- tanggal;
- jenis kelamin;
- umur;
- enam nilai panel;
- satuan dan baris nilai rujukan dari tabel parameter SiLAKES;
- untuk akun yang ditautkan: kolom `users.foto` beserta berkas fotonya di `storage/app/public/foto/` (dibaca dengan `cat`) dan kolom `users.email`, yang menjadi tujuan kode OTP. Nomor induk pegawai, telepon, dan alamat pegawai tidak dibaca.

Sinkronisasi bersifat bertahap. Setelah sinkronisasi berhasil, sinkronisasi berikutnya hanya membaca surat yang `updated_at`-nya tidak lebih awal dari waktu mulai sinkronisasi terakhir dikurangi 5 menit. Surat yang sudah tersimpan tidak dihitung ulang sebagai surat baru. Bila tidak ada surat baru, ringkasan sinkronisasi memberi tanda `ada_data_baru: false`.

Kolom Rujukan dan Ket pada detail hasil dihitung dengan aturan yang sama seperti `LabReferenceService` SiLAKES (`app/layanan/rujukan.py`):

- baris dicocokkan berdasarkan jenis kelamin;
- baris rujukan berbasis umur dalam hari dilewati;
- batas umur dalam tahun bersifat inklusif;
- baris pertama yang cocok menurut `sort_order` dipakai.

## Email OTP

Kode OTP dipakai untuk lupa kata sandi, ubah kata sandi, dan undangan akun baru. Aturannya (`app/layanan/otp.py`):

- kode 6 angka dari `secrets`, disimpan sebagai HMAC, berlaku 10 menit, dan sekali pakai;
- paling banyak 5 kali salah, setelah itu kode hangus;
- setelah kode salah, kode berikutnya baru diperiksa setelah jeda 10, 30, 60, 120 detik, lalu 5 menit (`OTP_JEDA_SALAH`); percobaan selama jeda dijawab 429 dengan `coba_lagi_dalam` dan tidak dihitung salah;
- kode undangan (tujuan `aktivasi`) berlaku 72 jam, hangus setelah salah 10 kali, dan tidak dihitung dalam batas per alamat IP; setelah kodenya benar, pengguna punya 60 menit untuk membuat kata sandi;
- jeda kirim ulang 60, 120, lalu 300 detik;
- paling banyak 5 permintaan per akun per jam (username dan email dihitung satu akun) dan 20 per alamat IP per jam;
- respons lupa kata sandi sama untuk akun yang ada dan yang tidak ada;
- setiap permintaan, kode salah, dan perubahan kata sandi dicatat di tabel `log_keamanan`;
- setelah kata sandi berubah, token JWT lama di perangkat lain ditolak (`pengguna.versi_token`).

| Variabel | Bawaan | Arti |
|---|---|---|
| `EMAIL_MODE` | `smtp` | `smtp` untuk server. `berkas` menulis email ke `FOLDER_KOTAK_SURAT` sebagai `.eml`, hanya untuk pengujian lokal. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_PENGIRIM` | kosong, port 587 | Hanya diisi bila ingin memakai akun email selain akun SiLAKES. Port 465 memakai SSL, port lain STARTTLS. |
| `FOLDER_KOTAK_SURAT` | `instance/kotak_surat` | Folder email untuk mode `berkas`. |
| `PROXY_TERPERCAYA` | `0` | Jumlah proxy di depan layanan. Produksi memakai `1` (nginx) agar IP klien dibaca dari `X-Forwarded-For`. |

Bila `SMTP_HOST` kosong, layanan memakai akun email SiLAKES. Kunci `MAIL_MAILER`, `MAIL_HOST`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_ENCRYPTION`, dan `MAIL_FROM_ADDRESS` dibaca dari `.env` SiLAKES (`SILAKES_ENV`) setiap kali email dikirim. Pembacaan ini hanya dilakukan bila layanan berjalan di server SiLAKES (`SILAKES_SSH_HOST=lokal`), sehingga kata sandi email tidak pernah dikirim lewat SSH atau disalin ke tempat lain.

`flask cek-email` menampilkan akun SMTP yang berlaku tanpa kata sandinya, lalu menguji login. `flask cek-email --kirim-ke <alamat>` juga mengirim satu email uji.

## Endpoint

| Metode | Jalur | Peran | Isi |
|---|---|---|---|
| POST | `/api/auth/masuk` | umum | `{username, kata_sandi}` → `{token, pengguna}`. Token JWT berlaku 8 jam. |
| GET | `/api/auth/saya` | semua | akun yang sedang masuk |
| POST | `/api/auth/lupa-sandi` | umum | `{identitas}` (username atau email) → 202 `{pesan, token_permintaan, berlaku_dalam, kirim_ulang_dalam, sisa_percobaan}`; 429 bila jeda atau batas berlaku |
| POST | `/api/auth/lupa-sandi/kirim-ulang` | umum | `{token_permintaan}` → kode baru, kode lama berstatus `diganti` |
| POST | `/api/auth/lupa-sandi/verifikasi` | umum | `{token_permintaan, kode}` → `{token_atur}` berlaku 10 menit |
| POST | `/api/auth/lupa-sandi/atur` | umum | `{token_atur, kata_sandi_baru, konfirmasi_kata_sandi}` |
| POST | `/api/otp/status` | umum | `{token_permintaan}` → status dan sisa waktu dalam detik, untuk hitung mundur di aplikasi |
| POST | `/api/akun/ubah-sandi` | semua | `{kata_sandi_saat_ini, kata_sandi_baru, konfirmasi_kata_sandi}` → kode dikirim ke email akun |
| POST | `/api/akun/ubah-sandi/kirim-ulang` | semua | `{token_permintaan}` |
| POST | `/api/akun/ubah-sandi/konfirmasi` | semua | `{token_permintaan, kode}` → `{token, pengguna}`; token baru untuk perangkat ini |
| PUT | `/api/akun/profil` | semua | `{nama}` (1 sampai 100 karakter, spasi dirapikan) → `{pesan, pengguna}`; dicatat `profil_diubah` |
| POST | `/api/akun/email` | semua | `{email, kata_sandi_saat_ini}` → 202, kode OTP tujuan `ubah_email` dikirim ke email baru; email yang sama ditolak 400, email milik akun lain 409. Email baru disimpan di `permintaan_otp.email_tertunda` sampai kode benar |
| POST | `/api/akun/email/kirim-ulang` | semua | `{token_permintaan}` |
| POST | `/api/akun/email/konfirmasi` | semua | `{token_permintaan, kode}` → `{pesan, pengguna}`; email dan `email_terverifikasi_pada` diganti, dicatat `email_diubah`, notifikasi keamanan akun dibuat; 409 bila email dipakai akun lain sementara itu |
| GET | `/api/ringkasan` | semua | jumlah per status, jumlah sudah ditindaklanjuti, tiga profil perlu ditinjau terbaru, sinkronisasi terakhir |
| GET | `/api/deteksi?status=&cari=&halaman=` | semua | daftar diurutkan dari peluang tertinggi, `jumlah_status` untuk cip saringan, `rentang_tanggal` |
| GET | `/api/deteksi/<id>` | semua | profil; panel dengan satuan, rujukan, dan keterangan; peluang; ambang; delapan kontribusi SHAP; nilai dasar; keluaran log-odds; riwayat tindak lanjut |
| POST | `/api/deteksi/<id>/tindak-lanjut` | petugas | `{keputusan, catatan}`, keputusan salah satu dari `hasil_sesuai`, `verifikasi_identitas_spesimen`, `pemeriksaan_ulang` |
| GET | `/api/admin/ringkasan` | admin | model aktif, ambang, sinkronisasi terakhir beserta jumlah perlu ditinjau dan tidak ada indikasi |
| POST | `/api/auth/aktivasi/verifikasi` | umum | `{username, kode}` dari email undangan → `{token_atur, berlaku_dalam, nama}`; username yang tidak ada dan akun yang sudah aktif dijawab sama (410) |
| POST | `/api/auth/aktivasi/atur` | umum | `{token_atur, kata_sandi_baru, konfirmasi_kata_sandi}`; akun aktif dan email ditandai terverifikasi |
| GET | `/api/admin/pengguna?peran=&q=&halaman=&per_halaman=` | admin | filter peran (`admin`, `petugas`, kosong untuk semua), pencarian nama atau username, paginasi di server (10 per halaman, paling banyak 50) → `{data, halaman, total, total_halaman, jumlah_peran}`; akun arsip tidak ikut |
| GET | `/api/admin/pengguna/unduh?format=xlsx\|pdf&peran=&q=` | admin | seluruh akun yang cocok dengan filter sebagai Excel atau PDF (`app/layanan/ekspor.py`); kata sandi tidak pernah ikut, dan teks berawalan `=` disimpan sebagai teks, bukan rumus |
| GET | `/api/admin/pegawai-silakes?akun=` | admin | email pegawai SiLAKES (baca saja, tanpa membaca berkas foto) untuk mengisi otomatis isian Email di form akun |
| POST | `/api/admin/pengguna` | admin | akun baru tanpa kata sandi: kata sandi acak yang tidak diketahui siapa pun, lalu email undangan berisi username dan kode aktivasi. Email wajib, atau diambil dari pegawai SiLAKES bila `akun_silakes` diisi. Isian `kata_sandi` ditolak. Akun tetap dibuat bila email gagal, dengan `undangan.terkirim=false` |
| PUT | `/api/admin/pengguna/<id>` | admin | ubah nama, username, email, peran, status aktif, dan tautan pegawai SiLAKES. Isian `kata_sandi` ditolak, email tidak boleh kosong, dan email yang terverifikasi saat aktivasi tidak dapat diubah. Mengganti email membatalkan kode yang sudah terkirim ke email lama. Admin tidak dapat menonaktifkan atau menurunkan peran akunnya sendiri. |
| POST | `/api/admin/pengguna/<id>/undangan` | admin | kirim ulang undangan untuk akun yang belum diaktifkan, dengan jeda kirim ulang yang sama seperti OTP |
| DELETE | `/api/admin/pengguna/<id>` | admin | `{alasan}` 5 sampai 500 karakter. Akun diarsipkan (`dihapus_pada`, `dihapus_oleh`, `alasan_hapus`), token dan kode OTP-nya tidak berlaku, riwayat tindak lanjut tetap utuh. Admin tidak dapat menghapus dirinya sendiri atau admin aktif terakhir. |
| POST, DELETE | `/api/admin/pengguna/<id>/foto` | admin | unggah atau hapus foto akun lain, aturan sama dengan `/api/akun/foto` |
| GET | `/api/dashboard?dari=&sampai=&pola=&status=&keputusan=&petugas=&satuan=&halaman=` | semua | dashboard analitik (`app/layanan/dashboard.py`): `ringkasan` (diperiksa, kejadian, perlu ditinjau per pola, sudah dan belum ditindaklanjuti per keputusan terakhir), `tren` per hari, minggu (mulai Senin), atau bulan dengan periode kosong tetap 0, `riwayat` berhalaman (20) berisi nama pasien, dan `pilihan` filter. Tanpa tanggal: 30 hari yang berakhir pada tanggal pemeriksaan terbaru. `diperiksa` hanya mengikuti rentang tanggal; angka tindak lanjut hanya menghitung profil perlu ditinjau |
| GET | `/api/dashboard/unduh` | semua | laporan PDF seluruh kejadian sesuai filter yang sama: tanggal periksa dan deteksi, nomor surat, nama dan kode pasien, pola dan peluang, keputusan, petugas, dan waktunya, beserta kotak ringkasan |
| GET, POST | `/api/tiket?status=&halaman=` | semua; POST hanya petugas | layanan pelanggan (`app/api_tiket.py`): petugas melihat tiketnya sendiri dan membuat tiket `{kategori: saran, kritik, bug, lainnya; judul 3 sampai 100 karakter; isi}`; admin melihat semua tiket. Daftar berisi `jumlah_status`, pratinjau pesan terakhir, dan `belum_dibaca` |
| GET | `/api/tiket/<id>` | pembuat dan admin | tiket dan pesannya; pesan dari pihak lain ditandai dilihat (`dilihat_pada`) dan notifikasi tiket itu ikut terbaca |
| POST | `/api/tiket/<id>/pesan` | pembuat dan admin | `{isi}` paling banyak 2000 karakter; balasan pertama admin mengubah status Baru menjadi Diproses; tiket Selesai menolak pesan (409) |
| PUT, DELETE | `/api/tiket/<id>/pesan/<id_pesan>` | pengirim | ubah atau tarik pesan sendiri selama belum dilihat penerima (UPDATE bersyarat); pesan yang ditarik dikosongkan dan notifikasinya yang belum dibaca dihapus |
| PUT | `/api/tiket/<id>/status` | admin | `{status: baru, diproses, selesai}`; pembuat diberi tahu |
| GET, POST | `/api/notifikasi`, `/api/notifikasi/jumlah`, `/api/notifikasi/<id>/baca`, `/api/notifikasi/baca-semua` | semua | lonceng: kelompok `tindakan` (tiket baru dan pesan petugas bagi admin, profil baru yang perlu ditinjau bagi petugas) dan `informasi` (balasan dan status tiket, keamanan akun, akun undangan aktif). `jumlah` juga memuat `tiket_aktif`, yaitu jumlah tiket milik pengguna yang berstatus `diproses` (titik merah pada tombol Butuh Bantuan?) |
| POST, DELETE | `/api/perangkat` | semua | `{token}` token FCM perangkat; satu token hanya milik akun yang terakhir masuk di ponsel itu |
| WebSocket | `/api/ws` | semua | header `Authorization: Bearer <token>`; layanan mengirim peristiwa kecil (`pesan_baru`, `pesan_diubah`, `pesan_ditarik`, `pesan_dilihat`, `status_tiket`, `tiket`, `notifikasi`) tanpa isi pesan, lalu aplikasi mengambil data lewat REST. Pengguna yang tidak terhubung dikirimi notifikasi FCM HTTP v1 (`app/layanan/fcm.py`) |
| GET | `/api/pengguna/<id>/foto` | semua | foto akun; petugas hanya fotonya sendiri, admin semua akun. Aplikasi menambahkan `?v=<foto_versi>` agar foto baru tidak tertutup cache |
| POST, DELETE | `/api/akun/foto` | semua | unggah (multipart, isian `foto`) atau hapus foto akun sendiri. JPG atau PNG, paling besar 2 MB; diputar sesuai EXIF, diperkecil ke 512 piksel, disimpan ulang sebagai JPEG tanpa metadata (`app/layanan/foto.py`) |
| GET, PUT | `/api/admin/ambang` | admin | ambang model aktif, 0 sampai 1 |
| POST | `/api/admin/sinkronisasi` | admin | menjalankan sinkronisasi dan deteksi, mengembalikan ringkasan hasil |

Status akun diperiksa pada setiap permintaan. Token milik akun yang dinonaktifkan langsung ditolak dengan 401.

Status deteksi ditentukan dengan aturan yang sama seperti pada evaluasi penelitian (`penelitian/src/eksperimen.py`): profil dengan **peluang > ambang** diberi status `perlu_ditinjau`, selebihnya `tidak_ada_indikasi`.

Nilai dasar SHAP diambil setelah penjelas TreeSHAP menghitung satu prediksi. Sebelum itu, `expected_value` milik pustaka SHAP masih berupa taksiran dan selisihnya terhadap nilai dasar sebenarnya 0,0038.

## Produksi

Layanan produksi: `https://analyzer.silakes.labkesdasumenep.id`, di VPS yang sama dengan SiLAKES. Polanya mengikuti situs lain di VPS tersebut: nginx sebagai *reverse proxy*, sertifikat dari certbot, dan proses dijaga supervisor.

| Bagian | Lokasi di VPS |
|---|---|
| Kode (klon repo ini) | `/var/www/analyzer.silakes.labkesdasumenep.id` |
| Lingkungan Python | `.venv` di folder yang sama (Python 3.12) |
| Basis data prototipe, kunci, model, foto | `instance/`, milik `www-data`, tidak ada di repo |
| Proses | supervisor `silakes-analyzer` (`deploy/silakes-analyzer.conf`), gunicorn `127.0.0.1:5065` |
| Nginx | `deploy/analyzer.silakes.labkesdasumenep.id`, HTTPS ditambahkan certbot |
| Log | `/var/log/silakes-analyzer.log`, `/var/log/nginx/analyzer.silakes.*.log` |

Memperbarui kode:

```bash
cd /var/www/analyzer.silakes.labkesdasumenep.id
git pull
.venv/bin/pip install -r requirements.txt     # bila requirements berubah
sudo -u www-data env SILAKES_SSH_HOST=lokal .venv/bin/flask --app wsgi.py init-db   # bila tabel berubah
sudo -u www-data env SILAKES_SSH_HOST=lokal .venv/bin/flask --app wsgi.py segarkan-pegawai   # foto dan email pegawai
sudo -u www-data env SILAKES_SSH_HOST=lokal .venv/bin/flask --app wsgi.py segarkan-nama-pasien   # nama pasien profil lama (baca saja)
# FCM (sekali saja): salin kunci service account ke instance/firebase-service-account.json, pemilik www-data, izin 600.
# WebSocket: pasang ulang konfigurasi nginx (deploy/analyzer.silakes.labkesdasumenep.id, blok /api/ws), lalu
# sudo nginx -t && sudo systemctl reload nginx; supervisor memakai --threads 32 (deploy/silakes-analyzer.conf).
sudo -u www-data env SILAKES_SSH_HOST=lokal .venv/bin/flask --app wsgi.py cek-email          # akun SMTP dan login
sudo supervisorctl restart silakes-analyzer
```

Catatan pemasangan revisi sidang (28 November 2026, commit `b9515bc`): folder `instance/` dicadangkan ke `/var/backups/silakes-analyzer/` sebelum `init-db`; `init-db` menambah kolom dan tabel baru tanpa menghapus data (980 profil, 101 perlu ditinjau tetap utuh). Berkas nginx di server memuat blok HTTPS milik certbot, sehingga berkas `deploy/analyzer.silakes.labkesdasumenep.id` tidak disalin utuh: hanya blok `location /api/ws` yang disisipkan sebelum `location /`, lalu `nginx -t` dan `systemctl reload nginx`. Konfigurasi supervisor disalin utuh, lalu `supervisorctl reread` dan `update`. Uji asap: `POST /api/auth/masuk` kosong 400, `PUT /api/akun/profil` tanpa token 401, WebSocket 101, dan aplikasi rilis dari emulator mendapat 401 untuk akun yang tidak ada.

Perintah `flask` lain (misalnya `buat-admin`, `impor-model`) dijalankan dengan cara yang sama, sebagai `www-data` dan dengan `SILAKES_SSH_HOST=lokal`, agar berkas di `instance/` tetap milik proses layanan.

## Pengujian

```bash
.venv/Scripts/python.exe -m pytest -v
```

`tests/test_api.py` berisi 19 uji:

1. login benar dan salah;
2. akun nonaktif ditolak;
3. tanpa token dan token rusak;
4. petugas tidak dapat membuka menu admin;
5. sinkronisasi mengikuti aturan persiapan data;
6. daftar, detail (termasuk sifat aditif SHAP), dan tindak lanjut;
7. admin mengelola pengguna;
8. token akun yang dinonaktifkan langsung ditolak;
9. admin tidak dapat mengunci dirinya sendiri;
10. ambang;
11. ringkasan admin memuat sinkronisasi terakhir;
12. klasifikasi rujukan sama dengan SiLAKES;
13. sinkronisasi tanpa surat baru;
14. status memakai aturan lebih dari ambang;
15. nilai dasar SHAP aditif sejak model dimuat;
16. kueri baca saja menolak kata perintah tulis;
17. akun baru ditautkan ke pegawai SiLAKES beserta fotonya, dan username SiLAKES yang tidak ada ditolak (reset kata sandi oleh admin dihapus pada T10);
18. foto akun hanya untuk pemilik dan admin, dan kueri foto pegawai hanya membaca kolom foto;
19. petunjuk pola pengenceran dan tertukar.

`tests/test_otp.py` berisi 18 uji email OTP. Waktu disimulasikan dengan jam tiruan, dan email dibaca dari kotak surat berkas:

1. alur lupa kata sandi lengkap, termasuk aturan kata sandi baru dan sesi lama yang berakhir;
2. respons sama untuk akun yang ada, tidak ada, nonaktif, dan tanpa email;
3. kode hangus setelah lima kali salah;
4. kode kedaluwarsa setelah 10 menit;
5. jeda kirim ulang 60, 120, dan 300 detik, lalu batas 5 per jam;
6. hitung mundur tetap sama saat halaman OTP dibuka ulang;
7. akun yang tidak ada mengikuti jeda yang sama;
8. batas 20 permintaan per alamat IP per jam;
9. batas akun dihitung gabungan username dan email;
10. akun arsip ditolak;
11. email gagal pada lupa kata sandi tetap disamarkan;
12. ubah kata sandi dengan OTP, termasuk permintaan milik akun lain;
13. kirim ulang pada ubah kata sandi memakai jeda yang sama;
14. ubah kata sandi dikunci setelah lima kali kata sandi saat ini salah;
15. ubah kata sandi tanpa email dan saat email gagal;
16. migrasi menambah kolom tanpa mengubah data lama;
17. dan 18. dua permintaan bersamaan tidak dapat memakai kode atau token atur yang sama.

`tests/test_foto.py` berisi 6 uji foto akun: unggah diperkecil menjadi JPEG tanpa EXIF, ganti foto menghapus berkas lama dan mengubah versi, hapus foto, berkas yang ditolak (bukan gambar, GIF, lebih dari 2 MB, permintaan lebih dari 3 MB, tanpa berkas, tanpa masuk), foto unggahan tidak ditimpa foto SiLAKES, dan foto SiLAKES yang dihapus pengguna tidak diambil kembali.

`tests/test_pengguna.py` berisi 24 uji manajemen pengguna (T10): undangan dan aktivasi lengkap, jawaban aktivasi yang sama untuk username tidak ada dan akun aktif, kode undangan kedaluwarsa 72 jam dan hangus setelah salah 10 kali dengan jeda 10, 30, 60, 120 detik lalu 5 menit, kirim ulang undangan, lupa kata sandi yang juga mengaktifkan akun undangan, email wajib, email undangan gagal, undangan tidak menghabiskan batas IP, admin tidak dapat mengisi kata sandi, arsip dengan alasan beserta riwayat tindak lanjut yang tetap utuh, admin tidak dapat menghapus dirinya sendiri, filter peran dan paginasi (termasuk `%` yang bukan wildcard), unduh Excel aman dari rumus dan unduh PDF, email terverifikasi yang tidak dapat diubah atau ditimpa SiLAKES, pencarian email pegawai SiLAKES, dan foto akun oleh admin. Uji mutasi: 21 kerusakan yang sengaja dibuat pada aturan T10 semuanya tertangkap.

`tests/test_tiket.py` berisi 12 uji layanan pelanggan (T12): pembuatan tiket dan notifikasi admin, petugas hanya melihat tiketnya sendiri, obrolan dua arah dengan status dilihat dan status otomatis, ubah dan tarik pesan sebelum dilihat, status tiket oleh admin, lonceng (kelompok, jumlah, tanda baca, tautan tiket yang persis), notifikasi otomatis (sinkronisasi, kata sandi diubah, akun undangan aktif), peristiwa WebSocket dan FCM hanya bila penerima tidak terhubung, token perangkat, token yang ditolak FCM dihapus, FCM nonaktif tanpa kunci, dan satu uji WebSocket sungguhan lewat server lokal berutas. FCM memakai mode tiruan sehingga uji tidak menghubungi Google. Uji mutasi: 16 dari 17 tertangkap; yang lolos adalah pemeriksaan "sudah dilihat" yang juga dijaga UPDATE bersyarat.

`tests/test_dashboard.py` berisi 12 uji dashboard analitik (T11). Data uji dibuat dengan tanggal, status, pola, dan tindak lanjut yang diketahui, lalu angka dashboard dibandingkan dengan kueri SQL langsung: ringkasan per pola dan per keputusan terakhir, setiap filter (pola, status, keputusan termasuk belum, petugas), tren harian, mingguan, dan bulanan beserta batas periode, rentang bawaan 30 hari, filter tidak valid, riwayat berurutan dan berhalaman dengan nama pasien, PDF sesuai filter dan isinya (nama pasien, keputusan, petugas; nama yang belum dibaca ditulis tanda strip), sinkronisasi yang menyimpan nama pasien dan pola yang sama dengan halaman detail, migrasi yang mengisi pola hasil lama, `segarkan-nama-pasien`, dan kueri nama pasien yang hanya membaca. Uji mutasi: 15 dari 15 kerusakan yang sengaja dibuat pada logika dashboard tertangkap.

`tests/test_email.py` berisi 8 uji email akun. Server SMTP diganti tiruan, sehingga tidak ada email sungguhan yang dikirim:

1. kueri pegawai hanya membaca foto dan email;
2. email akun diambil dari pegawai SiLAKES, email isian admin didahulukan, dan email kembar ditolak;
3. akun lama mendapat email saat tautan disimpan ulang;
4. `segarkan-pegawai` mengisi email yang kosong tanpa menimpa email yang ada;
5. pengaturan SMTP dibaca dari `.env` SiLAKES;
6. kode OTP lupa kata sandi terkirim lewat SMTP SiLAKES dengan STARTTLS dan login;
7. `cek-email` tidak menampilkan kata sandi;
8. `cek-email` melaporkan login yang gagal.

Log terakhir: `bukti_pengujian/log_pytest_layanan.txt` (103 lulus, 28 November 2026). Pengujian black box di emulator dijelaskan pada `sistem/mobile/README.md`.
