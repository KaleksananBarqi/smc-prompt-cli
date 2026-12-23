# ADR-0010: Provider Bitunix CFD / TradFi (`--provider bitunix-cfd`)

Menambahkan provider `bitunix-cfd` (`Bitunix CFD (TradFi)`) yang terpisah dari `bitunix` (Futures USDT-M) untuk menarik data candlestick OHLC Forex & Logam Mulia langsung dari endpoint publik internal web Bitunix tanpa API key, token OANDA, maupun bridge MT5 lokal.

## Status
Accepted

## Konteks
1. Adapter `bitunix` (`smc_prompt/bitunix_source.py`) terhubung ke `https://fapi.bitunix.com/api/v1/futures/...` yang hanya menyediakan kontrak perpetual kripto (816 pair USDT-M tanpa `EURUSD`, `GBPUSD`, `XAUUSD`).
2. Dokumentasi resmi Bitunix OpenAPI belum membuka modul CFD/TradFi, namun endpoint publik internal web trading Bitunix dapat diakses langsung tanpa autentikasi:
   `GET https://api.bitunix.com/b/cfd-kline/api/protected/v1/agg/realtime?end=0&interval=15min&limit=100&symbol=EURUSD&price_type=bid`.
3. Pengujian empiris Fase 0 (`2026-12-23`) menemukan beberapa perilaku API yang berbeda tajam dari `fapi.bitunix.com`:
   - Token interval khusus (`1h -> 60min`, `1d -> 1day`, `1w -> 1week`, `1M -> 1month`; `1M` tanpa pemetaan dianggap 1 menit oleh server).
   - HTTP 200 dengan `"code": "0"` tetap dapat membawa error parameter (`"msg": "invalid parameters..."`, `"data": []`).
   - Baris hanya berisi 5 elemen `[ts_detik, open, high, low, close]` tanpa volume, kronologis (*oldest-first*), dengan elemen terakhir berupa forming candle.
   - Server memotong trailing zero pada angka desimal (`"1.068"`, `"3593.7"`).
   - Parameter `end` bersifat eksklusif (`< end`) dan hanya `price_type=bid|ask` yang valid.
   - Indeks/komoditas standar seperti `DXY`, `SPX500`, `NASDAQ100` mengembalikan `code="1", symbol not enabled` pada nama standar.

## Keputusan
1. **Provider Terpisah & Di Luar `CRYPTO_FAILOVER_CHAIN`:**
   - Daftarkan sebagai `PROVIDER_BITUNIX_CFD = "bitunix-cfd"` (label `"Bitunix CFD (TradFi)"`).
   - Tidak dimasukkan ke `CRYPTO_FAILOVER_CHAIN` agar otomatis memakai profil biaya FX/CFD (`IS_FX_CFD_COST_MODEL = True`), `volume_available = False`, jadwal pasar TradFi/Forex di `qt_clock.py`, serta tidak memicu failover kripto.
2. **Kebijakan OHLC-Only & `price_type="bid"` + Spread Live:**
   - Candle utama ditarik dengan `price_type="bid"` agar level swing low / SL tidak bergeser oleh spread ask.
   - `fetch_current_price()` menarik 1 candle `1min` terbaru untuk `bid` (wajib) dan `ask` (best-effort, fail-open), menghitung spread live (`ask - bid`), dan menyuntikkannya ke `execution_context_note` bersama catatan OHLC-only.
3. **Validasi Envelope Ganda & Derivasi `tick_size` Anti-Truncation:**
   - `_request()` mewajibkan `str(code) == "0"` **dan** `str(msg).upper() == "SUCCESS"`.
   - `code == "1"` atau `"symbol not enabled"` dipetakan ke `SymbolNotFoundError`.
   - `validate_symbol()` memindai sampel 20 candle `15min` di seluruh kolom `O/H/L/C` untuk menurunkan `tick_size` yang tidak terdistorsi pemotongan trailing zero.
4. **Fail-Open SMT/Triad Peer, Prefiks Invers Per-Peer & Triad Default `EURUSD`/`GBPUSD`:**
   - `--smt-pair` mendukung prefiks `!` untuk invers per-peer (contoh: `--smt-pair GBPUSD,!USDCHF`) sehingga peer korelasi positif tidak ikut terbalik oleh `--smt-inverse` global.
   - Khusus `PROVIDER_BITUNIX_CFD`, triad default `EURUSD` adalah `("GBPUSD", "!USDCHF")` dan `GBPUSD` adalah `("EURUSD", "!USDCHF")` agar `--smt-triad` berjalan penuh 2/2 tanpa `DXY`. Untuk `XAUUSD`, triad tetap `("XAGUSD", "DXY")` (fail-open ke `XAGUSD`).
   - Di `fetch_smt_correlation_context()`, bila peer `DXY` diminta eksplisit dan tidak aktif di Bitunix CFD, CLI memancarkan warning non-fatal dengan saran `--smt-pair GBPUSD,!USDCHF` (atau `EURUSD,!USDCHF` untuk `GBPUSD`).
5. **Peta Alias 70 `apiSymbol` (Indeks & Komoditas) & Format `execution_context_note`:**
   - Verifikasi Fase 0 `trawangan` (`2026-12-23`) mengonfirmasi 70 `apiSymbol` aktif pada Bitunix CFD, termasuk indeks dan komoditas dengan suffix mata uang kuotasi (`US30USD`, `US500USD`, `NAS100USD`, `GER40EUR`, `UK100GBP`, `USOILUSD`, `UKOILUSD`, dll.). `PROVIDER_SYMBOLS[PROVIDER_BITUNIX_CFD]` memetakan alias umum non-suffixed (`US100`/`NAS100`, `SPX500`/`US500`, `US30`, `USOIL`, `UKOIL`, `GER40`, `UK100`, dll.), serta `_DEFAULT_SMT_PAIRS`/`_DEFAULT_SMT_TRIADS` mengenali `NAS100USD`, `US500USD`, dan `US30USD`.
   - `execution_context_note` menyertakan ekuivalen `(~X.X pips)` untuk pair Forex (4/5 desimal dan JPY 2/3 desimal) atau `(satuan harga)` untuk logam/indeks/komoditas, plus catatan `candle 1d/1w berpatokan 00:00 UTC` dan `feed OHLC-only tanpa volume (abaikan syarat Volume Spike)`.

## Konsekuensi & Risiko
- **Positif:** Akses cepat dan gratis ke 70 `apiSymbol` (Forex, Logam Mulia, Indeks & Komoditas bersuffix kuotasi seperti `NAS100USD`, `US500USD`, `US30USD`, `USOILUSD`) lengkap dengan spread Bid/Ask live (dalam pips atau satuan harga) tanpa kredensial atau MT5 lokal.
- **Risiko *Undocumented Web Endpoint*:** Endpoint internal `/b/cfd-kline/api/protected/v1/agg/realtime` dapat berubah atau dibatasi WAF/auth sewaktu-waktu tanpa pemberitahuan. Untuk mitigasinya, error HTTP `401`/`403`/`429` maupun respons envelope tak dikenal otomatis menyertakan saran fallback `--provider oanda` atau `--provider mt5`.
- **Keterbatasan Volume & `DXY`:** Feed tidak menyertakan volume (`volume=0`, `volume_available=False`), candle `1d`/`1w` berpatokan `00:00 UTC` (bukan `17:00 NY`), dan `DXY` standar tidak tersedia (triad `EURUSD`/`GBPUSD` otomatis memakai `!USDCHF`).
