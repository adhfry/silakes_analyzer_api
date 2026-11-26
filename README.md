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
- `buat-admin` membuat admin pertama, karena belum ada admin yang dapat membuatnya dari aplikasi. `foto-silakes` menautkan akun itu ke data pegawai SiLAKES dan menyalin foto serta emailnya (baca saja). Akun berikutnya dibuat admin dari aplikasi: form tambah akun memiliki isian *username* pegawai SiLAKES, dan layanan mengambil foto serta emailnya saat akun disimpan. `segarkan-pegawai` membaca ulang foto dan email semua akun tertaut; email yang sudah ada tidak ditimpa.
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
- kode pasien hasil SHA-256 dengan garam (nama, NIK, alamat, telepon, dan tanggal lahir tidak dibaca);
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

Kode OTP dipakai untuk lupa kata sandi dan ubah kata sandi. Aturannya (`app/layanan/otp.py`):

- kode 6 angka dari `secrets`, disimpan sebagai HMAC, berlaku 10 menit, dan sekali pakai;
- paling banyak 5 kali salah, setelah itu kode hangus;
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
| GET | `/api/ringkasan` | semua | jumlah per status, jumlah sudah ditindaklanjuti, tiga profil perlu ditinjau terbaru, sinkronisasi terakhir |
| GET | `/api/deteksi?status=&cari=&halaman=` | semua | daftar diurutkan dari peluang tertinggi, `jumlah_status` untuk cip saringan, `rentang_tanggal` |
| GET | `/api/deteksi/<id>` | semua | profil; panel dengan satuan, rujukan, dan keterangan; peluang; ambang; delapan kontribusi SHAP; nilai dasar; keluaran log-odds; riwayat tindak lanjut |
| POST | `/api/deteksi/<id>/tindak-lanjut` | petugas | `{keputusan, catatan}`, keputusan salah satu dari `hasil_sesuai`, `verifikasi_identitas_spesimen`, `pemeriksaan_ulang` |
| GET | `/api/admin/ringkasan` | admin | model aktif, ambang, sinkronisasi terakhir beserta jumlah perlu ditinjau dan tidak ada indikasi |
| GET, POST | `/api/admin/pengguna` | admin | daftar dan tambah akun; `akun_silakes` opsional menautkan akun ke pegawai SiLAKES dan mengambil foto serta emailnya (400 bila pegawai tidak ditemukan atau emailnya sudah dipakai akun lain); `email` yang diisi admin didahulukan |
| PUT | `/api/admin/pengguna/<id>` | admin | ubah nama, username, email, peran, status aktif, tautan pegawai SiLAKES, dan reset kata sandi (`kata_sandi` baru). Email kosong pada akun tertaut diisi dari SiLAKES. Admin tidak dapat menonaktifkan atau menurunkan peran akunnya sendiri. |
| GET | `/api/pengguna/<id>/foto` | semua | foto akun; petugas hanya fotonya sendiri, admin semua akun |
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
sudo -u www-data env SILAKES_SSH_HOST=lokal .venv/bin/flask --app wsgi.py cek-email          # akun SMTP dan login
sudo supervisorctl restart silakes-analyzer
```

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
17. akun baru ditautkan ke pegawai SiLAKES beserta fotonya, username SiLAKES yang tidak ada ditolak, dan reset kata sandi;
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

`tests/test_email.py` berisi 8 uji email akun. Server SMTP diganti tiruan, sehingga tidak ada email sungguhan yang dikirim:

1. kueri pegawai hanya membaca foto dan email;
2. email akun diambil dari pegawai SiLAKES, email isian admin didahulukan, dan email kembar ditolak;
3. akun lama mendapat email saat tautan disimpan ulang;
4. `segarkan-pegawai` mengisi email yang kosong tanpa menimpa email yang ada;
5. pengaturan SMTP dibaca dari `.env` SiLAKES;
6. kode OTP lupa kata sandi terkirim lewat SMTP SiLAKES dengan STARTTLS dan login;
7. `cek-email` tidak menampilkan kata sandi;
8. `cek-email` melaporkan login yang gagal.

Log terakhir: `bukti_pengujian/log_pytest_layanan.txt` (18 lulus). Pengujian black box di emulator dijelaskan pada `sistem/mobile/README.md`.
