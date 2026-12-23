# Plan Implementasi: Provider Bitunix CFD / TradFi (`--provider bitunix-cfd`)

**Tanggal:** 2026-12-23  
**Status:** Siap Eksekusi (Fase 0 Terverifikasi Live)  
**Domain Docs Terkait:** `GLOSSARY.md`, `docs/adr/0001-crypto-provider-failover-chain.md`, `docs/adr/0007-mt5-local-provider-and-tick-volume-context.md`, `docs/plans/2026-12-22-mt5-forex-ssmt-prompt-optimization.md`

---

## Ringkasan Masalah & Tujuan

Saat ini `smc-prompt-cli` sudah memiliki provider `bitunix` (`smc_prompt/bitunix_source.py`), namun adapter tersebut terhubung ke OpenAPI resmi **Bitunix Futures (USDT-M)** di `https://fapi.bitunix.com/api/v1/futures/...` yang hanya berisi kontrak perpetual kripto (816 pair, tanpa Forex/Logam CFD seperti `EURUSD`, `GBPUSD`, `XAUUSD`).

Sementara dokumentasi resmi Bitunix OpenAPI belum membuka modul CFD/TradFi, endpoint publik internal web trading Bitunix telah terverifikasi dapat diakses langsung tanpa login, cookie, atau API key:

```text
GET https://api.bitunix.com/b/cfd-kline/api/protected/v1/agg/realtime
    ?end=0&interval=15min&limit=100&symbol=EURUSD&price_type=bid
```

**Tujuan:** Menambahkan provider baru **`bitunix-cfd`** (`--provider bitunix-cfd`) yang mematuhi kontrak `MarketDataSource` di `smc-prompt-cli`, sehingga analisa Forex & Logam Mulia dapat memakai feed harga langsung dari Bitunix CFD tanpa memerlukan API key, token OANDA, maupun jembatan MT5 lokal.

---

## Hasil Verifikasi Fase 0 (Empiris Live — 2026-12-23)

Seluruh edge case kritis telah diuji langsung ke `api.bitunix.com`. Agen implementasi **wajib** mengikuti kontrak empiris berikut (terdapat beberapa jebakan API yang berbeda dari `fapi.bitunix.com`):

### 1. Pemetaan Token Interval (`BITUNIX_CFD_INTERVAL_MAP`) — TERKUNCI
> **JEBAKAN KRITIS:**
> - `1h` dan `1hour` **ditolak** (`invalid parameters`); untuk 1 jam **wajib pakai `60min`**.
> - `1M` di server dianggap **1 menit (delta 60 detik)**, bukan 1 bulan; untuk 1 bulan **wajib pakai `1month`**.
> - `1d`/`1D` dan `1w`/`1W` **ditolak**; wajib `1day` dan `1week`.
> - `3d` dan `2d` tidak didukung server.

```python
BITUNIX_CFD_INTERVAL_MAP: dict[str, str] = {
    "1m": "1min",
    "3m": "3min",
    "5m": "5min",
    "15m": "15min",
    "30m": "30min",
    "1h": "60min",
    "2h": "2h",
    "4h": "4h",
    "6h": "6h",
    "8h": "8h",
    "12h": "12h",
    "1d": "1day",
    "1w": "1week",
    "1M": "1month",
}
```

### 2. Kontrak Envelope & Error — TERKUNCI
> **JEBAKAN KRITIS:** Untuk parameter tidak valid (mis. `interval=1h` atau `price_type=mid`), server tetap mengembalikan **HTTP 200 dengan `"code": "0"`** tetapi `"msg": "invalid parameters..."` dan `"data": []`.
> Jadi validasi respons **TIDAK boleh hanya mengecek `code == "0"`** — wajib cek **keduanya**: `str(code) == "0"` **DAN** `str(msg).upper() == "SUCCESS"`.

| Kasus | HTTP | `code` | `msg` | `data` | Mapping Exception |
|---|---|---|---|---|---|
| Sukses | `200` | `"0"` | `"SUCCESS"` | `list[list[str]]` | Normal |
| Simbol tidak ditemukan / salah format (mis. `INVALIDPAIR`, `BTCUSDT`, `EUR/USD`) | `200` | `"1"` | `"invalid parameters, symbol not enabled"` | `[]` | `SymbolNotFoundError` |
| Parameter salah (`interval`, `price_type`) | `200` | `"0"` | `"invalid parameters"` / `"invalid parameters:price_type"` | `[]` | `NetworkError` / `ConfigError` |
| Auth / WAF / Rate-limit (antisipasi perubahan di masa depan) | `401`/`403`/`429` | — | — | — | `NetworkError` + saran fallback `--provider oanda` / `--provider mt5` |

### 3. `price_type` & Live Spread — TERKUNCI
- Hanya **`bid`** dan **`ask`** yang valid (`mid` dan `last` ditolak).
- Tes live `EURUSD`: `bid` close `1.06830`, `ask` close `1.06839` → spread aktual **`0.00009` (0.9 pips)**, identik dengan UI Bitunix CFD.
- **Default candle:** gunakan **`bid`** (standar chart Forex/SMC) agar level swing low/SL tidak bergeser oleh spread ask. Saat `fetch_current_price()`, ambil 1 candle terbaru dari `bid` dan `ask` untuk menghitung spread aktual (`ask - bid`) dan menyuntikkannya ke `execution_context_note`.

### 4. Format Baris, Timestamp, & Forming Candle — TERKUNCI
- Format setiap baris: `[timestamp_detik_str, open_str, high_str, low_str, close_str]` (5 kolom, **tanpa volume**).
- Urutan respons: **kronologis (*oldest-first*)**.
- Timestamp adalah **open time (UTC dalam detik)**, bukan milidetik.
  - Candle `1day` dibuka pada **`00:00:00 UTC`**.
  - Candle `1week` dibuka pada Senin **`00:00:00 UTC`**.
- **Elemen terakhir adalah forming candle (belum close)**: terbukti saat `07:13:17 UTC`, candle terakhir `1min` bertimestamp `07:13:00 UTC` dan `15min` bertimestamp `07:00:00 UTC`. Gunakan `is_closed = self._now() >= (open_time + delta)`.

### 5. Pagination (`end`) & Batas `limit` — TERKUNCI
- `limit=500`, `1000`, dan `1500` semuanya mengembalikan jumlah penuh dalam 1 request (`_BITUNIX_CFD_PAGE_LIMIT = 1000` aman & konservatif).
- `end=0` mengambil candle terbaru hingga saat ini.
- `end=<oldest_ts>` bersifat **exclusive** (`< end`): terbukti `oldest_ts` tidak ikut muncul di halaman berikutnya (hasil identik dengan `end=oldest_ts - 1`). Tetap terapkan deduplikasi berdasarkan `open_time` dan guard anti-loop (`new_oldest >= prev_oldest`).

### 6. Simbol, Case Sensitivity, & Presisi (`tick_size`) — TERKUNCI
- **Case-insensitive** di server (`eurusd` == `EURUSD`), namun tanda `/` ditolak (`EUR/USD` → `symbol not enabled`). Normalisasi di `provider_symbol()` wajib hapus `/` dan `_` lalu `.upper()`.
- **Server memotong trailing zero** pada angka desimal:
  - `EURUSD`, `GBPUSD`, `USDCAD`: `min_dec=4`, `max_dec=5` → `tick_size = 0.00001`
  - `AUDUSD`, `USDCHF`: `min_dec=3`, `max_dec=5` → `tick_size = 0.00001`
  - `USDJPY`: `min_dec=2`, `max_dec=3` → `tick_size = 0.001`
  - `XAUUSD`: `min_dec=1`, `max_dec=2` → `tick_size = 0.01`
  - `XAGUSD`: `min_dec=1`, `max_dec=3` → `tick_size = 0.001`
  - Maka `validate_symbol()` **wajib** mengambil sampel `limit=20` candle (mis. `15min`) dan memindai `max_decimals` di seluruh nilai `O/H/L/C` (jangan pernah hanya melihat 1 harga close).
- **Ketersediaan simbol & SMT/Triad:**
  - **Tersedia & terverifikasi:** `EURUSD`, `GBPUSD`, `AUDUSD`, `NZDUSD`, `USDJPY`, `USDCHF`, `USDCAD`, `XAUUSD`, `XAGUSD`.
  - **Tidak aktif pada nama standar (`code=1, symbol not enabled`):** `DXY`, `USDX`, `USDOLLAR`, `SPX500`, `US500`, `NASDAQ100`, `US100`, `NAS100`, `US30`, `UKOIL`, `USOIL`, `GER40`, `UK100` (indeks/komoditas kemungkinan memakai kode internal berbeda di backend Bitunix).
  - **Implikasi SMT/Triad:** untuk `EURUSD --smt-triad`, peer `GBPUSD` akan sukses sedangkan `DXY` akan gagal. Pastikan `enrich_smt_context()` tetap *fail-open* dengan warning non-fatal (dan user bisa memakai `--smt-pair GBPUSD,USDCHF --smt-inverse` jika ingin triad 3 aset penuh di Bitunix CFD).

### 7. Burst & Rate Limit — TERKUNCI
- 6 request beruntun tanpa jeda selesai dalam **1,85 detik**, seluruhnya **HTTP 200** tanpa `429` maupun Cloudflare challenge.

---

## Keputusan Desain yang Dikunci

| # | Keputusan | Ketentuan |
|---|---|---|
| **1** | **Provider Terpisah (`bitunix-cfd`)** | Daftarkan sebagai `PROVIDER_BITUNIX_CFD = "bitunix-cfd"` (label: `"Bitunix CFD (TradFi)"`), terpisah dari `PROVIDER_BITUNIX = "bitunix"`. **Tidak dimasukkan ke `CRYPTO_FAILOVER_CHAIN`** agar otomatis: (a) memakai profil biaya **FX/CFD** (`IS_FX_CFD_COST_MODEL = True`), (b) `volume_available = False`, (c) `qt_clock.py` memakai jadwal pasar TradFi/Forex, dan (d) tidak memicu failover kripto. |
| **2** | **Default `price_type = "bid"` + Spread Live** | Candle utama diambil dengan `price_type=bid`. Di `fetch_current_price()`, ambil 1 candle terbaru (`1min`) untuk `bid` dan `ask` (best-effort pada `ask`) guna menghitung `spread = ask - bid` dan mengisi `execution_context_note`. |
| **3** | **Validasi Envelope Ganda** | Di `_request()`, anggap gagal jika `str(payload.get("code")) != "0"` **atau** `str(payload.get("msg", "")).upper() != "SUCCESS"`. Jika `"symbol not enabled"` atau `code == "1"` → lempar `SymbolNotFoundError`. |
| **4** | **Derivasi `tick_size` Anti-Truncation** | `validate_symbol()` meminta `limit=20` candle `15min` (`price_type=bid`), lalu menghitung `max_decimals` dari seluruh elemen `row[1:5]` (default fallback `2` jika tidak ada titik desimal) → `Decimal(10) ** -max_decimals`. |
| **5** | **Injeksi `execution_context_note`** | Format 1 baris markdown (otomatis terinjeksi ke `MARKET_EXECUTION_NOTE_LINE` di `prompt_template.j2` dan `validate_setup_template.j2`): `- **Konteks Eksekusi Bitunix CFD:** Bid=<bid> | Ask=<ask> | Spread=<spread> (candle=bid); feed tidak menyertakan volume (OHLC only).` |
| **6** | **Handling Market Tutup / Weekend** | Jika request harga terkini gagal sementara atau mengembalikan data lama saat weekend, gunakan fallback `closed_ltf_fallback_price` tanpa crash. |

---

## Rencana Implementasi Per Workstream

### Workstream 1 — Katalog Provider & Konfigurasi
**File terdampak:**
- `smc_prompt/providers_catalog.py`
- `smc_prompt/config.py`

**Langkah:**
1. Di `providers_catalog.py`:
   - Tambah `PROVIDER_BITUNIX_CFD: str = "bitunix-cfd"` ke `PROVIDERS` (bukan ke `CRYPTO_FAILOVER_CHAIN`).
   - Tambah `PROVIDER_LABELS[PROVIDER_BITUNIX_CFD] = "Bitunix CFD (TradFi)"`.
   - Tambah `BITUNIX_CFD_HOST: str = "https://api.bitunix.com"`.
   - Tambah `BITUNIX_CFD_INTERVAL_MAP` persis sesuai tabel Fase 0 di atas.
   - Di `provider_symbol()`: untuk `PROVIDER_BITUNIX_CFD`, hapus `/` dan `_` lalu `.upper()` (`"EUR/USD"` / `"eur_usd"` → `"EURUSD"`).
   - Di `provider_interval()`: daftarkan `PROVIDER_BITUNIX_CFD: BITUNIX_CFD_INTERVAL_MAP`.
2. Di `config.py`:
   - Re-export `PROVIDER_BITUNIX_CFD`, `BITUNIX_CFD_HOST`, `BITUNIX_CFD_INTERVAL_MAP`.
   - Pastikan `resolved_volume_available` tetap `False` saat `provider == PROVIDER_BITUNIX_CFD` dan `volume_available is None`.

### Workstream 2 — Adapter `BitunixCfdSource`
**File baru:**
- `smc_prompt/bitunix_cfd_source.py`

**Langkah:**
1. Konstanta:
   - `KLINES_PATH = "/b/cfd-kline/api/protected/v1/agg/realtime"`
   - `_BITUNIX_CFD_PAGE_LIMIT = 1000`
   - `_DEFAULT_PRICE_TYPE = "bid"`
2. Implementasikan kelas `BitunixCfdSource` dengan kontrak paritas penuh terhadap `BitunixSource` / `Mt5Source`:
   - `__init__(config, *, base_urls=(cfg.BITUNIX_CFD_HOST,), price_type="bid", session=None, sleep=None, rand=None, now=None)`
   - `_request(params, *, context)`:
     - GET via `self._http.get_json(self._hosts, KLINES_PATH, params, context=context)`.
     - Validasi ganda: cek `str(code) != "0"` atau `str(msg).upper() != "SUCCESS"`.
     - Jika `"symbol not enabled"` di `msg.lower()` atau `str(code) == "1"` → `SymbolNotFoundError`.
     - Selain itu → `NetworkError` (tambahkan saran fallback `--provider oanda` atau `--provider mt5` jika pesan mengindikasikan blokir/perubahan endpoint).
   - `validate_symbol() -> SymbolMetadata`:
     - Panggil `_request` dengan `interval="15min"`, `limit=20`, `end=0`, `symbol=target`, `price_type=self._price_type`.
     - Jika `data` kosong → `SymbolNotFoundError`.
     - Pindai `max_decimals` dari `row[1:5]` semua baris untuk menghitung `tick_size`.
   - `fetch_klines(interval, limit, *, symbol=None) -> list[Candle]`:
     - Mapping interval via `cfg.provider_interval(cfg.PROVIDER_BITUNIX_CFD, canonical)`.
     - Loop pagination mundur memakai `end` (`0` pada halaman pertama, lalu `oldest_ts` pada halaman berikutnya karena `end` bersifat exclusive).
     - Guard anti-loop: hentikan jika `oldest_ts >= prev_oldest_ts` atau `len(data) == 0`.
     - Deduplikasi berdasarkan `open_time`, urutkan menaik (*oldest-first*), potong ke `limit` candle terakhir.
     - Konversi `open_time = datetime.fromtimestamp(int(row[0]), tz=timezone.utc)`, `close_time = open_time + delta`, `volume = Decimal("0")`, `is_closed = self._now() >= close_time`.
   - `fetch_current_price(symbol=None, *, reference_candle=None, tolerance=None) -> Decimal`:
     - Ambil 1 candle `1min` `price_type="bid"` (wajib) dan `price_type="ask"` (best-effort, fail-open).
     - Simpan `_last_bid`, `_last_ask`, `_last_spread` untuk `execution_context_note`.
     - Jika harga tidak valid dan `reference_candle` tersedia → fallback `closed_ltf_fallback_price`.
     - Jalankan `price_sanity_warning(...)`.
   - Properti `execution_context_note -> str`, `price_notes -> tuple[str, ...]`, `http_session`, `clock`, `with_now()`, `with_config()`, `fetch_server_time()`.

### Workstream 3 — Integrasi Factory, CLI, Interactive Wizard & SMT
**File terdampak:**
- `smc_prompt/provider_factory.py`
- `smc_prompt/interactive.py`
- `smc_prompt/market_context.py`

**Langkah:**
1. `provider_factory.py`:
   - Import `BitunixCfdSource` dan tambahkan cabang `if config.provider == cfg.PROVIDER_BITUNIX_CFD: return BitunixCfdSource(config)` di `make_provider_source()`.
   - Pastikan `is_standard_crypto_adapter()` tetap mengembalikan `False` untuk `BitunixCfdSource`.
2. `interactive.py`:
   - Tambah pilihan provider di menu: `(cfg.PROVIDER_BITUNIX_CFD, "Bitunix CFD / TradFi (Forex & Logam Mulia — tanpa API key)")`.
   - Masukkan `cfg.PROVIDER_BITUNIX_CFD` ke cabang contoh simbol Forex/Logam (`EURUSD`, `GBPUSD`, `XAUUSD`) tanpa prompt kredensial/API key.
3. `market_context.py`:
   - Di `enrich_smt_context()`: pastikan saat peer SMT/Triad (mis. `DXY`) gagal `validate_symbol()` di `PROVIDER_BITUNIX_CFD`, sistem tetap *fail-open* dan mengirim warning non-fatal via `warn_callback` agar pengguna tahu peer tersebut tidak tersedia di Bitunix CFD (saran: `--smt-pair GBPUSD,USDCHF --smt-inverse`).

### Workstream 4 — Dokumentasi & ADR
**File terdampak:**
- `docs/adr/0010-bitunix-cfd-internal-web-provider.md` (baru): catat keputusan pemisahan `bitunix-cfd` dari `bitunix`, risiko *undocumented web endpoint*, kebijakan zero-volume, dan hasil kontrak Fase 0.
- `README.md`: tambah contoh penggunaan `smc-prompt EURUSD --provider bitunix-cfd --preset intraday`.

---

## Rencana Verifikasi & Unit Test

**File test baru & terdampak:**
- `tests/test_bitunix_cfd_source.py` (baru — 100% offline dengan mock `requests.Session`):
  1. Mapping seluruh interval di `BITUNIX_CFD_INTERVAL_MAP` (termasuk verifikasi `1h -> 60min`, `1d -> 1day`, `1w -> 1week`, `1M -> 1month`).
  2. Parsing payload 5-kolom `[ts_sec, O, H, L, C]` → `Candle` dengan `volume=0` dan `open_time` UTC detik.
  3. Penentuan `is_closed` untuk closed candle vs forming candle terakhir.
  4. Pagination mundur dengan `end=<oldest_ts>` (exclusive), deduplikasi, urutan *oldest-first*, dan guard anti-loop.
  5. Derivasi `tick_size` anti-truncation (`"1.0676"` + `"1.06799"` → `0.00001`; `"3593.7"` + `"3593.73"` → `0.01`).
  6. Validasi envelope ganda: `code="0"` + `msg="invalid parameters"` → `NetworkError`; `code="1"` + `msg="invalid parameters, symbol not enabled"` → `SymbolNotFoundError`.
  7. `fetch_current_price()` menghitung spread Bid/Ask dan membentuk `execution_context_note`; fallback aman saat `ask` gagal atau pasar tutup.
  8. Normalisasi simbol (`EUR/USD`, `eur_usd`, `eurusd` → `EURUSD`).
- `tests/test_config.py` & `tests/test_provider_factory.py`:
  - Verifikasi `PROVIDER_BITUNIX_CFD` tidak berada di `CRYPTO_FAILOVER_CHAIN`, `volume_available=False`, dan `is_fx_cfd_cost_model=True`.
- **Regresi Penuh:**
  - Jalankan `pytest` untuk memastikan seluruh suite (termasuk golden render Binance & test MT5/OANDA) tetap hijau 100%.
- **Smoke Test Live:**
  - `smc-prompt EURUSD --provider bitunix-cfd --preset intraday --no-clipboard --out /tmp/test_bitunix_cfd.md`
  - Pastikan prompt selesai dengan profil biaya FX/CFD, `MARKET_EXECUTION_NOTE_LINE` berisi Bid/Ask/Spread + catatan OHLC-only, dan tanpa error volume.
