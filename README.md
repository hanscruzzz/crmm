# FOUR SEAS CRM — self-hosted application

Aplikasi Flask dengan login, role admin/supervisor/sales, database lead, import/export CSV, status lead, draft campaign, riwayat pesan, endpoint webhook dasar dan pengiriman template WhatsApp Cloud API.

## Status dan batas integrasi
- CRM, autentikasi, pengelolaan user, lead CRUD, CSV import/export, dashboard dan draft campaign berfungsi pada aplikasi yang dijalankan.
- WhatsApp sungguhan memerlukan Meta Business Portfolio, WhatsApp Business Account, nomor yang didaftarkan, access token, Phone Number ID, template approved, dan webhook HTTPS. Tidak ada blast tanpa persetujuan penerima.
- WhatsApp Inbox saat ini menyimpan pesan webhook dan log kirim template; UI chat balas bebas, assignment lanjutan, status delivery webhook dan validasi signature webhook harus diselesaikan sebelum produksi.
- Smart Lead Finder belum melakukan scraping live. Modul pencarian perlu API provider (misalnya Google Programmable Search) dan verifikasi manual. Tidak menjamin data publik menyatakan metode import borongan.
- SQLite cocok untuk uji internal satu server. Migrasikan ke PostgreSQL, backup, TLS, rate limiting, audit dan hardening sebelum multi-user produksi.

## Jalankan lokal (Windows)
1. Install Python 3.11+.
2. Buka folder project di PowerShell.
3. `py -m venv .venv`
4. `.venv\\Scripts\\Activate.ps1`
5. `pip install -r requirements.txt`
6. Salin `.env.example` menjadi `.env`, lalu atur environment (contoh PowerShell):
   `$env:SECRET_KEY='random-secret-panjang'`
   `$env:ADMIN_USERNAME='admin'`
   `$env:ADMIN_PASSWORD='PasswordUnikMinimal16Karakter'`
7. `python app.py`
8. Buka `http://127.0.0.1:5000`

Catatan: set environment sebelum menjalankan aplikasi. Akun awal dibuat saat database pertama kali diinisialisasi. Jika database sudah berisi akun, perubahan ADMIN_PASSWORD tidak otomatis mengganti password.

## Deploy Docker
1. Isi environment server berdasarkan `.env.example`; jangan commit `.env`.
2. `docker build -t four-seas-crm .`
3. Jalankan container dengan volume persisten untuk database dan reverse proxy HTTPS.
4. Untuk production, gunakan PostgreSQL terkelola dan konfigurasi secret manager.

## CSV
Header yang diterima: `company` (atau `nama_perusahaan`), `phone` (atau `whatsapp`), `email`, `website`, `address` (atau `alamat`), `category` (atau `kategori`), `product` (atau `produk`), `source_url`, `import_type`.

## Keamanan
Jangan mengirim access token/password melalui chat atau memasukkannya ke source code. Terapkan HTTPS, SECRET_KEY unik, password kuat, backup, least privilege, pembatasan akses jaringan, dan validasi signature webhook Meta sebelum penggunaan publik.
