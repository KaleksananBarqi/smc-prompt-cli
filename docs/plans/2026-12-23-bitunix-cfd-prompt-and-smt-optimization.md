# Plan Optimasi Prompt, Alias 70 Simbol, & Korelasi SMT/Triad untuk `--provider bitunix-cfd`

**Tanggal:** 2026-12-23  
**Status:** Draft Siap Review  
**Rujukan:**
- `docs/plans/2026-12-23-bitunix-cfd-provider.md` (Implementasi dasar `bitunix-cfd`, commit `d476996` & `d6b8e73`)
- `docs/adr/0010-bitunix-cfd-internal-web-provider.md`
- `/home/arthex1204/Koding/trawangan/docs/plans/2026-12-23-bitunix-cfd-provider-plan.md` (Hasil verifikasi Fase 0: 70 `apiSymbol` live OK)

---

## Ringkasan Masalah yang Diselesaikan

Audit pasca-implementasi dan perbandingan dengan riset Fase 0 `trawangan` menemukan 3 celah konkret yang dapat membuat hasil analisis LLM pada `--provider bitunix-cfd` kurang optimal atau keliru:

1. **Bug Korelasi Invers Global pada `--smt-pair` Campuran:**
   - Saat ini `--smt-inverse` berlaku untuk **semua** peer di `--smt-pair`. Jika pengguna mengikuti saran `--smt-pair GBPUSD,USDCHF --smt-inverse` pada `EURUSD`, maka `GBPUSD` (korelasi positif) ikut dihitung sebagai `[Invers]` bersama `USDCHF`, menghasilkan sinyal SSMT/Cracks yang terbalik.
   - Selain itu, karena `DXY` tidak tersedia di Bitunix CFD, `EURUSD --smt-triad` dan `GBPUSD --smt-triad` selalu gagal pada peer kedua (`DXY`) meski `USDCHF` tersedia sebagai proxy invers yang valid.
2. **Belum Terpetakannya 70 `apiSymbol` Non-Forex (Indeks & Komoditas) & Triad Indeks:**
   - Riset Fase 0 `trawangan` membuktikan indeks & komoditas **tersedia** di Bitunix CFD memakai suffix mata uang kuotasi (`US30USD`, `US500USD`, `NAS100USD`, `GER40EUR`, `UK100GBP`, `USOILUSD`, `UKOILUSD`, dll.).
   - Saat ini `provider_symbol()` belum memetakan alias umum (`US100`, `NAS100`, `SPX500`, `US500`, `US30`, `USOIL`, `UKOIL`), dan `_DEFAULT_SMT_PAIRS` / `_DEFAULT_SMT_TRIADS` belum mengenali `NAS100USD`/`US500USD`/`US30USD`, sehingga auto-SSMT/Triad indeks diam-diam kosong.
3. **Ambiguitas Ringan pada `execution_context_note` untuk LLM:**
   - `Spread=0.00009` belum menyertakan konversi pips (untuk Forex) atau penanda satuan harga (untuk logam/indeks), padahal instruksi FX/CFD di `prompt_template.j2` menyebut *(dalam pip/poin)*.
   - Belum ada catatan singkat bahwa candle `1d`/`1w` Bitunix CFD berpatokan `00:00 UTC` (bukan `17:00 NY` / broker EET) serta penegasan eksplisit untuk mengabaikan syarat `Volume Spike` (feed OHLC-only).

---

## Keputusan Desain

| # | Keputusan | Ketentuan |
|---|---|---|
| **1** | **Sintaks Invers Per-Peer (`!SYMBOL`)** | Dukung prefiks `!` pada setiap item `--smt-pair` (contoh: `--smt-pair GBPUSD,!USDCHF`). Peer bertanda `!` ditandai invers secara independen tanpa membalik peer lainnya. Flag `--smt-inverse` tetap dipertahankan demi kompatibilitas mundur (berlaku untuk semua peer jika tidak ada prefiks `!` yang dipakai). |
| **2** | **Triad Default Khusus `bitunix-cfd` untuk EUR/GBP** | Khusus `PROVIDER_BITUNIX_CFD`, triad default `EURUSD` adalah `("GBPUSD", "!USDCHF")` dan `GBPUSD` adalah `("EURUSD", "!USDCHF")` sehingga `--smt-triad` langsung berjalan penuh 2/2 tanpa warning gagal `DXY`. Untuk `XAUUSD` tetap `("XAGUSD", "DXY")` (fail-open ke `XAGUSD`). |
| **3** | **Peta Alias Indeks & Komoditas Terverifikasi** | Tambahkan pemetaan alias umum (non-suffixed) ke `apiSymbol` suffixed terverifikasi di `PROVIDER_SYMBOLS[PROVIDER_BITUNIX_CFD]`, sehingga input `US100`/`NAS100`, `SPX500`/`US500`, `US30`, `USOIL`, `UKOIL`, `GER40`, `UK100`, dll. otomatis teresolusi tanpa error `symbol not enabled`. |
| **4** | **Dukungan SMT/Triad Indeks Suffixed** | Tambahkan `NAS100USD`, `US500USD`, dan `US30USD` ke `_DEFAULT_SMT_PAIRS` dan `_DEFAULT_SMT_TRIADS` di `market_context.py`. |
| **5** | **Perkaya 1-Baris `execution_context_note`** | Tetap 1 baris hemat token tanpa mengubah struktur template: tampilkan ekuivalen `(~X.X pips)` untuk pair Forex (4/5 desimal & JPY 2/3 desimal) atau `(harga)` untuk non-FX, plus catatan ringkas `candle 1d/1w 00:00 UTC; OHLC-only tanpa volume (abaikan Volume Spike)`. |

---

## Rencana Implementasi Per Workstream

### Workstream 1 — Korelasi Invers Per-Peer (`!SYMBOL`) & Triad `bitunix-cfd`
**File terdampak:**
- `smc_prompt/market_context.py`
- `smc_prompt/cli.py` (help text `--smt-pair` / `--smt-inverse`)

**Langkah:**
1. Tambahkan helper internal `_parse_smt_peer_spec(raw: str) -> tuple[str, bool]` di `market_context.py`:
   - Jika `raw.strip().startswith("!")`, kembalikan `(raw.strip()[1:].strip(), True)`, selain itu `(raw.strip(), False)`.
2. Perbarui `resolve_smt_peers()`:
   - Tetap kembalikan daftar string peer (mempertahankan tanda `!` bila diberikan oleh user pada `--smt-pair` atau oleh triad default `bitunix-cfd`), sambil menormalisasi nama simbol di belakang `!` via `cfg.provider_symbol(provider, core)`.
   - Tambahkan override triad default khusus `PROVIDER_BITUNIX_CFD`:
     - `"EURUSD": ("GBPUSD", "!USDCHF")`
     - `"GBPUSD": ("EURUSD", "!USDCHF")`
3. Perbarui `fetch_smt_correlation_context()`:
   - Saat memproses tiap `peer_spec`, pisahkan `(peer_symbol, peer_explicit_inverse) = _parse_smt_peer_spec(peer_spec)`.
   - Cek apakah ada peer dalam daftar yang memakai prefiks `!` (`any_per_peer_inverse`).
   - Hitung `inverse_mode = is_inverse_smt_symbol(pair_display, explicit_inverse=(peer_explicit_inverse or (smt_inverse and not any_per_peer_inverse)))`.
   - Perbarui teks warning `SymbolNotFoundError` pada `bitunix-cfd`: jika ada saran manual, gunakan sintaks yang benar (`--smt-pair GBPUSD,!USDCHF`, bukan `--smt-inverse` global).
4. Perbarui help text `--smt-pair` di `smc_prompt/cli.py` agar menyebut dukungan prefiks `!` untuk invers per-pair (mis. `GBPUSD,!USDCHF`).

### Workstream 2 — Peta Alias 70 `apiSymbol` & SMT Indeks Suffixed
**File terdampak:**
- `smc_prompt/providers_catalog.py`
- `smc_prompt/market_context.py`
- `smc_prompt/interactive.py`

**Langkah:**
1. Di `providers_catalog.py`, tambahkan entri `PROVIDER_BITUNIX_CFD` ke `PROVIDER_SYMBOLS`:
   ```python
   PROVIDER_BITUNIX_CFD: {
       # Indices (terverifikasi Fase 0 trawangan)
       "US30": "US30USD",
       "DJ30": "US30USD",
       "US500": "US500USD",
       "SPX500": "US500USD",
       "NAS100": "NAS100USD",
       "US100": "NAS100USD",
       "USTEC": "NAS100USD",
       "US2000": "US2000USD",
       "GER40": "GER40EUR",
       "DAX40": "GER40EUR",
       "UK100": "UK100GBP",
       "FRA40": "FRA40EUR",
       "ESP35": "ESP35EUR",
       "SWI20": "SWI20CHF",
       "HK50": "HK50HKD",
       "JPN225": "JPN225JPY",
       # Commodities (terverifikasi Fase 0 trawangan)
       "USOIL": "USOILUSD",
       "WTI": "USOILUSD",
       "UKOIL": "UKOILUSD",
       "BRENT": "UKOILUSD",
       "NG": "NGUSD",
       "NATGAS": "NGUSD",
       "COCOA": "COCOAUSD",
       "COFFEE": "COFFEEUSD",
       "COTTON": "COTTONUSD",
   }
   ```
   Di `provider_symbol()` untuk `PROVIDER_BITUNIX_CFD`: bersihkan `/` dan `_`, `.upper()`, lalu lakukan lookup `PROVIDER_SYMBOLS[PROVIDER_BITUNIX_CFD].get(clean, clean)`.
2. Di `market_context.py`:
   - Tambahkan ke `_DEFAULT_SMT_PAIRS`:
     - `"NAS100USD": "US500USD"`
     - `"US500USD": "NAS100USD"`
     - `"US30USD": "US500USD"`
     - `"US30": "US500"`
   - Tambahkan ke `_DEFAULT_SMT_TRIADS`:
     - `"NAS100USD": ("US500USD", "US30USD")`
     - `"US500USD": ("NAS100USD", "US30USD")`
     - `"US30USD": ("US500USD", "NAS100USD")`
     - `"US30": ("US500", "US100")`
   - Pastikan saat `provider == PROVIDER_BITUNIX_CFD` dan user mengetik alias (`US100`, `SPX500`, `US30`), hasil peer dari `_DEFAULT_SMT_PAIRS` / `_DEFAULT_SMT_TRIADS` tetap dipetakan lewat `cfg.provider_symbol(provider, target)` → `US500USD` + `US30USD`.
3. Di `interactive.py`:
   - Perbarui hint simbol untuk `bitunix-cfd` agar menampilkan contoh Forex, Logam, dan Indeks (`Contoh: XAUUSD, EURUSD, NAS100USD, US500USD`).

### Workstream 3 — Penyempurnaan `execution_context_note` Bitunix CFD
**File terdampak:**
- `smc_prompt/bitunix_cfd_source.py`

**Langkah:**
1. Tambahkan helper murni `_format_spread_label(symbol: str, spread: Decimal) -> str`:
   - Untuk pair Forex 6 huruf yang bukan logam (`XAU`, `XAG`, `XPT`, `XPD`):
     - Jika berakhir `JPY` → hitung `pips = (spread * Decimal("100")).quantize(Decimal("0.1"))` → `f"{spread} (~{pips} pips)"`.
     - Selain `JPY` → hitung `pips = (spread * Decimal("10000")).quantize(Decimal("0.1"))` → `f"{spread} (~{pips} pips)"`.
   - Untuk logam, indeks, atau komoditas (`XAUUSD`, `NAS100USD`, `USOILUSD`, dll.) → `f"{spread} (satuan harga)"`.
2. Perbarui `execution_context_note`:
   ```text
   - **Konteks Eksekusi Bitunix CFD:** Bid=<bid> | Ask=<ask> | Spread=<spread_label> (candle=bid); candle 1d/1w berpatokan 00:00 UTC; feed OHLC-only tanpa volume (abaikan syarat Volume Spike).
   ```

### Workstream 4 — Dokumentasi, ADR & Verifikasi
**File terdampak:**
- `docs/adr/0010-bitunix-cfd-internal-web-provider.md`: tambahkan catatan pembaruan 70 `apiSymbol` (suffix kuotasi untuk indeks/komoditas), triad `EURUSD`/`GBPUSD` memakai `!USDCHF`, serta format `execution_context_note`.
- `README.md`: perbarui contoh `--smt-pair GBPUSD,!USDCHF`, tambah contoh indeks/komoditas (`NAS100USD`, `US500`, `USOIL`).
- `tests/test_bitunix_cfd_source.py` & `tests/test_config.py` & `tests/test_market_context.py`:
  1. Uji pemetaan alias `US100 -> NAS100USD`, `SPX500 -> US500USD`, `US30 -> US30USD`, `USOIL -> USOILUSD`, `GER40 -> GER40EUR`.
  2. Uji `--smt-pair GBPUSD,!USDCHF`: pastikan `GBPUSD` **tidak** bertanda `[Invers]` dan `USDCHF` bertanda `[Invers]`.
  3. Uji `--smt-triad` pada `EURUSD` (`bitunix-cfd`): otomatis memilih `GBPUSD` (positif) + `USDCHF [Invers]` tanpa warning gagal `DXY`.
  4. Uji `--smt-triad` pada `NAS100USD` dan `US100` (`bitunix-cfd`): otomatis memilih `US500USD` + `US30USD`.
  5. Uji format `execution_context_note` untuk `EURUSD` (`~0.9 pips`), `USDJPY` (`~1.2 pips`), `XAUUSD` (`(satuan harga)`), dan penegasan `00:00 UTC` + `OHLC-only`.
- **Regresi Penuh:** `.venv/bin/pytest -q` (100% hijau).
- **Live Smoke Test:**
  - `.venv/bin/smc-prompt EURUSD --provider bitunix-cfd --preset intraday --smt-triad --output-dir /tmp/smc_bitunix_cfd_opt`
  - `.venv/bin/smc-prompt US100 --provider bitunix-cfd --preset intraday --smt-triad --output-dir /tmp/smc_bitunix_cfd_opt`
  - `.venv/bin/smc-prompt USOIL --provider bitunix-cfd --preset intraday --output-dir /tmp/smc_bitunix_cfd_opt`
