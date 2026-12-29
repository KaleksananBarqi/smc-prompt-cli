# Panduan Provider Data & MetaTrader 5 Lokal (`--provider mt5`)

Dokumen ini merinci 8 provider data yang didukung `smc-prompt`, mekanisme *Crypto Failover Chain*, pemetaan simbol/interval, serta panduan setup lengkap **MetaTrader 5 Lokal**. Untuk ringkasan cepat, lihat [`README.md`](../../README.md).

## Perbandingan 8 Provider Data

| Provider | `--provider` | Instrumen | Pasar / Kontrak | 4h Native | Volume | Kredensial |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Binance Futures | `binance` *(default)* | Kripto | USDT-M Perpetual | Ya | Ya | Tidak perlu (publik) |
| Bitunix Futures | `bitunix` | Kripto | USDT-M Perpetual | Ya | Ya | Tidak perlu (publik) |
| Bitunix CFD (TradFi) | `bitunix-cfd` | FX, logam, indeks, komoditas | CFD/TradFi | Ya | Tidak (OHLC-only) | Tidak perlu (web publik) |
| MEXC Futures | `mexc` | Kripto | USDT-M Perpetual | Ya | Ya | Tidak perlu (publik) |
| Gate.io Futures | `gate` | Kripto | USDT-M Perpetual | Ya | Ya | Tidak perlu (publik) |
| Twelve Data | `twelvedata` | FX & logam (`XAU/USD`) | Spot OTC | Ya | Tidak (`0`) | API key gratis |
| OANDA v20 | `oanda` | FX & logam (`XAU_USD`) | Spot CFD/OTC | Ya | Tick count → dinolkan | Token (akun practice gratis) |
| MetaTrader 5 Lokal | `mt5` | Semua simbol broker MT5 | Broker MT5 aktif (100% identik chart) | Ya (`D1/H4/H1/M15`) | Ya (`real_volume` / `tick_volume`) | Tanpa API key (pakai Service `SmcPromptBridge`) |

Seluruh provider menyajikan interval `1d`, `4h`, `1h`, dan `15m` secara **native**, sehingga semua preset gaya trading dipetakan 1:1 tanpa resample buatan.

## Ketahanan Jaringan Kripto: Failover Chain & Host Fallback

### 1. Crypto Failover Chain (Antar-Exchange Publik)

Saat menarik data kripto, kegagalan jaringan (`NetworkError`, timeout, DNS block / TrustPositif, HTTP 451 geo-block, HTTP 403) otomatis memicu perpindahan berurutan:

```text
Binance Futures ➔ Bitunix Futures ➔ MEXC Futures ➔ Gate.io Futures
```

- **Clean Cutover (Atomik):** Bila gagal di tengah proses, seluruh data ditarik ulang utuh dari bursa berikutnya. Candle antar-bursa tidak pernah dicampur.
- **Pemicu Terbatas:** Hanya `NetworkError` yang memicu failover. Salah ketik simbol (`SymbolNotFoundError`) atau konfigurasi (`ConfigError`) langsung *fail-fast*.
- **Interval Skipping:** Bila bursa cadangan tidak mendukung interval tertentu (mis. `2h` tidak didukung MEXC), CLI melewati bursa tersebut dengan peringatan dan lanjut ke Gate.io. Jika `--provider mexc --htf-interval 2h` diminta eksplisit, CLI *fail-fast* (exit `2`).
- **Strict Provider Mode (`--no-fallback`):** Menonaktifkan failover otomatis agar hanya mengeksekusi bursa yang diminta.
- **Host Fallback Internal Binance:** Mencoba `--base-url` (bila ada) lalu `https://fapi.binance.com` (`DEFAULT_BASE_URLS` di [`smc_prompt/providers_catalog.py`](../../smc_prompt/providers_catalog.py)).

### 2. Pemetaan Simbol & Dukungan Interval Kripto

Input standar seperti `BTCUSDT` atau `ethusdt` otomatis dinormalisasi (`BTC_USDT` untuk MEXC & Gate.io):

- **Binance:** `1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d, 3d, 1w, 1M`
- **Bitunix:** `1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d, 1w`
- **MEXC:** `1m, 5m, 15m, 30m, 1h, 4h, 8h, 1d, 1w, 1M`
- **Gate.io:** `1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d, 7d, 1w, 30d`

### 3. Pengayaan Derivatif & Cache OI Lokal

Untuk pasangan kripto, `DERIVATIVES_CONTEXT` menarik *Funding Rate*, *Open Interest*, `OI Delta 4H`, *Spot-Perp Basis*, *Taker Buy/Sell Ratio*, dan *Top Trader L/S Ratio* (prioritas Binance dengan fallback anggun, semua *fail-open*):
- **Binance & Gate.io:** `OI Delta 4H` dari histori OI resmi.
- **MEXC & Bitunix:** dihitung dari cache snapshot lokal (`~/.cache/smc-prompt-cli/oi_snapshots/`, jendela pembanding 3,0–5,5 jam). Run pertama tidak mengarang delta. Atur lokasi via `SMC_OI_CACHE_DIR` atau matikan via `SMC_DISABLE_OI_CACHE=1`.

## Instrumen FX, Logam & Indeks (XAUUSD, EURUSD, NAS100)

### Kenapa XAUUSD Tidak Bisa dari Binance (dan Jangan Pakai XAUT/PAXG)

Bursa kripto tidak melisting spot gold/forex. Jangan memakai `XAUTUSDT`/`PAXGUSDT` sebagai pengganti XAU/USD karena:
- Terdapat premium/diskon persisten terhadap spot gold.
- Mikrostruktur orderbook tipis menciptakan swing dan FVG hantu.
- Sesi berbeda (kripto 24/7 vs gold tutup akhir pekan) sehingga boundary `1d` bergeser.

### Contoh Bitunix CFD (`--provider bitunix-cfd`, Tanpa API Key)

Feed OHLC publik internal web Bitunix dengan injeksi spread `Bid/Ask` live, anchor `00:00 UTC`, dan `OHLC-only`:

```bash
smc-prompt EURUSD --provider bitunix-cfd --preset intraday
smc-prompt XAUUSD --provider bitunix-cfd --preset balanced

# Triad otomatis (EURUSD vs GBPUSD + USDCHF invers; tanpa DXY)
smc-prompt EURUSD --provider bitunix-cfd --smt-triad

# Manual invers per-pair dengan prefiks '!'
smc-prompt EURUSD --provider bitunix-cfd --smt-pair GBPUSD,!USDCHF

# Alias indeks & komoditas otomatis terpetakan (NAS100USD, US500USD, USOILUSD)
smc-prompt NAS100USD --provider bitunix-cfd --preset intraday --smt-triad
smc-prompt US500 --provider bitunix-cfd --preset intraday
smc-prompt USOIL --provider bitunix-cfd --preset intraday
```

### Contoh Twelve Data & OANDA

```bash
# Twelve Data (API key gratis di https://twelvedata.com)
export TWELVEDATA_API_KEY=xxxxx
smc-prompt XAUUSD --provider twelvedata

# OANDA v20 (akun practice gratis)
export OANDA_API_TOKEN=xxxxx
smc-prompt XAUUSD --provider oanda --oanda-env practice
smc-prompt XAUUSD --provider oanda --oanda-env live --oanda-token "$LIVE_TOKEN"
```

Pemetaan simbol & interval: `XAUUSD` → `XAU/USD` (Twelve Data) / `XAU_USD` (OANDA); `1d`/`4h`/`1h` → `1day`/`4h`/`1h` (Twelve Data) atau `D`/`H4`/`H1` (OANDA).

**Catatan perilaku FX OTC (Twelve Data & OANDA):**
- Fakta volume dinonaktifkan (`volume_available=False` → dirender `n/a` / `unknown`) agar nilai `0` atau tick count tidak salah dilabeli sebagai volume transaksi, sekaligus mencegah peringatan palsu "delisted".
- Presisi harga memakai konvensi 2 dp logam (Twelve Data) atau `displayPrecision` venue (OANDA, biasanya 3 dp untuk `XAU_USD`).
- Khusus OANDA, flag `complete` dari venue dipakai langsung untuk menentukan candle closed.

## MetaTrader 5 Lokal (`--provider mt5`)

Dengan `--provider mt5`, `smc-prompt` menarik OHLCV dan harga **Bid** terkini langsung dari terminal MetaTrader 5 di komputer Anda sehingga struktur swing, FVG, OB, dan wick **100% cocok dengan chart broker Anda**.

### Cara Kerja (File-Based Bridge)

Integrasi memakai MQL5 Service ringan ([`integrations/mt5/SmcPromptBridge.mq5`](../../integrations/mt5/SmcPromptBridge.mq5)) yang bertukar JSON atomik di `MQL5/Files/smc_bridge/` (`req_<id>.json` ↔ `res_<id>.json`) — nol dependensi tambahan di Wine/Windows dan tanpa izin DLL/socket eksternal.

### Setup Sekali Saja

1. **Salin file Service ke folder `MQL5/Services/`:**
   - *Linux (Wine portable default):*
     ```bash
     cp integrations/mt5/SmcPromptBridge.mq5 \
       "$HOME/.wine/drive_c/Program Files/MetaTrader 5/MQL5/Services/SmcPromptBridge.mq5"
     ```
   - *Windows Native:* Di MT5 buka `File` → `Open Data Folder` → `MQL5/Services/` lalu salin `SmcPromptBridge.mq5`.
2. **Compile di MetaEditor (`F4`):** Buka `Services/SmcPromptBridge.mq5` lalu tekan **`F7` (Compile)** hingga `0 errors, 0 warnings` (menghasilkan `SmcPromptBridge.ex5`).
   - *Opsional via terminal Linux/Wine:*
     ```bash
     wine "$HOME/.wine/drive_c/Program Files/MetaTrader 5/MetaEditor64.exe" \
       /compile:"C:\Program Files\MetaTrader 5\MQL5\Services\SmcPromptBridge.mq5" /log
     ```
3. **Jalankan Service di MT5:** Buka **Navigator** (`Ctrl+N`) → perluas **Services** (klik kanan → *Refresh* bila belum muncul) → klik kanan **`SmcPromptBridge`** → **Start**. Pastikan tab *Experts/Journal* menampilkan `SmcPromptBridge aktif di MQL5\Files\smc_bridge`.

### Konfigurasi `.env` & Contoh Pemakaian MT5

```env
# Opsional — kosongkan jika memakai path Wine default:
# ~/.wine/drive_c/Program Files/MetaTrader 5/MQL5/Files
MT5_FILES_DIR=

# Opsional — suffix simbol broker (CASE-SENSITIVE! mis. 'm' untuk EURUSDm)
MT5_SYMBOL_SUFFIX=

# Opsional — timeout tunggu respons MT5 dalam detik (default: 10)
MT5_TIMEOUT_SECONDS=10
```

Urutan resolusi simbol: **exact match** (case-sensitive) terlebih dahulu, lalu `<SYMBOL><SUFFIX>`.

```bash
smc-prompt XAUUSD --provider mt5
smc-prompt EURUSD --provider mt5 --preset sniper --mt5-symbol-suffix m
smc-prompt XAUUSD --provider mt5 --validate-setup --unfilled --entry 2645.50 --tp 2668.00 --sl 2639.00
smc-prompt GBPUSD --provider mt5 --candles-only --review-interval 1h --review-candles 30
smc-prompt XAUUSD --provider mt5 --mt5-files-dir "/path/ke/MT5/MQL5/Files" --mt5-timeout 15
```

### Perilaku Khusus MT5

- **Fail-Fast (Tanpa Auto-Failover):** Jika MT5 tutup atau Service belum berjalan, CLI langsung berhenti dengan error yang jelas — tidak pernah diam-diam pindah ke Twelve Data/OANDA.
- **Konversi Waktu Server → UTC:** Bridge menghitung offset `TimeTradeServer() - TimeGMT()` (dibulatkan ke kelipatan 15 menit) dan mengambil `D1`/`H4` secara native tanpa re-aggregate.
- **Harga Bid, Spread & Profil Biaya FX/CFD:** `current_price` memakai **Bid** agar cocok 1:1 dengan candle MT5. Kuotasi `Bid`/`Ask`/`Spread` aktual dan catatan `tick_volume` disuntikkan ke `MARKET_EXECUTION_NOTE_LINE` (pada mode analisis & validasi). Model biaya otomatis memakai **FX/CFD** (spread + komisi ECN).

### Troubleshooting MT5 Lokal

| Pesan Error | Penyebab | Solusi |
| :--- | :--- | :--- |
| `Direktori MQL5/Files MT5 tidak ditemukan` | Path MT5 tidak di lokasi Wine default (Lutris/Bottles/Windows). | Set `MT5_FILES_DIR` di `.env` atau `--mt5-files-dir`. |
| `Bridge MetaTrader 5 belum aktif` / `Heartbeat kedaluwarsa` | Terminal MT5 tutup atau Service belum dijalankan. | Buka MT5 → Navigator (`Ctrl+N`) → `Services` → klik kanan `SmcPromptBridge` → **Start**. |
| `Simbol '<SYM>' tidak ditemukan di MetaTrader 5` | Broker memakai nama/suffix khusus (`EURUSDm`, `GOLD`, `XAUUSD.pro`). | Cek nama persis di Market Watch (`Ctrl+M`) atau set `MT5_SYMBOL_SUFFIX`. |
| `Timeout (10s) menunggu respons MetaTrader 5` | Simbol baru pertama dibuka sehingga MT5 sedang mengunduh history. | Pastikan koneksi broker MT5 aktif, naikkan `--mt5-timeout 20`, atau buka chart simbol sebentar. |
