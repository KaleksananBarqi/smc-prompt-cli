# smc-prompt

`smc-prompt` adalah **CLI Python sekali-jalan (single-run)** yang mengambil data
OHLC dari **provider market data publik read-only** (Binance, Bitunix, MEXC, dan
Gate.io USDT-M Futures secara publik tanpa API key; Twelve Data, OANDA, atau **MetaTrader 5 Lokal** via `--provider mt5` untuk FX/logam/indeks),
menghitung **fakta struktural yang objektif dan mekanis** (lapisan `[FAKTA]`),
menyuntikkan fakta tersebut ke dalam template prompt yang tetap, lalu
**menulis prompt akhir ke berkas `.md` di `./output`**, **menyalinnya ke clipboard**
(best-effort), dan opsional **mencetaknya ke terminal** lewat `--stdout`.

Alat ini adalah **utilitas penyiapan data (data-preparation utility)** untuk LLM
teks di hilir. Ia **tidak melakukan penalaran apa pun** sendiri; seluruh
interpretasi non-trivial (DOL, liquidity sweep, bias, konfirmasi entry)
didelegasikan sepenuhnya kepada LLM yang membaca prompt.

> Dokumentasi desain lengkap dan beku (frozen) tersedia di
> [`docs/DESIGN_SPEC.md`](docs/DESIGN_SPEC.md) dan keputusan arsitektur di [`docs/adr/`](docs/adr/).

---

## Mengapa Repositori Ini Dibuat?

Ada tiga alasan praktis di balik `smc-prompt`:

1. **Murah — SMC murni cukup dengan data publik.** Analisis Smart Money
   Concepts yang mekanis (swing, struktur, equal highs/lows, FVG, order block) hanya
   membutuhkan **OHLCV**. Tidak ada kebutuhan data eksotis seperti order flow,
   footprint, likuiditas berbayar, atau feed institusional. **Public REST API
   crypto futures (Binance, Bitunix, MEXC, Gate.io)** menyediakan seluruh data yang diperlukan **tanpa API key** dan
   **tanpa biaya** — cukup menarik data publik, selesai.

2. **Tanpa API AI berbayar.** Tool ini **tidak memanggil LLM API apa pun** dan
   tidak mengunci Anda ke penyedia AI berbayar (lihat "Non-Goals"). Ia hanya
   menyiapkan prompt akhir berbasis fakta mekanis; Anda cukup **mem-paste**
   prompt tersebut ke AI pilihan Anda — **termasuk layanan AI gratis**.

3. **Sederhana.** Satu CLI sekali-jalan: satu perintah mengambil data,
   menghitung fakta mekanis, merender prompt, lalu menulis berkas `.md` (plus
   salin clipboard). Tanpa server, tanpa database, tanpa konfigurasi berat.

Singkatnya: **data murah, tanpa biaya AI, dan alur sesederhana mungkin** — Anda
tinggal menjalankan satu perintah lalu menempelkan hasilnya ke LLM mana pun.

---

## Fitur Utama

- **Crypto Failover Chain & Ketahanan Multi-Exchange:** Pengalihan otomatis berurutan antar-exchange kripto publik (`binance` ➔ `bitunix` ➔ `mexc` ➔ `gate`) saat terjadi kegagalan jaringan atau pemblokiran ISP lokal (`NetworkError` seperti DNS block / TrustPositif / timeout / HTTP 451 / HTTP 403). Seluruh data ditarik ulang secara atomik (*clean cutover*) per exchange untuk mencegah percampuran candle. Dilengkapi opsi *Strict Provider Mode* (`--no-fallback`) jika ingin memaksakan eksekusi hanya pada exchange yang diminta.
- **Dukungan 4 Bursa Kripto USDT-M Futures Tanpa API Key:** Mengambil data candlestick dan harga live publik langsung dari **Binance Futures**, **Bitunix Futures**, **MEXC Futures**, dan **Gate.io Futures** secara gratis dan instan tanpa perlu akun atau API key.
- **Normalisasi Simbol Kontrak Otomatis:** Input simbol standar (mis. `BTCUSDT`, `ETHUSDT`) otomatis diterjemahkan ke format kontrak bursa masing-masing (mis. `BTC_USDT` untuk MEXC dan Gate.io).
- **Penanganan Cerdas Ketidakcocokan Interval (Interval Skipping):** Jika exchange cadangan di tengah rantai tidak mendukung interval tertentu (misal interval `2h` pada MEXC), sistem otomatis melompati exchange tersebut dengan peringatan (*warning*) dan melanjutkan ke exchange berikutnya (Gate.io).
- **Optimasi & Kompresi Token Output Prompt:** Output prompt dirancang hemat token (~3.000–4.000 token, terpangkas >65% dari prompt lama yang mencapai ~13.000 token) tanpa mengurangi akurasi indikator Layer-A. Slicing candle mentah default menggunakan *Render Tail* (HTF 20, MTF 30, LTF 40 candle terakhir), volume integer rounding, compact timestamp **seragam `MM-DD HH:MM` (UTC)** di seluruh tabel dan referensi untuk instrumen intraday (4H/1H/15m), label singkat (`SH`/`SL`, `BULL`/`BEAR`), dan deduplikasi referensi level. Tersedia flag `--full-candles` jika membutuhkan seluruh baris histori candle.
- **Pengayaan Konteks Pasar Otomatis (Binance-First Enrichment):**
  - **Konteks Derivatif (`DERIVATIVES_CONTEXT`):** Menarik *Funding Rate*, *Open Interest* (OI), dan perubahan 4H (`OI Delta 4H`) secara otomatis untuk pasangan kripto (prioritas Binance Futures dengan *fallback* anggun ke Bitunix, MEXC, atau Gate.io), diperkaya **Spot-Perp Basis** (`mark` vs `index`), **Taker Buy/Sell Ratio**, dan **Top Trader Long/Short Ratio** bila endpoint publik bursa menyediakannya (semua fail-open).
    - **Binance & Gate.io:** `OI Delta 4H` dari histori OI resmi (`openInterestHist` / `contract_stats`).
    - **MEXC & Bitunix:** tidak punya REST histori OI publik, sehingga `OI Delta ~4H` dihitung dari **cache snapshot lokal** (`~/.cache/smc-prompt-cli/oi_snapshots/`, jendela pembanding 3,0–5,5 jam). Run pertama tidak menampilkan delta (tidak ada data yang dikarang). Cache nonaktif pada `--input-csv`; ubah lokasi dengan env `SMC_OI_CACHE_DIR` atau matikan dengan `SMC_DISABLE_OI_CACHE=1`.
  - **Fakta ICT Tambahan di Layer A (`[FAKTA]` mekanis):** *Breaker/Mitigation/Rejection Block*, **BPR** (irisan Bull+Bear FVG), **CISD** & **MSS/CHoCH** event, **OTE** (`0.618/0.705/0.786`) + proyeksi **SD** (`-1/-2/-2.5/-4`), **NDOG/NWOG** & *Volume Imbalance*, serta `PDH/PDL`, `PWH/PWL`, range `London Q2` / `NY AM Q3`. Lihat `docs/adr/0009-core-ict-breakers-cisd-mss-ote-and-gaps.md`.
  - **Tag Sesi pada FVG Intraday (`1m`–`30m`):** Killzone `[KZ-LDN]` (`02–05 NY`), `[KZ-NYO]` (`07–10 NY`), `[KZ-LC]` (`10–12 NY`) dan Silver Bullet `[SB-LDN]` (`03–04`), `[SB-AM]` (`10–11`), `[SB-PM]` (`14–15 NY`), semuanya DST-aware.
  - **Acuan Struktur BTC & Deteksi SMT Divergence (`BTC_BENCHMARK`):** Saat menganalisis *altcoin* (simbol kripto selain BTC), sistem otomatis menyertakan ringkasan struktur HTF/MTF `BTCUSDT` beserta status swing terbarunya agar LLM dapat memvalidasi *Smart Money Technique (SMT) Divergence* secara kuantitatif.
- **Kerangka Analisis SMC/ICT v2 Terstruktur (Continuation-First) & Dual-Playbook Sideways:** Template prompt membimbing LLM melalui pemisahan tegas antara **Inducement (IDM / *internal liquidity trap*)** vs **Draw on Liquidity (DOL / target eksternal)**, **Sesi & Killzone UTC** (Asian Range, London Open, NY AM/PM), **3 Mode Eksekusi Prioritas Continuation-First** (`Mode Continuation / Breakout` sebagai prioritas utama dengan syarat kumulatif `broken ≥2 close + displacement + retest`; `Mode Sweep / Pullback` sebagai mode sekunder berpagar ketat dengan syarat sweep `[KZ-*]`—sweep `[DEAD-ZONE]` dilarang—serta *Hard Filter* waktu QT pada `Daily Q1`, `90m Q1`, dan `NY Equity Open Chaos 09:30–10:00 NY`; serta **`Mode Range Mean-Reversion`** berbasis *Deviation-First* di zona ekstrem `≤25%` / `≥75%` sambil memblokir `Middle Chop 25%–75%`), **Opsi Dual-Entry (`Entry 1 Aggressive`, `Entry 2 Moderate`, `Entry` Blended)** (Continuation boleh *split* `40%/60%`, sedangkan Sweep/Pullback wajib pilih satu `E1 ATAU E2` dan dilarang *layering*), kalkulasi **Position Sizing `1R` Adaptif Berbasis Provider** (`Crypto Perp`: estimasi *round-trip taker fee* `~0.10%` & `BEP + buffer fee`; `FX/CFD` untuk `mt5`/`oanda`/`twelvedata`: spread aktual broker + komisi ECN dalam pip/poin & `BEP + buffer spread/komisi`), **Glosarium Kondisional `SSMT & Cracks in Correlation`** (dirender hanya saat `SMT_CONTEXT_LINE` atau `BTC_BENCHMARK_LINE` aktif), **Rubrik Skor Konfluensi Adaptif (0–5) Continuation-First** (cabang `Continuation/Breakout`, cabang `Sweep/Pullback` dengan *cap* maks `4/5`, dan cabang `Range Mean-Reversion`, ditambah pembobotan seragam `Triad 2/2`, `Normal/Hidden SSMT`, dan `Cracks` pada poin ke-4) dengan batas tegas `NO VALID SETUP` jika skor `≤ 2/5` atau regime `Broadening/Chop`, serta ringkasan **Trade Thesis (1–2 Kalimat)** yang merangkum konteks, pemicu entry, dan target DOL utama.
- **Dua lapisan payload** yang disuntikkan ke prompt:
  - **Layer A — Computed Summary:** harga saat ini, swing high/low terdeteksi
    (harga + timestamp), **sequence swing berlabel** (HH/HL/LH/LL/EQH/EQL) lengkap dengan **status likuiditas 5 level + Sweep Recency** (`untested`, `wick_sweep(Nc)`, `reclaim_sweep(Nc)`, `pending_break`, `broken`),
    klasifikasi struktur mekanis (otomatis turun ke `Ranging/Mixed` apabila *protected swing* `HL`/`LH` terakhir sudah `broken`), **Market Regime (Mekanis) 5 kelas** (`Trending`, `Horizontal Range`, `Contraction/Squeeze`, `Broadening/Chop`, `Breakout/Transition`) yang berjalan 100% otomatis tanpa flag manual, **Dealing Range & Equilibrium (EQ 50%)**, **Range Box aktif** (batas konsolidasi multi-touch dengan toleransi terpisah `0.35×ATR`, posisi harga `0%–100%`, zona ekstrem vs `Middle Chop`, lebar `%` & `×ATR` dengan guard `Too Narrow < 2.0×ATR`, serta *touch count* beserta tanda `[Exhaustion Risk]` bila `≥ 4` touch), **Kompresi Volatilitas (`ATR Ratio` vs rata-rata 50 bar)** (`Compressed <0.75x`, `Normal`, `Expanding >1.25x`), **equal highs/lows (liquidity pool aktif)** yang menyaring level `broken` dan memvalidasi sisi harga (`EQH >= current_price`, `EQL <= current_price`),
    **Fair Value Gap (FVG) mekanis** (3-candle lengkap dengan 50% *Consequent Encroachment* `ce`, hanya menyaring gap `unfilled` atau yang baru `filled` dalam $\le 3$ candle terakhir, serta filter jarak `≤ 5.0×ATR` pada MTF/LTF), **Order Block (OB) mekanis** berbasis FVG displacement lengkap dengan 50% *Mean Threshold* (`mt`) dan status aktif (`unmitigated`, `tapped`; OB `invalidated` disaring keluar), **tiga jenis referensi level** (recent / nearest /
    window-extreme) diringkas secara padat, metrik jarak, dan
    ATR(14) opsional. Jarak swing juga disajikan **ternormalisasi ATR**
    (`x{n}×ATR`), ATR(14) diringkas sebagai **persentase harga**
    (`ATR ≈ x% of price`), dan candle terakhir diberi **sinyal volume mekanis**
    (volume relatif `last/mean(N)` dan flag spike).
  - **Layer B — Raw Candle Table:** tabel OHLCV ringkas format CSV hemat token untuk **tiga
    timeframe native** (HTF, MTF, LTF; default `1d` / `1h` / `15m`, tiap interval
    dapat dikonfigurasi) agar LLM dapat membaca pola mikro secara tajam.
- **Deteksi swing deterministik:** N-bar Williams Fractal (default `N = 5`)
  dengan post-filter pemisahan ATR dan **post-pass skeleton bergantian**
  (`enforce_alternation`) yang menjamin urutan H/L/H/L murni. Tanpa random,
  tanpa rekursi, tanpa lookahead.
- **Deteksi Order Block (OB) Mekanis (FVG-Linked):** Mendeteksi base candle secara deterministik di pangkal impuls sebelum lahirnya FVG displacement ($\ge 0.1 \times \text{ATR}$), menghitung titik tengah 50% *Mean Threshold*, serta melacak siklus hidup mitigasi (`unmitigated`, `tapped`, `invalidated`).
- **Diferensiasi Liquidity Sweep vs BOS:** Membedakan secara presisi antara manipulasi likuiditas (*wick sweep* 1-candle / *reclaim sweep* 2-candle stop hunt) dengan penembusan struktural (*Break of Structure* / BOS yang bertahan $\ge 2$ candle close berurutan).
- **Klasifikasi struktur mekanis:** `Bullish` / `Bearish` / `Ranging/Mixed` /
  `Equal Highs/Lows` — murni perbandingan numerik swing terakhir, **bukan**
  "bias".
- **Retry + backoff** dan **failover host** (connection error, HTTP 451
  geo-block, HTTP 403).
- **Waktu server Binance** (`GET /fapi/v1/time`) sebagai acuan `now` untuk
  keputusan candle closed dan `GENERATED_AT_UTC`, sehingga jam host yang miring
  tidak bisa menyuntikkan candle setengah-terbentuk. Bila endpoint gagal, jatuh
  ke jam host dengan peringatan.
- **Presisi harga dari `PRICE_FILTER.tickSize`** (`exchangeInfo`) — jumlah
  desimal mengikuti tickSize simbol (mis. `0.01000000` → 2 dp), dengan
  fallback berbasis magnitudo bila tick tidak tersedia.
- **Peringatan non-fatal** untuk status simbol non-`TRADING` dan untuk harga
  saat ini yang tidak wajar (non-positif atau di luar rentang
  `[low, high]` candle closed terakhir ± 1×ATR).
- **Output berbasis berkas (default):** prompt **selalu** ditulis ke
  `./output/<SYMBOL>-<YYYY-MM-DD-HH-MM-SS-UTC>.md` lalu disalin ke clipboard (best-effort);
  `--stdout` menambahkan cetak ke stdout. Jika clipboard tidak tersedia
  (lingkungan headless), itu hanya peringatan (exit 0).
- **Tiga timeframe native (3-tier)** — satu kali jalan mengambil, menganalisis,
  dan merender **tiga seri** (HTF + MTF + LTF; default `1d` / `1h` / `15m`) ke
  dalam satu prompt. Tier MTF adalah instance ketiga melalui pipeline
  `analyze()` yang sama; `TimeframeAnalysis` tidak berubah.
- **Mode offline / data lokal (Phase 4)** — `--input-csv` (opsional
  `--htf-file` / `--mtf-file` / `--ltf-file`) menjalankan tool **tanpa akses
  jaringan sama sekali** dari berkas CSV OHLCV lokal, dengan keluaran
  **deterministik** (bisa meregenerasi/meninjau perubahan template tanpa candle
  live). Jalur jaringan tetap menjadi **default**.
- **Guard ukuran prompt (Phase 5, #11)** — setelah render, ukuran prompt (byte
  UTF-8) diperiksa: melewati ambang lunak `PROMPT_BYTES_WARN` (default
  `120000`) memunculkan `WARN` berisi jumlah byte + perkiraan token; flag
  opsional `--max-prompt-bytes` menjadi batas keras yang membatalkan dengan
  `ConfigError` (exit `2`) sebelum berkas ditulis.
- **`--dry-run` (Phase 5, #16)** — validasi konfigurasi + simbol lalu cetak
  pengaturan yang diresolusi ke **stderr**, tanpa fetch klines, render, atau
  menulis berkas (cocok untuk CI/pre-flight).
- **Dukungan XAUUSD / FX-logam & MetaTrader 5 Lokal** — Binance Futures **tidak melisting**
  instrumen fiat/forex/logam, sehingga XAUUSD tidak bisa diambil dari Binance.
  Provider `twelvedata` (key gratis, **4h native**), `oanda` (akun practice
  gratis, spot `XAU_USD` asli, `H4` native), dan **`mt5` (MetaTrader 5 Lokal**
  via MQL5 Service bridge agar candle & *wick* 100% identik dengan chart broker
  Anda sendiri) menyajikan pair/logam sungguhan.
  Pipeline analisis **tidak berubah**: provider hanyalah sumber data lain dengan
  kontrak yang sama (`validate_symbol` / `fetch_klines` / `fetch_current_price` /
  `fetch_server_time` / `price_notes` / `with_now`).
- **Tanpa API key untuk Binance, Bitunix, MEXC, dan Gate.io**, hanya endpoint **read-only public market data**
  (provider FX opsional memerlukan key/token; lihat bagian XAUUSD di bawah).

## Non-Goals (batas keras)

- **Tidak ada panggilan LLM API apa pun.**
- **Tidak ada penalaran SMC/ICT** — tidak menghitung DOL, tidak menarasikan
  liquidity sweep, tidak menetapkan trading bias.
- **Tidak ada pemrosesan gambar/vision.**
- **Tidak ada eksekusi order / auto-trading.**
- Hanya endpoint **read-only public** Binance market data yang dipanggil.

> **Catatan (FVG — Phase 2).** Deteksi **Fair Value Gap (FVG) mekanis** kini
> **diizinkan** karena FVG adalah **celah harga 3-candle yang murni mekanis dan
> dapat diturunkan langsung dari OHLC** (bullish bila `low[i] > high[i-2]`,
> bearish bila `high[i] < low[i-2]`) — tanpa interpretasi apa pun. Karenanya FVG
> masuk ke lapisan `[FAKTA]`, sama seperti fakta swing/equal-level mekanis.
> Hal ini **tidak** mengubah non-goal lainnya: DOL, liquidity sweep, dan bias
> tetap didelegasikan ke LLM. Order Block dan CHoCH/MSS juga tetap diturunkan
> oleh LLM. Lihat [`docs/DESIGN_SPEC.md`](docs/DESIGN_SPEC.md) §2 (amendemen) dan
> §4.7.

## Persyaratan (Requirements)

- **Python 3.10 atau lebih baru** (`requires-python = ">=3.10"`).
- Sistem operasi: Windows / macOS / Linux.
- Koneksi internet ke endpoint publik Binance.
- Dependensi Python (lihat [`requirements.txt`](requirements.txt)):
  - [`requests`](https://pypi.org/project/requests/) `>= 2.31.0`
  - [`pandas`](https://pypi.org/project/pandas/) `>= 2.0.0`
  - [`pyperclip`](https://pypi.org/project/pyperclip/) `>= 1.8.2`
  - [`click`](https://pypi.org/project/click/) `>= 8.1.7`
  - [`jinja2`](https://pypi.org/project/jinja2/) `>= 3.1.2`
  - [`python-dotenv`](https://pypi.org/project/python-dotenv/) `>= 1.0.0`
    (membaca berkas `.env` kredensial opsional; lihat "Kredensial via `.env`")
- Catatan clipboard: di Linux headless, `pyperclip` membutuhkan `xclip`/`xsel`.
  Bila tidak ada, penyalinan dilewati dengan peringatan; berkas `.md` di
  `--output-dir` tetap selalu tertulis (exit code tetap `0`).

## Instalasi

```bash
# 1. Clone repositori
git clone <URL_REPO_ANDA> smc-prompt
cd smc-prompt

# 2. Buat dan aktifkan virtualenv
python -m venv .venv

# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

# 3. Pasang dependensi
pip install -r requirements.txt

# 4. Pasang paket dalam mode editable (opsional, untuk console script)
pip install -e .

# 5. (Opsional) Pasang extra dev untuk menjalankan test suite
pip install -e ".[dev]"   # menambahkan pytest
```

Setelah `pip install -e .`, skrip konsol `smc-prompt` tersedia di `PATH`.
Paket juga dapat dijalankan tanpa instalasi melalui `python -m smc_prompt`.

## Cara Penggunaan (Usage)

Bentuk umum:

```
smc-prompt <SYMBOL> [--preset P] [--htf-interval I] [--mtf-interval I] [--ltf-interval I]
                     [--htf-candles N] [--mtf-candles N] [--ltf-candles N]
                     [--swing-lookback N]
                     [--distance-reference {nearest,most-recent}] [--no-atr]
                     [--base-url URL] [--output-dir PATH] [--stdout]
                     [--input-csv FILE] [--htf-file FILE] [--mtf-file FILE] [--ltf-file FILE]
                     [--max-prompt-bytes BYTES] [--dry-run]
                     [--env-file PATH] [--no-dotenv] [--debug]
```

Entry point yang tersedia:

- `smc-prompt <SYMBOL> ...` — console script dari `pip install -e .`
  ([`pyproject.toml`](pyproject.toml)).
- `python -m smc_prompt <SYMBOL> ...` — tanpa instalasi
  ([`smc_prompt/__main__.py`](smc_prompt/__main__.py)).

Bantuan dan versi:

```bash
smc-prompt --help      # atau -h
smc-prompt --version
```

### Penjelasan Opsi / Flag CLI

Tabel berikut diturunkan langsung dari [`smc_prompt/cli.py`](smc_prompt/cli.py)
dan [`smc_prompt/config.py`](smc_prompt/config.py).

| Flag / Argumen | Tipe | Default | Keterangan |
|---|---|---|---|
| `SYMBOL` | positional `str` | `None` (opsional) | Simbol instrumen (mis. `BTCUSDT`, `ETHUSDT` untuk crypto; `XAUUSD` untuk FX/logam). Jika tidak diisi, otomatis meluncurkan **Terminal Interactive Mode**. |
| `-i`, `--interactive` | flag | off | **Terminal Interactive Mode.** Menjalankan panduan interaktif ramah pengguna langkah-demi-langkah (pilih provider, ticker, aksi) dengan smart defaults untuk timeframe. |
| `--provider` | pilihan: `binance` \| `bitunix` \| `bitunix-cfd` \| `mexc` \| `gate` \| `twelvedata` \| `oanda` \| `mt5` | `binance` | Sumber data market data. `binance`, `bitunix`, `mexc`, dan `gate` untuk crypto (USDT-M Futures publik tanpa API key); `bitunix-cfd` untuk Forex, Logam Mulia, Indeks & Komoditas CFD dari endpoint publik Bitunix tanpa API key (OHLC-only); `twelvedata` dan `oanda` untuk spot FX/logam (`XAUUSD`); `mt5` untuk menarik candle & harga Bid langsung dari MetaTrader 5 lokal Anda (*fail-fast*, tanpa fallback ke pihak ketiga). |
| `--mt5-files-dir` | `path` (folder) | auto-detect Wine / `MT5_FILES_DIR` | Path ke folder `MQL5/Files` milik MetaTrader 5 lokal (khusus `--provider mt5`). Jika kosong, otomatis mengarah ke `~/.wine/drive_c/Program Files/MetaTrader 5/MQL5/Files`. |
| `--mt5-symbol-suffix` | `str` | `None` / `MT5_SYMBOL_SUFFIX` | Suffix simbol broker MT5 (bersifat **case-sensitive**, mis. `m` untuk `EURUSDm`, `c` untuk `XAUUSDc`). CLI mencoba *exact match* terlebih dahulu sebelum menambahkan suffix ini. |
| `--mt5-timeout` | `float` (detik) | `10.0` / `MT5_TIMEOUT_SECONDS` | Batas waktu tunggu respons dari MQL5 Service bridge sebelum gagal (*fail-fast*). |
| `--no-fallback` | flag | off | **Strict Provider Mode.** Nonaktifkan rantai pengalihan otomatis antar-exchange crypto (`binance` ➔ `bitunix` ➔ `mexc` ➔ `gate`). Gagal seketika (*fail-fast*) jika exchange yang diminta mengalami error jaringan. |
| `--preset` (atau `--style`) | pilihan: `intraday` \| `sniper` \| `balanced` \| `swing` \| `scalp` | `intraday` (implisit) | **Preset Gaya Trading.** Otomatis mengonfigurasi trio timeframe (HTF/MTF/LTF): `intraday` (`1d/1h/15m`), `sniper` (`4h/1h/5m`), `balanced` (`4h/1h/15m`), `swing` (`1d/4h/1h`), `scalp` (`1h/15m/5m`). Dapat dioverride oleh `--htf-interval`, `--mtf-interval`, atau `--ltf-interval`. |
| `--htf-interval` | interval Binance | `1d` | Interval kline Binance untuk seri HTF. Nilai valid: `1m,3m,5m,15m,30m,1h,2h,4h,6h,8h,12h,1d,3d,1w,1M`. Nilai di luar daftar ditolak dengan exit code `2`. |
| `--mtf-interval` | interval Binance | `1h` | Interval kline Binance untuk seri MTF (medium). Daftar nilai valid sama dengan `--htf-interval`. Harus berbeda dari dua tier lainnya. |
| `--ltf-interval` | interval Binance | `15m` | Interval kline Binance untuk seri LTF. Daftar nilai valid sama dengan `--htf-interval`. Harus berbeda dari dua tier lainnya. |
| `--htf-candles` | `int >= 10` | `90` | Jumlah candle closed HTF yang diambil dari pasar untuk kalkulasi indikator/struktur Layer-A. |
| `--mtf-candles` | `int >= 10` | `186` | Jumlah candle closed MTF yang diambil dari pasar untuk kalkulasi indikator/struktur Layer-A. |
| `--ltf-candles` | `int >= 10` | `192` | Jumlah candle closed LTF yang diambil dari pasar untuk kalkulasi indikator/struktur Layer-A. |
| `--full-candles` | flag | off | Merender seluruh jendela candle closed kalkulasi ke dalam prompt. Default mati: prompt merender *tail* (HTF 20, MTF 30, LTF 40 candle terakhir) untuk menghemat token secara masif. |
| `--swing-lookback` | `int` ganjil `>= 3` | `5` | Ukuran window fractal `N` untuk deteksi swing. |
| `--distance-reference` | pilihan: `nearest` \| `most-recent` | `nearest` | Referensi swing untuk perhitungan jarak. `nearest` = swing terdekat berdasarkan jarak harga absolut ke harga saat ini; `most-recent` = swing terbaru berdasarkan timestamp. |
| `--no-atr` | flag | off (ATR aktif) | Menghilangkan baris ATR(14) dari prompt. Diimplementasikan lewat blok Jinja `{% if INCLUDE_ATR %}` di template (bukan pemotongan baris berbasis string). Perhitungan ATR tetap dilakukan (dipakai filter swing); hanya tampilan yang disembunyikan. |
| `--base-url` | `str` (URL) | `None` | Override host REST Binance. Host ini di-`prepend` ke daftar host default, tetap dengan failover. |
| `--output-dir` | `path` (folder) | `output` | Direktori untuk berkas prompt `.md` yang dihasilkan. |
| `--stdout` | flag | off | Selain menulis berkas `.md`, cetak juga prompt ke stdout. |
| `--input-csv` | `path` (file) | — | **Mode offline (Phase 4).** Baca candle OHLCV dari CSV lokal, bukan dari Binance. Memasok **ketiga** timeframe kecuali di-override `--htf-file`/`--mtf-file`/`--ltf-file`. Jalur jaringan tetap default; mode offline hanya aktif bila flag ini diberikan. Lihat bagian "Mode Offline (Data Lokal CSV)". |
| `--htf-file` | `path` (file) | — | CSV candle HTF untuk mode offline. **Wajib** disertai `--input-csv`; hanya menimpa seri HTF. |
| `--mtf-file` | `path` (file) | — | CSV candle MTF untuk mode offline. **Wajib** disertai `--input-csv`; hanya menimpa seri MTF. |
| `--ltf-file` | `path` (file) | — | CSV candle LTF untuk mode offline. **Wajib** disertai `--input-csv`; hanya menimpa seri LTF. |
| `--max-prompt-bytes` | `int` | — (nonaktif) | **Batas keras ukuran prompt (Phase 5).** Bila prompt hasil render melebihi jumlah byte ini, tool membatalkan dengan `ConfigError` (exit code `2`) **sebelum** menulis berkas. Nonaktif secara default. |
| `--dry-run` | flag | off | **Dry run (Phase 5).** Validasi konfigurasi + simbol lalu cetak pengaturan yang diresolusi ke **stderr**, tanpa fetch klines, render, atau menulis berkas. |
| `--candles-only` (atau `--review`) | flag | off | **Mode Post-Trade Review.** Hanya mengekspor data candle mentah (OHLCV) dan ringkasan pergerakan harga sesi ke berkas `.md` tanpa menyertakan template prompt analisis SMC pre-trade. |
| `--review-interval` | interval Binance | `1h` | Interval candle untuk mode review (misal `15m`, `1h`, `4h`). |
| `--review-candles` | `int` (5–500) | `30` | Jumlah candle closed yang diekspor pada mode review. |
| `--outcome` (atau `--trade-result`) | pilihan: `hit tp` \| `hit sl` \| `be` \| `cut manual` | — | Hasil trade untuk formulir checklist jurnal review pasca-trade: `'Hit TP'`, `'Hit SL'`, `'BE'`, `'Cut Manual'`. |
| `--exit-price` (atau `--exit`, `--hit-price`) | `float` | — | Level harga exit/hit aktual untuk menghitung Realized PnL (points) dan R-Multiple pada jurnal review. |
| `--notes` (atau `--review-notes`) | `str` | — | Catatan evaluasi/jurnal kustom untuk mode review pasca-trade. |
| `--validate-setup` (atau `--check-setup`) | flag | off | **Validasi Setup & Deteksi Front-Run.** Menghasilkan prompt terfokus untuk mengevaluasi apakah limit order/setup yang direncanakan masih valid, sudah ter-front-run, tersapu targetnya, atau sudah terjemput. **Wajib** menyertakan status order via `--unfilled` / `--partial` / `--filled` (atau `--order-status`). |
| `--unfilled` | flag | off | **Kewajiban Status Order:** Menegaskan bahwa limit order masih pending di orderbook dan **belum terisi/terjemput**. Mencegah LLM berhalusinasi menganggap posisi sudah rugi/kena SL berdasarkan candle masa lalu. |
| `--partial` | flag | off | **Kewajiban Status Order:** Menegaskan bahwa posisi **terisi sebagian (partial fill)** — Entry 1 aktif berjalan (40%), sedangkan limit Entry 2 masih pending di exchange (60%). |
| `--filled` | flag | off | **Kewajiban Status Order:** Menegaskan bahwa posisi **sudah terisi/terjemput penuh** dan sedang aktif berjalan di pasar untuk evaluasi manajemen trade. |
| `--order-status` (atau `--status`) | pilihan: `unfilled` \| `partial` \| `filled` | — | Opsi alternatif status order: `unfilled` (alias: `pending`), `partial`, atau `filled` (alias: `triggered`). |
| `--entry` (atau `--entry1`) | `float` | — | Level harga Entry 1 yang direncanakan (Aggressive / Proximal Edge; wajib untuk `--validate-setup`). |
| `--entry2` | `float` | `None` | Level harga Entry 2 yang direncanakan (Moderate / 50% CE atau MT; opsional untuk skema Dual-Entry). |
| `--tp` (atau `--tp1`) | `float` | — | Level harga Take Profit 1 / Nearest DOL yang direncanakan (wajib untuk `--validate-setup`). |
| `--tp2` | `float` | `None` | Level harga Take Profit 2 / Main DOL yang direncanakan (opsional). |
| `--sl` | `float` | `None` | Level harga Stop Loss yang direncanakan (opsional untuk `--validate-setup`). |
| `--direction` | pilihan: `long` \| `short` | otomatis | Arah posisi (`long`/`short`). Bila tidak diisi, otomatis disimpulkan dari perbandingan `entry` dan `tp`. |
| `--validate-interval` | interval Binance | `15m` | Interval candle LTF untuk melacak riwayat pendekatan harga (misal `15m`, `5m`, `1h`). |
| `--validate-candles` | `int` (5–500) | `50` | Jumlah candle closed yang dianalisis pada mode validasi setup. |
| `--env-file` | `path` (file) | `.env` | **Kredensial (Phase 6).** Berkas `.env` tempat kredensial provider dibaca. Tidak pernah menimpa variabel yang sudah ada di shell (prioritas: flag > environment > `.env`). Lihat "Kredensial via `.env`". |
| `--no-dotenv` | flag | off | **Kredensial (Phase 6).** Lewati pemuatan `.env` sepenuhnya. Berguna untuk CI dan debugging agar berkas lokal tidak diam-diam mengubah hasil run. |
| `--tz` | `str` (zona waktu IANA) | `Asia/Jakarta` (WIB) / env `SMC_LOCAL_TZ` | **Zona Waktu Lokal Quarterly Theory.** Mengatur zona waktu lokal (mis. `Asia/Jakarta`, `Asia/Makassar`, `UTC`) untuk pesan soft warning non-blocking di CLI/Wizard. Acuan pasar New York tetap otomatis menyesuaikan Winter (`EST`, UTC-5) dan Summer (`EDT`, UTC-4). |
| `--smt-pair` | `str` (simbol pasangan) | otomatis per aset | **Pasangan Korelasi SSMT (Multi-Asset).** Memilih simbol pembanding korelasi positif untuk deteksi *Normal & Hidden SSMT* (default otomatis dua arah: `XAUUSD↔XAGUSD`, `EURUSD↔GBPUSD`, `BTC*↔ETH*` termasuk `ETHUSDm↔BTCUSDm` / `ETH_USD↔BTC_USD`, `Altcoin→BTCUSDT`, dan `US100/NAS100/USTEC↔US500/SPX500`). Otomatis ikut suffix MT5 (`m`, `.c`, `+`, atau `MT5_SYMBOL_SUFFIX`). Aktif otomatis untuk Crypto/MT5/OANDA; opt-in untuk Twelve Data. |
| `--smt-inverse` | flag | off (otomatis aktif untuk `DXY`/`USDX`) | **Korelasi Invers SSMT.** Membalik interpretasi arah divergensi untuk pasangan berkorelasi negatif (mis. `EURUSD` vs `DXY`). |
| `--smt-triad` | flag | off | **Triad 3-Aset.** Mengevaluasi dua pasangan sekaligus (mis. `EURUSD` vs `GBPUSD` + `DXY`, `US100` vs `US500` + `US30`, `BTC` vs `ETH` + `SOL`) beserta *cracks* lanjutan (`PSP`, `PC`, `PG`, `SMT Fill`, `SMT MSS`). Di MT5, sistem mencoba fallback nama tanpa suffix & alias broker (`DXY` ↔ `USDX`/`USDOLLAR`/`DXYUSD`, `US100` ↔ `NAS100`/`USTEC`, `US500` ↔ `SPX500`, `US30` ↔ `DJ30`/`WS30`); jika seluruh kandidat gagal divalidasi, peer dilewati (*fail-open*) dengan warning non-fatal di `stderr`. |
| `--smt-csv` | `path` | - | CSV pasangan pembanding untuk SSMT **offline**; wajib dipakai bersama `--input-csv` (nol akses jaringan). |
| `--qt-json` | `path` | - | Muat state Quarterly Theory (`smc_qt_state.v1`) dari `QuarterlyTheory.pine` untuk *backfill* True Opens / range sesi yang kosong dan audit paritas `QT Bridge Parity: OK/DIFF`. Berlaku di mode prompt, `--validate-setup`, dan `--candles-only`. |
| `--export-qt-json` | `path` | - | Ekspor state QT hasil hitung CLI ke JSON `smc_qt_state.v1` (atomik; bisa dipakai bersama `--input-csv`). Bila konteks QT kosong (data kurang dari 2 candle), muncul warning dan ekspor dilewati. |
| `--qt-schedule` | flag | off | Tampilkan cheat-sheet jadwal jam saran Quarterly Theory per preset gaya trading & jendela kunci harian (DST-aware, sesuai `--tz`/`SMC_LOCAL_TZ`, nol panggilan jaringan) lalu keluar. Dapat digabung dengan `--preset` dan `--provider`. |
| `--no-smt` | flag | off | Nonaktifkan penarikan simbol pasangan kedua untuk kalkulasi Sequential SMT (termasuk benchmark BTC pada altcoin — menjamin 0 panggilan jaringan ekstra) agar eksekusi lebih cepat atau hemat kuota API. |
| `--debug` | flag | off | Cetak stack trace saat error. |
| `--version` | flag | — | Tampilkan versi program lalu keluar. |
| `-h`, `--help` | flag | — | Tampilkan bantuan lalu keluar. |

### Semantik `--distance-reference`

- `nearest` (default): swing high/low yang dilaporkan adalah swing terdeteksi
  yang **harganya paling dekat secara absolut** dengan harga saat ini.
- `most-recent`: swing high/low yang dilaporkan adalah **swing terdeteksi
  terbaru berdasarkan timestamp**.

Kedua mode terimplementasi penuh; default adalah `nearest`.

### Ketahanan Jaringan: Failover Host & Crypto Failover Chain

Untuk menjamin keandalan penarikan data publik tanpa terhambat pemblokiran ISP lokal (seperti TrustPositif / DNS block / Internet Baik) atau gangguan jaringan server, `smc-prompt` menerapkan dua lapis sistem failover:

#### 1. Crypto Failover Chain (Antar-Exchange Publik)

Secara default saat mengeksekusi simbol kripto, jika terjadi kegagalan jaringan (`NetworkError`, connection timeout, HTTP 451 geo-block, atau HTTP 403), CLI akan otomatis mengalihkan penarikan data ke exchange berikutnya secara berurutan:

```
Binance Futures ➔ Bitunix Futures ➔ MEXC Futures ➔ Gate.io Futures
```

Karakteristik penting Crypto Failover Chain:
- **Atomisitas Data (*Clean Cutover*):** Bila terjadi kegagalan jaringan di tengah penarikan data (mis. setelah validasi simbol atau setelah menarik HTF), seluruh proses dibatalkan dan diulang utuh dari awal pada exchange berikutnya. Candle antar-exchange **tidak pernah dicampur**.
- **Pemicu Terbatas:** Failover **hanya** dipicu oleh kendala jaringan (`NetworkError`). Kesalahan input simbol (`SymbolNotFoundError`) atau kesalahan konfigurasi (`ConfigError`) **tidak** memicu failover agar kesalahan pengetikan segera diketahui pengguna (*fail-fast*).
- **Penanganan Ketidakcocokan Interval (*Interval Skipping*):** Jika exchange cadangan di tengah rantai tidak mendukung interval yang diminta (mis. interval `2h` didukung Binance dan Gate.io tetapi tidak didukung MEXC), sistem otomatis melewati MEXC dengan pesan *warning* dan melanjutkan ke Gate.io.
- **Strict Provider Mode (`--no-fallback`):** Jika Anda ingin membatasi penarikan data secara ketat hanya pada satu exchange tanpa failover otomatis, tambahkan flag `--no-fallback`.
- **Pencatatan Metadata Provenance:** Header output Markdown (`output/<file>.md`) selalu mencatat nama exchange aktual yang sukses ditarik datanya (`Provider: Binance / Bitunix / MEXC / Gate.io`).

#### 2. Failover Host Internal Binance
Untuk provider Binance (`binance`), CLI mencoba host secara berurutan dan berpindah (failover) saat connection error, HTTP 451 (geo-block), dan HTTP 403:

1. Host override via `--base-url` (bila diberikan)
2. `https://fapi.binance.com` (host default)

Daftar host tersimpan di [`smc_prompt/providers_catalog.py`](smc_prompt/providers_catalog.py) sebagai
konstanta `DEFAULT_BASE_URLS` (dan tetap di-re-export lewat [`smc_prompt/config.py`](smc_prompt/config.py)).

### Format Output

- Prompt yang dirender **selalu** ditulis ke
  `output/<SYMBOL>-<YYYY-MM-DD-HH-MM-SS-UTC>.md`, mis.
  `output/BTCUSDT-2026-09-13-08-09-34-UTC.md` — berkas ini adalah artefak utama.
  Stamp selalu dinormalisasi ke **UTC** dan memakai pemisah tanda hubung
  (tanpa titik dua) sehingga aman di filesystem Windows maupun POSIX.
- Setelah berkas tertulis, prompt disalin ke **clipboard** secara **best-effort**.
  Bila clipboard tidak tersedia (lingkungan headless), hanya peringatan yang
  dikirim ke stderr dan exit code tetap `0`.
- **stdout kosong secara default**; prompt hanya dicetak ke stdout bila Anda
  memakai flag `--stdout`. Seluruh catatan, peringatan, dan error dikirim ke
  stderr.
- Setiap baris CSV berformat `MM-DD HH:MM,O,H,L,C,V` untuk seluruh interval intraday (`4h`, `1h`, `15m`, dll.) dan `MM-DD,O,H,L,C,V` untuk interval harian/mingguan (`1d`, `1w`, `1M`) — tanpa header, tanpa kolom indeks; kolom `volume`
  dibulatkan menjadi integer deterministik. Secara default hanya merender
  candle tail (20 HTF, 30 MTF, 40 LTF) untuk efisiensi token, atau seluruh
  candle kalkulasi bila menggunakan flag `--full-candles`.
- Setiap blok `Ringkasan Data [TF]` memuat baris **Klasifikasi struktur**, **Regime pasar (mekanis)** (`Trending`, `Horizontal Range`, `Contraction/Squeeze`, `Broadening/Chop`, `Breakout/Transition`), **Dealing Range (Recent)** + `EQ (50%)`, **Range Box** (batas klaster konsolidasi, posisi `%` & zona, lebar `%`/`×ATR` + flag `Too Narrow`, *touch count* + `[Exhaustion Risk]`), serta **Kompresi volatilitas (rasio ATR vs rata-rata 50 bar)**.
- Prompt memuat **tabel sequence swing** (oldest→newest, maksimum
  `swings_table_rows = 12` baris) berformat 5 kolom:
  `stamp,tipe,level,label,status` (tipe `SH`/`SL`, label `HH`/`HL`/`LH`/`LL`/`EQH`/`EQL`/`-`,
  dan status likuiditas `untested`/`wick_sweep(Nc)`/`reclaim_sweep(Nc)`/`pending_break`/`broken`).
- Prompt memuat **tabel FVG mekanis (unfilled)** per timeframe (oldest→newest,
  maksimum `fvg_table_rows = 8` gap) dengan baris:
  `stamp,tipe,lower,upper,ce,status` (tipe `BULL`/`BEAR`, `ce` 50% *Consequent Encroachment*, menyaring hanya gap `unfilled`
  atau gap `filled` yang baru tertembus dalam $\le 3$ candle terakhir, serta radius `≤ 5.0×ATR` pada MTF/LTF).
- Prompt memuat **tabel Order Block Aktif** per timeframe (oldest→newest,
  maksimum `ob_table_rows = 5` baris) dengan baris:
  `stamp,tipe,lower,upper,mt,status` (tipe `BULL_OB`/`BEAR_OB`, level 50% Mean Threshold `mt`,
  dan hanya menyaring status aktif `unmitigated`/`tapped` — OB `invalidated` dikecualikan agar tidak memakan kuota slot aktif).
- Seluruh blok data per timeframe disusun konsisten:
  1. Ringkasan Data [TF] (struktur, regime pasar, summary referensi level padat, Dealing Range + EQ 50%, Range Box, ATR & kompresi volatilitas, pool equal levels aktif, volume)
  2. Sequence Swing Terdeteksi [TF]
  3. FVG Mekanis (Unfilled) [TF]
  4. Order Block Aktif [TF]
  5. Data Candle Mentah [TF]

---

### Examples

Bagian ini berisi contoh siap-tempel (copy-paste) untuk skenario umum.

#### 0. Mode Terminal Interaktif (Interactive Wizard)

Jika Anda tidak ingin menghafal perintah atau opsi one-liner, cukup jalankan `smc-prompt` tanpa argumen apa pun (atau gunakan flag `-i`):

```bash
smc-prompt
# atau
smc-prompt -i
```

CLI akan memandu Anda langkah-demi-langkah:
1. Memilih asal data (Binance, Bitunix, MEXC, Gate.io, Twelve Data, OANDA, MetaTrader 5 Lokal, atau CSV lokal).
2. Memilih simbol/ticker (mis. `BTCUSDT`, `ETHUSDT`, `XAUUSD`).
3. Memilih tindakan (Generate Prompt SMC/ICT, Review Pasca-Trade, atau Validasi Setup).
4. **Pemilihan Template Gaya Trading & Mode Korelasi SMT/SSMT:** Wizard menyediakan pilihan template siap pakai: Intraday Konservatif (`1d / 1h / 15m` [Default]), Sniper Killzone (`4h / 1h / 5m`), Intraday Seimbang (`4h / 1h / 15m`), Swing Trading (`1d / 4h / 1h`), Scalping Cepat (`1h / 15m / 5m`), atau Kustom. Khusus alur prompt live (non-CSV), Wizard juga menawarkan pilihan mode korelasi **SMT/SSMT**: `Auto 1-pair` [Default], `Triad 3-aset` (`--smt-triad`), `Custom pair` (`--smt-pair`, opsional mode invers), atau `Nonaktif` (`--no-smt`). Cukup tekan `ENTER` untuk langsung memakai default!
5. **Dukungan Dual-Entry & Validasi Proaktif:** Pada mode Review dan Validasi Setup, Anda dapat memasukkan input harga single maupun dual-entry (mis. `65000, 64800` untuk Entry 1 dan 2) dan multi-TP (`67000, 68000`). Wizard memvalidasi kelogisan hierarki harga (posisi SL/TP terhadap arah entry) secara instan via `build_trade_plan()`.
6. **Perintah One-Liner Otomatis:** Wizard selalu menyajikan perintah terminal satu baris (*one-liner CLI*) yang ekuivalen (termasuk flag `--smt-triad`, `--smt-pair`, `--smt-inverse`, atau `--no-smt` bila dipilih) di kotak ringkasan akhir untuk kenyamanan eksekusi cepat di masa mendatang.

#### 0b. Mengambil data dari Bitunix Futures (USDT-M)

Mengambil data candlestick dan harga live langsung dari exchange **Bitunix Futures** secara publik (tanpa memerlukan API key):

```bash
smc-prompt BTCUSDT --provider bitunix
```

#### 0c. Mengambil data dari MEXC Futures (USDT-M)

Mengambil data candlestick dan harga live langsung dari exchange **MEXC Futures** secara publik tanpa API key (simbol `BTCUSDT` otomatis dinormalisasi menjadi kontrak `BTC_USDT`):

```bash
smc-prompt BTCUSDT --provider mexc
```

#### 0d. Mengambil data dari Gate.io Futures (USDT-M)

Mengambil data candlestick dan harga live langsung dari exchange **Gate.io Futures** secara publik tanpa API key:

```bash
smc-prompt BTCUSDT --provider gate
```

#### 0e. Pengalihan Otomatis Failover Kripto (Anti-Blokir ISP)

Secara default, jika endpoint Binance mengalami gangguan jaringan atau pemblokiran ISP lokal (TrustPositif / Internet Baik), sistem otomatis mengalihkan penarikan data ke Bitunix, lalu MEXC, lalu Gate.io tanpa interupsi manual:

```bash
# Otomatis failover: Binance ➔ Bitunix ➔ MEXC ➔ Gate.io
smc-prompt BTCUSDT
```

#### 0f. Strict Provider Mode (--no-fallback)

Jika Anda ingin menonaktifkan pengalihan otomatis dan memastikan eksekusi hanya berjalan pada exchange yang diminta:

```bash
# Gagal seketika jika Binance terblokir, tidak beralih ke Bitunix/MEXC/Gate
smc-prompt BTCUSDT --provider binance --no-fallback
```

#### 1. Menjalankan standar (default) pada BTCUSDT (Binance Futures)

Menghasilkan prompt dengan 3-tier timeframe native (default HTF `1d` [90 candle closed], MTF `1h` [186 candle closed], LTF `15m` [192 candle closed]),
`--swing-lookback 5`, referensi jarak `nearest`, ATR(14) aktif, dan render tail hemat token.

```bash
smc-prompt BTCUSDT
```

Keluaran yang diharapkan:

- Prompt lengkap tertulis ke `output/BTCUSDT-<YYYY-MM-DD-HH-MM-SS-UTC>.md`.
- Pesan `[smc-prompt] Prompt written to output/<file>.md.` dan
  `[smc-prompt] Prompt copied to clipboard.` ke **stderr**.
- stdout kosong (tanpa teks prompt) secara default.
- Exit code `0`.

#### 1b. Merender seluruh candle kalkulasi (--full-candles)

Secara default prompt hanya merender tail 20 HTF, 30 MTF, dan 40 LTF candle terakhir demi efisiensi token LLM. Gunakan `--full-candles` jika ingin seluruh window candle closed dicetak ke tabel CSV prompt:

```bash
smc-prompt BTCUSDT --full-candles
```

#### 1c. Menggunakan Preset Gaya Trading (--preset / --style)

Alih-alih mengetik ketiga interval secara manual, Anda dapat menggunakan preset gaya trading yang terstandarisasi:

```bash
# Gaya Sniper / Killzone (HTF 4h, MTF 1h, LTF 5m) - untuk entri presisi SL ketat di sesi aktif
smc-prompt BTCUSDT --preset sniper

# Gaya Seimbang / Balanced (HTF 4h, MTF 1h, LTF 15m) - rasio fraktal 4x harmonis
smc-prompt BTCUSDT --preset balanced

# Gaya Swing Trading (HTF 1d, MTF 4h, LTF 1h) - holding makro beberapa hari s.d. minggu
smc-prompt BTCUSDT --preset swing

# Gaya Scalping Cepat (HTF 1h, MTF 15m, LTF 5m) - eksekusi menit pada session extremes
smc-prompt BTCUSDT --preset scalp

# Kombinasi preset + override interval spesifik (misal LTF 3m)
smc-prompt BTCUSDT --preset sniper --ltf-interval 3m
```

#### 2. Menjalankan tanpa instalasi (via `python -m`)

Cocok bila Anda hanya ingin menjalankan dari source tree tanpa
`pip install -e .`.

```bash
python -m smc_prompt BTCUSDT
```

Keluaran yang diharapkan sama dengan contoh 1.

#### 3. Simbol kustom, case-insensitive

Simbol dinormalisasi otomatis ke huruf besar (`ethusdt` menjadi `ETHUSDT`).

```bash
smc-prompt ethusdt
```

Keluaran yang diharapkan: prompt untuk `PAIR = ETHUSDT`, exit code `0`.

#### 4. Mengatur jumlah candle HTF dan LTF kustom

Mengambil 60 candle daily closed untuk HTF dan 100 candle hourly closed untuk
LTF (nilai default, ditulis eksplisit). Minimum yang valid adalah `10`.

```bash
smc-prompt ETHUSDT --htf-candles 60 --ltf-candles 100
```

Keluaran yang diharapkan: ukuran tabel candle pada prompt mengikuti angka yang
diminta (`HTF_CANDLE_COUNT` dan `LTF_CANDLE_COUNT`). Bila histori closed yang
tersedia lebih sedikit, tabel otomatis diperkecil dan sebuah peringatan
dikirim ke stderr dengan exit code tetap `0`.

#### 4b. Mengubah interval HTF dan LTF

Default adalah HTF `1d` dan LTF `1h`. Kedua interval dapat diubah lewat
`--htf-interval` / `--ltf-interval`; nilai harus salah satu interval Binance
(`1m,3m,5m,15m,30m,1h,2h,4h,6h,8h,12h,1d,3d,1w,1M`). Label pada judul prosa
prompt (`Ringkasan Data HTF (...)`, `Sequence Swing Terdeteksi LTF (...)`, dan
`Data Candle Mentah HTF/LTF (...)`) otomatis mengikuti interval yang dipakai.

```bash
smc-prompt BTCUSDT --htf-interval 4h --ltf-interval 15m
```

Keluaran yang diharapkan: data kline diambil pada interval `4h` (HTF) dan `15m`
(LTF); judul prosa prompt menampilkan label `4H` dan `15m`. Nilai interval di
luar daftar akan gagal dengan exit code `2`.

#### 5. Histori lebih panjang untuk konteks lebih banyak

Meminta 200 candle daily dan 300 candle hourly (fetch internal ditambah
`context_buffer` 50, dibatasi maksimum 1000 candle).

```bash
smc-prompt BTCUSDT --htf-candles 200 --ltf-candles 300
```

Keluaran yang diharapkan: tabel candle lebih panjang pada prompt. Prompt menjadi
lebih besar; perhatikan batas panjang paste pada UI chat tujuan.

#### 6. Mengubah ukuran window fractal swing

Window `N` harus bilangan ganjil `>= 3`. Nilai lebih besar menghasilkan swing
yang lebih sedikit namun lebih signifikan.

```bash
smc-prompt SOLUSDT --swing-lookback 7
```

Keluaran yang diharapkan: swing high/low terdeteksi dapat berbeda dari `N = 5`.
Argumen genap atau `< 3` akan gagal dengan exit code `2`.

#### 7. Memilih referensi swing `most-recent`

Melaporkan swing high/low **terbaru berdasarkan timestamp**, bukan yang terdekat
secara harga.

```bash
smc-prompt SOLUSDT --distance-reference most-recent
```

Keluaran yang diharapkan: baris "Swing high/low terdeteksi" pada prompt memakai
swing paling anyar. Nilai selain `nearest`/`most-recent` akan ditolak oleh
`click.Choice` (exit code `2`).

#### 8. Menghilangkan baris ATR (opsional)

ATR(14) aktif secara default. Gunakan `--no-atr` untuk menyembunyikan baris ATR
dari prompt (perhitungan ATR internal tetap digunakan untuk filter swing).

```bash
smc-prompt BTCUSDT --no-atr
```

Keluaran yang diharapkan: prompt tanpa baris `- ATR(14): ... (opsional)` pada
bagian HTF maupun LTF.

#### 9. Memilih host / data source alternatif

Meng-override host REST Binance. Host ini dicoba lebih dulu, lalu fallback ke
host default bila terblokir.

```bash
smc-prompt BTCUSDT --base-url https://data-api.binance.vision
```

Keluaran yang diharapkan: permintaan dilayani oleh host yang diberikan. Bila
host gagal (connection error / HTTP 451 / HTTP 403), CLI berpindah ke host
fallback berikutnya.

#### 10. Menentukan direktori output untuk berkas `.md`

Mengarahkan berkas prompt `.md` ke direktori kustom. Direktori dibuat
otomatis bila belum ada.

```bash
smc-prompt BTCUSDT --output-dir ./hasil
```

Keluaran yang diharapkan:

- Berkas prompt selalu ditulis ke
  `./hasil/BTCUSDT-<YYYY-MM-DD-HH-MM-SS-UTC>.md`.
- Bila clipboard tersedia: prompt juga tersalin, pesan
  `[smc-prompt] Prompt copied to clipboard.` pada stderr.
- Bila clipboard tidak tersedia (headless): hanya peringatan yang dikirim ke
  stderr; berkas prompt tetap ada dan exit code tetap `0`.

#### 11. Mode debug untuk stack trace

Menampilkan stack trace lengkap saat terjadi error, berguna untuk pelaporan bug.

```bash
smc-prompt BTCUSDT --debug
```

Keluaran yang diharapkan: pada error, stack trace dicetak ke stderr selain pesan
error ringkas.

#### 12. Menggabungkan beberapa opsi

Contoh realistis: ETHUSDT, referensi swing terbaru, tanpa ATR, output ke folder
kustom, dan mode debug.

```bash
smc-prompt ETHUSDT --htf-candles 120 --ltf-candles 200 \
  --swing-lookback 5 --distance-reference most-recent \
  --no-atr --output-dir ./output --debug
```

Keluaran yang diharapkan: satu prompt lengkap sesuai seluruh opsi, exit code
`0`.

#### 13. Menampilkan bantuan dan versi

```bash
smc-prompt --help
smc-prompt -h
smc-prompt --version
```

Keluaran yang diharapkan:

- `--help` / `-h`: ringkasan usage, argumen, dan seluruh opsi beserta default.
- `--version`: menampilkan `smc-prompt, version 0.1.0` (versi dari
  [`smc_prompt/__init__.py`](smc_prompt/__init__.py)).

#### 13b. Dry run — validasi konfigurasi tanpa fetch / tulis berkas (Phase 5)

Berguna untuk CI / pre-flight: memvalidasi konfigurasi + simbol lalu mencetak
pengaturan yang diresolusi ke **stderr**. Tidak ada klines yang diambil, tidak
ada berkas yang ditulis.

```bash
smc-prompt BTCUSDT --dry-run
smc-prompt BTCUSDT --dry-run --htf-interval 4h --ltf-interval 15m
```

Keluaran yang diharapkan (stderr):

```text
[smc-prompt] DRY RUN — no file written, no klines fetched.
[smc-prompt] symbol=BTCUSDT
[smc-prompt] data source=Binance network
[smc-prompt] htf_interval=1d (Daily) ltf_interval=1h (1H)
[smc-prompt] htf_candles=60 ltf_candles=100 swing_lookback=5
[smc-prompt] distance_reference=nearest include_atr=True
[smc-prompt] htf_fetch_limit=110 ltf_fetch_limit=150
[smc-prompt] output_dir=output stdout=False
[smc-prompt] volume_mean_period=20 volume_spike_mult=1.5
[smc-prompt] prompt_bytes_warn=120000 max_prompt_bytes=None
```

Exit code `0`. Tidak ada berkas `.md` yang dibuat.

#### 13c. Batas keras ukuran prompt (Phase 5)

Membatalkan (exit `2`) bila prompt hasil render melebihi jumlah byte yang
ditentukan, **sebelum** berkas ditulis. Berguna untuk menjaga prompt tetap di
bawah batas paste UI chat tujuan.

```bash
smc-prompt BTCUSDT --max-prompt-bytes 60000
```

Keluaran yang diharapkan bila terlampaui:

```text
[smc-prompt] ERROR: Rendered prompt is <n> bytes, exceeding --max-prompt-bytes (60000). Reduce --htf-candles/--ltf-candles or raise the limit.
```

Tanpa `--max-prompt-bytes`, hanya ambang lunak `PROMPT_BYTES_WARN`
(default `120000` byte) yang memunculkan `[smc-prompt] WARN:` berisi jumlah byte
dan perkiraan token; exit code tetap `0`.

#### 13d. Mode Post-Trade Review — ekspor data candle, jurnal & ekskursi harga

Digunakan setelah posisi di-entry untuk mengevaluasi jalannya trade (*post-review* / jurnal). Mode ini mengekspor **data candle mentah (OHLCV)**, **ringkasan pergerakan harga sesi**, **fakta ekskursi mekanis (MFE / MAE)**, dan secara otomatis menyertakan **konteks struktur pasar Layer-A** (Dealing Range, Swings, FVG `ce`, OB `mt`), tanpa memuat teks instruksi analisis SMC pre-trade.

```bash
# Default: 30 candle terakhir pada interval 1h
smc-prompt BTCUSDT --candles-only

# Kustomisasi interval dan jumlah candle
smc-prompt BTCUSDT --candles-only --review-interval 15m --review-candles 50

# Input jurnal dengan skema Dual-Entry dan multi-TP
smc-prompt BTCUSDT --review --entry1 83700 --entry2 82500 --sl 81500 --tp1 88000 --tp2 92000 --exit 88000 --outcome "Hit TP"

# Matikan penyertaan blok konteks struktur jika ingin data minimalis
smc-prompt BTCUSDT --review --no-structure
```

Berkas ditulis ke `<output_dir>/<SYMBOL>-REVIEW-<TIMESTAMP>.md` dan disalin ke clipboard. Berkas berisi:
- Metadata & rentang waktu candle beserta Sesi Killzone UTC saat fill/generate.
- Ringkasan statistik sesi harga (Open pertama, Close terakhir, Net change %, Highest, Lowest, Range).
- Formulir checklist jurnal trading (Mendukung Dual-Entry E1/E2/Blended, SL, TP1, TP2, Realized PnL, dan Realized R-Multiple).
- **Fakta Ekskursi Mekanis (MFE / MAE):** Puncak keuntungan (*Maximum Favorable Excursion* dalam nominal dan kelipatan $+X\text{R}$), penarikan terdalam (*Maximum Adverse Excursion* dalam nominal dan kelipatan $-X\text{R}$), dan urutan kronologis sentuhan pertama (*First-Touch*: misal `TP1 ➔ SL`).
- **Konteks Struktur Pasar SMC v2:** Dealing Range, EQ 50% (Premium vs Discount), Sequence Swings dengan status penembusan, FVG mekanis dengan Consequent Encroachment (`ce`), dan Order Block aktif dengan Mean Threshold (`mt`).
- **Panduan Evaluasi Terstruktur untuk AI:** Memandu LLM menilai efektivitas dual-entry, buffer ATR front-run, kualitas entry thd EQ Dealing Range, ekskursi floating profit, dan disiplin manajemen risiko dengan label integritas `[FAKTA]`/`[INFERENSI]`/`[SPEKULASI]`.
- Tabel CSV candle mentah siap pakai (format `tanggal` untuk $\ge 1\text{d}$, `datetime` untuk intraday $< 1\text{d}$).

#### 13e. Mode Validasi Setup & Deteksi Front-Run (--validate-setup)

Digunakan saat Anda telah memiliki rencana setup (misal limit order di Order Block atau FVG), tetapi ingin mengecek secara objektif apakah harga sudah sempat mendekati entry lalu berbalik dan melaju ke arah target (*front-runned*), apakah target TP1/DOL sudah tersapu duluan sebelum entry terisi (*invalidated*), atau bagaimana memanajemen posisi yang baru terisi sebagian (*partial fill*).

> ⚠️ **Kewajiban Parameter Status Order (`--unfilled` / `--partial` / `--filled`):**
> Anda **wajib** memberitahu sistem status eksekusi order Anda di exchange saat ini:
> - **`--unfilled` (Belum Terjemput):** Limit order masih pending di exchange dan belum pernah terisi. Sistem menyuntikkan instruksi tegas anti-halusinasi agar LLM tidak menganggap trade sudah berjalan atau terkena SL berdasarkan candle lama di masa lalu.
> - **`--partial` (Terisi Sebagian):** Khusus skema Dual-Entry di mana Entry 1 (Aggressive / 40% size) sudah terjemput dan aktif, sedangkan Entry 2 (Moderate / 60% size) masih berstatus pending limit order. LLM dipandu mengevaluasi pengamanan posisi E1 (Move SL to BE) sekaligus menentukan nasib pembatalan pending order E2.
> - **`--filled` (Sudah Terjemput):** Posisi sudah terisi penuh di pasar. Fokus evaluasi pada *Trade Management* menuju TP1/TP2.

```bash
# 1. Validasi Long Setup Single-Entry yang BELUM TERJEMPUT
smc-prompt BTCUSDT --validate-setup --unfilled --entry 83700 --tp 88000 --sl 81700

# 2. Validasi Long Setup DUAL-ENTRY yang BELUM TERJEMPUT (E1 Aggressive + E2 Moderate + TP1 & TP2)
smc-prompt BTCUSDT --validate-setup --unfilled --entry1 83700 --entry2 82500 --tp1 88000 --tp2 92000 --sl 81500

# 3. Validasi Setup PARTIAL FILL (Entry 1 aktif berjalan, Entry 2 pending)
smc-prompt BTCUSDT --validate-setup --partial --entry1 83700 --entry2 82500 --tp1 88000 --tp2 92000 --sl 81500

# 4. Validasi Short Setup yang SUDAH TERJEMPUT dengan kustomisasi interval
smc-prompt ETHUSDT --validate-setup --filled --entry 2500 --tp 2300 --sl 2580 --validate-interval 15m --validate-candles 60

# 5. Menggunakan opsi eksplisit --status
smc-prompt SOLUSDT --validate-setup --status partial --entry1 140 --entry2 136 --tp 155
```

Berkas ditulis ke `<output_dir>/<SYMBOL>-VALIDATION-<TIMESTAMP>.md` dan disalin ke clipboard. Prompt ini memuat:
- **Fakta Kuantitatif Setup:** Level Entry 1, Entry 2, Blended Entry (acuan 1R & RRR), Stop Loss, Target TP1 (Nearest DOL), Target TP2 (Main DOL), rasio RRR terencana, status order trader, titik pendekatan terdekat (*closest approach*), selisih jarak ke Entry 1 dan Entry 2 (dalam harga dan kelipatan ATR), status mitigasi entry, status DOL, serta **Rasio Jelajah Target (*Target Travel Ratio* dihitung dari E1 ➔ TP1)**.
- **Konteks Derivatif & Benchmark BTC:** Funding Rate, Open Interest, dan benchmarking struktural `BTCUSDT` otomatis disertakan untuk pairs kripto live.
- **Konteks Struktur Pasar Layer-A:** Klasifikasi struktur & **Regime Pasar (Mekanis)**, Dealing Range & **Range Box** (posisi `%`, lebar `×ATR`, *touch count*), **Kompresi Volatilitas (`ATR Ratio`)**, Sequence Swings mekanis dengan umur sweep `(Nc)`, FVG dengan Consequent Encroachment (`ce`), dan Order Block aktif (`mt`), dilengkapi pengecekan **Regime Shift / Range Broken** (batal otomatis jika batas range `broken` melawan setup) serta peringatan **Boundary Exhaustion (`≥ 4` touch / `[Exhaustion Risk]`)**.
- **Indikasi Status Mekanis:**
  - `FRESH`: Limit order belum terjemput dan pantulan harga pasca-pendekatan baru menempuh <60% ke target TP1. Setup segar & valid.
  - `FRONT_RUNNED`: Harga berbalik arah sebelum menyentuh Entry 1 dan telah melaju $\ge 60\%$ menuju target TP1. Risiko *chasing* tinggi / order rawan dibatalkan.
  - `DOL_REACHED`: Target TP1/DOL telah tersapu sebelum limit order terjemput. Setup gugur (*invalidated*).
  - `PARTIAL_IN_PLAY`: Entry 1 aktif berjalan, Entry 2 masih pending limit di exchange.
  - `TP1_REACHED` / `TP2_REACHED`: Target take profit tercapai.
  - `STOPPED_OUT`: Level SL tertembus.
- **Guardrails Anti-Halusinasi:** Instruksi ketat bagi LLM berdasarkan status order (`unfilled`, `partial`, atau `filled`).
- **Tabel OHLCV CSV Mentah:** Riwayat sekuens pergerakan candle perjalanan harga dengan header format compact temporal yang tepat.

#### 14. Contoh kegagalan yang umum (beserta exit code)

Simbol tidak terdaftar di Binance Spot (exit code `3`):

```bash
smc-prompt NOTACOIN
```

Keluaran yang diharapkan:
`[smc-prompt] ERROR: Symbol 'NOTACOIN' is not listed on Binance Spot. Check the spelling (e.g. BTCUSDT).`

Argumen tidak valid, mis. `--swing-lookback` genap (exit code `2`):

```bash
smc-prompt BTCUSDT --swing-lookback 4
```

Keluaran yang diharapkan:
`[smc-prompt] ERROR: --swing-lookback must be an odd integer >= 3.`

Jumlah candle di bawah minimum (exit code `2`):

```bash
smc-prompt BTCUSDT --htf-candles 5
```

Keluaran yang diharapkan:
`[smc-prompt] ERROR: --htf-candles must be an integer >= 10.`

Interval tidak valid, mis. `--htf-interval 2H` (exit code `2`):

```bash
smc-prompt BTCUSDT --htf-interval 2H
```

Keluaran yang diharapkan:
`[smc-prompt] ERROR: --htf-interval must be one of: 1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d, 3d, 1w, 1M.`

---

## Provider Data: Binance, Bitunix, MEXC, Gate.io, Twelve Data, OANDA, dan MetaTrader 5 Lokal

### Kenapa XAUUSD tidak bisa diambil dari Binance

Binance Futures (maupun bursa kripto lainnya) **tidak melisting** instrumen fiat/forex/logam riil. `GET
/fapi/v1/exchangeInfo` tidak memuat pasangan `XAUUSD`, sehingga pencarian instrumen ini pada provider kripto berujung
`SymbolNotFoundError` (exit `3`). Ini masalah ketiadaan **instrumen**, bukan masalah host atau koneksi — sehingga
`--base-url` tidak bisa menolong.

**Jangan memakai `XAUTUSDT`/`PAXGUSDT` sebagai pengganti.** Itu token emas kripto, bukan
spot gold:

- **Premium/diskon persisten** terhadap XAU/USD spot — inilah selisih "beberapa
  point" yang terlihat.
- **Mikrostruktur crypto** (orderbook tipis, wick dari trade token besar, drift
  peg USDT/USD) → memunculkan **swing dan FVG hantu** yang tidak ada di pasar gold riil.
- **Sesi berbeda** — gold spot tutup akhir pekan, bursa kripto buka 24/7; boundary candle
  `1d` pun bergeser (00:00 UTC vs 21:00/22:00 UTC), sehingga timestamp swing dan
  ambang EQH/EQL ikut bergeser.

### Provider yang tersedia

| Provider | `--provider` | Instrumen | Pasar / Kontrak | 4h native | Volume | Kredensial |
|---|---|---|---|---|---|---|
| Binance Futures | `binance` (default) | crypto | USDT-M Perpetual | ya | ya | tidak perlu (publik) |
| Bitunix Futures | `bitunix` | crypto | USDT-M Perpetual | ya | ya | tidak perlu (publik) |
| Bitunix CFD (TradFi) | `bitunix-cfd` | FX, logam, indeks & komoditas (`EURUSD`, `GBPUSD`, `XAUUSD`, `NAS100USD`, `US500USD`, `USOILUSD`) | CFD/TradFi | ya | tidak (OHLC-only) | tidak perlu (endpoint web publik) |
| MEXC Futures | `mexc` | crypto | USDT-M Perpetual | ya | ya | tidak perlu (publik) |
| Gate.io Futures | `gate` | crypto | USDT-M Perpetual | ya | ya | tidak perlu (publik) |
| Twelve Data | `twelvedata` | FX & logam (`XAU/USD`) | Spot OTC | ya | tidak (0) | API key gratis |
| OANDA v20 | `oanda` | FX & logam (`XAU_USD`) | Spot CFD/OTC | ya | tick count → dinolkan | token (akun practice gratis) |
| MetaTrader 5 Lokal | `mt5` | Semua simbol di broker MT5 Anda (FX, Gold, Indeks, dll.) | Broker MT5 aktif (100% identik dengan chart) | ya (`D1`/`H4`/`H1`/`M15` native) | ya (`real_volume` atau `tick_volume` broker) | Tidak perlu API key (pakai terminal MT5 lokal + Service `SmcPromptBridge`) |

Seluruh provider menyajikan interval `1d`, `4h`, `1h`, dan `15m` secara **native**, sehingga seluruh preset gaya trading (termasuk default `1d` / `1h` / `15m`) dipetakan
1:1 tanpa memerlukan resample atau agregasi buatan.

### Pemetaan Simbol Kontrak Kripto & Normalisasi Otomatis

Setiap exchange memiliki konvensi penulisan ticker yang berbeda. `smc-prompt` secara otomatis menormalisasi simbol input Anda melalui `provider_symbol()`:

| Simbol Input | Binance | Bitunix | MEXC (`_`) | Gate.io (`_`) |
|---|---|---|---|---|
| `BTCUSDT` | `BTCUSDT` | `BTCUSDT` | `BTC_USDT` | `BTC_USDT` |
| `ETHUSDT` | `ETHUSDT` | `ETHUSDT` | `ETH_USDT` | `ETH_USDT` |
| `SOLUSDT` | `SOLUSDT` | `SOLUSDT` | `SOL_USDT` | `SOL_USDT` |

Anda cukup menginputkan format standar `BTCUSDT` atau `ethusdt`, dan sistem akan otomatis menyesuaikan pemisah kontrak untuk MEXC dan Gate.io.

### Dukungan Interval per Exchange Kripto

- **Binance:** `1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d, 3d, 1w, 1M`
- **Bitunix:** `1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d, 1w`
- **MEXC:** `1m, 5m, 15m, 30m, 1h, 4h, 8h, 1d, 1w, 1M`
- **Gate.io:** `1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d, 7d, 1w, 30d`

> **Interval Skipping pada Failover:** Jika Anda menggunakan interval seperti `2h` (didukung Binance dan Gate.io tetapi tidak oleh MEXC), saat terjadi failover dari Binance, sistem secara cerdas melompati MEXC dengan pesan peringatan non-fatal dan langsung mencoba Gate.io. Namun jika pengguna meminta `--provider mexc --htf-interval 2h` secara eksplisit, CLI menerapkan prinsip *fail-fast* dengan `ConfigError` (exit code `2`).

### Contoh: XAUUSD via Twelve Data

Daftar API key gratis di <https://twelvedata.com>, lalu:

```bash
# Lewat flag
smc-prompt XAUUSD --provider twelvedata --twelvedata-key "$TWELVEDATA_API_KEY"

# Atau lewat environment variable (lebih nyaman untuk pemakaian rutin)
export TWELVEDATA_API_KEY=xxxxx            # Windows: set TWELVEDATA_API_KEY=xxxxx
smc-prompt XAUUSD --provider twelvedata
```

### Contoh: EURUSD / XAUUSD / Indeks & Komoditas via Bitunix CFD (Tanpa API Key)

Feed OHLC langsung dari endpoint publik internal web Bitunix (tanpa login, API key, atau bridge MT5 lokal), dengan injeksi spread `Bid/Ask` live (dalam pips atau satuan harga), catatan anchor `00:00 UTC`, dan `OHLC-only`:

```bash
smc-prompt EURUSD --provider bitunix-cfd --preset intraday
smc-prompt XAUUSD --provider bitunix-cfd --preset balanced
# Triad otomatis (EURUSD vs GBPUSD + USDCHF invers; tanpa DXY)
smc-prompt EURUSD --provider bitunix-cfd --smt-triad
# Sintaks manual invers per-pair dengan prefiks '!'
smc-prompt EURUSD --provider bitunix-cfd --smt-pair GBPUSD,!USDCHF
# Alias indeks & komoditas otomatis terpetakan ke suffix kuotasi (NAS100USD, US500USD, USOILUSD, dll.)
smc-prompt NAS100USD --provider bitunix-cfd --preset intraday --smt-triad
smc-prompt US500 --provider bitunix-cfd --preset intraday
smc-prompt USOIL --provider bitunix-cfd --preset intraday
```

### Contoh: XAUUSD via OANDA

Buat akun **practice** gratis, ambil token dari portal OANDA, lalu:

```bash
export OANDA_API_TOKEN=xxxxx               # token environment practice
smc-prompt XAUUSD --provider oanda --oanda-env practice

# OANDA live (butuh akun terdanai)
smc-prompt XAUUSD --provider oanda --oanda-env live --oanda-token "$LIVE_TOKEN"
```

### Pemetaan simbol & interval

| Kanonik | Twelve Data | OANDA |
|---|---|---|
| `XAUUSD` | `XAU/USD` | `XAU_USD` |
| `EURUSD` | `EUR/USD` (heuristik FX 6 huruf) | `EUR_USD` |
| `1d` | `1day` | `D` |
| `4h` | `4h` | `H4` |
| `1h` | `1h` | `H1` |

Interval yang tidak didukung provider ditolak dengan `ConfigError` (exit `2`).

### Perbedaan perilaku yang perlu diketahui

- **Fakta volume dinonaktifkan** untuk Twelve Data dan OANDA (`volume_available=False`),
  sehingga baris volume dirender `n/a` / `spike: unknown`. Alasannya: Twelve Data
  melaporkan `0` untuk logam, sementara "volume" OANDA adalah **hitungan tick**,
  bukan volume transaksi — menampilkannya di kolom `volume` akan salah label
  sebagai `[FAKTA]`. Penonaktifan ini juga mematikan heuristik **zero-volume
  "delisted"**; tanpa itu setiap run gold akan memunculkan peringatan palsu
  "may be delisted or halted".
- **Presisi harga** diambil dari `PRICE_FILTER.tickSize` sintetis: Twelve Data
  memakai konvensi 2 dp logam, OANDA memakai `displayPrecision` venue (biasanya
  3 dp untuk `XAU_USD`).
- **Waktu server** — hanya Binance yang punya endpoint jam bursa; provider FX
  memakai jam host untuk keputusan candle closed dan `GENERATED_AT_UTC`. Khusus
  OANDA, flag `complete` dari venue dipakai langsung sebagai penentu candle
  tertutup (otoritatif, bukan perbandingan jam).
- **Boundary candle harian** — gold spot menutup pada 17:00 ET, bukan 00:00 UTC,
  sehingga timestamp swing harian dan ambang EQH/EQL bergeser relatif terhadap
  candle crypto. Ini disengaja: data yang benar untuk instrumen yang benar.
- **Baris provenance prompt** kini mengikuti provider terpilih, mis.
  `live market data API (Twelve Data)` — template tetap provider-agnostic, dan
  output Binance **byte-identik** dengan sebelumnya.

---

## MetaTrader 5 Lokal (`--provider mt5`)

Di pasar forex/CFD yang bersifat OTC (*Over-The-Counter*), setiap *liquidity provider* dan broker memiliki variasi spread, jam pergantian candle harian, serta panjang *wick* (ekor candle) masing-masing. Mengambil data dari API pihak ketiga seperti Twelve Data atau OANDA sering kali berbeda beberapa pip dibanding chart MT5 tempat Anda mengeksekusi order.

Dengan `--provider mt5`, `smc-prompt` menarik **OHLCV dan harga Bid terkini langsung dari terminal MetaTrader 5 yang sedang berjalan di komputer Anda**, sehingga struktur swing, FVG, Order Block, dan *sweep* pada prompt **100% cocok hingga ke ujung wick-nya** dengan chart broker Anda.

### Cara Kerja (File-Based Bridge)

Karena paket Python resmi `MetaTrader5` hanya berjalan di Windows native (tidak berjalan langsung di Python Linux), integrasi ini menggunakan **MQL5 Service** ringan ([`integrations/mt5/SmcPromptBridge.mq5`](integrations/mt5/SmcPromptBridge.mq5)) yang berkomunikasi secara atomik lewat folder `MQL5/Files/smc_bridge/`:

1. `smc-prompt` menulis file request sementara (`.tmp`) lalu me-rename secara atomik menjadi `req_<id>.json`.
2. `SmcPromptBridge` (berjalan di background MT5 tanpa perlu membuka chart khusus) membaca request, melakukan resolusi simbol + sinkronisasi *history* (`SymbolSelect` + `CopyRates`), lalu menulis hasil atomik ke `res_<id>.json`.
3. `smc-prompt` memvalidasi, menormalisasi seluruh angka melalui `Decimal` (tanpa pembulatan `float`), dan mengonversi timestamp server broker ke **UTC**.

Keunggulan pendekatan ini: **nol dependensi tambahan di Wine/Windows** (tidak perlu menginstall Python Windows atau mengaktifkan izin DLL/socket eksternal).

### Panduan Instalasi & Setup (Sekali Saja)

#### 1. Salin file source MQL5 Service ke folder MT5
Salin [`integrations/mt5/SmcPromptBridge.mq5`](integrations/mt5/SmcPromptBridge.mq5) ke folder `MQL5/Services/` di instalasi MT5 Anda:

- **Linux (Wine Portable Default):**
  ```bash
  cp integrations/mt5/SmcPromptBridge.mq5 \
    "$HOME/.wine/drive_c/Program Files/MetaTrader 5/MQL5/Services/SmcPromptBridge.mq5"
  ```
- **Windows Native:**
  Buka MT5 → `File` → `Open Data Folder` → buka `MQL5/Services/` → salin `SmcPromptBridge.mq5` ke sana.

#### 2. Compile `SmcPromptBridge.mq5`
Buka **MetaEditor** (tekan `F4` di dalam MetaTrader 5):
1. Di panel Navigator MetaEditor sebelah kiri, buka folder `Services` → klik ganda `SmcPromptBridge.mq5`.
2. Tekan **`F7` (Compile)** — pastikan tab *Errors* di bawah menunjukkan `0 errors, 0 warnings` dan menghasilkan file `SmcPromptBridge.ex5`.

*(Opsional via terminal Linux/Wine)*:
```bash
wine "$HOME/.wine/drive_c/Program Files/MetaTrader 5/MetaEditor64.exe" \
  /compile:"C:\Program Files\MetaTrader 5\MQL5\Services\SmcPromptBridge.mq5" /log
```

#### 3. Jalankan Service di MetaTrader 5
1. Di jendela utama MetaTrader 5, buka panel **Navigator** (`Ctrl+N`).
2. Perluas bagian **Services** (jika belum muncul, klik kanan `Services` → **Refresh**).
3. Klik kanan **`SmcPromptBridge`** → pilih **Start** (atau **Add** jika belum ada instance service-nya).
4. Periksa tab **Experts** atau **Journal** di bawah: akan muncul pesan `SmcPromptBridge aktif di MQL5\Files\smc_bridge`.

> **Catatan:** Service akan otomatis menjaga statusnya tetap aktif (`bridge_heartbeat.json` diperbarui setiap 2 detik). Selama MT5 terbuka dan Anda tidak menghentikan Service secara manual, Service tetap berjalan setiap kali MT5 dibuka kembali.

### Mode Hemat Token (`compact` & `payload-only`) + Integrasi `SKILL.md`

Selain mode default `full` (100% kompatibel mundur & byte-stable), `smc-prompt` menyediakan dua mode ringkas untuk memangkas konsumsi input token LLM tanpa mengurangi ketajaman analisa SMC/ICT maupun Quarterly Theory:

| Mode | Cakupan Konten | Jendela CSV Default (HTF / MTF / LTF / Validate) | Penghematan vs `full` (Golden Fixture) | Cocok Untuk |
|---|---|---|---|---|
| `full` *(default)* | Template lengkap mandiri | `20 / 30 / 40 / 50` | 0% (`32.616` byte) | Chat kosong sekali pakai & kompatibilitas penuh |
| `compact` | Template telegraphic + *conditional regime pruning* + dedup Bagian 5 | `8 / 12 / 20 / 25` | **~56%** (`14.316` byte) | Chat kosong sekali pakai yang hemat token |
| `payload-only` | Data pasar dinamis + 1 baris header protokol (`SKILL_PROTOCOL_VERSION`) | `8 / 12 / 20 / 25` | **~73–82%** (`8.627` byte) | Pemakaian harian bersama `SKILL.md` / Custom Gem / Claude Project / API Prompt Caching |

> Fetch window untuk kalkulasi Swings, FVG/IFVG, OB/Breaker, ATR(14), dan Range Box **tetap utuh** (`90 / 186 / 192`). Gunakan `--full-candles` bila ingin tetap mencetak seluruh baris CSV. Untuk feed tanpa volume (`volume_available=False`), kolom volume otomatis dihilangkan pada mode `compact` & `payload-only`.

### 1. Memakai `--prompt-mode` & env `SMC_PROMPT_MODE`

```bash
# Mode ringkas mandiri (hemat ~56% token)
smc-prompt BTCUSDT --preset intraday --prompt-mode compact

# Mode payload-only (hemat ~73-82% token, pasangkan dengan SKILL.md)
smc-prompt BTCUSDT --preset intraday --prompt-mode payload-only

# Mode validasi setup hemat token (25 candle default)
smc-prompt BTCUSDT --validate-setup --unfilled --entry 65000 --tp 67000 --prompt-mode payload-only

# Set default global lewat env (flag CLI tetap menang)
export SMC_PROMPT_MODE=compact
```

### 2. Ekspor & Pakai Template `SKILL.md` (`--export-skill`)

Salinan kanonis siap pakai tersedia di [`integrations/skill/smc-analyst/SKILL.md`](integrations/skill/smc-analyst/SKILL.md) (dihasilkan dari template tunggal [`smc_prompt/templates/analyst_skill_template.md.j2`](smc_prompt/templates/analyst_skill_template.md.j2)). Anda bisa mengekspornya kapan saja tanpa fetch data pasar:

- **Agent / IDE / CLI (Antigravity, Claude Code, Gemini CLI, Codex):**
  ```bash
  smc-prompt --export-skill ~/.agents/skills/smc-analyst/SKILL.md
  # atau untuk Claude Code:
  smc-prompt --export-skill ~/.claude/skills/smc-analyst/SKILL.md
  ```
  Setelah itu cukup generate payload dengan `--prompt-mode payload-only` lalu tempelkan ke chat bersama skill `/smc-analyst`.

- **Web Chat (Gemini Custom Gem, Claude Project, ChatGPT Custom GPT):**
  ```bash
  smc-prompt --export-skill --no-frontmatter --stdout
  ```
  Tempel hasilnya **sekali saja** ke *System / Project Instructions*. Setiap analisa atau validasi berikutnya cukup paste output `--prompt-mode payload-only`.

- **API Automation dengan Prompt Caching:** kirim isi `SKILL.md` sebagai `system` message yang di-cache dan output `--prompt-mode payload-only` sebagai `user` message.

> **Version Guard:** Payload `payload-only` selalu diawali `> Protocol: smc-analyst/v1 | Mode: ANALYSIS|VALIDATE | Cost-Model: CRYPTO_PERP|FX_CFD`. Bila versi `SKILL.md` yang terpasang berbeda, LLM akan memperingatkan Anda untuk menjalankan ulang `smc-prompt --export-skill`.

---

## Konfigurasi `.env` & Flag CLI MT5

Tambahkan konfigurasi berikut di berkas `.env` Anda bila diperlukan (lihat [`.env.example`](.env.example)):

```env
# Opsional — kosongkan jika memakai path Wine portable default:
# ~/.wine/drive_c/Program Files/MetaTrader 5/MQL5/Files
MT5_FILES_DIR=

# Opsional — isi jika broker memakai suffix simbol (CASE-SENSITIVE! mis. 'm' untuk EURUSDm)
MT5_SYMBOL_SUFFIX=

# Opsional — timeout tunggu respons MT5 dalam detik (default: 10)
MT5_TIMEOUT_SECONDS=10
```

Urutan resolusi simbol di bridge MT5:
1. **Exact match** sesuai input (mis. `XAUUSD`, `EURUSD`, `EURUSDm`). Kapitalisasi input dipertahankan *case-sensitive* khusus untuk provider `mt5`.
2. Jika tidak ketemu dan `MT5_SYMBOL_SUFFIX` / `--mt5-symbol-suffix` diisi, coba **`<SYMBOL><SUFFIX>`** (mis. `EURUSD` + `m` → `EURUSDm`).

### Contoh Pemakaian MT5 Lokal

```bash
# 1. Generate prompt SMC/ICT standar untuk XAUUSD (1d / 1h / 15m)
smc-prompt XAUUSD --provider mt5

# 2. Menggunakan preset gaya trading (mis. sniper 4h / 1h / 5m)
smc-prompt EURUSD --provider mt5 --preset sniper

# 3. Broker dengan suffix simbol (mis. akun Cent / Micro: EURUSDm, XAUUSDc)
smc-prompt EURUSD --provider mt5 --mt5-symbol-suffix m

# 4. Validasi setup limit order sebelum entry
smc-prompt XAUUSD --provider mt5 --validate-setup --unfilled \
  --entry 2645.50 --tp 2668.00 --sl 2639.00

# 5. Review pasca-trade / ekspor candle mentah
smc-prompt GBPUSD --provider mt5 --candles-only --review-interval 1h --review-candles 30

# 6. Override folder MQL5/Files kustom dan batas timeout 15 detik
smc-prompt XAUUSD --provider mt5 \
  --mt5-files-dir "/path/ke/MT5/MQL5/Files" \
  --mt5-timeout 15

# 7. Lewat Mode Interaktif Wizard (pilih nomor 7: mt5)
smc-prompt -i
```

### Perilaku Khusus Provider MT5

- **Fail-Fast (Tanpa Auto-Failover):** Jika MT5 sedang tutup, tidak terkoneksi ke broker, atau Service `SmcPromptBridge` belum aktif, CLI langsung berhenti dengan error yang jelas — **tidak pernah** diam-diam pindah ke Twelve Data atau OANDA agar kemurnian data & wick broker Anda tidak tercampur.
- **Progress Interaktif di `stderr`:** Saat mengambil data dan menunggu sinkronisasi history simbol baru di MT5, CLI menampilkan status progres ke `stderr` (`[MT5] Mengambil data ...`, `[MT5] Menunggu sinkronisasi history MT5 ...`) tanpa mengganggu output prompt di `stdout`.
- **Konversi Waktu Server Broker → UTC:** MT5 menyimpan bar dalam jam server broker (umumnya UTC+2 / UTC+3). Bridge menghitung selisih `TimeTradeServer() - TimeGMT()` (dibulatkan ke kelipatan 15 menit agar tahan drift & tetap akurat saat akhir pekan) lalu mengonversi seluruh timestamp candle ke **UTC**. Candle `D1` dan `H4` diambil langsung secara native tanpa re-aggregate agar bentuk body & wick sama persis dengan chart broker.
- **Harga Saat Ini Menggunakan Bid & Konteks Eksekusi MT5 di Prompt:** Karena seluruh OHLC candle di MT5 dibentuk dari harga **Bid**, `current_price` juga mengambil **Bid** agar jarak ke POI/swing cocok 1:1 dengan chart. Kuotasi `Bid`/`Ask`/`Spread` aktual (tertangkap otomatis dari `symbol_info`, `price`, maupun `fetch_current_price`) dan keterangan `tick_volume` broker disuntikkan ke dalam isi prompt melalui `MARKET_EXECUTION_NOTE_LINE` pada mode analisis utama **maupun** `--validate-setup` (tidak pada `--candles-only`), selain dicatat di `warnings` non-fatal.
- **Profil Biaya Eksekusi FX/CFD:** Provider non-kripto (`mt5`, `oanda`, `twelvedata`) otomatis memakai model biaya **FX/CFD** (spread aktual broker + komisi ECN dalam pip/poin dan `BEP + buffer spread/komisi`) alih-alih *taker fee* kripto perpetual `~0.10%`.
- **Volume Tetap Dimunculkan:** Untuk forex/CFD di mana `real_volume` bernilai `0`, provider otomatis menggunakan `tick_volume` broker (`volume_available=True`) disertai catatan di prompt (`MARKET_EXECUTION_NOTE_LINE`) agar LLM dapat memanfaatkannya sebagai konteks tambahan aktivitas pasar.

### Troubleshooting MT5 Lokal

| Masalah / Pesan Error | Penyebab | Solusi |
|---|---|---|
| `Direktori MQL5/Files MT5 tidak ditemukan` | Path instalasi MT5 bukan di `~/.wine/drive_c/Program Files/MetaTrader 5/MQL5/Files` (mis. pakai Lutris/Bottles/Windows). | Set `MT5_FILES_DIR` di `.env` atau kirim `--mt5-files-dir "/path/ke/MQL5/Files"`. |
| `Bridge MetaTrader 5 belum aktif` / `Heartbeat ... kedaluwarsa` | Terminal MT5 tutup atau Service `SmcPromptBridge` belum dijalankan. | Buka MT5, buka Navigator (`Ctrl+N`) → `Services` → klik kanan `SmcPromptBridge` → **Start**. |
| `Simbol '<SYM>' tidak ditemukan di MetaTrader 5` | Broker memakai nama/suffix khusus (mis. `EURUSDm`, `GOLD`, `XAUUSD.pro`). | Cek nama persis di **Market Watch** MT5 (`Ctrl+M`), lalu pakai nama tsb atau set `MT5_SYMBOL_SUFFIX`. |
| `Timeout (10s) menunggu respons MetaTrader 5` | Simbol baru pertama kali dibuka sehingga MT5 sedang mengunduh history dari broker. | Pastikan koneksi internet/broker di MT5 tersambung (pojok kanan bawah MT5 hijau/biru), atau naikkan `--mt5-timeout 20` / buka chart simbol sebentar. |

---

## Panduan Waktu & Quarterly Theory (Kapan Nge-Prompt + Indikator PineTS)

Dalam pendekatan ICT/SMC, **harga (*Price*) dan waktu (*Time*) tidak terpisahkan**. Pola FVG, Order Block, atau Swing yang secara mekanis identik bisa berbuah ekspansi bersih di satu jam, lalu tersapu SL (*whipsaw*) di jam lain. Bagian ini merangkum cara menyelaraskan eksekusi `smc-prompt-cli` dengan **Quarterly Theory (QT)** berdasarkan riset di [`docs/research/2026-12-05-quarterly-theory-prompt-timing-and-pinets.md`](docs/research/2026-12-05-quarterly-theory-prompt-timing-and-pinets.md).

### 1. Prinsip Dasar Quarterly Theory & Perbedaan Musim (DST)

Quarterly Theory membagi setiap siklus pasar ke dalam **4 kuartal (Q1–Q4)** berbasis waktu **New York (`America/New_York`)**:

1. **Siklus Fraktal:**
   - **Monthly:** Minggu penuh ke-1 (`Q1`), ke-2 (`Q2`), ke-3 (`Q3`), ke-4 (`Q4`) (*minggu parsial awal bulan dianggap distortion*).
   - **Weekly:** Senin (`Q1`), Selasa (`Q2`), Rabu (`Q3`), Kamis (`Q4`). Hari trading QT dimulai pukul **`18:00 NY`** malam sebelumnya, sehingga **True Week Open** jatuh pada **Senin `18:00 NY`** (awal Weekly `Q2`). Hari Jumat memiliki fungsi terpisah (non-Q).
   - **Daily (6-Jam per Kuartal):**
     - **Q1 — Asia (`18:00–00:00 NY`):** Fase akumulasi / pembentukan range awal (*barometer* harian).
     - **Q2 — London (`00:00–06:00 NY`):** Fase manipulasi (*Judas Swing* / menyapu Asia High–Low) atau awal ekspansi.
     - **Q3 — New York AM (`06:00–12:00 NY`):** Fase distribusi / ekspansi likuiditas utama harian.
     - **Q4 — New York PM (`12:00–18:00 NY`):** Lanjutan tren, konsolidasi, atau pembalikan akhir hari (kecuali jadwal FOMC `14:00 NY`).
   - **90-Minute Cycles:** Setiap sesi 6 jam dibagi lagi menjadi 4 blok × 90 menit (`Q1–Q4`). Siklus terbaik sesi New York berada pada **`09:00–10:30 NY`**.
   - **Micro Cycles:** Setiap blok 90 menit dibagi menjadi 4 blok × **22,5 menit**.
2. **True Opens (Filter Discount / Premium Berbasis Waktu):**
   - *True Open* adalah harga pembukaan **Q2** pada setiap siklus: **True Day Open (`00:00 NY`)**, **True London Open (`01:30 NY`)**, **True NY Open (`07:30 NY`)**, dan **True Afternoon Open (`13:30 NY`)**.
   - **Aturan filter:** Untuk bias **Bullish (Long)**, prioritaskan entry **di bawah** *True Open*; untuk bias **Bearish (Short)**, prioritaskan entry **di atas** *True Open*.
3. **Macro Windows NY (30-Menit Sekitar Pergantian Candle 1H):**
   - **`09:45–10:15 NY`** dan **`10:45–11:15 NY`** (serta `11:45–12:15 NY`) merupakan jendela algoritma tersering untuk ekspansi menuju *Draw on Liquidity*.
4. **Perbedaan Musim Biasa (Summer / EDT) vs Winter (EST):**
   - **Winter / Standard Time (`EST = UTC-5`, awal November – awal Maret):** `UTC = NY + 5 jam`, **`WIB = NY + 12 jam`**.
   - **Summer / Daylight Saving Time (`EDT = UTC-4`, awal Maret – awal November):** `UTC = NY + 4 jam`, **`WIB = NY + 11 jam`** (seluruh jadwal WIB bergeser **1 jam lebih awal**).

### 2. Tabel Konversi Waktu Lengkap (NY ↔ UTC ↔ WIB)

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

### 3. Kapan Nge-Prompt yang Pas per Preset `smc-prompt-cli`

Karena `smc-prompt` hanya memproses **closed candles** (render tail 40 candle LTF), jalankan perintah **1–3 menit setelah candle MTF/LTF tertutup** tepat di batas pergantian kuartal (mis. `XX:01`, `XX:16`, `XX:31`):

| Preset (`--preset`) | Trio Timeframe & Cakupan 40 Candle LTF | Jam Generate Terbaik (**WIB Winter / EST**) | Jam Generate Terbaik (**WIB Summer / EDT**) | Tujuan & Catatan Eksekusi |
| :--- | :--- | :--- | :--- | :--- |
| **`scalp`** | `1h / 15m / 5m` *(~3j 20m)* | `15:01–15:16`, `19:31`, `20:35`, **`21:01–21:35`** | `14:01–14:16`, `18:31`, `19:35`, **`20:01–20:35`** | Menangkap sweep 90m Q1/Q2 & konfirmasi `5m` di London Q3 atau NY `09:00–10:30 NY` / Macro. *Catatan: kripto di 5m lebih bising.* |
| **`sniper`** | `4h / 1h / 5m` *(~3j 20m)* | `13:31`, `19:31`, **`21:01`** | `12:31`, `18:31`, **`20:01`** | Pasca *True London Open* (`01:30 NY`), *True NY Open* (`07:30 NY`), & gerbang `09:00–10:30 NY` dengan SL ketat. |
| **`balanced`** | `4h / 1h / 15m` *(~10 jam, **Daily Sync 15m**)* | `14:01`, **`18:01`**, `20:01` | `13:01`, **`17:01`**, `19:01` | Paling sinkron dengan *Daily Sync (15m)*: 40 candle `15m` pada `18:01 WIB` (`17:01` Summer) memuat penuh sesi Asia & London. |
| **`intraday`** *(default)* | `1d / 1h / 15m` *(~10 jam, PDH/PDL)* | `12:01–13:31` *(PENDING)*, **`18:01–19:31`** *(Eksekusi)* | `11:01–12:31` *(PENDING)*, **`17:01–18:31`** *(Eksekusi)* | 1–2× prompt/hari cukup: pemetaan `PENDING` di awal London, eksekusi setelah sweep menuju DOL NY. |
| **`swing`** | `1d / 4h / 1h` *(~40 jam)* | **Selasa `12:01`** *(Weekly Q2)* & **Rabu `12:01`** *(Weekly Q3)* | **Selasa `11:01`** & **Rabu `11:01`** | Fokus ekspansi mingguan pasca *True Week Open* (`Senin 18:00 NY`); hindari open posisi swing baru pada Kamis sore / Jumat. |

**Kapan sebaiknya TIDAK nge-prompt agresif / skip entry:**
- Di tengah **Q1 Asia** (`06:00–12:00 WIB` Winter) atau **`90m Q1 Pra-True Open`** untuk preset `scalp`/`sniper`/`intraday` (rawan *chop* dan sapuan pra-True Open; tahan status maksimal `PENDING`).
- Pada jendela **`NY Equity Open Chaos` (`09:30–10:00 NY`)** saat pembukaan bursa saham AS memicu *whipsaw* dua arah — dilarang keras status `ACTIVE`, tunggu struktur tutup setelah `10:00 NY`.
- Tepat 15 menit menjelang rilis *red-folder news* (`08:30 NY` / `14:00 NY` FOMC); tunggu candle news tutup terlebih dahulu.
- Pada hari **Jumat (`Friday Reversal/Profit-Taking Risk`)** tanpa konfirmasi struktur ketat (waspadai pembalikan/profit-taking mingguan dan pertimbangkan *reduced risk*).
- Setelah **PDH/PDL atau DOL utama harian** sudah tersapu bersih dan harga masuk Q4 Late NY.

### 4. Konteks QT di Payload Prompt, Soft Warning CLI & Pengaturan Zona Waktu (`--tz` / `SMC_LOCAL_TZ`)

CLI mengintegrasikan fakta **Quarterly Theory** pada dua lapisan:
- **Di Dalam Payload Prompt `.md` (`QT_CONTEXT_BLOCK`, IFVG, Turtle Soup & Multi-Asset Auto-SSMT):**
  - Python mengekstrak secara deterministik dari jendela *fetch* penuh: fase siklus aktif (`Daily`, `90m`, `Weekly`, `Macro Window`), **Guard Waktu QT** (menandai fakta jendela aktif seperti `NY Equity Open Chaos (09:30–10:00 NY)`, `90m Q1 Pra-True Open`, dan `Friday Reversal/Profit-Taking Risk`), **True Opens NY** (`TWO` Senin `18:00`, `TDO 00:00`, `TLO 01:30`, `TNYO 07:30 NY`) beserta relasi `DI ATAS`/`DI BAWAH` & catatan *cross/reclaim* TDO, **Asia Q1 Range (`18:00–00:00 NY`)** + barometer terhadap `ATR_1d` + status sweep, sinyal **Clean Turtle Soup** & **Inverse FVG (`inverted_bull`/`inverted_bear`)**.
  - **Tag Sesi Sweep pada Level QT (`[KZ-*]` vs `[DEAD-ZONE]`):** Status `wick_sweep(Nc)` / `reclaim_sweep(Nc)` pada level likuiditas QT (`Asia Q1`, `London Q2`, `NY AM Q3`, `PDH/PDL`, `PWH/PWL`) untuk seri intraday (`≤ 60m`) otomatis diberi tag `[KZ-LDN]`/`[KZ-NYO]`/`[KZ-LC]` atau `[DEAD-ZONE]`. Sweep bertanda `[DEAD-ZONE]` tidak valid sebagai pemicu `Mode Sweep / Pullback`.
  - **Multi-Asset Auto Normal & Hidden SSMT:** mendeteksi divergensi kuartalan pada siklus `90m` (`5m`), `Daily` (`15m`), dan `Weekly` (`1h`/`4h`, termasuk Senin–Jumat):
    - **Altcoin → `BTCUSDT`:** terintegrasi pada baris `BTC_BENCHMARK_LINE` bersama struktur HTF/MTF BTC.
    - **Pair Non-Altcoin (`SSMT-Focused` via `SMT_CONTEXT_LINE`):** memakai peta pasangan positif dua arah (`XAUUSD↔XAGUSD`, `EURUSD↔GBPUSD`, `BTC*↔ETH*` termasuk `ETHUSDm↔BTCUSDm` / `ETH_USD↔BTC_USD`, dan `US100/NAS100/USTEC↔US500/SPX500`), hanya menarik maks. 2 timeframe sinkron yang aktif agar cepat dan bebas *noise*.
    - **Kebijakan Provider, Fallback Alias MT5 & Fail-Open:** otomatis aktif untuk **Crypto**, **MT5** (otomatis ikut `MT5_SYMBOL_SUFFIX` dan suffix broker seperti `m`, `.c`, `+`, serta fallback berurutan `<base><suffix>` → `<base>` → `<alias><suffix>` → `<alias>` untuk `DXY`/`USDX`/`USDOLLAR`/`DXYUSD`, `US100`/`NAS100`/`USTEC`, `US500`/`SPX500`, `US30`/`DJ30`/`WS30`), dan **OANDA**; **opt-in** untuk **Twelve Data** (hanya aktif jika `--smt-pair` atau `--smt-triad` diisi agar hemat kuota 8 req/menit); **0 panggilan jaringan** pada `--input-csv` atau `--no-smt`. Jika seluruh kandidat simbol peer MT5 gagal divalidasi, evaluasi tetap berjalan (*fail-open*) sambil menampilkan warning non-fatal di `stderr` (tanpa duplikasi).
    - **Monthly SSMT, Triad & Invers:** interval `4h` memakai siklus `Monthly`; `--smt-pair DXY` (atau `--smt-inverse` untuk semua peer, maupun prefiks `!` seperti `--smt-pair GBPUSD,!USDCHF` untuk invers per-pair) membalik arah korelasi, dan `--smt-triad` mengevaluasi dua pasangan sekaligus (khusus `bitunix-cfd`, `EURUSD`/`GBPUSD` otomatis memakai `!USDCHF` sebagai pengganti `DXY`). Offline: `--smt-csv` bersama `--input-csv`.
    - Contoh cepat:
      - `smc-prompt EURUSD --provider mt5 --smt-triad` *(EURUSD vs GBPUSD + DXY invers)*
      - `smc-prompt XAUUSD --provider mt5 --preset sniper` *(otomatis cek 90m/Weekly SSMT vs `XAGUSD`)*
      - `smc-prompt XAUUSD --provider twelvedata --smt-pair XAG/USD` *(opt-in SSMT pada Twelve Data)*
      - `smc-prompt XAUUSD --provider mt5 --no-smt` *(matikan tarikan simbol pasangan kedua)*
  - **Konteks QT Lengkap:** selain 4 True Open inti, blok QT memuat `TAO 19:30`, `NY 08:30/09:30`, `TPMO 13:30`, `TMO`, `TYO`, siklus `Yearly/Monthly/Micro`, `PDH/PDL`, `PWH/PWL`, serta range `London Q2` / `NY AM Q3`. Blok yang sama kini juga disuntikkan ke mode `--validate-setup` dan `--candles-only`.
  - Template prompt membedakan tegas **Manipulation (*Judas Swing* berlawanan HTF Bias → Reversal)** vs **Expansion (tembus TDO searah HTF DOL dengan displacement → ikuti tren)**.
- **Jadwal Jam Saran QT per Preset di Wizard & CLI (`--qt-schedule`, `stderr`, `--dry-run`):**
  - **Cheat-Sheet Cepat (`--qt-schedule`):** Jalankan tanpa `SYMBOL` dan tanpa panggilan jaringan untuk melihat jadwal jam saran seluruh preset beserta status live-nya dan jendela kunci QT harian (otomatis menyesuaikan musim Winter `EST` vs Summer `EDT` serta zona waktu `--tz` / `SMC_LOCAL_TZ`):
    - `smc-prompt --qt-schedule` *(tabel 5 preset + jendela kunci Daily Q1–Q4, True Opens, Best NY 90m, Macro)*
    - `smc-prompt --qt-schedule --preset sniper` *(fokus detail preset tertentu)*
    - `smc-prompt --qt-schedule --tz Asia/Makassar --provider mt5` *(konversi ke WITA + status pasar FX/Logam)*
  - **Wizard Interaktif (Langkah 4/5):** Sebelum memilih template gaya trading, tiap preset langsung menampilkan badge status live (`[IDEAL]`, `[INFO]`, `[WARN]`) dan baris **`Jam pas (<TZ>):`** dalam zona waktu lokal aktif (khusus `csv`, badge live disembunyikan dan `custom` tetap polos 1 baris). Setelah memilih preset, kotak evaluasi menampilkan jam saran preset, slot terdekat, dan alternatif preset yang lebih cocok bila statusnya `WARN`.
  - **One-Liner CLI (`stderr` & `--dry-run`):** Pada run normal (non-offline), `stderr` selalu menginformasikan konteks QT agar cepat dihafal: baris ringkas `QT [IDEAL]` / `QT [INFO]` (atau `QT [CUSTOM]` jika interval kustom tidak cocok preset mana pun) saat kondisi aman, serta `WARN:` lengkap (alasan, jam pas preset, slot terdekat, dan saran alternatif) saat `WARN`. Untuk preset `intraday` dan `balanced` pada hari Jumat, `evaluate_qt_timing()` juga menyertakan catatan peringatan **`Friday Reversal/Profit-Taking Risk`**. Status `emit_qt_warning` hanya mengontrol `stderr`, sehingga isi berkas `.md` tetap identik. Info `qt_timing` & `qt_recommended_hours` juga tampil pada `--dry-run`.
- **Mengubah Zona Waktu Lokal:** Default adalah **`Asia/Jakarta` (WIB)**. Kamu bisa menggantinya lewat:
  - `.env` atau shell: `SMC_LOCAL_TZ=Asia/Makassar` (WITA) / `Asia/Jayapura` (WIT) / `UTC`
  - Flag CLI per perintah: `smc-prompt XAUUSD --provider mt5 --preset sniper --tz Asia/Makassar`

### 5. Indikator Quarterly Theory untuk PineTS (Trawangan) & TradingView

Repo ini menyertakan skrip Pine Script v6 resmi siap pakai di [`integrations/pinescript/QuarterlyTheory.pine`](integrations/pinescript/QuarterlyTheory.pine) yang dirancang kompatibel ganda untuk **TradingView** maupun runtime **PineTS (`@luxalgo/vela-pinets` di Trawangan)**:

- **Pane Bawah (Skala `0–100`, 5 Baris Strip Warna Adaptif + Nama Baris + Kode Fraktal, 100% Lokal Tanpa `request.security`):**
  - `Q1` = Abu-abu lembut | `Q2` = Merah muda | `Q3` = Hijau mint | `Q4` = Biru/Ungu | Non-kuartal (Jumat / Akhir Pekan) = Netral tipis.
  - **Otomatis menyesuaikan timeframe chart (dari baris bawah `0` ke baris atas `100`):**
    - `>= 1H` (`1H`, `4H`, `1D`): **Yearly** → **Quarterly** → **Monthly** → **Weekly** → **Daily**.
    - `5m – 30m` (`5m`, `15m`, `30m`): **Quarterly** → **Monthly** → **Weekly** → **Daily** → **90m**.
    - `<= 3m` (`1m`, `3m`): **Monthly** → **Weekly** → **Daily** → **90m** → **Micro (22,5m)**.
  - **Nama Baris & Kode Angka Fraktal 3-Digit:** Di setiap blok warna tampil kode fraktal hierarkis (seperti `434` pada Monthly = Tahun `Q4` · Bulan ke-`3` · Minggu ke-`4`, dan `341`/`342`/`343`/`344`/`Fri` pada Weekly) atau mode sederhana `Q1–Q4`, lengkap dengan label nama baris sejajar di sisi kanan.
  - Menyertakan arsiran tipis opsional untuk **Macro Windows NY** (`09:45–10:15`, `10:45–11:15`, `11:45–12:15 NY`).
- **Overlay Opsional di Chart Harga Utama (`force_overlay = true`, bisa di-toggle):**
  - Garis vertikal putus-putus pembatas sesi/hari (`18:00` / `00:00` / `06:00` / `12:00 NY`) beserta label hari (`Q1`, `Q2`, `Q3`, `Q4`, `Friday`).
  - Garis horizontal **True Opens**: **TDO (`00:00 NY`)**, **True London (`01:30 NY`)**, dan **True NY (`07:30 NY`)** sebagai filter cepat *Discount/Premium* berbasis waktu.
  - Proyeksi **Asia Q1 High / Low (`18:00–00:00 NY`)** hingga akhir hari trading sebagai target sapuan likuiditas sesi London/NY.
- **Cara Pakai di PineTS / Trawangan:**
  1. Salin seluruh isi [`integrations/pinescript/QuarterlyTheory.pine`](integrations/pinescript/QuarterlyTheory.pine) ke Pine Editor di Trawangan (atau TradingView) dan tambahkan ke chart (`overlay = false` otomatis terbuka sebagai pane bawah, sementara True Opens & garis vertikal otomatis menempel ke chart atas lewat `force_overlay = true`).
  2. Biarkan `Mode Timezone New York` pada **`Auto NY (EST/EDT)`** (jika runtime membutuhkan offset manual, pilih `Manual Winter (UTC-5)` atau `Manual Summer (UTC-4)`).
  3. **Alur entry 5 detik:** Cek di chart apakah sudah melewati *True Open* dan apakah Asia High/Low sudah tersapu (`Q2`→`Q3`), lalu jalankan `smc-prompt` pada jam pas sesuai tabel preset di atas.
- **Jembatan Data JSON Dua Arah (`smc_qt_state.v1`):**
  - Aktifkan **`Aktifkan Ekspor JSON smc_qt_state.v1`** di pengaturan [`QuarterlyTheory.pine`](integrations/pinescript/QuarterlyTheory.pine) (opsional bersama Alert TradingView atau label salin JSON di chart), lalu simpan hasilnya ke file `.json` dan suntikkan ke CLI lewat `--qt-json qt_state.json` untuk mem-*backfill* True Opens / Asia Q1 yang belum tercakup fetch candle CLI sekaligus mengecek paritas 7 siklus.
  - Sebaliknya, gunakan `--export-qt-json out_qt.json` (berjalan di mode normal, `--validate-setup`, `--candles-only`, maupun `--input-csv`) untuk mengekspor state QT hasil kalkulasi Python agar bisa dikonsumsi skrip atau worker PineTS eksternal.

---

## Mode Offline (Data Lokal CSV)

Mulai Phase 4, `smc-prompt` dapat dijalankan **tanpa akses jaringan sama
sekali** dengan membaca candle OHLCV dari berkas CSV lokal. Ini berguna untuk
meregenerasi dan meninjau perubahan template secara **byte-for-byte** tanpa
candle live. **Jalur jaringan tetap menjadi default** — mode offline hanya aktif
bila flag `--input-csv` diberikan.

### Schema CSV

Satu berkas per timeframe, **baris header wajib**:

```
open_time,open,high,low,close,volume[,close_time]
```

| Kolom | Wajib | Format |
|---|---|---|
| `open_time` | ya | ISO-8601 UTC (`2026-07-15T00:00:00Z` / `... +00:00` / `2026-07-15 00:00` / `2026-07-15`); nilai bilangan bulat murni diartikan sebagai **epoch milidetik** |
| `open` | ya | string desimal (`Decimal`) |
| `high` | ya | string desimal |
| `low` | ya | string desimal |
| `close` | ya | string desimal |
| `volume` | ya | string desimal (dirender via `fmt_volume`, byte-stable) |
| `close_time` | tidak | aturan timestamp sama dengan `open_time`; bila tidak ada, diturunkan sebagai `open_time + delta`, dengan `delta` = selang positif pertama antar `open_time` berurutan |

Catatan:
- Nama kolom **case-insensitive**; kolom tambahan diabaikan; baris diurutkan
  secara kronologis sebelum analisis.
- Setiap baris dianggap **sudah tertutup (closed)** — snapshot offline memang
  histori closed — sehingga render offline deterministik dan tidak bergantung
  pada jam host.
- `GENERATED_AT_UTC` diturunkan sebagai `max(close_time) + 1 detik` dari data,
  jadi **nama berkas output dan seluruh isi prompt adalah fungsi murni dari
  berkas input**.
- Harga saat ini (current price) offline = **close candle LTF closed terakhir**.
- Mode offline memerlukan `--htf-interval`, `--mtf-interval`, dan `--ltf-interval`
  yang **berbeda** (satu CSV memetakan tepat ke satu timeframe).

### Contoh

Memakai satu berkas untuk **ketiga** timeframe:

```bash
smc-prompt BTCUSDT --input-csv candles.csv
```

Memakai berkas terpisah untuk HTF, MTF, dan LTF:

```bash
smc-prompt BTCUSDT --input-csv candles_1d.csv \
  --htf-file candles_1d.csv --mtf-file candles_4h.csv --ltf-file candles_1h.csv
```

Keluaran yang diharapkan: prompt lengkap tertulis ke
`output/BTCUSDT-<YYYY-MM-DD-HH-MM-SS-UTC>.md` dengan nilai `GENERATED_AT_UTC`
yang diturunkan dari CSV (deterministik), **tanpa** panggilan jaringan apa pun.

`--htf-file` / `--mtf-file` / `--ltf-file` **wajib** disertai `--input-csv`;
memberikannya tanpa `--input-csv` akan gagal dengan exit code `2`.

---

## Mode Hemat Token (`compact` & `payload-only`) + Integrasi `SKILL.md`

Selain mode default `full` (100% kompatibel mundur & byte-stable), `smc-prompt` menyediakan dua mode ringkas untuk memangkas konsumsi input token LLM tanpa mengurangi ketajaman analisa SMC/ICT maupun Quarterly Theory:

| Mode | Cakupan Konten | Jendela CSV Default (HTF / MTF / LTF / Validate) | Penghematan vs `full` (Golden Fixture) | Cocok Untuk |
|---|---|---|---|---|
| `full` *(default)* | Template lengkap mandiri | `20 / 30 / 40 / 50` | 0% (`32.616` byte) | Chat kosong sekali pakai & kompatibilitas penuh |
| `compact` | Template telegraphic + *conditional regime pruning* + dedup Bagian 5 | `8 / 12 / 20 / 25` | **~56%** (`14.316` byte) | Chat kosong sekali pakai yang hemat token |
| `payload-only` | Data pasar dinamis + 1 baris header protokol (`SKILL_PROTOCOL_VERSION`) | `8 / 12 / 20 / 25` | **~73–82%** (`8.627` byte) | Pemakaian harian bersama `SKILL.md` / Custom Gem / Claude Project / API Prompt Caching |

> Fetch window untuk kalkulasi Swings, FVG/IFVG, OB/Breaker, ATR(14), dan Range Box **tetap utuh** (`90 / 186 / 192`). Gunakan `--full-candles` bila ingin tetap mencetak seluruh baris CSV. Untuk feed tanpa volume (`volume_available=False`), kolom volume otomatis dihilangkan pada mode `compact` & `payload-only`.

### 1. Memakai `--prompt-mode` & env `SMC_PROMPT_MODE`

```bash
# Mode ringkas mandiri (hemat ~56% token)
smc-prompt BTCUSDT --preset intraday --prompt-mode compact

# Mode payload-only (hemat ~73-82% token, pasangkan dengan SKILL.md)
smc-prompt BTCUSDT --preset intraday --prompt-mode payload-only

# Mode validasi setup hemat token (25 candle default)
smc-prompt BTCUSDT --validate-setup --unfilled --entry 65000 --tp 67000 --prompt-mode payload-only

# Set default global lewat env (flag CLI tetap menang)
export SMC_PROMPT_MODE=compact
```

### 2. Ekspor & Pakai Template `SKILL.md` (`--export-skill`)

Salinan kanonis siap pakai tersedia di [`integrations/skill/smc-analyst/SKILL.md`](integrations/skill/smc-analyst/SKILL.md) (dihasilkan dari template tunggal [`smc_prompt/templates/analyst_skill_template.md.j2`](smc_prompt/templates/analyst_skill_template.md.j2)). Anda bisa mengekspornya kapan saja tanpa fetch data pasar:

- **Agent / IDE / CLI (Antigravity, Claude Code, Gemini CLI, Codex):**
  ```bash
  smc-prompt --export-skill ~/.agents/skills/smc-analyst/SKILL.md
  # atau untuk Claude Code:
  smc-prompt --export-skill ~/.claude/skills/smc-analyst/SKILL.md
  ```
  Setelah itu cukup generate payload dengan `--prompt-mode payload-only` lalu tempelkan ke chat bersama skill `/smc-analyst`.

- **Web Chat (Gemini Custom Gem, Claude Project, ChatGPT Custom GPT):**
  ```bash
  smc-prompt --export-skill --no-frontmatter --stdout
  ```
  Tempel hasilnya **sekali saja** ke *System / Project Instructions*. Setiap analisa atau validasi berikutnya cukup paste output `--prompt-mode payload-only`.

- **API Automation dengan Prompt Caching:** kirim isi `SKILL.md` sebagai `system` message yang di-cache dan output `--prompt-mode payload-only` sebagai `user` message.

> **Version Guard:** Payload `payload-only` selalu diawali `> Protocol: smc-analyst/v1 | Mode: ANALYSIS|VALIDATE | Cost-Model: CRYPTO_PERP|FX_CFD`. Bila versi `SKILL.md` yang terpasang berbeda, LLM akan memperingatkan Anda untuk menjalankan ulang `smc-prompt --export-skill`.

---

## Konfigurasi

Secara default `smc-prompt` **tidak memerlukan variabel lingkungan apa pun** —
semua nilai tuning adalah konstanta di
[`smc_prompt/config.py`](smc_prompt/config.py) yang dapat diubah di level kode
(API Python). Pengecualiannya hanya **kredensial provider** FX/logam (Phase 6),
yang bersifat rahasia dan karena itu dibaca dari lingkungan:

| Variabel | Dipakai oleh | Wajib? |
|---|---|---|
| `TWELVEDATA_API_KEY` | `--provider twelvedata` | ya, untuk provider ini |
| `OANDA_API_TOKEN` | `--provider oanda` | ya, untuk provider ini |
| `OANDA_ACCOUNT_ID` | `--provider oanda` | tidak (ditemukan otomatis) |
| `SMC_PROMPT_MODE` | `--prompt-mode` | tidak (default `full`; opsi `full`, `compact`, `payload-only`) |

Binance (provider default) tidak memerlukan kredensial sama sekali.

### Kredensial via `.env` (opsional, direkomendasikan)

Alih-alih meng-`export` key di setiap shell baru, taruh kredensial di berkas
`.env`. CLI memuatnya otomatis saat dijalankan.

**Langkah setup:**

```bash
# 1. Salin templat
copy .env.example .env          # Windows cmd
# cp .env.example .env          # macOS / Linux
# Copy-Item .env.example .env   # Windows PowerShell

# 2. Isi nilainya (buka .env di editor)
TWELVEDATA_API_KEY=key-anda-di-sini
# atau untuk MetaTrader 5 Lokal (opsional jika path Wine default & tanpa suffix):
MT5_SYMBOL_SUFFIX=m
# Zona waktu lokal opsional untuk panduan & soft warning Quarterly Theory (default: Asia/Jakarta / WIB):
SMC_LOCAL_TZ=Asia/Jakarta

# 3. Jalankan seperti biasa
smc-prompt XAUUSD --provider twelvedata
# atau via MT5 lokal:
smc-prompt XAUUSD --provider mt5
```

**Urutan prioritas (yang lebih atas menang):**

```
flag CLI  >  environment shell  >  file .env
```

Artinya: variabel yang sudah Anda `export`/`set` di shell **tidak akan ditimpa**
oleh isi `.env`, dan flag `--twelvedata-key` tetap yang paling kuat. Jadi `.env`
aman dipakai sebagai fallback tanpa mengganggu override sesekali.

**Flag terkait:**

| Flag | Kegunaan |
|---|---|
| `--env-file PATH` | Memakai berkas `env` lain, bukan `.env` di direktori kerja. |
| `--no-dotenv` | Mematikan pemuatan `.env` sama sekali (cocok untuk CI/debugging). |

**Catatan penting:**

- `.env` **tidak akan ter-commit** (lihat [`.gitignore`](.gitignore)); templat
  [`.env.example`](.env.example) justru memang di-commit — jangan pernah menaruh key asli di sana.
- Pemuatan `.env` hanya terjadi di entry point CLI, **bukan** di jalur API Python
  ([`smc_prompt/cli.py`](smc_prompt/cli.py) `main()`, bukan `run()`). Ini menjaga
  test suite tetap hermetik dan bebas dari berkas lokal.
- Bila `.env` ada **tetapi** `python-dotenv` tidak terpasang, CLI memunculkan
  `WARN` dan tetap berjalan (exit code `0`) — tidak pernah gagal diam-diam.
- Bila key tetap kosong setelah semua sumber, provider gagal cepat dengan
  `ConfigError` (exit `2`).

Konstanta penting (`smc_prompt/config.py`, termasuk konstanta yang di-re-export dari [`smc_prompt/providers_catalog.py`](smc_prompt/providers_catalog.py) dan [`smc_prompt/formatting.py`](smc_prompt/formatting.py)):

| Konstanta | Default | Keterangan |
|---|---|---|
| `HTF_INTERVAL` | `1d` | Default `--htf-interval` (interval kline Binance untuk HTF). |
| `MTF_INTERVAL` | `1h` | Default `--mtf-interval` (interval kline Binance untuk MTF). |
| `LTF_INTERVAL` | `15m` | Default `--ltf-interval` (interval kline Binance untuk LTF). |
| `DEFAULT_PRESET` | `intraday` | Default preset gaya trading (`1d / 1h / 15m`). |
| `TIMEFRAME_PRESETS` | `dict` | Pemetaan preset gaya trading resmi (`intraday`, `sniper`, `balanced`, `swing`, `scalp`). |
| `DEFAULT_LOCAL_TZ` | `Asia/Jakarta` | Zona waktu lokal default (WIB) untuk panduan & soft warning Quarterly Theory. |
| `ENV_LOCAL_TZ` | `SMC_LOCAL_TZ` | Variabel environment untuk mengubah zona waktu lokal tanpa flag `--tz`. |
| `SMC_OI_CACHE_DIR` | `~/.cache/smc-prompt-cli/oi_snapshots` | Lokasi cache snapshot OI untuk `OI Delta ~4H` pada MEXC/Bitunix. |
| `SMC_DISABLE_OI_CACHE` | *(kosong)* | Isi `1`/`true`/`yes` untuk menonaktifkan cache snapshot OI. |
| `KILLZONE_TAG_WINDOWS` | `(2,5,KZ-LDN), (7,10,KZ-NYO), (10,12,KZ-LC)` | Tabel jam NY (DST-aware) untuk tag Killzone pada FVG intraday. |
| `TIME_PATH` | `/fapi/v1/time` | Endpoint waktu server Binance Futures untuk keputusan candle closed dan `GENERATED_AT_UTC`. |
| `EXCHANGE_INFO_PATH` | `/fapi/v1/exchangeInfo` | Sumber `PRICE_FILTER.tickSize` (presisi harga) dan `status` simbol. |
| `MAX_PRICE_DECIMALS` | `8` | Batas atas desimal harga dari tickSize. |
| `BINANCE_INTERVALS` | `(1m,3m,5m,15m,30m,1h,2h,4h,6h,8h,12h,1d,3d,1w,1M)` | Himpunan interval kline Binance yang valid (dipakai untuk validasi interval). |
| `INTERVAL_LABELS` | `{1d: Daily, 1h: 1H, 4h: 4H, ...}` | Pemetaan interval → label yang dirender pada judul prosa prompt. |
| `DEFAULT_BASE_URLS` | `(https://fapi.binance.com,)` | Daftar host fallback yang dapat di-override. |
| `CRYPTO_FAILOVER_CHAIN` | `("binance", "bitunix", "mexc", "gate")` | Rantai prioritas failover otomatis untuk provider crypto publik (USDT-M Futures). |
| `BITUNIX_HOST` | `https://fapi.bitunix.com` | Host endpoint REST Bitunix Futures default. |
| `MEXC_HOST` | `https://api.mexc.com` | Host endpoint REST MEXC Futures default. |
| `GATE_HOST` | `https://api.gateio.ws` | Host endpoint REST Gate.io Futures default. |
| `DEFAULT_HTF_CANDLES` | `90` | Default `--htf-candles` (jendela kalkulasi HTF). |
| `DEFAULT_MTF_CANDLES` | `186` | Default `--mtf-candles` (jendela kalkulasi MTF). |
| `DEFAULT_LTF_CANDLES` | `192` | Default `--ltf-candles` (jendela kalkulasi LTF). |
| `DEFAULT_HTF_RENDER_CANDLES` | `20` | Jumlah baris candle tail HTF yang dirender ke prompt CSV (hemat token). |
| `DEFAULT_MTF_RENDER_CANDLES` | `30` | Jumlah baris candle tail MTF yang dirender ke prompt CSV (hemat token). |
| `DEFAULT_LTF_RENDER_CANDLES` | `40` | Jumlah baris candle tail LTF yang dirender ke prompt CSV (hemat token). |
| `DEFAULT_SWING_LOOKBACK` | `5` | Default `--swing-lookback`. |
| `DEFAULT_SWING_MERGE_ATR_MULT` | `0.5` | Pemisahan minimum antar swing sejenis (`× ATR(14)`); lebih dekat akan digabung. |
| `DEFAULT_ATR_PERIOD` | `14` | Lookback ATR. |
| `DEFAULT_STRUCTURE_MIN_SWINGS` | `4` | Minimum swing untuk mencoba klasifikasi. |
| `DEFAULT_STRUCTURE_LAST_SWINGS` | `6` | Jumlah swing terakhir untuk klasifikasi. |
| `DEFAULT_SWINGS_TABLE_ROWS` | `12` | Jumlah baris tabel sequence swing yang dirender (swing terakhir). |
| `DEFAULT_EQUAL_LEVELS_ATR_MULT` | `0.1` | Toleransi equal highs/lows (`× ATR(14)`) dan penurunan label EQH/EQL. |
| `DEFAULT_FVG_ATR_MULT` | `0.1` | Ukuran minimum Fair Value Gap (`× ATR(14)`); gap lebih kecil dianggap sub-noise dan dibuang. |
| `DEFAULT_FVG_TABLE_ROWS` | `8` | Jumlah FVG terbaru yang dirender per tabel timeframe (menjadi `fvg_table_rows`). |
| `DEFAULT_OB_TABLE_ROWS` | `5` | Jumlah Order Block aktif terbaru yang dirender per tabel timeframe. |
| `DEFAULT_CONTEXT_BUFFER` | `50` | Candle ekstra yang di-fetch agar swing di tepi kiri tabel tetap terdeteksi. |
| `FETCH_LIMIT_MAX` | `1000` | Batas keras klines Binance. |
| `DEFAULT_REQUEST_TIMEOUT` | `10.0` | Timeout per request (detik). |
| `DEFAULT_RETRY_MAX` | `3` | Jumlah percobaan ulang. |
| `DEFAULT_MT5_TIMEOUT_SECONDS` | `10.0` | Batas tunggu respons default (detik) untuk bridge MetaTrader 5 Lokal (`--provider mt5`). |
| `DEFAULT_OUTPUT_DIR` | `output` | Direktori berkas prompt `.md`. |
| `DEFAULT_DELISTED_ZERO_VOLUME_STREAK` | `3` | Ambang peringatan zero-volume. |
| `DEFAULT_VOLUME_MEAN_PERIOD` | `20` | Lookback rata-rata volume untuk volume relatif (`last / mean(N)`). |
| `DEFAULT_VOLUME_SPIKE_MULT` | `1.5` | Candle ditandai spike volume bila volume relatif `≥` nilai ini. |
| `PROMPT_BYTES_WARN` | `120000` | Ambang peringatan lunak ukuran prompt pasca-render (byte); `None` menonaktifkan. |
| `PROMPT_BYTES_PER_TOKEN` | `4` | Pembagi untuk memperkirakan jumlah token pada peringatan ukuran. |
| `MIN_CANDLES` | `10` | Minimum candle yang diminta. |
| `MIN_SWING_LOOKBACK` | `3` | Minimum window fractal. |

Turunan: `htf_fetch_limit = min(htf_candles + context_buffer, fetch_limit_max)`,
sama untuk MTF dan LTF.

## Struktur Proyek

```
smc_prompt/
├── __init__.py            # konstanta versi paket
├── __main__.py            # memungkinkan `python -m smc_prompt`
├── bitunix_source.py      # data source Bitunix USDT-M Futures publik (fapi.bitunix.com)
├── cli.py                 # entrypoint Click CLI & shell terminal tipis (orkestrasi ke pipeline.py)
├── config.py              # default imutabel, preset trading, serta re-export formatting & providers_catalog
├── csv_source.py          # adapter data candle CSV lokal offline deterministik (--input-csv)
├── data_fetcher.py        # klien REST Binance (klines/ticker/exchangeInfo/time) via ProviderHttp
├── env_loader.py          # pemuat kredensial .env opsional dengan prioritas flag > env > .env
├── errors.py              # hierarki exception (memetakan exit code) + warning non-fatal
├── formatting.py          # primitif pemformatan byte-stable (PriceFormat, tickSize, harga/ATR/volume/timestamp)
├── gate_source.py         # data source Gate.io USDT-M Futures publik (api.gateio.ws)
├── interactive.py         # Terminal Interactive Wizard (-i / tanpa argumen) di balik seam WizardIO & format_cli_command
├── market_acquisition.py  # snapshot pasar multi-timeframe terisolasi & failover chain
├── market_context.py      # pengayaan derivatif (Funding/OI), BTC benchmark, & korelasi Multi-Asset SSMT
├── mexc_source.py         # data source MEXC USDT-M Futures publik (api.mexc.com)
├── models.py              # dataclass / kontrak payload bertipe
├── mt5_source.py          # data source MetaTrader 5 Lokal berbasis file bridge
├── ny_session.py          # kalender sesi NY (DST-aware), Killzone, Silver Bullet, & is_ny_equity_open_chaos
├── oanda_source.py        # data source OANDA v20 (XAU_USD, H4 native, flag `complete`)
├── output.py              # tulis berkas .md + salin clipboard (best-effort)
├── pipeline.py            # deep module orkestrasi pipeline eksekusi (prepare_plan, execute_plan) lintas 3 mode
├── provider_base.py       # scaffolding provider bersama: ProviderHttp, SymbolMetadata, MarketDataSource
├── provider_factory.py    # factory tunggal untuk membangun & mengkloning adapter sumber data pasar
├── providers_catalog.py   # katalog provider pasar: URL host, pemetaan simbol, & pemetaan interval
├── qt_bridge.py           # jembatan JSON dua arah smc_qt_state.v1 (QuarterlyTheory.pine <-> CLI)
├── qt_clock.py            # evaluator waktu, jadwal preset, & status siklus Quarterly Theory (DST-aware)
├── qt_context.py          # ekstraktor konteks harga QT (True Opens, Asia Q1, likuiditas kunci, Guard Waktu QT)
├── quarterly_theory.py    # facade kompatibilitas QT yang mere-ekspor qt_clock, qt_context, & ssmt_detector
├── request.py             # kontrak RunRequest, RunResult, & AcquisitionMode lintas CLI dan Wizard
├── review_renderer.py     # perender laporan review pasca-trade & ekskursi MFE/MAE
├── setup_validator.py     # analisis validasi setup & deteksi front-run (--validate-setup)
├── skill_exporter.py      # render & ekspor template kanonis SKILL.md (--export-skill)
├── ssmt_detector.py       # detektor Sequential SMT (Normal/Hidden) & Cracks lanjutan (PSP/PC/PG/SMT Fill/MSS)
├── structure_analyzer.py  # deteksi swing, dealing range, OB, FVG/IFVG, Turtle Soup, sweep/BOS, regime, ATR
├── template_renderer.py   # pembangun placeholder + render Jinja2 (full, compact, payload-only)
├── trade_plan.py          # domain model TradePlan & kalkulasi metrik ekskursi MFE/MAE
├── twelvedata_source.py   # data source Twelve Data (XAU/USD, 4h native)
└── templates/
    ├── analyst_skill_template.md.j2    # template kanonis SKILL.md (single source of truth)
    ├── prompt_template.j2              # template prompt SMC/ICT v2 (byte-frozen, mode full)
    ├── prompt_template_compact.j2      # template prompt ringkas + conditional regime pruning
    ├── prompt_template_payload_only.j2 # payload data pasar murni untuk SKILL.md
    ├── validate_setup_template.j2      # template validasi setup (full/compact)
    └── validate_setup_payload_only.j2  # payload validasi setup murni untuk SKILL.md

integrations/
├── mt5/
│   └── SmcPromptBridge.mq5    # MQL5 Service bridge file-based untuk MT5 Lokal
├── pinescript/
│   └── QuarterlyTheory.pine   # Indikator Pine Script v6 pane bawah 5-strip + kode fraktal + True Opens (TradingView & PineTS)
└── skill/
    └── smc-analyst/
        └── SKILL.md           # artefak siap pakai hasil render analyst_skill_template.md.j2

docs/
├── DESIGN_SPEC.md         # spesifikasi desain beku
├── agents/                # panduan domain, issue tracker, dan label triase untuk agen AI
├── research/              # catatan riset mendalam berbasis sumber primer
└── adr/
    ├── 0001-crypto-provider-failover-chain.md            # ADR failover chain & multi-exchange
    ├── 0002-binance-first-enrichment-and-optional-context.md # ADR pengayaan derivatif & BTC benchmark
    ├── 0008-quarterly-theory-prompt-context-ifvg-and-ssmt.md # ADR QT prompt context, IFVG, Turtle Soup & Multi-Asset SSMT
    ├── 0009-core-ict-breakers-cisd-mss-ote-and-gaps.md       # ADR Layer A ICT: Breaker/Mitigation/BPR, CISD/MSS, OTE/SD, & NDOG/NWOG/VI
    ├── 0010-bitunix-cfd-internal-web-provider.md             # ADR provider Bitunix CFD (TradFi)
    └── 0011-prompt-token-optimization-and-skill-split.md     # ADR optimasi token prompt (compact/payload-only) & split SKILL.md

GLOSSARY.md                # kamus bahasa ubikuitas domain (Dealing Range, IDM, DOL, MSS, Killzone, SMT)
AGENTS.md                  # indeks aturan & skill agen repositori
pyproject.toml             # metadata paket, dependensi, entry point, extra [dev]
requirements.txt           # daftar dependensi runtime
README.md                  # dokumen ini
```

### Tests

Suite uji berbasis **pytest**, **tanpa jaringan** (fetcher tidak pernah dipanggil
tanpa mock; jalur data memakai sumber CSV offline). Suite mencakup:
`detect_swings` (equal highs + tabrakan ATR), `classify_structure`
(HH/HL, LH/LL, downgrade saat `HL`/`LH` kunci sudah `broken`, mixed/ranging, equal-levels), `select_dealing_range_bounds` & `format_dealing_range_summary`, `fmt_distance`
(sign/magnitudo), `prepare_series` + `InsufficientDataError`, `enforce_alternation`,
`detect_equal_levels` (termasuk penyaringan level `broken` dan validasi sisi harga), `detect_fvg` (bounds/birth_time/filled/sub-noise),
`detect_order_blocks` & penyaringan OB aktif (`unmitigated`/`tapped`), `compute_level_status` (wick sweep vs BOS), pengayaan `market_context` (Funding/OI & BTC benchmark), derivasi
`tickSize → desimal`, skema CSV + parity data source, failover chain multi-exchange, orkestrasi `pipeline` (`tests/test_pipeline.py`), alur `WizardIO` interaktif (`tests/test_interactive.py`), detektor Layer A ICT (Breaker/BPR/CISD/MSS/OTE/NDOG), SSMT lanjutan (Triad, invers, *cracks*), tag Killzone/Silver Bullet pada FVG, Guard Waktu QT (`NY Equity Open Chaos`, `90m Q1`, `Friday Risk`) & tag `[KZ-*]`/`[DEAD-ZONE]` pada sweep QT (`tests/test_quarterly_theory.py`), adapter derivatif fallback + cache snapshot OI, serta jembatan JSON `smc_qt_state.v1` (`tests/test_qt_bridge.py`).

```bash
# Pasang extra dev (pytest) lalu jalankan suite
pip install -e ".[dev]"
pytest
```

Fixture deterministik ada di `tests/fixtures/` (`htf_daily.csv`, `mtf_4h.csv`,
`ltf_hourly.csv`). Regenerasi dengan
`python tests/fixtures/generate_fixtures.py` lalu tinjau diff-nya. Hash golden
yang dipatok adalah
`4433f5ecb3b4442e487b789690cf9d797f904e0ef27f10aacd9f177353ec973d`
(`32348` byte). Bila template atau placeholder berubah, regenerasi berkas
lalu perbarui `GOLDEN_SHA256`/`GOLDEN_BYTES` di
[`tests/conftest.py`](tests/conftest.py) setelah meninjau diff byte-for-byte.

## Klasifikasi Struktur & Dealing Range

`structure_class` adalah perbandingan mekanis murni dari swing terakhir beserta validasi status penembusannya:

- **Bullish** — dua swing high terakhir membentuk Higher High **dan** dua swing
  low terakhir membentuk Higher Low, **serta** Higher Low terakhir belum berstatus `broken` / `pending_break`.
- **Bearish** — dua swing high terakhir membentuk Lower High **dan** dua swing
  low terakhir membentuk Lower Low, **serta** Lower High terakhir belum berstatus `broken` / `pending_break`.
- **Equal Highs/Lows** — dua swing high terakhir **dan** dua swing low terakhir
  masing-masing berada dalam toleransi `0.1 × ATR(14)` (liquidity pool). Ini
  fakta tersendiri, sengaja **tidak** dilebur ke `Ranging/Mixed`.
- **Ranging/Mixed** — selain di atas, kurang dari dua high / dua low, atau ketika *protected swing* terakhir (`HL` pada Bullish / `LH` pada Bearish) sudah tertembus (`broken` / `pending_break`).

**Dealing Range & Equilibrium (EQ 50%):** Setiap timeframe menyertakan baris `Dealing Range (Recent)` yang ditarik dari pasangan swing low dan swing high **aktif** (`status != "broken"`) yang mengapit `current_price`. Jika `recent_low` atau `recent_high` terbaru sudah `broken` atau berada di sisi harga yang salah setelah pergerakan impulsif tajam, `select_dealing_range_bounds()` otomatis melacak mundur ke swing aktif yang mengapit harga (misal `Extreme Low` / `Extreme High`), lalu menghitung titik tengah `EQ (50%)` dan zona valuasi harga (`DISCOUNT` di bawah EQ, `PREMIUM` di atas EQ, atau `AT EQ`).

## Deteksi Swing

N-bar Williams Fractal (default `N = 5`) dengan post-filter deterministik: dua
swing sejenis berurutan yang berjarak kurang dari `0.5 × ATR(14)` digabung,
menyisakan yang lebih ekstrem. Sebuah post-pass O(n) (`enforce_alternation`)
lalu memampatkan setiap rentetan swing sejenis menjadi satu titik paling ekstrem
(max untuk HIGH, min untuk LOW) sehingga dihasilkan skeleton `H/L/H/L` yang
benar-benar bergantian. Tanpa random, tanpa rekursi, tanpa lookahead melebihi
window.

Candle terakhir yang **belum tertutup (half-open) dikecualikan** dari seluruh
perhitungan swing, ATR, klasifikasi, dan tabel. Candle tersebut hanya dipakai
sebagai fallback harga saat ini bila endpoint ticker tidak tersedia (endpoint
ticker adalah sumber utama).

## Fair Value Gap (FVG) Mekanis

FVG dihitung secara **murni mekanis** dari OHLC (tanpa interpretasi), sehingga
masuk lapisan `[FAKTA]`. `detect_fvg(candles, min_gap_atr_mult, *, atr_value)`
memindai seri closed satu kali:

- **Bullish FVG** pada candle `i` bila `low[i] > high[i-2]`; rentang
  `[lower, upper] = [high[i-2], low[i]]`.
- **Bearish FVG** pada candle `i` bila `high[i] < low[i-2]`; rentang
  `[lower, upper] = [high[i], low[i-2]]`.

Setiap FVG menyimpan rentang harga (`lower`/`upper`), arah (`bullish`/`bearish`),
**timestamp lahir** (open time candle ke-3), dan flag `filled`. **Filter
sub-noise:** gap yang lebih sempit dari `fvg_atr_mult × ATR(14)` (default `0.1`)
dibuang.

**Status fill.** Bullish FVG `filled` bila ada candle **closed** setelahnya dengan
`low <= lower`; bearish FVG `filled` bila ada candle setelahnya dengan
`high >= upper`. Mekanis, hanya seri closed, tanpa lookahead melebihi window
3 candle.

`fvg_table_rows` (default `8`) FVG terbaru per timeframe dirender sebagai blok
berpagar di dalam bagian §4 template; literal `NONE` dipakai bila tidak ada gap.
Baris: `<stamp>,<FVG_BULLISH|FVG_BEARISH>,<lower>,<upper>,<filled|unfilled>`.

Pada timeframe intraday (`1m`–`30m`) kolom status dapat diberi akhiran tag sesi NY DST-aware, misalnya `unfilled[KZ-LDN][SB-LDN]`, `unfilled[KZ-NYO]`, atau `unfilled[SB-PM]` (lihat *Tag Sesi pada FVG Intraday* di Fitur Utama).

## Sinyal Turunan ATR & Volume (Phase 5)

Phase 5 menambah fakta **mekanis murni** (lapisan `[FAKTA]`) ke Layer A:

- **Jarak ternormalisasi ATR (#6).** Selain jarak persen/absolut, tiap swing
  kini menyertakan `x{abs_distance / ATR(14):.2f}×ATR` (mis. `x2.85×ATR(14)`).
  Placeholder: `HTF_DIST_TO_HIGH_ATR` / `HTF_DIST_TO_LOW_ATR` (dan ekuivalen
  LTF). **Guard:** bila ATR `None` atau `0`, nilai menjadi literal `n/a`
  (tidak pernah terjadi divide-by-zero).
- **ATR sebagai persentase harga (#6).** Baris ringkas `ATR ≈ 2.93% of price`
  (`{{ATR_PCT_OF_PRICE}}`) dihitung dari `ATR(14) / current_price × 100`,
  `abs`, 2 desimal; jatuh ke `n/a` bila ATR tak tersedia / harga non-positif.
- **Volume relatif & flag spike (#16).** `compute_relative_volume` menghitung
  `last / mean(N)` atas `N = volume_mean_period` (default `20`) candle closed
  terakhir, dikuantisasi 4 desimal untuk byte-stability. Candle ditandai spike
  bila `relative ≥ volume_spike_mult` (default `1.5`). Placeholder:
  `*_VOLUME_RELATIVE` (mis. `x1.05`) dan `*_VOLUME_SPIKE`
  (`yes` / `no` / `unknown`). **Guard:** kurang dari 2 candle → `n/a`; mean nol
  (mis. simbol halt/delisted) → `relative = 0` sehingga tak ada divide-by-zero.

## Guard Ukuran Prompt (Phase 5, #11)

Setelah render, ukuran prompt dihitung dalam **byte UTF-8**:

- Bila melebihi ambang lunak `PROMPT_BYTES_WARN` (default `120000`), sebuah
  `[smc-prompt] WARN: Rendered prompt is <n> bytes (~<t> tokens), above the
  120000-byte warning threshold.` dikirim ke stderr (perkiraan token =
  `bytes / PROMPT_BYTES_PER_TOKEN`, default `4`); exit code tetap `0`.
- Bila flag `--max-prompt-bytes` diberikan dan terlampaui, tool membatalkan
  dengan `ConfigError` (exit code `2`) **sebelum** berkas ditulis.

## Exit Codes

| Kode | Arti |
|---|---|
| 0 | Sukses (peringatan mungkin tetap dikeluarkan). |
| 1 | Error internal tak terduga. |
| 2 | Argumen / konfigurasi tidak valid. |
| 3 | Simbol tidak terdaftar di exchange provider yang dipilih. |
| 4 | Provider API tidak dapat dijangkau setelah retry dan seluruh rantai failover exchange gagal. |
| 5 | Histori closed tidak cukup untuk menghitung struktur. |
| 6 | Gagal menulis berkas prompt `.md` output. |

## Troubleshooting

- **`Clipboard unavailable ... Prompt written to <path>`** — lingkungan headless
  atau `xclip`/`xsel` tidak terpasang. Ini **hanya peringatan** (exit code tetap
  `0`); berkas prompt sudah tertulis di `--output-dir`; tidak ada tindakan
  tambahan yang diperlukan.
- **`Symbol '<SYM>' is not listed ...` (exit 3)** — periksa ejaan
  simbol; gunakan format seperti `BTCUSDT` (base + quote, tanpa pemisah).
- **`Crypto exchange API unreachable ...` (exit 4)** — masalah jaringan atau host
  terblokir (mis. DNS block ISP lokal / Internet Baik). Secara default, CLI otomatis
  mencoba exchange cadangan (**Binance ➔ Bitunix ➔ MEXC ➔ Gate.io**). Bila seluruh
  rantai tetap gagal atau Anda mengaktifkan `--no-fallback`, periksa koneksi jaringan Anda
  atau gunakan `--base-url`.
- **`Not enough closed <tf> history ...` (exit 5)** — histori closed tidak
  mencukupi. Gunakan simbol dengan histori cukup, atau (mode offline) berkas CSV
  dengan lebih banyak baris.
- **`Offline CSV ...` (exit 2)** — berkas CSV tidak ditemukan, kolom wajib
  hilang, isi kosong, atau ada timestamp/angka yang tidak valid. Periksa header
  `open_time,open,high,low,close,volume` dan format nilainya (lihat "Mode Offline").
- **`--htf-file / --mtf-file / --ltf-file require --input-csv ...` (exit 2)** —
  flag berkas per-timeframe butuh `--input-csv` agar mode offline aktif secara
  eksplisit.
- **`... must be three DISTINCT intervals ...` (exit 2)** — `--htf-interval`,
  `--mtf-interval`, dan `--ltf-interval` tidak boleh sama; ketiganya harus
  berbeda agar tiap tier memetakan ke seri sendiri.
- **`Rendered prompt is <n> bytes, exceeding --max-prompt-bytes ...` (exit 2)** —
  prompt melebihi batas keras. Turunkan
  `--htf-candles`/`--mtf-candles`/`--ltf-candles` atau naikkan
  `--max-prompt-bytes`. Bila hanya peringatan lunak yang muncul (tanpa
  `--max-prompt-bytes`), prompt tetap ditulis (exit `0`).
- **Argumen ditolak (exit 2)** — pastikan `--swing-lookback` ganjil `>= 3` dan
  `--htf-candles`/`--mtf-candles`/`--ltf-candles` `>= 10`.
- **Karakter non-ASCII pada Windows** — CLI memaksa stream stdout/stderr ke
  UTF-8 secara otomatis; tidak perlu konfigurasi manual.
- **`Symbol <SYM> has exchange status '<status>' (not TRADING)` (peringatan)** —
  simbol terdaftar tetapi pasar sedang tidak trading (mis. `BREAK`). Prompt
  tetap dihasilkan dari data historis; ini hanya peringatan (exit code `0`).
- **`Ticker price rejected ... Using last closed <tf> candle close ...` (peringatan)** —
  harga ticker non-positif atau di luar rentang wajar; tool memakai close candle
  closed terakhir. Hanya peringatan (exit code `0`).
- **`Binance server time unavailable ... falling back to the host clock` (peringatan)** —
  endpoint waktu server tidak dapat dijangkau; tool memakai jam host untuk
  keputusan candle closed dan `GENERATED_AT_UTC`. Hanya peringatan (exit code `0`).

## Catatan dan Batasan Diketahui

- **Peringatan sanity referensi (non-fatal).** Bila `structure_class` Bullish
  tetapi swing low terdekat sudah berada **di atas** harga saat ini (level
  rusak), atau Bearish tetapi swing high terdekat sudah **di bawah** harga,
  `reference_sanity_warnings` mengeluarkan baris `[smc-prompt] WARN:` ke stderr.
  Prompt tetap dirender dengan fakta mentah; exit code tetap `0`.
- **Presisi harga diturunkan dari tick size simbol** (`PRICE_FILTER.tickSize`
  dari `exchangeInfo`): jumlah desimal mengikuti tickSize (mis.
  `0.01000000` → 2 dp, `0.00000100` → 6 dp, `1.00000000` → 0 dp), dibatasi 8 dp.
  Bila tick tidak tersedia/tidak dapat diparse, fallback ke aturan berbasis
  magnitudo: `>= 1000` → 2 desimal, `>= 1` → 4 desimal, `< 1` → 8 desimal.
  Kedua jalur deterministik; untuk sampel BTCUSDT beku keduanya identik.
- **Waktu closure memakai jam server Binance** (`GET /fapi/v1/time`), bukan jam
  host, sehingga jam host yang miring tidak mengklasifikasi candle terakhir
  secara keliru. Bila server time tidak tersedia, jam host dipakai dengan
  peringatan `[smc-prompt] WARN:` dan exit code tetap `0`.
- **Peringatan status simbol non-fatal.** Bila `status` simbol dari
  `exchangeInfo` bukan `TRADING` (mis. `BREAK`/`HALT`), sebuah
  `[smc-prompt] WARN:` dikirim ke stderr. Prompt tetap dirender dengan fakta
  mentah; exit code tetap `0`.
- **Peringatan harga saat ini (sanity).** Harga ticker yang non-positif atau
  berada di luar rentang `[low, high]` candle closed LTF terakhir ± 1×ATR
  ditolak dan diganti dengan close candle closed terakhir, disertai
  `[smc-prompt] WARN:`. Prompt tetap dirender; exit code tetap `0`.
- **`half = (N-1)/2` bar closed terbaru tidak pernah bisa menjadi swing**,
  sehingga swing yang dilaporkan bisa tertinggal beberapa bar. Ini melekat pada
  metode fractal.
- **Heuristik zero-volume untuk simbol delisted hanyalah peringatan** (exit 0).
  Pasangan bervolume rendah namun tetap tradable dapat memicu peringatan palsu.
- Semua timestamp adalah **UTC**.
- Prompt tidak disanitasi terhadap prompt-injection, tetapi seluruh konten yang
  disuntikkan adalah data numerik/simbol yang dikendalikan oleh alat ini.

---

## Lisensi

Dirilis di bawah **MIT License**.
