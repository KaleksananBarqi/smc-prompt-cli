# Riset: Integrasi Logika & Model Quarterly Theory ke dalam Payload Prompt `smc-prompt-cli`

- **Tanggal:** 2026-12-05
- **Konteks Proyek:** `smc-prompt-cli` (Layer A deterministik Python + Layer B Jinja2 prompt `prompt_template.j2`)
- **Riset Pendahulu:** [2026-12-05-quarterly-theory-prompt-timing-and-pinets.md](2026-12-05-quarterly-theory-prompt-timing-and-pinets.md)
- **Sumber Primer:**
  1. **Video 1 (Trader Daye):** *Introduction to Quarterly Theory (Something You Shouldn't Know)* (`https://youtu.be/SG9gkRXRhis`), transkrip lokal `/home/arthex1204/Documents/buku/Introduction to Quarterly Theory (Something You Shouldn't Know)_a-en.srt`.
  2. **Video 2 (Complete QT + ICT System):** *My Complete Trading Strategy (Quarterly Theory + ICT)* (`https://youtu.be/WIZV0op8F6w`), transkrip lokal `/home/arthex1204/Documents/buku/My Complete Trading Strategy (Quarterly Theory + ICT)_a-en.srt`.
  3. **Kode & Kontrak `smc-prompt-cli`:**
     - `smc_prompt/quarterly_theory.py`
     - `smc_prompt/config.py` (`TIMEFRAME_PRESETS`, `fetch_limit`, `render_candles`, `fmt_session_killzone`)
     - `smc_prompt/structure_analyzer.py` (`detect_swings`, `compute_level_status_with_age`, `detect_fvg`, `detect_order_blocks`, `detect_range_box`, `classify_market_regime`)
     - `smc_prompt/models.py` (`REQUIRED_PLACEHOLDERS`, `OPTIONAL_PLACEHOLDERS`)
     - `smc_prompt/template_renderer.py` (`DERIVATIVES_CONTEXT_VAR`, `BTC_BENCHMARK_VAR`, `_template_env`)
     - `smc_prompt/market_context.py` (`format_btc_benchmark_line`, `fetch_btc_benchmark_context`)
     - `smc_prompt/templates/prompt_template.j2` (Bagian 1, 4, 5, 6)
     - `integrations/pinescript/QuarterlyTheory.pine`
     - `docs/adr/0002-binance-first-enrichment-and-optional-context.md`, `docs/adr/0003-anti-front-run-dual-entry-and-poi-proximity-filter.md`, `docs/adr/0006-market-regime-range-trading-playbook-and-sweep-recency.md`
     - `tests/test_golden_render.py`, `tests/conftest.py`, `tests/test_phase5_features.py`, `tests/test_quarterly_theory.py`

---

## Ringkasan Eksekutif

1. **Apakah logika Quarterly Theory (QT) bisa dimasukkan ke payload prompt `smc-prompt-cli`?**
   **Ya, sangat bisa**—dengan pembagian tugas yang tegas: **Python (Layer A)** mengekstrak fakta waktu & level QT secara deterministik (`[FAKTA]`), sedangkan **LLM (Layer B)** memadukan konteks QT tersebut dengan narasi HTF DOL, Regime Pasar, dan POI untuk memilih eksekusi (`[INFERENSI]`). Saat ini `smc_prompt/quarterly_theory.py` baru dipakai untuk *soft warning* di CLI/Wizard (`cli.py:931-945`) dan sengaja tidak menyentuh payload prompt (`quarterly_theory.py:4`).
2. **Klarifikasi Kritis soal "Harga Tembus TDO → Cari Reversal karena Manipulasi":**
   Dalam sumber primer QT, **tidak semua penembusan True Day Open (TDO, `00:00 NY`) berarti harus mencari reversal!**
   - TDO berfungsi sebagai **filter Discount/Premium berbasis waktu** yang tunduk pada **HTF Bias / Draw on Liquidity (DOL)**:
     - **Bullish Bias:** cari entry **di bawah** TDO (`Discount`). Jika harga turun menembus TDO di Q2/Q3, sapuan tersebut diperlakukan sebagai **Judas Swing (Manipulation)** untuk mencari **Long Reversal kembali ke atas TDO** (*hanya* jika struktur/HTF mendukung Bullish dan muncul konfirmasi MSS/IFVG/Turtle Soup).
     - **Bearish Bias:** cari entry **di atas** TDO (`Premium`). Jika harga naik menembus TDO, cari **Short Reversal kembali ke bawah TDO**.
   - Sebaliknya, jika penembusan TDO terjadi **searah HTF DOL** dengan *displacement* dan *retest* di sisi baru, itu adalah **Expansion / Continuation**, bukan manipulasi yang boleh dilawan (*fade*). Jika prompt hanya diberi aturan naif *"tembus TDO = counter-trend reversal"*, AI akan melawan tren kuat saat sesi London/NY sedang ekspansi.
3. **Model QT Terbaik untuk `smc-prompt-cli`:**
   - **Tier 1 (Siap Masuk Prompt Sekarang — Single-Asset & Deterministik):**
     1. *True Open Filter & Manipulation vs Expansion* (`TDO 00:00 NY`, `TLO 01:30 NY`, `TNYO 07:30 NY`, `TWO Senin 18:00 NY`).
     2. *Asia Q1 Range (`18:00–00:00 NY`) + Sweep Status + Q1 Barometer* (range sempit vs *overextended* thd ATR).
     3. *Daily / 90-Minute / Macro Window Phase Context* (menjaga agar tidak agresif di Q1 Asia atau saat DOL harian sudah tercapai di Q4).
   - **Tier 2 (Tahap Lanjutan — Butuh Ekstensi Detektor / Multi-Asset):**
     4. *Inverse FVG (IFVG) + Displacement* & *Clean Turtle Soup* sebagai pembeda trigger entry di `structure_analyzer.py`.
     5. *Auto Sequential SMT (SSMT) & Hidden SSMT* (mulai dari altcoin vs `BTCUSDT` di `market_context.py`, lalu Triad opsional seperti `EURUSD/GBPUSD` atau `XAUUSD/XAGUSD`).
   - **Tier 3 (Jangan Dipaksakan ke Prompt):**
     6. Pelabelan kaku *AMDX vs XAMD* per kuartal (ditinggalkan sendiri oleh Video 2 di `00:08:21–00:08:58`).
     7. *Micro Cycle (22,5 menit / 30 detik)* (tidak punya resolusi data di preset `5m`/`15m`/`1h`).
     8. *Red-Folder News Filter* sebagai syarat keras tanpa API kalender ekonomi.

---

## Bagian 1 — Katalog Model Quarterly Theory Berdasarkan Sumber Primer

### Model 1: *True Open Filter & Manipulation vs Expansion*
- **Sumber Primer:**
  - Video 1 (`00:05:35–00:07:10`): *True Open* adalah harga pembukaan **awal Q2** di setiap siklus. Aturan dasarnya: **Bullish → beli di bawah True Open; Bearish → jual di atas True Open**.
  - Video 2 (`00:47:42–00:52:44`, `01:34:06–01:34:29`): Untuk eksekusi intraday NY, pembicara menyederhanakan fokus hanya pada dua level: **True Day Open (`00:00 NY`, valid hingga `18:00 NY`)** dan **True Session Open (`07:30 NY`, valid hingga `12:00 NY`)**. Jika tren sangat kuat dan harga tidak kembali ke TDO `00:00 NY`, trader cukup memakai True Session Open `07:30 NY` (`00:51:00–00:51:18`).
- **Daftar True Opens (Waktu NY):**
  - *True Week Open (TWO):* Senin `18:00 NY` (`00:06:40`).
  - *True Day Open (TDO):* `00:00 NY` (`00:06:44`).
  - *True London Open (TLO):* `01:30 NY` (`00:06:55`).
  - *True NY Session Open (TNYO):* `07:30 NY` (`00:06:59`).
  - *True Afternoon Open:* `13:30 NY` (`00:07:02`).
- **Matriks Keputusan: Kapan Tembusan TDO = Manipulasi (Reversal) vs Ekspansi (Continuation)?**

| Bias HTF / DOL Utama (`prompt_template.j2` Bag. 1) | Posisi & Aksi Harga thd TDO (`00:00 NY`) | Klasifikasi QT | Aksi yang Benar untuk Prompt |
| :--- | :--- | :--- | :--- |
| **Bullish** (DOL di atas / `BSL`) | Harga **turun menembus di bawah TDO** (apalagi sambil menyapu Asia Low / SSL) lalu *reclaim* / MSS naik | **Q2/Q3 Judas Swing (Manipulation)** | **Cari Long Reversal** (diskon di bawah TDO, target kembali ke atas TDO → BSL/HTF DOL). |
| **Bullish** (DOL di atas / `BSL`) | Harga sudah **di atas TDO**, menembus swing high dengan *displacement* (FVG/OB searah) | **Expansion / Continuation** | Jangan *fade* Short hanya karena "di atas TDO"! Cari **Continuation Long** dari *pullback* FVG/OB (atau tunggu True Session Open `07:30 NY` sebagai filter sekunder). |
| **Bearish** (DOL di bawah / `SSL`) | Harga **naik menembus di atas TDO** (apalagi sambil menyapu Asia High / BSL) lalu *reclaim* / MSS turun | **Q2/Q3 Judas Swing (Manipulation)** | **Cari Short Reversal** (premium di atas TDO, target turun ke bawah TDO → SSL/HTF DOL). |
| **Bearish** (DOL di bawah / `SSL`) | Harga sudah **di bawah TDO**, menembus swing low dengan *displacement* | **Expansion / Continuation** | Jangan *fade* Long hanya karena "di bawah TDO"! Cari **Continuation Short** dari *pullback* FVG/OB / TNYO. |

- **Sinergi dengan `smc-prompt-cli`:** Sangat cocok dengan `Mode Sweep / Reversal`, `Mode Range Mean-Reversion` (*Deviation-First*), dan `Mode Continuation` di `prompt_template.j2:171-177`.

---

### Model 2: *Q1 Barometer & Asia Q1 Range Sweep*
- **Sumber Primer:**
  - Video 1 (`00:04:53–00:05:23`): Q1 adalah barometer algoritmik. Jika **Q1 overextended**, Q2 cenderung **consolidate**; jika **Q1 tight range**, Q2 cenderung **expand**.
  - Video 1 (`00:02:17–00:02:40`, `00:07:21–00:08:20`): Di siklus Daily, **Q1 = Asia (`18:00–00:00 NY`)**. High/Low Q1 Asia menjadi kolam likuiditas awal yang paling sering disapu saat **Q2 London (`00:00–06:00 NY`)** atau awal **Q3 NY (`06:00–12:00 NY`)**.
- **Mekanisme & Syarat Valid:**
  1. Hitung `Asia Q1 High`, `Asia Q1 Low`, `Asia Q1 Mid (50%)`, dan `Width = High - Low`.
  2. Bandingkan `Width` terhadap `ATR(1d)` (atau rata-rata range sesi): apakah `Tight (<0.40x ATR_1d)`, `Normal`, atau `Overextended (>0.80x ATR_1d)`.
  3. Lacak apakah `Asia Q1 High` atau `Asia Q1 Low` sudah berstatus `untested`, `wick_sweep`, `reclaim_sweep`, atau `broken`.
- **Validasi vs Invalidasi:**
  - Jika `Asia Q1 = Tight` dan Q2 London baru menyapu satu sisi (`wick_sweep`/`reclaim_sweep`) + membalik melintasi TDO → sinyal manipulasi kuat menuju sisi seberang Asia Range sebagai DOL terdekat.
  - Jika `Asia Q1 = Overextended` → turunkan ekspektasi breakout agresif di awal London karena Q2 berisiko konsolidasi.

---

### Model 3: *AMDX vs XAMD vs Fraktal AMD*
- **Sumber Primer:**
  - Video 1 (`00:07:15–00:09:50`):
    - **AMDX:** Q1 *Accumulation* → Q2 *Manipulation* (*Judas Swing*) → Q3 *Distribution* (fase terbaik) → Q4 *X* (*Continuation/Reversal* di HTF PD Array).
    - **XAMD:** Q1 *Continuation/Reversal* → Q2 *Accumulation* → Q3 *Manipulation* → Q4 *Distribution*. Meski profil berubah ke XAMD, posisi **True Open tetap di pembukaan Q2** untuk menyaring *Judas Swing* Q3 (`00:09:12–00:09:44`).
  - Video 2 (`00:08:21–00:08:58`, `01:26:28–01:27:27`): Pembicara **menolak pelabelan kaku AMDX/XAMD per kuartal** (*"skip the XAMD... I don't use that anymore"*), dan memindahkan **AMD menjadi konsep fraktal** di dalam MMXM, struktur swing, dan OHLC candle.
- **Kesimpulan untuk Prompt:**
  - **Jangan** memaksa LLM melabeli *"hari ini pasti AMDX"* atau *"hari ini pasti XAMD"* berdasarkan nomor kuartal semata.
  - Cukup gunakan prinsip **Fraktal AMD** (yang sudah selaras dengan `Inducement Sweep → MSS → FVG/OB → DOL` di `prompt_template.j2`) ditambah fakta kuartal mana yang sedang berjalan dan apakah `Asia Q1` sudah tersapu.

---

### Model 4: *90-Minute Cycle & Macro Window Execution Model*
- **Sumber Primer:**
  - Video 1 (`00:02:40–00:04:36`): Setiap sesi 6 jam dibagi 4 kuartal × 90 menit.
  - Video 2 (`00:11:12–00:11:22`, `00:56:28–00:56:50`): Siklus 90-menit terbaik di NY adalah **`09:00–10:30 NY`** (`Q3` dari NY AM `06:00–12:00 NY`), dengan jendela algo **Macro Windows** `09:45–10:15 NY`, `10:45–11:15 NY`, dan `11:45–12:15 NY` (dua pertama berprobabilitas tertinggi).
- **Mekanisme:**
  - Dalam satu blok 90 menit, kuartal 90m ke-1 (`Q1`, mis. `00:00–01:30` atau `06:00–07:30 NY`) sering membentuk range awal; kuartal ke-2 (`Q2`, pasca `01:30` atau `07:30 NY`) memicu manipulasi; kuartal ke-3 (`Q3`, mis. `03:00–04:30` London atau `09:00–10:30` NY) melahirkan ekspansi utama.
  - **Filter Waktu di Prompt:** `quarterly_theory.py` sudah menghitung `daily_quarter`, `cycle_90m_quarter`, `is_best_ny_90m`, dan `macro_window`. Bila fakta ini masuk ke payload prompt (bukan cuma `stderr`), LLM dapat menyesuaikan keyakinan setup (mis. `Q1 Asia` → preferensi `PENDING` menunggu sweep Q2; `NY 09:00–10:30 / Macro` → bobot waktu tinggi).

---

### Model 5: *Q4 / X-Phase Continuation vs Reversal & Daily DOL Exhaustion*
- **Sumber Primer:**
  - Video 1 (`00:07:55–00:08:20`): Di fase akhir (`Q4 / X`), harga melanjutkan distribusi atau berbalik arah jika membentur **HTF PD Array** (Weekly/Daily/4H key level sesuai mapping `1m→15m`, `5m→1h`, `15m→4h`, `1h→Daily`, `4h→Weekly` di `00:08:28–00:08:54`).
  - Video 2 (`01:04:42–01:05:00`, `02:18:04–02:18:19`): Aturan keras—**jika DOL harian / target likuiditas utama sudah tersapu bersih, STOP mencari entry baru** pada sisa hari (terutama memasuki Q4 NY PM `12:00–18:00 NY`).
- **Dampak bagi `smc-prompt-cli`:** Sangat efektif untuk mencegah LLM memaksakan *chase entry* di Q4 NY PM atau tepat setelah PDH/PDL sudah tersapu dan menghasilkan `NO VALID SETUP` yang lebih disiplin.

---

### Model 6: *Cracks in Correlation (SSMT, Hidden SSMT, PSP, PC, PG, SMT Fill, SMT MSS)*
- **Sumber Primer:** Video 2 (`00:05:40–00:35:20`, `01:21:40–01:30:55`).
- **Mekanisme Kunci:**
  1. **Sequential SMT (SSMT):** membandingkan **highest high / lowest low kuartal sebelumnya** antar aset berkorelasi (Triad: `ES/NQ/YM`, `DXY/EURUSD/GBPUSD`, atau `BTC/ETH/SOL` pada HTF). Berlaku pula untuk **Kamis–Jumat** dan **Jumat–Senin** (`01:51:32–01:52:03`, `02:10:00`).
  2. **Hidden SSMT (probabilitas tertinggi, `01:21:40–01:22:27`):** kedua aset sama-sama menyapu wick high/low kuartal sebelumnya, namun pada **Timeframe Sync** (`Monthly→4h`, `Weekly→1h`, `Daily→15m`, `90m→5m`), satu aset *close candle* menembus *highest/lowest close* kuartal sebelumnya, sedangkan pasangannya gagal *close* menembus.
  3. **Precision Swing Point (PSP) (`00:21:23–00:24:19`):** fractal 3-candle swing di mana warna close candle ekstrem berlawanan antar-aset Triad.
  4. **Precision Candle (PC) / Precision Gap (PG) / SMT Fill / SMT MSS:** varian lanjutan untuk validasi FVG dan shift struktur lintas-aset.

---

### Model 7: *Entry Confirmation Models (Displacement + IFVG & Clean Turtle Soup)*
- **Sumber Primer:** Video 2 (`00:59:17–01:02:23`, `01:15:55–01:17:46`).
- **Dua Trigger Entry Utama:**
  1. **Synced-TF Displacement + Inverse FVG (IFVG):** ada candle *displacement* pada Timeframe Sync (`15m` untuk Daily, `5m` untuk 90m) yang **menutup penuh (*close through*) sebuah FVG berlawanan** sehingga FVG tersebut berbalik fungsi menjadi support/resistance (IFVG).
  2. **Clean Turtle Soup:** *wick sweep* bersih menembus level likuiditas/kuartal sebelumnya **tanpa** candle *displacement* yang meneruskan tembusan, lalu candle segera **close kuat kembali masuk/berlawanan** searah *HTF orderflow* dan valid terhadap *True Open*.

---

## Bagian 2 — Analisis Kelayakan Integrasi ke `smc-prompt-cli` (Tiering & Matriks)

### 2.1 Audit Ketersediaan Data per Preset (`smc_prompt/config.py`)

Di `smc_prompt/config.py:459-507` dan `939-955`, jumlah bar yang di-fetch ke Layer A (`structure_analyzer.py`) adalah `requested + 50` (`HTF=140`, `MTF=236`, `LTF=242` bar), sedangkan yang dicetak ke tabel CSV prompt (`template_renderer.py:601-605`) adalah **`20` HTF, `30` MTF, `40` LTF** (kecuali `--full-candles`).

| Preset | Tier (`HTF/MTF/LTF`) | Fetch Window (`140 / 236 / 242`) | Render CSV (`20 / 30 / 40`) | Kecukupan untuk Level QT di Layer A (Python) |
| :--- | :--- | :--- | :--- | :--- |
| **`intraday`** *(Default)* | `1d / 1h / 15m` | `140h / 236j / 60,5j` | `20h / 30j / 10j` | **Sangat Cukup:** `15m` (`60,5j`) mencakup `TDO (00:00)`, `TLO (01:30)`, `TNYO (07:30)`, & `Asia Q1 (18:00–00:00)`; `1h` mencakup `TWO (Senin 18:00)`. |
| **`balanced`** | `4h / 1h / 15m` | `23,3h / 236j / 60,5j` | `3,3h / 30j / 10j` | **Sangat Cukup:** identik di MTF & LTF dengan `intraday`; selaras penuh dengan *Daily Sync (`15m`)* & *Weekly Sync (`1h`)*. |
| **`sniper`** | `4h / 1h / 5m` | `23,3h / 236j / 20j 10m` | `3,3h / 30j / 3j 20m` | **Cukup s/d Awal NY PM:** hanya LTF `5m` yang punya resolusi `:30` (`01:30` & `07:30 NY`). Setelah pukul `14:10 NY`, awal `Asia Q1 (18:00 NY)` mulai keluar dari fetch window `5m` (`20j 10m`)—bisa diambil fallback dari MTF `1h` (jam penuh `18:00–00:00` akurat pada `1h`!). |
| **`scalp`** | `1h / 15m / 5m` | `5,8h / 59j / 20j 10m` | `20j / 7,5j / 3j 20m` | **Sangat Cukup:** MTF `15m` (`59j`) menutup penuh `TDO`, `TLO`, `TNYO`, dan `Asia Q1` meski fetch `5m` hanya `20j 10m`. |
| **`swing`** | `1d / 4h / 1h` | `140h / 39,3h / 242j` | `20h / 5h / 40j` | **Cukup untuk TWO, TDO, & Asia Q1** via LTF `1h` (`10j`). **Tidak** memiliki resolusi `:30` untuk `01:30` & `07:30 NY` (wajar karena fokus Weekly Q1–Q4). |

**Temuan Penting:**
Karena **render tail CSV LTF hanya 40 bar** (`3j 20m` di `5m`, `10j` di `15m`), saat pengguna me-generate prompt di sesi NY AM (`09:30 NY`), **LLM tidak lagi melihat candle `00:00 NY` (TDO), `01:30 NY` (TLO), maupun awal `Asia Q1 (18:00–23:30 NY)` di tabel CSV LTF!**
Oleh karena itu, **satu-satunya cara agar LLM mengetahui harga pasti TDO, TLO, TNYO, dan Asia Q1 tanpa menebak-nebak adalah menghitungnya di Python dari `fetch_limit` penuh (`236`/`242` candle), lalu menyuntikkannya sebagai baris `[FAKTA]` terverifikasi ke prompt.**

---

### 2.2 Matriks Kelayakan Model QT

| Model QT | Bisa Dihitung 100% Deterministik (Python `[FAKTA]`)? | Cukup dengan 1 Aset? | Sinergi dengan `prompt_template.j2` | Risiko Halusinasi / Token Bloat | Tier Rekomendasi |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1. True Opens (`TDO`, `TLO`, `TNYO`, `TWO`) + Posisi Harga** | **Ya** (dari timestamp NY pada series `≤ 30m` / `1h`) | **Ya** | Sangat tinggi (filter Discount/Premium waktu untuk Mode Sweep/Range/Continuation) | Sangat rendah (2–3 baris `[FAKTA]`) | **Tier 1** |
| **2. Asia Q1 Range (`18:00–00:00 NY`) + Barometer + Sweep Status** | **Ya** (High/Low/Mid + rasio thd ATR + `compute_level_status_with_age`) | **Ya** | Sangat tinggi (mengisi peta likuiditas Bagian 2a/2b & DOL) | Sangat rendah (1–2 baris `[FAKTA]`) | **Tier 1** |
| **3. Siklus QT Aktif (`Weekly`, `Daily`, `90m`, `Macro`) & `QT Manipulation vs Expansion` Rules** | **Ya** (`quarterly_theory.py` sudah ada) | **Ya** | Sangat tinggi (disiplin `PENDING` di Q1, waspada exhaustion di Q4) | Rendah (perlu aturan eksplisit anti-melawan tren) | **Tier 1** |
| **4. Inverse FVG (IFVG) + Clean Turtle Soup** | **Ya** (`structure_analyzer.py` perlu ekstensi definisi `body close` tembus FVG & penolakan wick) | **Ya** | Tinggi (mempertajam `ACTIVE / TRIGGERED` di Bagian 4) | Sedang (perlu uji regresi golden & parser) | **Tier 2** |
| **5. Auto SSMT & Hidden SSMT** | **Parsial** (butuh OHLC MTF/LTF `1:1` aset pasangan pada kuartal berjalan & sebelumnya) | **Tidak** (perlu Triad / `BTCUSDT` LTF) | Tinggi (pengganti/penguat catatan SMT di Rubrik Bag. 6) | Sedang–Tinggi (mismatch jam tutup candle antar provider/broker FX) | **Tier 2** |
| **6. PSP / PC / PG / SMT Fill / SMT MSS** | **Sulit lintas-broker** (sensitif terhadap perbedaan tick/close 1 candle) | **Tidak** | Sedang | Tinggi (noise & biaya fetch multi-simbol) | **Tier 3 (Manual di Chart)** |
| **7. Pelabelan Kaku AMDX vs XAMD** | Tidak andal (ditolak Video 2) | Ya | Rendah (rawan bertabrakan dengan Market Regime) | Tinggi (bias konfirmasi) | **Tier 3 (Hindari)** |
| **8. Micro Cycle (`22,5m / 30s`) & Red-Folder News Gate** | Tidak (tanpa feed `30s` & tanpa API kalender ekonomi) | Ya / Eksternal | Rendah | Tinggi | **Tier 3 (Tetap Manual)** |

---

## Bagian 3 — Blueprint Desain Integrasi ke Prompt (Hemat Token & Anti-Halusinasi)

### 3.1 Kontrak Template & Keamanan *Golden Render*
Berdasarkan audit `smc_prompt/models.py:300-367`, `smc_prompt/template_renderer.py:67-114`, ADR-0002, dan `tests/test_golden_render.py:42-78`:
1. **Jangan** menambahkan kunci ke `REQUIRED_PLACEHOLDERS` (akan memutus kontrak 62 placeholder yang dikunci `tests/test_phase5_features.py:490-500`).
2. Gunakan pola **Render Variable Opsional** seperti `DERIVATIVES_CONTEXT_LINE` dan `BTC_BENCHMARK_LINE` di `prompt_template.j2:10-15`, misalnya `QT_CONTEXT_BLOCK` yang dibungkus `{% if QT_CONTEXT_BLOCK %}` dengan `trim_blocks=True`.
3. **Mode Offline & Golden Test:** Saat `QT_CONTEXT_BLOCK = ""` (atau dikontrol flag opt-in/off pada fixture test), `test_offline_render_matches_golden_hash` (`GOLDEN_SHA256`, `GOLDEN_BYTES = 25771`) tetap terlindungi atau hanya diperbarui secara terencana bila instruksi statis Bagian 1/4/6 ikut diperbarui.
4. **Kompatibilitas Parser `Trawangan` (ADR-0003 & ADR-0006):** Jangan mengubah struktur **1 Tabel Trading Plan tunggal** di Bagian 5 (`Bias`, `Entry 1 (Aggressive)`, `Entry 2 (Moderate)`, `Entry`, `Stop Loss`, `TP1`, `TP2`).

### 3.2 Contoh Blok `[FAKTA]` Ringkas (~6–8 Baris, Hemat Token)
Di bawah `SESSION_KILLZONE_UTC` pada header `prompt_template.j2`, Python (Layer A) menyuntikkan fakta objektif seperti contoh berikut:

```markdown
- **Konteks Waktu QT (NY/DST):** Daily Q3 (NY AM) | 90m Q3 (09:00–10:30 NY) | Weekly Q2 (Selasa) | Macro: 09:45–10:15 NY
- **True Opens (NY):**
  - TWO (Sen 18:00): `95,400.0` (harga DI ATAS +0.92%)
  - TDO (00:00): `96,120.0` (harga DI ATAS +0.17% | pernah ditembus ke bawah & reclaim 4c lalu)
  - TLO (01:30): `96,250.0` (harga DI ATAS) | TNYO (07:30): `96,050.0` (harga DI ATAS)
- **Asia Q1 Range (18:00–00:00 NY):** `95,780.0 – 96,340.0` (Mid `96,060.0`, Lebar `560.0` = `0.34x ATR_1d [Tight]`) | High: `wick_sweep(6c)` | Low: `untested`
```

**Catatan Fallback Bersih:**
- Jika `TNYO (07:30 NY)` belum terjadi pada jam generate (misal generate dilakukan saat sesi London `03:00 NY`), tampilkan `TNYO (07:30): belum terbuka` — **jangan** pernah mengosongkan string atau menebak level.
- Untuk preset `swing` (`1d/4h/1h`) yang tidak punya tier `≤ 30m`, `TLO (01:30)` dan `TNYO (07:30)` dilewati (`n/a — butuh ≤30m`), cukup render `TWO (Sen 18:00)`, `TDO (00:00)`, dan `Asia Q1 Range`.
- Untuk `sniper` (`4h/1h/5m`) di sesi NY PM ketika `Asia Q1` sudah lewat dari jendela `242` bar `5m`, ambil `Asia Q1 Range` dari tier `MTF 1h` (yang mencakup `236` jam) karena batas `18:00–00:00 NY` sejajar tepat pada pergantian candle `1h`.
- Sekaligus, `fmt_session_killzone` (`config.py:816-830`) sebaiknya diselaraskan agar tidak berbenturan label jam statis UTC vs jam NY DST-aware saat musim Summer (`EDT`).

### 3.3 Pemetaan Perubahan Aturan Logika di `prompt_template.j2`

Jika blok fakta QT aktif, aturan ringkas di template AI cukup disisipkan pada 3 titik agar tidak bertentangan dengan arsitektur *Regime* & *DOL* yang sudah ada:

1. **Bagian 1 (`Multi-Timeframe Alignment`):**
   - Tambahkan aturan **True Open sebagai Filter Discount/Premium Waktu (tunduk pada HTF DOL & Regime)**:
     - Bias **Bullish**: utamakan entry di bawah `TDO` (atau `TNYO` saat tren kuat). Penembusan ke bawah `TDO` + sapuan `Asia Q1 Low` yang diikuti *reclaim/MSS* dibaca sebagai **Judas Swing (Manipulation)** → peluang **Long Reversal** menuju BSL/HTF DOL.
     - Bias **Bearish**: utamakan entry di atas `TDO` (atau `TNYO`). Penembusan ke atas `TDO` + sapuan `Asia Q1 High` yang diikuti *reclaim/MSS* dibaca sebagai **Judas Swing** → peluang **Short Reversal**.
     - **Larangan Naif Counter-Trend:** Jika harga menembus `TDO` **searah HTF DOL** dan bertahan dengan *displacement* (FVG/OB searah), perlakukan sebagai **Expansion**—dilarang memaksa *fade reversal* melawan struktur tren HTF/MTF.
2. **Bagian 4 (`Mode Eksekusi`):**
   - Pada **Q1 Asia (`18:00–00:00 NY`)** atau **90m Q1 (`pra-True Open`)**, untuk preset intraday (`scalp`/`sniper`/`balanced`/`intraday`), arahkan status ke **`PENDING`** (peta range & tunggu sapuan Q2 pasca-True Open), kecuali ada momentum *Breakout/Continuation* HTF yang sangat jelas.
   - Pada **Q4 NY PM (`12:00–18:00 NY`)** apabila `Asia Q1 High/Low` dan `HTF DOL` terdekat sudah tersapu (`broken`/`wick_sweep`), wajib evaluasi ketat kemungkinan **DOL Exhaustion** → `NO VALID SETUP`.
3. **Bagian 6 (`Rubrik Konfluensi 0–5`):**
   - Di poin ke-4 (*Konfluensi POI LTF & Waktu/Sesi*), tambahkan keselarasan **True Open Filter** (`Long < TDO/TSO` atau `Short > TDO/TSO`) dan **Sesi/Macro QT** (`Q2/Q3 pasca True Open`, `NY 09:00–10:30`, `Macro Windows`) sebagai penambah bobot konfluensi—tetap menjaga total skor 0–5 tanpa merusak skala High (4–5) / Medium (3) / Low (≤2).

### 3.4 Roadmap Implementasi Bertahap yang Disarankan
1. **Fase 1 (Paket Tier 1 — Low Risk, High Impact):**
   - Buat fungsi deterministik `extract_qt_price_context(...)` (di `quarterly_theory.py` atau modul baru) yang menerima seri candle MTF/LTF penuh (sebelum pemotongan 40-bar render tail) untuk mengekstrak `TWO`, `TDO`, `TLO`, `TNYO`, `Asia Q1 Range`, `Barometer (vs ATR)`, serta status sweep & posisi harga saat ini terhadap tiap True Open.
   - Render sebagai variabel opsional `QT_CONTEXT_BLOCK` di `prompt_template.j2` (dengan flag/opsi CLI jika ingin tetap memisahkan mode *pure-price* vs *QT-enriched*) + perbarui instruksi Bagian 1, 4, 6 beserta update terukur pada `GOLDEN_SHA256` & `GOLDEN_BYTES` bila instruksi statis ikut diubah.
2. **Fase 2 (Paket Tier 2 — Ekstensi Detektor & SSMT Altcoin):**
   - Tambah deteksi **Inverse FVG (IFVG)** di `structure_analyzer.py` (melacak `close` penuh menembus FVG berlawanan).
   - Perluas `market_context.py` agar `BTCUSDT` benchmark juga menyimpan high/low & highest/lowest close kuartal Daily (`15m`) dan Weekly (`1h`) untuk mendeteksi **Normal & Hidden SSMT** otomatis bagi altcoin.
