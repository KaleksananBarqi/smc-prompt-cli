# Riset: Quarterly Theory, Timing Eksekusi `smc-prompt-cli` per Preset, dan Kebutuhan Indikator di PineTS

- **Tanggal:** 2026-12-05
- **Konteks Proyek:** `smc-prompt-cli` + terminal charting `PineTS` (`@luxalgo/vela` / `@luxalgo/vela-pinets`)
- **Sumber Primer:**
  1. **Video 1:** *Introduction to Quarterly Theory (Something You Shouldn't Know)* — Trader Daye (`https://youtu.be/SG9gkRXRhis`), transkrip lokal `/home/arthex1204/Documents/buku/Introduction to Quarterly Theory (Something You Shouldn't Know)_a-en.srt` (durasi `00:09:55`).
  2. **Video 2:** *My Complete Trading Strategy (Quarterly Theory + ICT)* (`https://youtu.be/WIZV0op8F6w`), transkrip lokal `/home/arthex1204/Documents/buku/My Complete Trading Strategy (Quarterly Theory + ICT)_a-en.srt` (durasi `02:22:17`).
  3. **Kode & ADR `smc-prompt-cli`:** `smc_prompt/config.py` (`TIMEFRAME_PRESETS`, `fmt_session_killzone`), `smc_prompt/structure_analyzer.py`, `smc_prompt/templates/prompt_template.j2`, `GLOSSARY.md`, dan `docs/adr/0005-trading-style-presets-and-daily-default-timeframe.md`.

---

## Ringkasan Eksekutif

1. **Video 1 vs Video 2:** Video 1 (Trader Daye) memetakan fondasi fraktal **Quarterly Theory** (siklus Yearly → 90-Minute, *True Opens*, serta pola **AMDX / XAMD**). Video 2 (praktisi Futures yang berguru kepada **Trader Daye** dan **Justin Werlein**) memperluasnya menjadi sistem eksekusi utuh berbasis **6 Cracks in Correlation** (terutama **Sequential SMT / SSMT** dan **Hidden SSMT**), **Timeframe Sync**, **4 Konteks Wajib**, serta **secara eksplisit meninggalkan pelabelan kaku AMDX/XAMD per kuartal** (`00:08:14`–`00:08:44`) demi pembacaan fraktal AMD + *liquidity/cracks*.
2. **Kapan Nge-Prompt yang Pas di `smc-prompt-cli`:** Karena `smc-prompt-cli` memproses *closed candles* dan analisis strukturnya bersifat *price-only* (*time-agnostic*), jam generate menentukan apakah *Judas Swing* / *sweep* sudah tercetak di data. Titik generate paling efektif berada **tepat setelah candle close di batas transisi kuartal**—terutama pasca *True London Open* (`01:30 NY`), akhir London / awal Q3 (`06:00 NY`), pasca *True NY Open* (`07:30 NY`), atau di gerbang siklus 90-menit utama NY (`09:00–10:30 NY`).
3. **Indikator di PineTS (Trawangan):** **Ya, sangat disarankan memasang 1 indikator ringan khusus *Time & Liquidity* (Quarterly Theory + True Opens + Asia Q1 Range)**—bukan indikator sinyal beli/jual baru dan bukan indikator SMT multi-simbol berat. Tujuannya menutup *blind spot* waktu pada `smc-prompt-cli` sekaligus memisahkan visibilitas siklus berdasarkan timeframe agar chart tetap bersih.

---

## Bagian 1 — Bedah Sumber Primer: Video 1 vs Video 2

### 1.1 Video 1: Fondasi *Quarterly Theory* (Trader Daye)

Video 1 menegaskan bahwa teori ini di-*reverse-engineer* dari konsep ICT dan bertumpu pada satu prinsip inti: **waktu bersifat fraktal (*time is fractal*) dan harus dibagi menjadi empat kuartal (Q1–Q4)** (`00:00:00`–`00:00:40`, `00:04:12`).

#### Hierarki Siklus Fraktal (Video 1)
| Siklus | Pembagian 4 Kuartal (Q1–Q4) | Catatan Aturan Spesifik | Timestamp |
| :--- | :--- | :--- | :--- |
| **Yearly** | Q1: Jan–Mar, Q2: Apr–Jun, Q3: Jul–Sep, Q4: Okt–Des | 3 bulan per kuartal | `00:00:40`–`00:01:01` |
| **Monthly** | Q1: Minggu penuh ke-1, Q2: ke-2, Q3: ke-3, Q4: ke-4 | Minggu parsial di awal bulan diabaikan sebagai *distortion* | `00:01:01`–`00:01:42` |
| **Weekly** | Q1: Senin, Q2: Selasa, Q3: Rabu, Q4: Kamis | **Jumat** tidak masuk siklus Q1–Q4 karena punya fungsi terpisah | `00:01:42`–`00:02:02` |
| **Daily** | Q1: Asia, Q2: London, Q3: New York, Q4: Afternoon/PM | 6 jam per kuartal | `00:02:02`–`00:02:22` |
| **90-Minute** | 4 kuartal × 90 menit di dalam setiap sesi 6 jam | Total 16 blok 90-menit per hari (4 per sesi) | `00:02:22`–`00:04:41` |

Rincian **90-Minute Cycles** dalam waktu **New York (EST/EDT)** pada Video 1 (`00:02:44`–`00:04:41`):
- **Asia (Q1 Harian, `18:00–00:00 NY`):** `18:00–19:30` (Q1) | `19:30–21:00` (Q2) | `21:00–22:30` (Q3) | `22:30–00:00` (Q4).
- **London (Q2 Harian, `00:00–06:00 NY`):** `00:00–01:30` (Q1) | `01:30–03:00` (Q2) | `03:00–04:30` (Q3) | `04:30–06:00` (Q4).
- **New York AM (Q3 Harian, `06:00–12:00 NY`):** `06:00–07:30` (Q1) | `07:30–09:00` (Q2) | `09:00–10:30` (Q3) | `10:30–12:00` (Q4).
- **Afternoon / NY PM (Q4 Harian, `12:00–18:00 NY`):** `12:00–13:30` (Q1) | `13:30–15:00` (Q2) | `15:00–16:30` (Q3) | `16:30–18:00` (Q4).

#### Fungsi Q1 sebagai Barometer & Aturan *True Opens*
- **Barometer Q1:** Q1 menjadi input awal yang menentukan karakter kuartal berikutnya—jika Q1 bergerak *overextended*, Q2 cenderung berkonsolidasi; jika Q1 berada di *tight range*, Q2 cenderung berekspansi (`00:04:41`–`00:05:18`).
- **True Open = Harga pembukaan Q2 di setiap siklus** (`00:05:18`–`00:06:22`):
  - **Bias Bullish:** cari posisi beli **di bawah** *True Open*.
  - **Bias Bearish:** cari posisi jual **di atas** *True Open*.
- **Daftar True Opens (Waktu New York):**
  - *True Year Open:* Harga buka Senin pertama bulan April (`00:06:22`).
  - *True Month Open:* Harga buka Senin kedua bulan berjalan (`00:06:22`).
  - *True Week Open:* Senin `18:00` (`00:06:22`).
  - *True Day Open:* `00:00` tengah malam (`00:06:22`).
  - *True Asia Open:* `19:30` (`00:06:48`).
  - *True London Open:* `01:30` (`00:06:48`).
  - *True New York Open:* `07:30` (`00:06:48`).
  - *True Afternoon Open:* `13:30` (`00:06:48`).

#### Pola AMDX vs XAMD & Mapping PD Array (Video 1)
- **AMDX** (`00:07:08`–`00:08:42`): Q1 *Accumulation* (range sempit) → Q2 *Manipulation* (*Judas Swing*) → Q3 *Distribution* (fase termudah di-trade) → Q4 *X* (*Continuation* atau *Reversal* di HTF PD Array).
- **XAMD** (`00:08:42`–`00:09:44`): Q1 meneruskan/membalikkan siklus sebelumnya → Q2 *Accumulation* → Q3 *Manipulation* → Q4 *Distribution*. **Catatan penting:** meski profilnya XAMD, lokasi **True Open tetap statis di pembukaan Q2** dan dipakai untuk menyaring *Judas Swing* yang muncul di Q3 (`00:09:01`–`00:09:44`).
- **Pemetaan Timeframe Eksekusi → HTF PD Array** (`00:08:26`–`00:08:42`): `1m → 15m`, `5m → 1H`, `15m → 4H`, `1H → Daily`, `4H → Weekly`.

---

### 1.2 Video 2: *My Complete Trading Strategy (Quarterly Theory + ICT)*

Video 2 dibawakan oleh seorang day trader/scalper Index Futures (`NQ`, `ES`, `YM`) dengan pengalaman ~2,5 tahun (sempat melewati crypto dan forex) (`00:00:30`–`00:01:31`) yang menggabungkan materi dua mentor: **Justin Werlein** (ICT/SMC, MMXM, psikologi) (`00:00:30`, `00:01:31`) dan **Trader Daye** (*private mentorship* ~1 tahun untuk Quarterly Theory & Cracks in Correlation) (`00:02:02`, `00:04:06`).

#### Perbedaan Kritis Video 2 vs Video 1
1. **Penolakan Pelabelan Kaku AMDX / XAMD per Kuartal:** Pembicara secara tegas tidak lagi memakai rumus "Q1=A, Q2=M, Q3=D, Q4=X" dari konten lama, dan menyebut pendekatan itu hanya *"tip of the iceberg"* (`00:08:14`–`00:08:44`). Sebaliknya, **AMD dipahami secara fraktal** di dalam struktur MMXM, candle OHLC, dan siklus: *Accumulation* membangun likuiditas → *Manipulation* memicu *Cracks* → *Distribution* menuju *Draw on Liquidity* (`01:26:39`–`01:27:09`).
2. **Aturan Hari Jumat & Siklus Micro:** Jumat tetap masuk analisis sehingga **Sequential SMT valid antara Kamis–Jumat maupun Jumat–Senin** (`01:51:32`, `02:09:44`). Selain 90-Minute Cycle (terutama `09:00–10:30 EST`, `00:11:18`), ia menambah **Micro Cycle** (4 × 22,5 menit di dalam blok 90 menit; batas validasi 30-detik seperti `10:52:30` disinggung di `01:31:06`).
3. **Catatan Instrumen Crypto:** Dalam perbandingan *Triads*, pembicara menilai **Crypto paling buruk** untuk strategi LTF/scalping ini dan hanya layak dibaca pada HTF `1H / 4H / 1D / 1W` (`00:04:36`).

#### Triads & 6 Jenis *Cracks in Correlation*
Strategi Video 2 bertumpu pada ketidaksimetrisan antar-aset berkorelasi dalam satu **Triad** (`00:02:34`–`00:04:36`):
- **Index Futures (IFT — utama):** `ES`, `NQ`, `YM` (`YM` dipakai sebagai konfirmator/*third wheel*, bukan instrumen eksekusi utama; `01:22:31`–`01:24:04`).
- **Forex (FXT):** `DXY` (indikator/*third wheel*), `EURUSD`, `GBPUSD`.
- **Interest Rates (IRT):** Bond/10Y/5Y T-Note (indikator).
- **Inter-Triad vs Inter-Market:** Prioritaskan *Inter-Triad*; gunakan *Inter-Market* hanya jika seluruh aset Triad bergerak identik tanpa crack (`00:32:37`, `01:24:04`).

Enam jenis cracks yang digunakan (`00:05:40`–`00:31:35`):
1. **Sequential SMT (SSMT)** *(fondasi utama)*: SMT antara **dua kuartal berurutan** pada siklus yang sama (`00:09:15`). Terbagi dua:
   - *Normal SSMT:* satu aset menyapu high/low kuartal sebelumnya, aset lain gagal menyapu (`00:12:49`).
   - *Hidden SSMT* (**probabilitas lebih tinggi dari Normal SSMT**, `01:21:27`): kedua aset sama-sama menyapu wick high/low kuartal sebelumnya, tetapi pada **Timeframe Sync**, satu aset *candle close* menembus *highest/lowest close* kuartal sebelumnya sedangkan aset lainnya gagal *close* di luar (`00:16:25`–`00:20:03`).
2. **Precision Swing Point (PSP)** *(crack terkuat kedua)*: pola swing 3-candle dengan arah penutupan candle (*up-close* vs *down-close*) yang berlawanan antar-aset Triad (`00:21:05`–`00:24:19`).
3. **Precision Candle (PC):** candle berlawanan warna close bukan pada swing ekstrem (`00:24:49`).
4. **Precision Gap (PG):** PSP yang sekaligus membentuk FVG pada satu aset tetapi tidak pada aset lain (`00:25:49`–`00:27:21`).
5. **SMT Fill:** FVG setara sudah *filled/tapped* di satu aset namun masih *unfilled* di aset korelasi (`00:27:21`–`00:28:53`).
6. **SMT Market Structure Shift (SMT MSS):** penembusan struktur di satu aset saja untuk mengonfirmasi MSS atau retracement sementara (`00:28:53`–`00:31:35`).

#### Tabel *SSMT Timeframe Sync* (`00:10:16`–`00:10:47`, `00:34:41`, `01:29:14`–`01:30:00`)
| Siklus Quarterly | Timeframe Sync (Cek SSMT, Hidden SSMT, PSP & Konfirmasi Displacement) | Alur Ideal Key Level → Entry |
| :--- | :--- | :--- |
| **Monthly** | **4H** | Weekly Key Level → Monthly SSMT + 4H PSP → Entry 1H FVG (`01:29:14`) |
| **Weekly** | **1H** | — |
| **Daily** | **15m** | 4H FVG Key Level → Daily SSMT + 15m PSP → Entry 5m FVG (`01:30:00`) |
| **90-Minute** | **5m** | — |
| **Micro** | **30s** *(atau `1m` bila tanpa feed 30s, `01:58:42`)* | — |

#### 4 Kombinasi Setup, 4 Konteks Wajib & Entry Model
- **4 Kombinasi Setup Valid (minimal 2 cracks, diperkuat HTF Key Level/PD Array)** (`00:36:15`–`00:43:30`):
  1. **HTF SMT/SSMT + LTF SSMT** *(favorit utama, idealnya siklus berurutan seperti Weekly+Daily atau 90m+Micro)*.
  2. **SSMT + PSP** *(ideal pada Timeframe Sync yang sama, `01:27:42`)*.
  3. **SSMT di dalam Gap** *(FVG, NWOG, NDOG, atau Volume Imbalance)*.
  4. **HTF SSMT + Clean Turtle Soup pada LTF SSMT**.
- **4 Konteks Wajib** (`00:43:30`–`00:57:20`):
  1. **Alasan Pergerakan:** *Hunt liquidity*, *rebalance 50% equilibrium*, *rebalance FVG*, atau *generate liquidity* (LRLR / EQH-EQL / PSP-PC).
  2. **Draw on Liquidity (DOL):** harus ada HTF DOL dan LTF DOL (struktur MMXM 1m/5m).
  3. **True Opens (fokus 2 level saja untuk scalper NY):** **True Day Open (`00:00 EST`)** valid hingga `18:00 EST`, dan **True Session Open (`07:30 EST`)** valid hingga `12:00 EST` (`00:49:36`–`00:52:09`). Long harus di bawah True Open; Short di atas True Open (minimal pada 1 aset Triad).
  4. **Time & Price Alignment:** struktur MMXM bersih + berada dalam **90 menit dari *red-folder news*** (NFP, FOMC, CPI/PPI — news dianjurkan sebagai katalis, `00:54:17`–`00:55:48`), sekitar **NY Open (`09:30 EST`)**, atau **Macro Windows** (`09:45–10:15`, `10:45–11:15`, `11:45–12:15 EST`; dua pertama terbaik, `00:56:19`).
- **Bias, Konfirmasi, SL, TP & Risk** (`00:57:20`–`01:19:25`):
  - **Bias:** ikut **biggest confirmed cracks** (SSMT baru terkonfirmasi setelah ada *displacement* di Timeframe Sync-nya, atau ada LTF SSMT di dalamnya yang sudah mendapat displacement, `01:14:43`–`01:17:19`).
  - **Konfirmasi Entry:** *(a)* **Synced-TF Displacement + Inverse FVG (IFVG)** (utama), atau *(b)* **Clean Turtle Soup** (sweep + body close kuat searah HTF orderflow).
  - **SL:** 90% kasus diletakkan di high/low crack LTF (`01:06:05`–`01:08:37`).
  - **TP:** maksimal 2 target — **TP1 = Low-Hanging Fruit** (tutup ≥50% + trail SL agresif) dan **TP2 = Close Clean HTF Draw** (`01:08:37`–`01:13:11`).
  - **Aturan Berhenti / Skip:** stop setelah 2 win (maks. 1 re-entry setelah 1 loss) (`01:13:11`); jangan masuk bila setup tidak *"dumb clear"* (`01:21:27`), DOL harian sudah tercapai (`01:04:33`), atau hari tanpa *red-folder news* (`00:54:47`).

#### Setup Chart & Indikator yang Dipakai Pembicara di Video 2
- **Indikator Quarterly Theory:** *Daye Quarterly Theory* (`00:34:41`) / *TA Quarterly Theory* (`01:41:19`).
- **Pemisahan 2 Tab Wajib (Anti-Clutter)** (`01:39:49`–`01:41:50`):
  - **Tab HTF (`4H`/`1H`):** hanya tampilkan siklus **Monthly & Weekly**.
  - **Tab LTF (`15m`/`5m`/`1m`):** hanya tampilkan siklus **Daily, 90-Minute & Micro**.
- **Indikator News:** *Live Economic Calendar* oleh **toodegrees** (`00:54:17`, `01:43:54`).
- **True Opens:** digambar **manual** tiap hari di `5m` (`00:00 EST` dan `07:30 EST`, `00:49:36`–`00:50:07`).

---

### 1.3 Sintesis: Apa yang Sudah Ada vs Belum Ada di `smc-prompt-cli`

| Aspek | Kondisi `smc-prompt-cli` Saat Ini | Gap terhadap Quarterly Theory (Video 1 & 2) |
| :--- | :--- | :--- |
| **Label Waktu/Sesi** | `fmt_session_killzone` (`smc_prompt/config.py:809-824`) memetakan jam UTC tetap (`00-07`, `07-10`, `10-12`, `12-15`, `15-20`, `20-00`). | Belum DST-aware (`EST = UTC-5` vs `EDT = UTC-4`) dan belum melabeli Q1–Q4 harian, siklus 90-menit, atau Macro Windows. |
| **Analisis Struktur** | `smc_prompt/structure_analyzer.py` murni deterministik berbasis harga & ATR (Swing, FVG, OB, Dealing Range, Range Box, Market Regime). | Belum menghitung *True Opens* (`00:00`, `01:30`, `07:30 EST`), belum memetakan *Asia Q1 Range High/Low*, dan belum memberi bobot waktu saat FVG/OB terbentuk. |
| **Korelasi / SMT** | `smc_prompt/market_context.py` hanya mengambil benchmark `BTCUSDT` untuk altcoin; `XAUUSD`/FX (MT5/OANDA/TwelveData) belum punya pasangan Triad. | Belum ada deteksi otomatis *Sequential SMT (SSMT)*, *Hidden SSMT*, maupun *Precision Swing Point (PSP)* lintas aset Triad. |
| **Preset Timeframe** | 5 preset di `smc_prompt/config.py:36-42` (`intraday`, `sniper`, `balanced`, `swing`, `scalp`) dengan render tail `20/30/40` (`GLOSSARY.md:4`). | `15m` (`balanced`/`intraday`) dan `5m` (`sniper`/`scalp`) sudah sangat cocok dengan *Timeframe Sync* Daily (`15m`) & 90-Minute (`5m`) dari Video 2. |

---

## Bagian 2 — Kapan Nge-Prompt yang Pas di QT Harian per Preset `smc-prompt-cli`

### 2.1 Tabel Konversi Waktu Lengkap (NY ↔ UTC ↔ WIB)

> **Aturan Konversi:**
> - **Winter (EST = UTC-5, berlaku awal Nov – awal Mar, termasuk Desember 2026):** `UTC = NY + 5 jam` | `WIB = NY + 12 jam`.
> - **Summer (EDT = UTC-4, berlaku awal Mar – awal Nov):** `UTC = NY + 4 jam` | `WIB = NY + 11 jam`.

| Event / Siklus QT | Waktu NY (`EST/EDT`) | UTC Winter (`EST`) | **WIB Winter (`EST`)** | UTC Summer (`EDT`) | **WIB Summer (`EDT`)** | Makna Operasional |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Q1 Harian (Asia)** | `18:00 – 00:00` | `23:00 – 05:00` | `06:00 – 12:00` | `22:00 – 04:00` | `05:00 – 11:00` | Pembentukan range awal / barometer Q1 |
| *True Asia Open* | `19:30` | `00:30` | `07:30` | `23:30` | `06:30` | Awal Q2 Asia |
| **Q2 Harian (London)** | `00:00 – 06:00` | `05:00 – 11:00` | `12:00 – 18:00` | `04:00 – 10:00` | `11:00 – 17:00` | Sering jadi *Judas Swing* / sweep Asia H/L |
| **True Day Open** | `00:00` | `05:00` | `12:00` | `04:00` | `11:00` | Filter Discount/Premium harian utama |
| **True London Open** | `01:30` | `06:30` | `13:30` | `05:30` | `12:30` | Awal Q2 London (filter Judas Swing London) |
| *London 90m Q3* | `03:00 – 04:30` | `08:00 – 09:30` | `15:00 – 16:30` | `07:00 – 08:30` | `14:00 – 15:30` | Fase ekspansi/distribusi sesi London |
| **Q3 Harian (NY AM)** | `06:00 – 12:00` | `11:00 – 17:00` | `18:00 – 00:00` | `10:00 – 16:00` | `17:00 – 23:00` | Sesi likuiditas & ekspansi utama harian |
| **True NY Session Open** | `07:30` | `12:30` | `19:30` | `11:30` | `18:30` | Filter Discount/Premium sesi NY AM |
| *US Red-Folder News* | `08:30` | `13:30` | `20:30` | `12:30` | `19:30` | NFP/CPI/PPI/Claims (katalis sweep/ekspansi) |
| **Best NY 90m Cycle** | `09:00 – 10:30` | `14:00 – 15:30` | `21:00 – 22:30` | `13:00 – 14:30` | `20:00 – 21:30` | Siklus 90m terbaik NY (`00:11:18`) + *Open* `09:30` |
| **Macro Window 1** | `09:45 – 10:15` | `14:45 – 15:15` | `21:45 – 22:15` | `13:45 – 14:15` | `20:45 – 21:15` | Window algo terbaik #1 (`00:56:19`) |
| **Macro Window 2** | `10:45 – 11:15` | `15:45 – 16:15` | `22:45 – 23:15` | `14:45 – 15:15` | `21:45 – 22:15` | Window algo terbaik #2 (`00:56:19`) |
| **Q4 Harian (NY PM)** | `12:00 – 18:00` | `17:00 – 23:00` | `00:00 – 06:00` | `16:00 – 22:00` | `23:00 – 05:00` | Lanjutan/pembalikan akhir hari (FOMC `14:00 NY`) |

### 2.2 Prinsip Emas Waktu Generate (`smc-prompt`)
Karena `smc-prompt-cli` hanya memproses **closed candles** (`smc_prompt/structure_analyzer.py:4`) dan merender tabel LTF sebanyak **40 candle terakhir** (`GLOSSARY.md:4`), ada 2 aturan praktis sebelum mengetik perintah CLI:
1. **Generate 1–3 menit setelah candle MTF/LTF tertutup** tepat di batas pergantian kuartal (mis. `XX:01`, `XX:16`, `XX:31`, `XX:46`), bukan di tengah candle yang belum tutup.
2. **Jangan mengeksekusi setup agresif sebelum Q2 kuartal berjalan dibuka (sebelum *True Open*):** di Q1, generate hanya dipakai untuk memetakan *Range* dan memasang status `PENDING`; eksekusi terbaik dilakukan setelah *sweep* di Q2/True Open selesai dan mulai ada *displacement* masuk ke Q3.

### 2.3 Jadwal Generate & Aturan per Preset (`smc_prompt/config.py`)

| Preset (`--preset`) | Tier (`HTF/MTF/LTF`) & Cakupan Render Tail LTF | Kapan Nge-Prompt yang Pas (WIB Winter / EST) | Tujuan Prompt pada Jam Tersebut |
| :--- | :--- | :--- | :--- |
| **`scalp`** | `1h / 15m / 5m`<br>*(40 × 5m = **3j 20m** ≈ 2 blok 90m)* | **1) London Q3:** `15:01–15:16 WIB` *(setelah `03:00 NY` close)*<br>**2) NY AM Q2/Q3:** `19:31 WIB` *(True NY Open `07:30 NY`)*, `20:35 WIB` *(pasca news `08:30 NY`)*, dan **`21:01–21:35 WIB`** *(siklus `09:00–10:30 NY` + Open `09:30 NY`)* | Menangkap *sweep* 90m Q1/Q2 + konfirmasi MSS/IFVG `5m` di `90m Q3` atau Macro `21:45–22:15 WIB`. |
| **`sniper`** | `4h / 1h / 5m`<br>*(40 × 5m = **3j 20m**, MTF `1H` = Weekly Sync)* | **1) Awal London:** `13:31 WIB` *(pasca `01:30 NY` True London Open)*<br>**2) Awal NY:** `19:31 WIB` *(pasca `07:30 NY`)* atau **`21:01 WIB`** *(menjelang NY 90m terbaik `09:00–10:30 NY`)* | Memastikan `4H` & `1H` sudah memetakan PD Array + range sesi sebelumnya, lalu mencari entry presisi `5m` ber-SL ketat pasca-sweep. |
| **`balanced`** | `4h / 1h / 15m`<br>*(40 × 15m = **10 jam**, LTF `15m` = Daily Sync)* | **1) Awal London Q2/Q3:** `14:01 WIB` *(02:00 NY, lihat reaksi True London Open)*<br>**2) Transisi NY Q3:** `18:01 WIB` *(06:00 NY, seluruh Asia + London sudah masuk dalam 40 candle `15m`!)*<br>**3) Konfirmasi NY:** `20:01 WIB` *(08:00 NY)* | **Paling sinkron dengan *Daily Sync (15m)* Video 2:** 40 candle `15m` pada `18:01–20:01 WIB` merekam penuh sesi Asia & London sehingga Daily SSMT/sweep langsung terbaca di tabel LTF. |
| **`intraday`** *(Default)* | `1d / 1h / 15m`<br>*(40 × 15m = **10 jam**, fokus PDH/PDL)* | **1) Pre-London / Pemetaan:** `12:01–13:31 WIB` *(00:00–01:30 NY)* untuk skenario `PENDING`<br>**2) Main Execution:** `18:01–19:31 WIB` *(06:00–07:30 NY)* sebelum dorongan Q3 NY | 1–2× prompt/hari cukup. Menyelaraskan bias PDH/PDL (`1d`) dengan sapuan London (`1h`/`15m`) untuk target DOL hingga sesi NY. |
| **`swing`** | `1d / 4h / 1h`<br>*(40 × 1h = **40 jam** ≈ 1,7 hari)* | **1) Awal Minggu (Weekly Q2):** Selasa `12:01 WIB` *(00:00 NY, setelah Q1 Senin selesai)* atau Senin malam pasca `True Week Open` (`06:01 WIB` Selasa pagi)<br>**2) Mid-Week:** Rabu `12:01 WIB` *(Weekly Q3)*<br>**3) Monthly:** Minggu penuh ke-2 (*True Month Open*) | Membaca Weekly Q1–Q4 (`1H` = Weekly Sync) dan Monthly Q1–Q4 (`4H` = Monthly Sync); menghindari noise *intraday* sesi Asia. |

*(Catatan: Untuk jadwal Summer / EDT dari Maret–November, geser seluruh jam WIB di tabel di atas **1 jam lebih awal**, misalnya `19:31 WIB` menjadi `18:31 WIB` dan `21:01 WIB` menjadi `20:01 WIB`.)*

### 2.4 Checklist Kapan TIDAK Boleh Nge-Prompt / Eksekusi
Berdasarkan gabungan Video 2 dan arsitektur `smc-prompt-cli`:
1. **Tengah Q1 Asia (`06:00–12:00 WIB` Winter) untuk `scalp`/`sniper`:** Range belum matang, rawan menghasilkan setup *Broadening/Chop* atau tersapu saat London Q2 (`00:00–06:00 NY`).
2. **Setelah DOL Harian / Target Utama Tercapai (`01:04:33`, `02:17:50`):** Setelah ekspansi NY AM menembus PDH/PDL atau HTF DOL, Q4/akhir NY AM sering berubah menjadi konsolidasi liar.
3. **Menjelang Rilis Red-Folder News (`15 menit` sebelum `08:30 NY` / `14:00 NY` FOMC):** Tunggu candle news close terlebih dahulu (Video 2 mendorong trading *bersama* reaksi news dalam jendela 90 menit, bukan memasang order tipis tepat sebelum rilis agar tidak kena *slippage* spread).
4. **Hari Senin / Hari Tanpa Red-Folder News bagi Scalper (`00:54:47`):** Jika ingin tetap pakai CLI pada hari tanpa news, turunkan ekspektasi menjadi mode *Range Mean-Reversion* di `balanced`/`intraday` atau pilih *skip*.
5. **Crypto di LTF (`00:04:36`):** Untuk kripto (`BTCUSDT`/altcoin), gunakan **`intraday`, `balanced`, atau `swing`** pada jendela *NY/London overlap*, bukan over-trading `scalp` 5m di jam Asia sepi.

---

## Bagian 3 — Apakah Perlu Memasang Indikator di PineTS (Trawangan)?

### 3.1 Jawaban Singkat & Rasional
**Perlu—tetapi cukup 1 indikator ringan khusus *Time & Liquidity Context* (Quarterly Theory + True Opens + Session Range)**, bukan indikator sinyal entry baru.

Alasan teknisnya:
1. Di Trawangan, preset bawaan yang sudah tersedia (`double-ema`, `key-levels`, `smc-luxalgo`) berfokus pada **Price** (`PDH/PDL/PWH/PWL/Opens` dan struktur SMC). Namun **`smc-prompt-cli` masih buta terhadap siklus waktu QT**: ia tidak menampilkan batas Q1–Q4 harian/90m, *True Day Open (`00:00 NY`)*, *True London Open (`01:30 NY`)*, *True NY Open (`07:30 NY`)*, ataupun kotak *Asia Q1 Range*.
2. Di Video 2 (`00:34:41`, `01:39:49`–`01:43:54`), pembicara sendiri tidak memakai puluhan indikator—ia hanya memakai **Quarterly Theory cycle dividers**, **garis True Opens** (`00:00` & `07:30 NY`), dan **kalender news**.
3. Dengan 1 indikator QT di PineTS, kamu bisa melakukan **pre-filter visual dalam 5 detik** di chart sebelum menjalankan `smc-prompt`:
   - *Apakah sekarang sudah lewat True Open (`00:00` / `01:30` / `07:30 NY`)?*
   - *Apakah harga saat ini berada di **Discount** (di bawah True Open untuk Long) atau **Premium** (di atas True Open untuk Short)?*
   - *Apakah Asia Q1 High/Low sudah tersapu oleh Q2 London?*

### 3.2 Spesifikasi Indikator Ideal untuk Runtime PineTS (`@luxalgo/vela-pinets`)

Mengingat PineTS di Trawangan berjalan di **Web Worker** dengan target rendering **60 FPS** (dan `key-levels` sebelumnya membutuhkan konteks `fetchSeries` untuk `request.security`), indikator QT untuk PineTS sebaiknya dirancang **100% lokal pada deret bar aktif (tanpa `request.security`)**:

| Fitur Indikator | Perilaku yang Direkomendasikan | Alasan |
| :--- | :--- | :--- |
| **Auto-Decluster per Timeframe** (`timeframe.in_seconds()`) | • Chart `>= 1H`: tampilkan **Monthly & Weekly** cycles.<br>• Chart `<= 15m`: tampilkan **Daily (Q1–Q4) & 90-Minute** cycles.<br>• Chart `<= 1m`: opsional tampilkan **Micro (22.5m)**. | Mengadopsi aturan 2-tab Video 2 (`01:39:49`–`01:41:50`) dalam 1 skrip agar garis vertikal tidak menumpuk. |
| **True Opens Horizontal Lines** | Plot garis horizontal putus-putus dari pembukaan **00:00 NY** (*True Day Open*, valid s/d `18:00 NY`) dan **07:30 NY** (*True NY Open*, valid s/d `12:00 NY`), plus opsi **01:30 NY** (*True London Open*). | Menggantikan gambar manual setiap hari (`00:49:36`) dan langsung memberi batas Discount/Premium waktu. |
| **Asia Q1 Range Box (`18:00–00:00 NY`)** | Kotak tipis atau garis High/Low dari sesi Asia Q1 yang diperpanjang hingga Q3 NY. | Menandai target likuiditas wajib untuk *Judas Swing* London (`Q2`) dan NY (`Q3`). |
| **Macro Window Shading** | Arsiran latar sangat tipis pada `09:45–10:15 NY` & `10:45–11:15 NY` (opsional toggle). | Menandai jendela eksekusi probabilitas tertinggi tanpa mengganggu bentuk candle. |
| **Timezone & DST Fallback** | Gunakan `hour(time, "America/New_York")` + `minute(time, "America/New_York")`, **dengan input fallback manual `NY UTC Offset` (`-5` Winter / `-4` Summer)**. | Memastikan kompatibilitas penuh apabila implementasi `hour(time, tz)` di versi runtime `@luxalgo/vela-pinets` memiliki keterbatasan parsing string IANA timezone. |

### 3.3 Kenapa Belum Perlu Indikator *SMT Multi-Simbol* di PineTS?
Untuk saat ini, **hindari menaruh indikator *Auto-SMT / SSMT Multi-Symbol* ke dalam PineTS** untuk kebutuhan entry:
- **Beban `request.security` / `fetchSeries`:** Mengambil 2–3 ticker sekaligus (`ES` + `NQ` + `YM` atau `DXY` + `EURUSD` + `GBPUSD`) di setiap update bar LTF berisiko membebani worker dan memicu perbedaan jam tutup candle antar-broker/provider (terutama pada XAUUSD MT5 vs DXY atau kripto).
- **Alternatif lebih bersih:** Gunakan 1 indikator QT+True Open ringan di PineTS untuk **Time**, lalu untuk **SMT** cukup pakai `BTCUSDT` benchmark yang sudah otomatis ditarik `smc-prompt-cli` (untuk kripto) atau cek cepat 2 chart berdampingan (`XAUUSD` vs `XAGUSD`/`DXY`, atau `EURUSD` vs `GBPUSD`) sebelum entry.

---

## Bagian 4 — Workflow Gabungan Praktis (PineTS + `smc-prompt-cli`)

1. **Cek Waktu & True Open di Trawangan (PineTS):**
   - Pastikan berada di jendela kerja preset (misal `13:31` / `18:01` / `21:01 WIB` Winter).
   - Cek posisi harga terhadap **True Day Open (`00:00 NY`)** dan **True Session Open (`01:30` / `07:30 NY`)**: jika ingin Long, pastikan harga sudah membuat *sweep* di bawah True Open; jika ingin Short, di atas True Open.
   - Pastikan **Asia Q1 High/Low** atau swing sesi sebelumnya sudah tersapu (*Q2 Manipulation*) atau siap menjadi target DOL.
2. **Generate Prompt via `smc-prompt-cli`:**
   - Jalankan segera setelah candle MTF/LTF tertutup (`--preset balanced` untuk Daily Sync `15m`, `--preset sniper`/`scalp` untuk presisi `5m`, `--preset intraday` untuk harian `1d/1h/15m`).
   - Pastikan kolom `stamp` pada FVG/OB yang direkomendasikan AI bukan berasal dari candle jam sepi yang sudah basi, melainkan terbentuk pada sesi/Killzone aktif.
3. **Validasi & Evaluasi:**
   - Sebelum order tersentuh, gunakan mode `validate` jika harga mendekati target duluan (*front-run*), dan gunakan `review` setelah posisi selesai untuk melacak rasio menang/SL berdasarkan jam `Sesi Killzone saat Fill`.
