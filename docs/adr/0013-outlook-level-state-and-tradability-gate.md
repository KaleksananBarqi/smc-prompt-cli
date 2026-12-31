# ADR-0013: Outlook Level State (`smc_outlook_state.v1`), Validasi Read-Only, & Tradability Verdict ("Tutup Laptop Gate")

Memperkenalkan kontrak state kejadian level harga (*Outlook Level State*, skema `smc_outlook_state.v1`) yang dibaca `smc-prompt-cli` secara *read-only* lewat `--outlook-state <PATH>` pada mode `--outlook` (`smc-outlook/v1`, non-breaking), sekaligus menambahkan **Tradability Verdict** (`ACTIVE` | `SELECTIVE` | `STAND ASIDE`) di `smc-outlook` dengan pengayaan data aliran/partisipasi FlowState Vault MCP (`coin`).

## Status
Accepted

## Konteks
Setelah `ADR-0012` meluncurkan mode Market Outlook (`--outlook` / `--otl`) dan skill `smc-outlook`, alur pemakaian harian berkembang menjadi siklus otomatis yang dijalankan oleh AI harness + script pemantau harga eksternal (mis. cron harian jam 12:30 WIB + polling harga publik 0-token untuk notifikasi grup Telegram). Dalam alur ini muncul dua kebutuhan nyata:
1. **Outlook harian tidak boleh "lupa ingatan":** Tanpa konteks kejadian sejak outlook terakhir, run hari berikutnya tidak mengetahui apakah level BSL/SSL kemarin sudah tersentuh, berapa kali EQ dites, atau apakah level *Invalidation* (batal bias) kemarin sudah ditembus *close* candle.
2. **Kebutuhan filter "apakah market hari ini layak ditradingkan atau tutup laptop saja?":** Bagian 5 `smc-outlook` sebelumnya langsung meminta rekomendasi 1–2 simbol terbersih, sehingga LLM cenderung memaksakan watchlist bahkan ketika seluruh basket berada di *Broadening/Chop*, *Too Narrow*, volatilitas terkompresi, atau partisipasi pasar mati.

## Keputusan
1. **Peran `smc-prompt-cli` Bersifat *Read-Only* dengan Kontrak `smc_outlook_state.v1`:**
   - `smc-prompt-cli` tidak menulis atau memutasi file state outlook (tanpa flag ekspor dua arah di fase ini), karena daftar level final yang diumumkan ke grup—terutama *Invalidation* (batal bias) dan level `[FAKTA-MCP]`—baru terbentuk setelah LLM selesai menyusun outlook.
   - CLI menyediakan flag khusus **`--outlook-state <PATH>`** (tanpa variabel lingkungan global agar state tidak bocor antar basket) dan membatasi cakupannya pada mode `--outlook` terlebih dahulu, dengan parser/renderer terisolasi di modul mandiri `smc_prompt/outlook_state.py`.

2. **Pemisahan Status Faktual dari Status Notifikasi & Kosakata Layer A:**
   - Status kejadian di state file dikunci ke tiga nilai faktual murni: **`untested`**, **`touched`** (wick/harga menyentuh), dan **`closed_through`** (close candle timeframe acuan menembus level), terpisah tegas dari istilah kalkulasi OHLC Layer A (`wick_sweep`, `reclaim_sweep`, `pending_break`, `broken`) serta terpisah dari flag notifikasi Telegram (`notified`) di sisi script pemantau.
   - Mendukung transisi progresif (`untested` → `touched` → `closed_through`) serta pencatatan `touch_count`, `first_touched_at_utc`, `closed_through_at_utc`, `direction` (`above` | `below`), `watch_mode` (`touch` | `close`), `prior_bias` per simbol (`bullish` | `bearish` | `neutral`), dan `note` singkat opsional (maks 60 karakter).

3. **Guard Validasi Ramah Cron & Anti-Bug Pemisah Ribuan:**
   - **File belum ada:** *graceful skip* dengan warning di `stderr` (tidak menggagalkan cron run pertama).
   - **File kedaluwarsa:** bila melewati `expires_at_utc` (atau batas fallback horizon `>36 jam` untuk `DAILY`, `>9 hari` untuk `WEEKLY`), blok state di-skip penuh dengan warning di `stderr` agar level basi tidak mencemari prompt LLM.
   - **Simbol parsial & normalisasi:** simbol dinormalisasi (`BTC` ↔ `BTCUSDT` untuk kripto) dan disaring otomatis hanya untuk simbol yang sedang dianalisis.
   - **Sanity check skala harga:** setiap level yang terpaut terlalu ekstrem dari harga pasar sekarang (`>50%`, mis. bug pemisah ribuan Indonesia `49.627` vs `49627`) ditolak per-level dengan warning jelas di `stderr`.

4. **Penempatan Per-Simbol Inline & Kompatibilitas Non-Breaking `smc-outlook/v1`:**
   - Blok `Prior Outlook (...)` dirender per simbol tepat di bawah header `## <SYMBOL>` pada `outlook_payload_only.j2` dan `outlook_compact.j2` untuk menjaga akurasi asosiasi angka antar-simbol dan efisiensi token (~25–45 token per simbol).
   - Protokol tetap **`smc-outlook/v1`** (non-breaking): tanpa `--outlook-state`, output payload 100% identik; dengan `--outlook-state`, `smc-outlook` membaca blok tersebut sebagai **`[FAKTA-STATE]`**.

5. **Tradability Verdict ("Tutup Laptop Gate") & Upgrade FlowState MCP (`coin`):**
   - Menambahkan penilaian **Tradability Verdict** (`ACTIVE` | `SELECTIVE` | `STAND ASIDE`) di `smc-outlook` berdasarkan kombinasi `[FAKTA]` Layer A (`Market Regime`, `Middle Chop 25%–75%`, `Too Narrow <2.0xATR`, `VolRatio <0.75x`, QT `NON-Q` / `Asia Q1`), `[FAKTA-STATE]` (seluruh level `untested` atau `INVALIDATION` baru `closed_through`), dan `[FAKTA-MCP]`.
   - Pada protokol FlowState Vault MCP (`FlowState-MCP: OPTIONAL`), panggilan simbol jangkar ditingkatkan dari `levels` menjadi **`coin`** (satu call yang sudah mencakup seluruh field `levels` sekaligus menambahkan `volume_zscore_1h/4h/24h`, `taker_delta_1h/4h/24h_usd`, `oi_change_4h_pct`, `funding_8h_pct`, `long_short_account_ratio_binance`, dan `liq_long/short_4h_usd`), guna mendeteksi *dead market* (`volume_zscore_4h < -0.5` + OI datar), *equilibrium chop* (harga lengket di `vwap_day`/`vwap_week` sementara PDH/PDL `untouched`), atau *two-sided whipsaw*.
   - Bila verdict bernilai **`STAND ASIDE`**, Bagian 5 (`Invalidation & Watchlist Focus`) **wajib** merekomendasikan **0 simbol (Tutup Laptop)** tanpa memaksakan watchlist, tetap mematuhi pagar anti-setup `ADR-0012`.

## Relasi dengan ADR Terdahulu
- **Memperluas ADR-0012** (non-breaking): mempertahankan `OUTLOOK_PROTOCOL_VERSION = "smc-outlook/v1"`, arsitektur 2-tier tanpa LTF, pagar anti-setup, dan pola *MCP-Optional Two-Layer*, sambil memperkaya konteks lintas-hari (`--outlook-state`) dan kualitas filter tradability.
- **Mengadopsi pola keamanan `qt_bridge.py` (ADR-0008):** memakai validasi `Decimal` ketat, batas ukuran file JSON, normalisasi simbol, dan isolasi modul tanpa panggilan jaringan.

## Konsekuensi & Kompromi
- **Positif:**
  - *Market Outlook* menjadi peta bias yang berkesinambungan antar-hari dengan tambahan token sangat kecil (~25–45 token/simbol).
  - Menjawab langsung kebutuhan praktis trader ("layak trade atau tutup laptop?") dengan dasar objektif Layer A + FlowState Vault tanpa melanggar pagar anti-setup.
  - Kontrak `smc_outlook_state.v1` terdokumentasi jelas di repo (`README.md`, `ADR-0013`, `docs/plans/`) sehingga AI harness dan script pemantau bisa langsung mengikutinya.
- **Kompromi / Risiko:**
  - Penulisan file state awal bergantung pada disiplin format harness/LLM; dimitigasi oleh contoh kontrak eksplisit di `README.md` dan guard validasi skala harga (`>50%`) di CLI.
  - Pengguna yang sudah memasang skill `smc-outlook` perlu menjalankan ulang `smc-prompt --export-skill --outlook` untuk mendapatkan aturan `[FAKTA-STATE]` dan *Tradability Verdict* terbaru.
