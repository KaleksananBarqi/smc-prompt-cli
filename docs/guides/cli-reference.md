# Referensi CLI, Contoh, Format Output & Troubleshooting

Panduan lengkap opsi baris perintah, format output prompt, contoh penggunaan lintas mode, dan pemecahan masalah `smc-prompt`. Untuk ringkasan cepat, kembali ke [`README.md`](../../README.md).

## Entry Point & Bentuk Umum

- `smc-prompt <SYMBOL> ...` — console script dari `pip install -e .` ([`pyproject.toml`](../../pyproject.toml))
- `python -m smc_prompt <SYMBOL> ...` — tanpa instalasi ([`smc_prompt/__main__.py`](../../smc_prompt/__main__.py))

```bash
smc-prompt [SYMBOL] [OPTIONS]
smc-prompt --help       # atau -h
smc-prompt --version
```

## Referensi Lengkap Opsi / Flag CLI

Diturunkan dari [`smc_prompt/cli.py`](../../smc_prompt/cli.py) dan [`smc_prompt/config.py`](../../smc_prompt/config.py).

### Umum, Provider & Mode Prompt

| Flag / Argumen | Tipe | Default | Keterangan |
| :--- | :--- | :--- | :--- |
| `SYMBOL` | positional `str` | `None` (opsional) | Simbol instrumen (mis. `BTCUSDT`, `XAUUSD`). Jika kosong, otomatis meluncurkan **Terminal Interactive Mode**. |
| `-i`, `--interactive` | flag | off | Menjalankan panduan interaktif langkah-demi-langkah (pilih provider, ticker, mode, preset, SMT) dan menampilkan perintah one-liner ekuivalen di akhir. |
| `--provider` | `binance` \| `bitunix` \| `bitunix-cfd` \| `mexc` \| `gate` \| `twelvedata` \| `oanda` \| `mt5` | `binance` | Sumber market data. Lihat [Panduan Provider & MT5](providers-and-mt5.md). |
| `--no-fallback` | flag | off | **Strict Provider Mode.** Menonaktifkan failover otomatis antar-bursa kripto (`binance` ➔ `bitunix` ➔ `mexc` ➔ `gate`); gagal seketika (*fail-fast*) saat error jaringan. |
| `--prompt-mode` | `full` \| `compact` \| `payload-only` | `full` / `SMC_PROMPT_MODE` | Mode render prompt. `compact` memangkas ~56% token (mandiri); `payload-only` memangkas ~73,5%+ (dipasangkan dengan `SKILL.md` `smc-analyst/v2`). Pada kripto perpetual live (`ANALYSIS` & `VALIDATE`), menyertakan penanda opsional `FlowState-MCP: OPTIONAL` (`NONE` untuk FX/CFD & offline CSV). |
| `--export-skill` | `path` (opsional) | — | Mengekspor template kanonis `SKILL.md` (`smc-analyst/v2`, mendukung *MCP-Optional Two-Layer* FlowState Vault untuk kripto perpetual pada `ANALYSIS` & `VALIDATE`) ke path tujuan (atau `--stdout`) tanpa menarik data pasar. Tambahkan `--outlook` untuk mengekspor `smc-outlook`. |
| `--no-frontmatter` | flag | off | Menanggalkan YAML frontmatter saat memakai `--export-skill` (cocok untuk Custom Gem / Claude Project / Custom GPT). |
| `--outlook` / `--otl` | flag | off | Mode Market Outlook 2-tier (`HTF+MTF`, tanpa LTF dan tanpa tabel setup). Menerima basket (`crypto`, `fx`, `metals`, `indices`), simbol tunggal, atau daftar kustom dipisah koma (maks 5 simbol). Default `--prompt-mode payload-only` (opsi mandiri `compact`; `full` ditolak). |
| `--horizon` | `daily` \| `weekly` | `daily` | Horizon untuk mode Market Outlook: `daily` (`1d + 1h`) atau `weekly` (`1w + 1d`). Dapat di-override via `--htf-interval` / `--mtf-interval`. |
| `--outlook-state` | `path` (file JSON) | `None` | Khusus mode `--outlook` (tanpa env var global). Membaca state kejadian level Outlook sebelumnya (`smc_outlook_state.v1`) secara *read-only* sebagai `[FAKTA-STATE]` per simbol. *Fail-safe*: file belum ada / kedaluwarsa (`>36h` daily, `>9d` weekly) dilewati dengan warning `stderr`; deviasi harga `>50%` di-skip per-level; JSON rusak/skema salah gagal dengan exit `2`. |
| `--base-url` | `str` (URL) | `None` | Override host REST Binance (dicoba pertama, tetap dengan failover). |
| `--output-dir` | `path` (folder) | `output` | Direktori penyimpanan berkas prompt `.md`. |
| `--stdout` | flag | off | Selain menulis berkas `.md`, cetak juga isi prompt ke stdout. |
| `--max-prompt-bytes` | `int` | nonaktif | Batas keras ukuran prompt hasil render (byte UTF-8). Jika terlampaui, batal dengan `ConfigError` (exit `2`) sebelum menulis berkas. |
| `--dry-run` | flag | off | Validasi konfigurasi + simbol lalu cetak pengaturan teresolusi ke `stderr` tanpa fetch klines atau menulis berkas. |
| `--env-file` | `path` (file) | `.env` | Path berkas `.env` kustom (prioritas: `flag CLI > environment shell > .env`). |
| `--no-dotenv` | flag | off | Lewati pemuatan berkas `.env` sepenuhnya (cocok untuk CI/debugging). |
| `--debug` | flag | off | Cetak stack trace penuh saat error. |
| `--version` / `-h`, `--help` | flag | — | Tampilkan versi program atau bantuan lalu keluar. |

### Timeframe, Indikator & Struktur Layer A

| Flag | Tipe | Default | Keterangan |
| :--- | :--- | :--- | :--- |
| `--preset` / `--style` | `intraday` \| `sniper` \| `balanced` \| `swing` \| `scalp` | `intraday` | Preset trio timeframe (HTF/MTF/LTF): `intraday` (`1d/1h/15m`), `sniper` (`4h/1h/5m`), `balanced` (`4h/1h/15m`), `swing` (`1d/4h/1h`), `scalp` (`1h/15m/5m`). Dapat dioverride per tier. |
| `--htf-interval` / `--mtf-interval` / `--ltf-interval` | interval bursa | `1d` / `1h` / `15m` | Interval kline masing-masing tier. Ketiganya harus **berbeda**. Nilai valid Binance: `1m,3m,5m,15m,30m,1h,2h,4h,6h,8h,12h,1d,3d,1w,1M`. |
| `--htf-candles` / `--mtf-candles` / `--ltf-candles` | `int >= 10` | `90` / `186` / `192` | Jumlah candle closed yang diambil untuk kalkulasi indikator & struktur Layer A. |
| `--full-candles` | flag | off | Merender seluruh jendela candle closed kalkulasi ke tabel CSV prompt (default hanya *render tail*: `20/30/40` pada `full`, atau `8/12/20` pada `compact`/`payload-only`). |
| `--swing-lookback` | `int` ganjil `>= 3` | `5` | Ukuran window Williams Fractal `N` untuk deteksi swing. |
| `--distance-reference` | `nearest` \| `most-recent` | `nearest` | Referensi swing untuk jarak: `nearest` (terdekat absolut terhadap harga saat ini) atau `most-recent` (terbaru berdasarkan timestamp). |
| `--no-atr` | flag | off | Menyembunyikan baris ATR(14) dari tampilan prompt (perhitungan ATR internal tetap aktif untuk filter swing). |

### Quarterly Theory, SSMT & PineTS Bridge

| Flag | Tipe | Default | Keterangan |
| :--- | :--- | :--- | :--- |
| `--tz` | IANA timezone | `Asia/Jakarta` / `SMC_LOCAL_TZ` | Zona waktu lokal untuk jadwal & soft warning QT. Acuan NY otomatis DST-aware (`EST`/`EDT`). |
| `--qt-schedule` | flag | off | Tampilkan cheat-sheet jadwal jam saran QT per preset & jendela kunci harian (0 panggilan jaringan) lalu keluar. Bisa digabung dengan `--preset`, `--tz`, `--provider`. |
| `--smt-pair` | `str` | otomatis per aset | Simbol pasangan korelasi SSMT. Mendukung multi-pair & prefiks `!` untuk invers per-pair (mis. `GBPUSD,!USDCHF`). |
| `--smt-inverse` | flag | off (otomatis untuk `DXY`/`USDX`) | Membalik interpretasi korelasi untuk seluruh pasangan SSMT. |
| `--smt-triad` | flag | off | Evaluasi Triad 3-aset beserta *cracks* lanjutan (`PSP`, `PC`, `PG`, `SMT Fill`, `SMT MSS`). |
| `--no-smt` | flag | off | Nonaktifkan penarikan simbol pasangan kedua / BTC benchmark (0 panggilan jaringan ekstra). |
| `--qt-json` | `path` | — | Muat state QT (`smc_qt_state.v1`) dari `QuarterlyTheory.pine` untuk *backfill* True Opens / range sesi dan audit paritas. |
| `--export-qt-json` | `path` | — | Ekspor state QT hasil hitung CLI ke JSON `smc_qt_state.v1` secara atomik. |

### MetaTrader 5 Lokal & Mode Offline CSV

| Flag | Tipe | Default | Keterangan |
| :--- | :--- | :--- | :--- |
| `--mt5-files-dir` | `path` | auto-detect Wine / `MT5_FILES_DIR` | Folder `MQL5/Files` milik terminal MT5 lokal (khusus `--provider mt5`). |
| `--mt5-symbol-suffix` | `str` | `None` / `MT5_SYMBOL_SUFFIX` | Suffix simbol broker MT5 (**case-sensitive**, mis. `m` untuk `EURUSDm`, `c` untuk `XAUUSDc`). |
| `--mt5-timeout` | `float` (detik) | `10.0` / `MT5_TIMEOUT_SECONDS` | Batas waktu tunggu respons MQL5 Service bridge sebelum gagal (*fail-fast*). |
| `--input-csv` | `path` | — | Aktifkan mode offline (0 jaringan) dari berkas CSV OHLCV lokal. Lihat [Panduan Offline CSV](offline-csv.md). |
| `--htf-file` / `--mtf-file` / `--ltf-file` | `path` | — | Override berkas CSV per tier (wajib disertai `--input-csv`). |
| `--smt-csv` | `path` | — | CSV pasangan pembanding untuk SSMT offline (wajib disertai `--input-csv`). |

### Validasi Setup (`--validate-setup`) & Post-Trade Review (`--candles-only` / `--review`)

| Flag | Tipe | Default | Keterangan |
| :--- | :--- | :--- | :--- |
| `--validate-setup` / `--check-setup` | flag | off | Mode validasi limit order / deteksi front-run. **Wajib** menyertakan status order (`--unfilled`, `--partial`, `--filled`, atau `--order-status`). |
| `--unfilled` / `--partial` / `--filled` | flag | off | Status eksekusi order saat ini di exchange untuk guardrails anti-halusinasi LLM. |
| `--order-status` / `--status` | `unfilled` \| `partial` \| `filled` | — | Alternatif eksplisit status order (`pending` = `unfilled`, `triggered` = `filled`). |
| `--entry` / `--entry1` | `float` | — | Harga Entry 1 (Aggressive / Proximal Edge; wajib untuk `--validate-setup`). |
| `--entry2` | `float` | `None` | Harga Entry 2 (Moderate / 50% CE atau MT; opsional untuk skema Dual-Entry). |
| `--tp` / `--tp1` | `float` | — | Harga Take Profit 1 / Nearest DOL (wajib untuk `--validate-setup`). |
| `--tp2` | `float` | `None` | Harga Take Profit 2 / Main DOL (opsional). |
| `--sl` | `float` | `None` | Harga Stop Loss (opsional). |
| `--direction` | `long` \| `short` | otomatis | Arah posisi (otomatis disimpulkan dari perbandingan `entry` vs `tp`). |
| `--validate-interval` / `--validate-candles` | interval / `int` (5–500) | `15m` / `50` (`25` di mode ringkas) | Interval & jumlah candle LTF untuk melacak perjalanan harga. |
| `--candles-only` / `--review` | flag | off | Mode Post-Trade Review: ekspor OHLCV, statistik sesi, MFE/MAE, dan konteks struktur Layer A tanpa instruksi pre-trade. |
| `--review-interval` / `--review-candles` | interval / `int` (5–500) | `1h` / `30` | Interval & jumlah candle pada mode review. |
| `--no-structure` | flag | off | Matikan penyertaan blok konteks struktur Layer A pada mode `--review` agar lebih minimalis. |
| `--outcome` / `--trade-result` | `hit tp` \| `hit sl` \| `be` \| `cut manual` | — | Hasil trade untuk formulir checklist jurnal pasca-trade. |
| `--exit-price` / `--exit` / `--hit-price` | `float` | — | Harga exit aktual untuk menghitung Realized PnL dan R-Multiple. |
| `--notes` / `--review-notes` | `str` | — | Catatan evaluasi kustom untuk jurnal review. |

## Format Output & Guard Ukuran Prompt

- **Artefak utama:**
  - Mode analisis: `<output_dir>/<SYMBOL>-<YYYY-MM-DD-HH-MM-SS-UTC>.md`
  - Mode Market Outlook: `<output_dir>/<TARGET>-OUTLOOK-<HORIZON>-<TIMESTAMP>.md`
  - Mode validasi: `<output_dir>/<SYMBOL>-VALIDATION-<TIMESTAMP>.md`
  - Mode review: `<output_dir>/<SYMBOL>-REVIEW-<TIMESTAMP>.md`
- **Clipboard & stream:** Prompt disalin ke clipboard secara *best-effort*. `stdout` kosong secara default (gunakan `--stdout` untuk mencetak); log, peringatan, dan error selalu ke `stderr`.
- **Susunan blok per timeframe (HTF / MTF / LTF):**
  1. **Ringkasan Data [TF]:** klasifikasi struktur, Market Regime 5 kelas (`Trending`, `Horizontal Range`, `Contraction/Squeeze`, `Broadening/Chop`, `Breakout/Transition`), referensi level padat, Dealing Range + `EQ (50%)`, Range Box aktif (posisi `%`, lebar `%`/`×ATR`, *touch count* + `[Exhaustion Risk]`), ATR(14) + kompresi volatilitas (`ATR Ratio`), equal levels aktif, sinyal volume, serta fakta ICT tambahan (Breaker/BPR/CISD/MSS/OTE/NDOG/NWOG).
  2. **Sequence Swing Terdeteksi [TF]** (maks. 12 baris): `stamp,tipe,level,label,status` (`SH`/`SL`, `HH`/`HL`/`LH`/`LL`/`EQH`/`EQL`, status 5 level + umur sweep `wick_sweep(Nc)` / `reclaim_sweep(Nc)`).
  3. **FVG Mekanis (Unfilled) [TF]** (maks. 8 gap): `stamp,tipe,lower,upper,ce,status` (dilengkapi tag sesi intraday DST-aware seperti `[KZ-LDN]`, `[KZ-NYO]`, `[SB-AM]`).
  4. **Order Block Aktif [TF]** (maks. 5 baris): `stamp,tipe,lower,upper,mt,status` (hanya `unmitigated`/`tapped`).
  5. **Data Candle Mentah [TF]:** CSV tanpa header `MM-DD HH:MM,O,H,L,C,V` (intraday) atau `MM-DD,O,H,L,C,V` (harian/mingguan). Pada feed tanpa volume di mode `compact`/`payload-only`, kolom `V` otomatis dihilangkan.
- **Guard ukuran prompt:** Melewati ambang lunak `PROMPT_BYTES_WARN` (default `120000` byte) memunculkan `WARN` di `stderr` (exit `0`). Flag `--max-prompt-bytes` menjadi batas keras yang membatalkan dengan exit `2` sebelum berkas ditulis.

## Katalog Contoh Penggunaan

### 1. Mode Interaktif & Preset Harian

```bash
# Wizard interaktif (panduan langkah-demi-langkah + cetak one-liner di akhir)
smc-prompt
smc-prompt -i

# Market Outlook (2-tier, default payload-only, auto-provider per basket)
smc-prompt crypto --otl --horizon daily
smc-prompt crypto --otl --horizon daily --outlook-state state/crypto.json --stdout
smc-prompt crypto --otl --dry-run --outlook-state state/crypto.json
smc-prompt fx --otl --horizon weekly
smc-prompt metals --otl --dry-run
smc-prompt BTCUSDT,ETHUSDT --otl --prompt-mode compact
smc-prompt --export-skill ~/.agents/skills/smc-outlook/SKILL.md --outlook

# Default intraday (1d / 1h / 15m) pada BTCUSDT dengan failover crypto otomatis
smc-prompt BTCUSDT

# Preset gaya trading & override interval spesifik
smc-prompt BTCUSDT --preset sniper
smc-prompt BTCUSDT --preset balanced
smc-prompt BTCUSDT --preset swing
smc-prompt BTCUSDT --preset scalp
smc-prompt BTCUSDT --preset sniper --ltf-interval 3m

# Render seluruh window candle kalkulasi (matikan render tail default)
smc-prompt BTCUSDT --full-candles
```

### 2. Pilihan Provider, Strict Mode & Kustomisasi Parameter

```bash
# Memilih bursa kripto spesifik atau strict mode tanpa failover
smc-prompt BTCUSDT --provider bitunix
smc-prompt BTCUSDT --provider mexc
smc-prompt BTCUSDT --provider gate
smc-prompt BTCUSDT --provider binance --no-fallback

# Override jumlah candle, fractal lookback, referensi jarak, tanpa ATR, folder output
smc-prompt ETHUSDT --htf-candles 120 --mtf-candles 186 --ltf-candles 200 \
  --swing-lookback 7 --distance-reference most-recent \
  --no-atr --output-dir ./hasil --debug

# Dry-run pre-flight (validasi konfigurasi + simbol tanpa fetch klines)
smc-prompt BTCUSDT --dry-run --preset balanced

# Batas keras ukuran prompt (batal sebelum tulis berkas bila melebihi 60 KB)
smc-prompt BTCUSDT --max-prompt-bytes 60000
```

### 3. Validasi Setup & Deteksi Front-Run (`--validate-setup`)

Wajib menyertakan status order saat ini:
- **`--unfilled`**: limit order masih pending di exchange (mencegah halusinasi posisi sudah berjalan/kena SL).
- **`--partial`**: skema Dual-Entry di mana Entry 1 (40%) sudah aktif berjalan dan Entry 2 (60%) masih pending.
- **`--filled`**: posisi sudah terisi penuh; fokus pada manajemen trade menuju TP1/TP2.

```bash
# Single-entry belum terjemput
smc-prompt BTCUSDT --validate-setup --unfilled --entry 83700 --tp 88000 --sl 81700

# Dual-entry belum terjemput (E1 Aggressive + E2 Moderate + TP1/TP2)
smc-prompt BTCUSDT --validate-setup --unfilled \
  --entry1 83700 --entry2 82500 --tp1 88000 --tp2 92000 --sl 81500

# Partial fill (E1 aktif, E2 pending)
smc-prompt BTCUSDT --validate-setup --partial \
  --entry1 83700 --entry2 82500 --tp1 88000 --tp2 92000 --sl 81500

# Posisi sudah terisi dengan kustomisasi interval & mode hemat token
smc-prompt ETHUSDT --validate-setup --filled --entry 2500 --tp 2300 --sl 2580 \
  --validate-interval 15m --validate-candles 60 --prompt-mode payload-only
```

Indikasi status mekanis yang dihitung: `FRESH`, `FRONT_RUNNED` (harga berbalik sebelum E1 dan menempuh $\ge 60\%$ ke TP1), `DOL_REACHED` (TP1 tersapu duluan), `PARTIAL_IN_PLAY`, `TP1_REACHED` / `TP2_REACHED`, dan `STOPPED_OUT`.

### 4. Mode Post-Trade Review (`--candles-only` / `--review`)

```bash
# Ekspor standar: 30 candle terakhir pada interval 1h + konteks struktur Layer A
smc-prompt BTCUSDT --candles-only

# Jurnal lengkap dengan Dual-Entry, multi-TP, exit aktual, & kalkulasi MFE/MAE
smc-prompt BTCUSDT --review --review-interval 15m --review-candles 50 \
  --entry1 83700 --entry2 82500 --sl 81500 --tp1 88000 --tp2 92000 \
  --exit 88000 --outcome "Hit TP" --notes "Eksekusi sesuai plan London Q2"

# Minimalis tanpa blok konteks struktur Layer A
smc-prompt BTCUSDT --review --no-structure
```

## Exit Codes

| Kode | Arti |
| :--- | :--- |
| `0` | Sukses (peringatan non-fatal mungkin tetap dicetak ke `stderr`). |
| `1` | Error internal tak terduga. |
| `2` | Argumen / konfigurasi tidak valid (termasuk pelanggaran `--max-prompt-bytes`). |
| `3` | Simbol tidak terdaftar pada provider yang dipilih. |
| `4` | Provider API tidak dapat dijangkau setelah retry & seluruh rantai failover gagal. |
| `5` | Histori candle closed tidak cukup untuk menghitung struktur. |
| `6` | Gagal menulis berkas `.md` output. |

## Troubleshooting & Catatan Perilaku

- **`Clipboard unavailable ... Prompt written to <path>`** — lingkungan headless atau `xclip`/`xsel` belum terpasang. Hanya peringatan (exit `0`); berkas tetap tertulis.
- **`Symbol '<SYM>' is not listed ...` (exit `3`)** — cek ejaan simbol (format `BTCUSDT` tanpa pemisah) atau pastikan instrumen tersedia di provider terkait.
- **`Crypto exchange API unreachable ...` (exit `4`)** — jaringan terputus atau terblokir ISP lokal (TrustPositif/DNS block). Tanpa `--no-fallback`, CLI otomatis mencoba `Binance ➔ Bitunix ➔ MEXC ➔ Gate.io`; bila tetap gagal, cek jaringan atau pakai `--base-url`.
- **`Not enough closed <tf> history ...` (exit `5`)** — histori closed kurang; gunakan simbol lain atau tambah baris pada berkas CSV offline.
- **Argumen ditolak (exit `2`)** — pastikan `--swing-lookback` ganjil `>= 3`, `--htf/mtf/ltf-candles >= 10`, ketiga interval berbeda, dan `--htf/mtf/ltf-file` selalu disertai `--input-csv`.
- **Peringatan non-fatal (tetap exit `0`):**
  - *Reference sanity warning*: bila `structure_class` Bullish tapi swing low terdekat sudah di atas harga saat ini (atau sebaliknya).
  - *Symbol status non-`TRADING`*: simbol sedang `BREAK`/`HALT`, prompt tetap dirender dari histori.
  - *Ticker price rejected*: harga ticker tidak wajar (non-positif atau di luar `[low, high] ± 1×ATR`), otomatis fallback ke close candle closed terakhir.
  - *Server time unavailable*: gagal mengambil jam server Binance (`/fapi/v1/time`), otomatis fallback ke jam host.
  - *Zero-volume delisted heuristic*: pasangan bervolume sangat tipis dapat memicu peringatan palsu.
- **Presisi harga & lag fractal:** Desimal harga mengikuti `PRICE_FILTER.tickSize` (maks. 8 dp) dengan fallback magnitudo (`>= 1000` → 2 dp, `>= 1` → 4 dp, `< 1` → 8 dp). Karena fractal memerlukan `half = (N-1)/2` bar di kanan, bar closed paling kanan tidak bisa langsung menjadi swing.
- **Karakter non-ASCII di Windows:** CLI otomatis memaksa stream stdout/stderr ke UTF-8.
