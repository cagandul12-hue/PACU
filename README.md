# PACU – Pantau Akuisisi & Capaian Unit

Dashboard Streamlit untuk memantau akuisisi harian, target produk, dan capaian karyawan. Data tersimpan permanen di
Supabase (atau Firebase) dan tersinkron otomatis antar perangkat.

## Aturan hitung
- **Base point** = Σ (jumlah × bobot produk). **Achievement karyawan** = base point ÷ target group × 100
  (target group per bulan: R01 = 6, R02 = 10, R03 = 15, R04 = 20; periode lebih dari satu bulan dikalikan jumlah bulan).
- **Capaian produk** = realisasi ÷ target cabang × 100. Status: ≥ 100% *Achieved*, ≥ 80% *On Track*, < 80% *Need Push*.
- **Bobot bawaan**: Livin' Mandiri 1, Livin' Merchant 1, MCY/MTI 0,5, EDC 1, MTR 1, MTB 5, Prioritas 5, Deposito 5, Kopra 2.
  Bobot, target, dan nama produk punya **riwayat per bulan**: perubahan berlaku mulai bulan yang dipilih dan tidak
  mengubah bulan-bulan sebelumnya.
- Group karyawan di leaderboard/rekap mengikuti group pada input terakhirnya.
- Input tanpa karyawan tetap dihitung di realisasi produk, tetapi tidak masuk leaderboard/capaian karyawan.

### Satuan dan arah target
- Satuan produk: **Jumlah**, **Rupiah**, atau **Persen**. Jumlah dan Rupiah dijumlahkan sepanjang periode; **Persen**
  memakai *nilai input terbaru* (posisi, bukan penjumlahan).
- Target dan realisasi boleh **desimal** (koma gaya Indonesia: `1,5%`, `1.000.000,2`, maksimal 3 angka di belakang
  koma). Semua nominal ditampilkan **lengkap** (tanpa singkatan M/jt), mis. `Rp 10.000.000.000`.
- **Arah target**: *Naik = bagus* (default) atau *Turun = bagus (batas maksimal)* untuk indikator seperti NPL / Kol 2.
  Untuk "turun = bagus", target dianggap batas: di bawah/sama dengan batas = **Aman**, di atas batas = **Lewat Batas**.
  Nama yang mengandung NPL, Kol 2–5, atau DPD otomatis diset "turun = bagus" (bisa diubah manual). Indikator Persen
  "turun = bagus" yang belum pernah diisi tampil **Belum diisi**, bukan Aman, dan tidak ikut rata-rata kartu.

## Fitur
- **Filter periode global** – Bulan ini, Per bulan, Per tahun, Hari ini, 7 hari terakhir, Bulan lalu, Semua waktu, Kustom.
  Berlaku untuk KPI, ringkasan, leaderboard, rekap, dan detail. Tombol ◀ ▶ pindah antar bulan.
- **📊 Ringkasan**
  - KPI, capaian per group (R01–R04), dan **pengingat belum input**: panel "⏰ N karyawan belum input ≥ 3 hari kerja"
    (hari kerja Senin–Jumat, batas bisa 1/2/3/5/7, dihitung dari seluruh riwayat input) lengkap dengan teks siap
    salin ke WhatsApp.
  - **Kartu target & realisasi produk** – ringkas dan tinggi menyesuaikan isi (susunan masonry, tanpa kotak kosong).
    Pil status ada di pojok kanan atas. Satu kartu bisa punya beberapa **bagian** (mis. Kopra = Ureg + Usak, atau
    Booking/Bade/NPL/Kol 2) dengan satuan, target, bobot, dan arah sendiri; tiap bagian satu baris ringkas, klik untuk
    rincian.
  - **Kategori kartu** (mis. Kredit Consumer, DPK) yang bisa dilipat, dengan ringkasan % di judulnya.
  - **Geser kartu bebas**: tekan-tahan lalu geser untuk mengurutkan, menaruh di bawah produk lain, atau memindahkan ke
    **kategori lain** (termasuk kategori kosong dan "Tanpa Kategori"). Tersimpan untuk semua perangkat. Di HP
    halaman ikut bergulir saat kartu diseret ke tepi layar. Tombol "↺ Reset urutan" mengembalikan urutan bawaan.
  - Ikon pensil/hapus per kartu, tombol ＋ untuk produk baru, **🗓️ Atur Target Bulanan** (target & bobot semua produk
    sekaligus, bisa disalin dari bulan lain), dan **🗂️ Kategori**.
  - Filter **🎯 Tampilkan yang perlu didorong saja** (capaian < 80% atau indikator yang lewat batas). Saat filter
    aktif, geser kartu dinonaktifkan.
  - Periode lebih dari satu bulan menampilkan tabel *Rincian per Bulan*.
  - **Bagikan Ringkasan** – gambar PNG/JPG dan teks WhatsApp (ikut aturan arah target).
- **✍️ Input Harian**
  - Form cepat; tanggal dan karyawan tetap tersimpan setelah simpan. Perhitungan poin otomatis. Karyawan boleh kosong
    (dengan konfirmasi).
  - Kolom **Rupiah** berformat titik ribuan dan menerima **singkatan**: `45 M`, `45 miliar`, `1,5 jt`, `500 rb`, `2 T`
    – otomatis menjadi angka lengkap.
  - Kolom **Persen** menampilkan nilai terakhir tercatat dan tanggalnya (nilai terbaru, tidak dijumlah).
  - **Peringatan angka tidak wajar** sebelum simpan (lebih dari 5× rata-rata input sebelumnya, atau ≥ 50% target bulan
    itu dalam satu input untuk produk Rupiah / target ≥ 10), digabung dengan konfirmasi "tanpa karyawan".
  - **↶ Batalkan** selama 15 detik setelah simpan: input dihapus dan isian form dikembalikan untuk diperbaiki.
- **🏆 Leaderboard** – podium 3 teratas + tabel ranking dengan filter group/karyawan.
- **👥 Karyawan** – tambah karyawan, rekap per produk, hapus karyawan (dengan konfirmasi).
- **🗂️ Detail Input** – klik baris untuk **Edit** (dialog) atau **Hapus** (konfirmasi).
- **⬇️ Export & Backup** – XLSX/PDF dengan pilihan dataset (Product Target & Realization Summary, Leaderboard,
  Detail Input Harian; file berawalan `pacu-`), serta backup & restore JSON.
- **🔒 Kunci mode edit (opsional)** – isi `edit_pin` di Secrets; tanpa PIN semua orang bisa mengedit. Mode edit
  terkunci otomatis lagi setelah 1 jam, dan PIN salah 5 kali ditahan 1 menit.
- **🌙 Mode gelap** – toggle di bagian atas (pilihan diingat lewat `?tema=gelap` di alamat). Tampilan menyesuaikan
  layar HP (kartu satu kolom di layar sempit, tombol hapus dipisah dari tombol edit).

## Menjalankan lokal
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```
Aplikasi memerlukan penyimpanan Supabase (atau Firebase) yang diisi lewat `.streamlit/secrets.toml`
(lihat di bawah). Tanpa secrets, aplikasi menampilkan kotak "🔧 Cek koneksi penyimpanan" berisi petunjuk nama
secret yang terbaca. Untuk Streamlit Community Cloud, `packages.txt` memasang font yang dipakai gambar ringkasan.
Fitur hitung-mundur Batalkan butuh Streamlit ≥ 1.37 (di versi lama tombolnya tetap ada, hanya tanpa hitung mundur).

## Penyimpanan Supabase (data permanen & sinkron antar perangkat)
1. Jalankan `supabase_setup.sql` sekali di Supabase (SQL Editor). Seluruh data disimpan sebagai satu baris JSON
   di tabel `pacu_state`.
2. Isi di Streamlit Cloud → Settings → Secrets (lihat `.streamlit/secrets.toml.example`):
   ```toml
   supabase_url = "https://<project-id>.supabase.co"
   supabase_key = "<secret key>"
   supabase_table = "pacu_state"     # opsional
   edit_pin = "123456"               # opsional: kunci mode edit
   ```
3. Perangkat lain memperbarui tampilan otomatis sekitar 8 detik setelah ada data baru.

Data awal (karyawan, target, contoh input) diambil dari `data/seed.json` saat baris pertama dibuat.
Ubah `seed.json` bila ingin memulai dari data kosong.

> **Catatan:** seluruh data berada dalam satu baris, dan setiap simpan menulis ulang seluruhnya. Dua orang yang
> menyimpan hampir bersamaan bisa saling menimpa. Rutin unduh backup JSON di tab Export & Backup.

## Opsi: Firebase Realtime Database
```toml
firebase_db_url = "https://<project-id>-default-rtdb.<region>.firebasedatabase.app"
firebase_auth = ""                 # opsional: database secret / token bila Rules tidak terbuka
firebase_node = "raceDashboard"    # opsional: nama node data (default ini agar data lama tetap terbaca)
```
Database Rules harus mengizinkan akses REST dari aplikasi ini. Firebase dipakai hanya bila `supabase_url` dan
`supabase_key` tidak diisi.

## Struktur
```
app.py                tampilan Streamlit (kartu, form, dialog, tab)
core.py               logika hitung, katalog produk, arah target, pengingat, export XLSX/PDF, penyimpanan
share.py              ringkasan untuk dibagikan: teks WhatsApp dan gambar PNG/JPG (Pillow)
cards_component.py    komponen papan kartu yang bisa digeser (SortableJS), antar kategori
packages.txt          paket sistem untuk Streamlit Cloud (fonts-dejavu-core)
data/seed.json        data awal
assets/               logo & ikon
tests/                python tests/test_core.py   (logika)
                      python tests/smoke_stub.py  (menjalankan app.py dengan Streamlit tiruan)
```
`core.py` dan `share.py` tidak bergantung pada Streamlit sehingga bisa diuji terpisah.

## Data yang disimpan
`employees`, `records`, `productTargets`, `targetHistory`, `weightHistory`, `nameHistory`, `customProducts`,
`productParts`, `productWeights`, `productNames`, `removedProducts`, `productOrder`, `categories`,
`productCategory`, `productDirection`. Semuanya ikut backup/restore JSON.
