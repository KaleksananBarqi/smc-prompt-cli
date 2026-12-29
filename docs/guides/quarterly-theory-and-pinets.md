# Panduan Waktu, Quarterly Theory, SSMT & Indikator PineTS

Panduan menyelaraskan eksekusi `smc-prompt` dengan **Quarterly Theory (QT)**, korelasi **Multi-Asset Auto-SSMT**, serta indikator Pine Script v6 [`QuarterlyTheory.pine`](../../integrations/pinescript/QuarterlyTheory.pine). Disarikan dari riset primer di [`docs/research/2026-12-05-quarterly-theory-prompt-timing-and-pinets.md`](../research/2026-12-05-quarterly-theory-prompt-timing-and-pinets.md). Untuk ringkasan utama, kembali ke [`README.md`](../../README.md).

## 1. Prinsip Dasar Quarterly Theory & DST

Quarterly Theory membagi setiap siklus pasar ke dalam **4 kuartal (Q1–Q4)** berbasis waktu **New York (`America/New_York`)**:

1. **Siklus Fraktal:**
   - **Monthly:** Minggu penuh ke-1 (`Q1`) s.d. ke-4 (`Q4`) (*minggu parsial awal bulan dianggap distortion*).
   - **Weekly:** Senin (`Q1`), Selasa (`Q2`), Rabu (`Q3`), Kamis (`Q4`). Hari trading dimulai `18:00 NY` malam sebelumnya sehingga **True Week Open** jatuh pada **Senin `18:00 NY`**; Jumat non-Q.
   - **Daily (6 jam/kuartal):** **Q1 Asia (`18:00–00:00 NY`)** = akumulasi/barometer; **Q2 London (`00:00–06:00 NY`)** = manipulasi (*Judas Swing*); **Q3 NY AM (`06:00–12:00 NY`)** = distribusi/ekspansi utama; **Q4 NY PM (`12:00–18:00 NY`)** = lanjutan/konsolidasi/profit-taking (kecuali FOMC `14:00 NY`).
   - **90-Minute & Micro (22,5m):** Setiap sesi 6 jam dibagi 4 × 90 menit (siklus terbaik NY: **`09:00–10:30 NY`**), dan tiap 90m dibagi 4 × 22,5 menit.
2. **True Opens (Filter Discount / Premium Berbasis Waktu):**
   - Harga pembukaan **Q2**: **True Day Open (`00:00 NY`)**, **True London Open (`01:30 NY`)**, **True NY Open (`07:30 NY`)**, dan **True Afternoon Open (`13:30 NY`)**.
   - Bias **Bullish** prioritaskan entry **di bawah** True Open; bias **Bearish** prioritaskan **di atas** True Open.
3. **Macro Windows NY:** `09:45–10:15 NY`, `10:45–11:15 NY`, dan `11:45–12:15 NY`.
4. **Perbedaan Musim (DST):**
   - **Winter / EST (`UTC-5`, awal Nov – awal Mar):** `WIB = NY + 12 jam`.
   - **Summer / EDT (`UTC-4`, awal Mar – awal Nov):** `WIB = NY + 11 jam` (seluruh jadwal WIB 1 jam lebih awal).

## 2. Tabel Konversi Waktu (NY ↔ UTC ↔ WIB)

| Event / Siklus QT | Waktu NY | UTC Winter (`EST`) | **WIB Winter (`EST`)** | UTC Summer (`EDT`) | **WIB Summer (`EDT`)** | Peran Operasional |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Daily Q1 (Asia)** | `18:00–00:00` | `23:00–05:00` | `06:00–12:00` | `22:00–04:00` | `05:00–11:00` | Pembentukan Asia Range (`Q1`) |
| *True Asia Open* | `19:30` | `00:30` | `07:30` | `23:30` | `06:30` | Awal Q2 sesi Asia |
| **Daily Q2 (London)** | `00:00–06:00` | `05:00–11:00` | `12:00–18:00` | `04:00–10:00` | `11:00–17:00` | *Judas Swing* / sapuan Asia High–Low |
| **True Day Open** | `00:00` | `05:00` | `12:00` | `04:00` | `11:00` | Acuan Discount/Premium harian |
| **True London Open** | `01:30` | `06:30` | `13:30` | `05:30` | `12:30` | Filter *Judas Swing* London |
| *London 90m Q3* | `03:00–04:30` | `08:00–09:30` | `15:00–16:30` | `07:00–08:30` | `14:00–15:30` | Ekspansi utama sesi London |
| **Daily Q3 (NY AM)** | `06:00–12:00` | `11:00–17:00` | `18:00–00:00` | `10:00–16:00` | `17:00–23:00` | Sesi likuiditas & distribusi utama |
| **True NY Session Open** | `07:30` | `12:30` | `19:30` | `11:30` | `18:30` | Filter Discount/Premium sesi NY AM |
| *US Red-Folder News* | `08:30` | `13:30` | `20:30` | `12:30` | `19:30` | NFP/CPI/PPI/Claims (katalis sweep/ekspansi) |
| **Best NY 90m Cycle** | `09:00–10:30` | `14:00–15:30` | `21:00–22:30` | `13:00–14:30` | `20:00–21:30` | Siklus 90m terbaik NY + *Equities Open* `09:30` |
| **Macro Window 1** | `09:45–10:15` | `14:45–15:15` | `21:45–22:15` | `13:45–14:15` | `20:45–21:15` | Jendela eksekusi algoritmik #1 |
| **Macro Window 2** | `10:45–11:15` | `15:45–16:15` | `22:45–23:15` | `14:45–15:15` | `21:45–22:15` | Jendela eksekusi algoritmik #2 |
| **Daily Q4 (NY PM)** | `12:00–18:00` | `17:00–23:00` | `00:00–06:00` | `16:00–22:00` | `23:00–05:00` | Akhir hari / profit-taking (FOMC `14:00 NY`) |

## 3. Jam Generate Terbaik per Preset

Jalankan CLI **1–3 menit setelah candle MTF/LTF tertutup** di batas pergantian kuartal (mis. `XX:01`, `XX:16`, `XX:31`):

| Preset (`--preset`) | Trio TF & Cakupan 40 LTF | Jam Terbaik (**WIB Winter / EST**) | Jam Terbaik (**WIB Summer / EDT**) | Catatan Eksekusi |
| :--- | :--- | :--- | :--- | :--- |
| **`scalp`** | `1h / 15m / 5m` *(~3j 20m)* | `15:01–15:16`, `19:31`, `20:35`, **`21:01–21:35`** | `14:01–14:16`, `18:31`, `19:35`, **`20:01–20:35`** | Menangkap sweep 90m Q1/Q2 di London Q3 atau NY `09:00–10:30 NY`. |
| **`sniper`** | `4h / 1h / 5m` *(~3j 20m)* | `13:31`, `19:31`, **`21:01`** | `12:31`, `18:31`, **`20:01`** | Pasca TLO (`01:30 NY`), TNYO (`07:30 NY`), & gerbang `09:00–10:30 NY`. |
| **`balanced`** | `4h / 1h / 15m` *(~10 jam)* | `14:01`, **`18:01`**, `20:01` | `13:01`, **`17:01`**, `19:01` | Sinkron *Daily Sync (15m)*: `18:01 WIB` (`17:01` Summer) memuat penuh Asia & London. |
| **`intraday`** *(default)* | `1d / 1h / 15m` *(~10 jam)* | `12:01–13:31` *(PENDING)*, **`18:01–19:31`** | `11:01–12:31` *(PENDING)*, **`17:01–18:31`** | 1–2× prompt/hari: pemetaan awal London, eksekusi setelah sweep menuju DOL NY. |
| **`swing`** | `1d / 4h / 1h` *(~40 jam)* | **Selasa `12:01`** & **Rabu `12:01`** | **Selasa `11:01`** & **Rabu `11:01`** | Fokus ekspansi pasca *True Week Open* (Senin `18:00 NY`); hindari swing baru Kamis sore/Jumat. |

**Kapan sebaiknya skip entry agresif:** tengah Q1 Asia / `90m Q1 Pra-True Open`, jendela `NY Equity Open Chaos (09:30–10:00 NY)`, 15 menit menjelang *red-folder news* (`08:30 NY` / `14:00 NY`), hari Jumat tanpa konfirmasi ketat, atau setelah PDH/PDL/DOL utama harian tersapu di Q4 Late NY.

## 4. Fitur QT, Multi-Asset Auto-SSMT & Jadwal Live CLI

### Cheat-Sheet Jadwal & Zona Waktu (`--qt-schedule`, `--tz`)

```bash
# Tabel live 5 preset + jendela kunci harian (0 jaringan, DST-aware)
smc-prompt --qt-schedule
smc-prompt --qt-schedule --preset sniper
smc-prompt --qt-schedule --tz Asia/Makassar --provider mt5
```

Default zona waktu lokal adalah `Asia/Jakarta` (WIB). Ubah permanen lewat `.env` (`SMC_LOCAL_TZ=Asia/Makassar`) atau per perintah via `--tz`. Pada run normal & Wizard, CLI otomatis menampilkan badge status live (`[IDEAL]`, `[INFO]`, `[WARN]`) dan peringatan Jumat (*Friday Reversal/Profit-Taking Risk*) di `stderr`.

### Konteks QT & Multi-Asset Auto-SSMT di Payload

- **Blok `QT_CONTEXT_BLOCK`** (aktif di mode analisis, `--validate-setup`, dan `--candles-only`): fase siklus aktif (`Yearly/Monthly/Weekly/Daily/90m/Micro/Macro`), **Guard Waktu QT**, semua True Opens (`TWO`, `TDO`, `TLO`, `TNYO`, `TAO`, `TPMO`, `TMO`, `TYO`, `NY 08:30/09:30`), `Asia Q1` / `London Q2` / `NY AM Q3`, `PDH/PDL`, `PWH/PWL`, Clean Turtle Soup, IFVG, dan tag sesi sweep (`[KZ-*]` vs `[DEAD-ZONE]`).
- **Auto Normal & Hidden SSMT:**
  - *Altcoin → `BTCUSDT`* terintegrasi di `BTC_BENCHMARK_LINE`.
  - *Pair Non-Altcoin* (`SMT_CONTEXT_LINE`): peta dua arah otomatis (`XAUUSD↔XAGUSD`, `EURUSD↔GBPUSD`, `BTC*↔ETH*`, `US100/NAS100/USTEC↔US500/SPX500`), otomatis aktif di **Crypto**, **MT5** (ikut suffix + fallback alias broker `DXY`/`USDX`/`USDOLLAR`, `US100`/`NAS100`/`USTEC`, `US500`/`SPX500`, `US30`/`DJ30`/`WS30` secara *fail-open*), dan **OANDA**; **opt-in** di **Twelve Data**; 0 jaringan pada `--input-csv` / `--no-smt`.
  - *Triad & Invers:* `--smt-triad` mengevaluasi 2 peer + *cracks* (`PSP`, `PC`, `PG`, `SMT Fill`, `SMT MSS`). Prefiks `!` (mis. `--smt-pair GBPUSD,!USDCHF`) membalik korelasi per pair; khusus `bitunix-cfd`, `EURUSD`/`GBPUSD` otomatis memakai `!USDCHF` pengganti `DXY`.

```bash
smc-prompt EURUSD --provider mt5 --smt-triad
smc-prompt XAUUSD --provider mt5 --preset sniper
smc-prompt XAUUSD --provider twelvedata --smt-pair XAG/USD
smc-prompt XAUUSD --provider mt5 --no-smt
```

## 5. Indikator Pine Script (`QuarterlyTheory.pine`) & JSON Bridge

Skrip resmi Pine Script v6 di [`integrations/pinescript/QuarterlyTheory.pine`](../../integrations/pinescript/QuarterlyTheory.pine) kompatibel ganda untuk **TradingView** dan **PineTS (Trawangan)**:

- **Pane bawah (`0–100`, 5 strip warna adaptif tanpa `request.security`):** otomatis menyesuaikan timeframe (`>= 1H`: Yearly→Daily; `5m–30m`: Quarterly→90m; `<= 3m`: Monthly→Micro 22,5m), lengkap dengan kode fraktal 3-digit (mis. `434`, `341–344`, `Fri`) dan arsiran Macro Windows NY.
- **Overlay chart utama (`force_overlay = true`, opsional):** garis vertikal sesi/hari, horizontal True Opens (`TDO`, `TLO`, `TNYO`), dan proyeksi Asia Q1 High/Low.
- **Cara pakai:** Salin isi `QuarterlyTheory.pine` ke Pine Editor di Trawangan/TradingView, biarkan `Mode Timezone New York` pada **`Auto NY (EST/EDT)`**, lalu cek posisi harga terhadap True Open & Asia High/Low sebelum menjalankan `smc-prompt`.
- **Jembatan JSON Dua Arah (`smc_qt_state.v1`):**
  - Dari Pine ke CLI: aktifkan **`Aktifkan Ekspor JSON smc_qt_state.v1`** di indikator, simpan sebagai file `.json`, lalu suntikkan lewat `--qt-json qt_state.json` untuk *backfill* True Opens / Asia Q1 dan audit paritas 7 siklus.
  - Dari CLI ke eksternal: jalankan `--export-qt-json out_qt.json` (mendukung semua mode termasuk `--input-csv`).
