# Plan Implementasi: Mode Market Outlook (`--outlook` / `--otl`), Skill `smc-outlook`, & Integrasi Opsional FlowState Vault MCP

**Tanggal:** 2026-12-30  
**Status:** Disetujui via `/grill-with-docs` — Siap Implementasi  
**Rujukan:**
- `docs/adr/0012-market-outlook-mode-and-skill.md`
- `docs/adr/0011-prompt-token-optimization-and-skill-split.md`
- `GLOSSARY.md`
- `smc_prompt/config.py`, `smc_prompt/request.py`, `smc_prompt/pipeline.py`, `smc_prompt/cli.py`, `smc_prompt/interactive.py`
- `smc_prompt/skill_exporter.py`, `smc_prompt/template_renderer.py`, `smc_prompt/market_acquisition.py`

---

## Ringkasan Masalah & Tujuan

Saat ini `smc-prompt-cli` hanya memiliki mode berorientasi eksekusi (`prompt` / `ANALYSIS`, `validate_setup` / `VALIDATE`, dan `candles_only` / `REVIEW`). Pengguna membutuhkan mode **Market Outlook (`--outlook` / `--otl`)** yang:
1. Membedakan UX secara tegas dari pembuatan setup (tanpa tabel Entry/SL/TP/sizing/RRR).
2. Mendukung **Asset-Class Basket** (`crypto`, `fx`, `metals`, `indices`), simbol tunggal, maupun daftar kustom dipisah koma (maksimal 5 simbol).
3. Berjalan pada 2 horizon terpetakan: **`daily`** (`1d` + `1h`) dan **`weekly`** (`1w` + `1d`), tanpa LTF eksekusi, dengan override `--htf-interval` / `--mtf-interval`.
4. Secara default langsung menggunakan **`payload-only`** (dan opsi mandiri **`compact`**, tanpa `full`) dengan jendela CSV ramping (`HTF=6c`, `MTF=10c`) namun *fetch window* kalkulasi tetap penuh (`90/186`).
5. Memisahkan SOP ke skill tersendiri **`smc-outlook`** (`Protocol: smc-outlook/v1`) dengan arsitektur **MCP-Optional Two-Layer** agar otomatis diperkaya **FlowState Vault MCP** (`screener`, `liquidations`, `levels`) pada kripto perpetual saat tersedia, namun tetap mandiri tanpa MCP dan pada seluruh kelas aset TradFi.

---

## Keputusan Desain yang Dikunci

| # | Keputusan | Ketentuan |
|---|---|---|
| **1** | **CLI Flag & UX Pembeda** | Flag `--outlook` / `--otl` sejajar dengan `--validate-setup` dan `--review`, ditambah `--horizon daily\|weekly` (default `daily`), menu khusus Outlook di wizard `-i`, dan output file `<TARGET>-OUTLOOK-<HORIZON>-<TIMESTAMP>.md`. |
| **2** | **Basket & Auto-Provider** | `crypto` → `BTCUSDT, ETHUSDT, SOLUSDT` (`binance` failover); `fx` → `EURUSD, GBPUSD, USDCHF` (`bitunix-cfd`); `metals` → `XAUUSD, XAGUSD` (`bitunix-cfd`); `indices` → `NAS100, US500, US30` (`bitunix-cfd`). Simbol tunggal dan daftar kustom dipisah koma (maks 5 simbol) didukung; 1 simbol gagal → *graceful degradation* (warning + catatan di payload). |
| **3** | **Horizon 2-Tier Tanpa LTF** | `daily`: `1d` + `1h`; `weekly`: `1w` + `1d`. Overridable lewat `--htf-interval` & `--mtf-interval`. |
| **4** | **Prompt Mode & Kompresi** | Default khusus Outlook = `payload-only`; fallback mandiri = `compact`. Tidak ada template `full` untuk Outlook (menerima `--prompt-mode full` bersama `--outlook` mengembalikan `ConfigError` yang jelas). Render CSV: `HTF=6c`, `MTF=10c` (fetch window tetap `90/186`), tanpa LTF. |
| **5** | **Skill Terpisah `smc-outlook`** | Template kanonis `smc_prompt/templates/outlook_skill_template.md.j2`, artefak `integrations/skill/smc-outlook/SKILL.md`, protokol `OUTLOOK_PROTOCOL_VERSION = "smc-outlook/v1"`. Ekspor via `--export-skill [PATH] --outlook` (mendukung `--no-frontmatter` & `--stdout`). `smc-analyst/v1` tetap utuh. |
| **6** | **MCP-Optional Two-Layer** | Header payload menyertakan `Asset-Class: CRYPTO_PERP\|FX\|METALS\|INDICES` dan `FlowState-MCP: OPTIONAL\|NONE`. `smc-outlook` memicu `screener`, `liquidations`, `levels` hanya bila `FlowState-MCP: OPTIONAL` dan MCP tersedia di Agent. |
| **7** | **Struktur Output 5 Bagian + Pagar Anti-Setup** | (1) Macro/Basket Bias & Regime Matrix, (2) Liquidity & Key Levels Map, (3) Cross-Asset/Rotation & Crowding, (4) Directional Scenarios (Primary vs Alternate), (5) Invalidation & Watchlist Focus. **Dilarang keras** menghasilkan Entry/SL/TP/sizing/RRR. |

---

## Rencana Implementasi Per Workstream

### Workstream 1 — Konstanta Domain, Basket Resolver & Konfigurasi Outlook
**File terdampak:**
- `smc_prompt/config.py`
- `smc_prompt/request.py`

**Langkah:**
1. Di `config.py`, tambahkan konstanta:
   - `OUTLOOK_PROTOCOL_VERSION = "smc-outlook/v1"`
   - `OUTLOOK_HORIZON_DAILY = "daily"`, `OUTLOOK_HORIZON_WEEKLY = "weekly"`
   - `OUTLOOK_HORIZONS = (OUTLOOK_HORIZON_DAILY, OUTLOOK_HORIZON_WEEKLY)`
   - `OUTLOOK_HORIZON_INTERVALS = {"daily": ("1d", "1h"), "weekly": ("1w", "1d")}`
   - `OUTLOOK_HTF_RENDER_CANDLES = 6`, `OUTLOOK_MTF_RENDER_CANDLES = 10`
   - `OUTLOOK_MAX_SYMBOLS = 5`
   - `OUTLOOK_ASSET_BASKETS`:
     - `"crypto"`: `("BTCUSDT", "ETHUSDT", "SOLUSDT")`, `asset_class="CRYPTO_PERP"`, `default_provider=PROVIDER_BINANCE`
     - `"fx"`: `("EURUSD", "GBPUSD", "USDCHF")`, `asset_class="FX"`, `default_provider=PROVIDER_BITUNIX_CFD`
     - `"metals"`: `("XAUUSD", "XAGUSD")`, `asset_class="METALS"`, `default_provider=PROVIDER_BITUNIX_CFD`
     - `"indices"`: `("NAS100", "US500", "US30")`, `asset_class="INDICES"`, `default_provider=PROVIDER_BITUNIX_CFD`
   - Helper `resolve_outlook_target(raw_target: str, explicit_provider: str | None) -> OutlookTargetSpec` yang mengembalikan `(label, symbols, asset_class, resolved_provider, flowstate_mcp_hint)`:
     - Cek apakah `raw_target.lower()` cocok dengan kunci di `OUTLOOK_ASSET_BASKETS`.
     - Jika tidak, pecah berdasarkan koma (`,`), bersihkan whitespace & deduplikasi urutan, validasi `1 <= len(symbols) <= OUTLOOK_MAX_SYMBOLS`.
     - Infer `asset_class` & `flowstate_mcp_hint` (`OPTIONAL` jika provider kripto atau simbol berakhiran `USDT`/`USDC`; `NONE` untuk non-kripto/TradFi).
2. Di `request.py`:
   - Perluas `AcquisitionMode = Literal["prompt", "validate_setup", "candles_only", "outlook"]`.
   - Tambahkan field di `RunRequest`:
     - `outlook: bool = False`
     - `horizon: str = cfg.OUTLOOK_HORIZON_DAILY`
   - Validasi eksklusivitas mode: `--outlook` tidak boleh digabung dengan `--validate-setup` atau `--candles-only`/`--review`.
   - Resolusi `prompt_mode` khusus `outlook`: jika `prompt_mode` tidak diset eksplisit (dan `SMC_PROMPT_MODE` tidak diset atau bernilai `full`), gunakan `payload-only`. Jika user secara eksplisit mengirim `--prompt-mode full` bersama `--outlook`, lempar `ConfigError` yang menjelaskan bahwa mode Outlook hanya mendukung `payload-only` (default) dan `compact`.

### Workstream 2 — Akuisisi Multi-Simbol (2-Tier) & Pipeline Outlook
**File terdampak:**
- `smc_prompt/outlook_pipeline.py` *(baru — menjaga `pipeline.py` & `market_acquisition.py` tetap bersih dan modular)*
- `smc_prompt/pipeline.py`
- `smc_prompt/output.py`

**Langkah:**
1. Buat `smc_prompt/outlook_pipeline.py` dengan fungsi inti:
   - `acquire_outlook_basket(target_spec, config, fetcher_factory, ...) -> OutlookBasketSnapshot`:
     - Tarik hanya **2 timeframe** (`htf_interval`, `mtf_interval`) per simbol dengan *fetch window* penuh (`90/186`) dan analisis struktur Layer A lengkap (`prepare_series` untuk HTF & MTF).
     - Untuk simbol jangkar pertama pada basket kripto, tarik konteks derivatif (Funding/OI) bila tersedia.
     - Jalankan konteks QT (`resolve_qt_context_and_bridge`) sesuai horizon (`daily` → Daily QT/Asia Q1/True Open; `weekly` → Weekly QT/PWH–PWL/NWOG).
     - Evaluasi SSMT/Triad lintas simbol di dalam basket secara langsung tanpa fetch simbol ekstra jika basket sudah memiliki 2–3 aset berkorelasi (mis. `BTCUSDT` vs `ETHUSDT`/`SOLUSDT`, `EURUSD` vs `GBPUSD`/`!USDCHF`, `XAUUSD` vs `XAGUSD`, `NAS100` vs `US500`/`US30`).
     - **Graceful degradation:** jika satu simbol gagal (network/delisted/symbol not found), tangkap error, tambahkan ke `failed_symbols` + `warnings`, dan lanjutkan simbol lain. Jika **semua** simbol gagal, lempar error aslinya.
   - `render_outlook_prompt(snapshot, config) -> str`:
     - Merender `outlook_payload_only.j2` (default) atau `outlook_compact.j2`.
     - Menggunakan `render_csv_table(..., compact=True, include_volume=...)` dengan batas baris `HTF=6c` dan `MTF=10c` (kecuali `--full-candles` aktif).
2. Di `output.py`:
   - Tambahkan penamaan berkas khusus mode `outlook`: `<TARGET_LABEL>-OUTLOOK-<HORIZON_UPPER>-<TIMESTAMP>.md` (mis. `CRYPTO-OUTLOOK-DAILY-2026-12-30-12-00-00-UTC.md` atau `BTCUSDT-OUTLOOK-WEEKLY-...md`).

### Workstream 3 — Template Outlook (`payload-only` & `compact`) dan Skill `smc-outlook`
**File terdampak:**
- `smc_prompt/templates/outlook_payload_only.j2` *(baru)*
- `smc_prompt/templates/outlook_compact.j2` *(baru)*
- `smc_prompt/templates/outlook_skill_template.md.j2` *(baru)*
- `smc_prompt/skill_exporter.py`
- `integrations/skill/smc-outlook/SKILL.md` *(baru — hasil render kanonis)*

**Langkah:**
1. **Header Protokol `outlook_payload_only.j2`:**
   ```markdown
   > Protocol: {{OUTLOOK_PROTOCOL_VERSION}} | Mode: OUTLOOK | Horizon: {{HORIZON_UPPER}} | Asset-Class: {{ASSET_CLASS}} | FlowState-MCP: {{FLOWSTATE_MCP_HINT}}

   - Target: {{TARGET_LABEL}} ({{SYMBOLS_CSV}}) | UTC: {{GENERATED_AT_UTC}} | Sesi: {{SESSION_KILLZONE_UTC}}
   - Timeframes: HTF={{HTF_INTERVAL_LABEL}} ({{HTF_RENDER_CANDLES}}c) / MTF={{MTF_INTERVAL_LABEL}} ({{MTF_RENDER_CANDLES}}c) | Source: {{PROVIDER_LABEL}}
   ```
   Diikuti blok QT/SSMT lintas basket (jika ada), lalu loop per simbol yang masing-masing memuat:
   - Baris harga, ATR%, derivatif (jika ada)
   - Blok HTF (`Struct`, `Regime`, `VolRatio`, `Ref High/Low`, `Dealing Range`, `Range Box`, `EQH/EQL`, Swings, FVG, OB, CSV 6c)
   - Blok MTF (sama, CSV 10c)
   - Catatan `FAILED_SYMBOLS` bila ada kegagalan parsial.
2. **`outlook_compact.j2`:**
   - Memuat instruksi telegraphic 5 bagian + pagar anti-setup + panduan opsional FlowState MCP secara ringkas di bagian atas, lalu me-render blok data yang sama dengan `outlook_payload_only.j2`.
3. **`outlook_skill_template.md.j2` (`smc-outlook`):**
   - YAML frontmatter (`name: smc-outlook`, trigger pada `Protocol: smc-outlook/v1` atau permintaan outlook dari `smc-prompt`).
   - **Peran & Pagar Anti-Setup:** Senior ICT/SMC & Quarterly Theory Macro/Structure Outlook Analyst. **Larangan keras** mengeluarkan tabel Trading Plan, angka Entry 1/2, Stop Loss, TP1/TP2, sizing, atau RRR.
   - **Protokol FlowState Vault MCP (`FlowState-MCP: OPTIONAL`):**
     - Jika lingkungan memiliki akses MCP FlowState Vault: panggil `levels` untuk simbol utama di basket, `liquidations` (`window: 4h` untuk `DAILY` atau `24h` untuk `WEEKLY`), dan `screener` (mis. sort `oi_change_4h` / `funding_8h` untuk deteksi crowding & rotasi altcoin). Gabungkan sebagai `[FAKTA-MCP]`.
     - Jika tidak ada akses MCP atau header bernilai `NONE`: lewati senyap tanpa komplain/error dan gunakan 100% data OHLC/QT/SSMT dari payload.
   - **Version Guard:** Peringatkan user menjalankan `smc-prompt --export-skill --outlook` bila versi protokol payload tidak cocok dengan `smc-outlook/v1`.
   - **5 Bagian Output Wajib:**
     1. **Macro / Basket Bias & Regime Matrix** (tabel per simbol: HTF/MTF Regime, Bias, Posisi Dealing Range, Key Trigger/QT).
     2. **Liquidity & Key Levels Map** (BSL/SSL, PDH/PDL, PWH/PWL, EQ 50%, FVG/OB besar + VWAP/sweep/likuidasi jika MCP aktif).
     3. **Cross-Asset / Rotation & Crowding** (SSMT/Triad antar-simbol basket + anomali OI/funding/z-score dari FlowState `screener` untuk kripto).
     4. **Directional Scenarios (Primary vs Alternate)** (berbasis zona & reaksi struktur, **tanpa** Entry/SL/TP/sizing/RRR).
     5. **Invalidation & Watchlist Focus** (level batal bias per simbol + rekomendasi 1–2 simbol terbersih untuk diturunkan ke `smc-prompt <SYMBOL>`).
4. **Pembaruan `skill_exporter.py`:**
   - Tambahkan `OUTLOOK_SKILL_TEMPLATE_NAME = "outlook_skill_template.md.j2"`.
   - Tambahkan `render_outlook_skill(*, include_frontmatter: bool = True) -> str` dan parameter `skill_kind: Literal["analyst", "outlook"] = "analyst"` pada `export_skill_file()`.
   - Render & simpan salinan siap pakai di `integrations/skill/smc-outlook/SKILL.md`.

### Workstream 4 — Integrasi CLI, `--dry-run`, & Interactive Wizard
**File terdampak:**
- `smc_prompt/cli.py`
- `smc_prompt/interactive.py`

**Langkah:**
1. Di `cli.py`:
   - Tambahkan opsi `--outlook` / `--otl` (flag boolean) dan `--horizon` (`click.Choice(["daily", "weekly"])`, default `"daily"`).
   - Perbarui cabang `--export-skill`: bila `--outlook` juga aktif, ekspor `smc-outlook` (default path `SKILL.md` atau sesuai argumen); bila tidak, tetap ekspor `smc-analyst`.
   - Perbarui `_print_resolved_settings()` (`--dry-run`) agar mencetak detail khusus Outlook (`mode=outlook`, `target_label`, `symbols`, `asset_class`, `flowstate_mcp`, `horizon`, `htf/mtf intervals`, `prompt_mode`, `render_candles=6/10`).
   - Pastikan `--outlook` menolak `--prompt-mode full` secara eksplisit dengan pesan bantu yang jelas.
2. Di `interactive.py`:
   - Tambahkan pilihan mode **"Market Outlook (OTL — Harian / Mingguan, tanpa setup)"** sejajar dengan Analisis Setup, Validasi Setup, dan Post-Trade Review.
   - Alur wizard Outlook:
     1. Pilih target: `crypto` / `fx` / `metals` / `indices` / simbol tunggal / daftar kustom.
     2. Pilih horizon: `daily (1d + 1h)` atau `weekly (1w + 1d)` (+ opsi override interval).
     3. Pilih provider (default otomatis sesuai kelas aset, bisa diganti).
     4. Pilih prompt mode: `payload-only` (default) atau `compact`.
   - Cetak one-liner CLI ekuivalen di akhir (mis. `smc-prompt crypto --otl --horizon daily`).

### Workstream 5 — Dokumentasi Pengguna & Panduan
**File terdampak:**
- `README.md`
- `docs/guides/cli-reference.md`

**Langkah:**
1. Tambahkan bagian ringkas "Market Outlook (`--outlook` / `--otl`)" pada `README.md` (termasuk cara ekspor `smc-outlook` dan pemakaian dengan/tanpa FlowState Vault MCP).
2. Dokumentasikan flag `--outlook` / `--otl`, `--horizon`, basket default, dan contoh perintah di `docs/guides/cli-reference.md`.

---

## Rencana Verifikasi & Unit Test

1. **Test Unit Basket & Config (`tests/test_outlook_config.py`):**
   - Resolusi 4 basket (`crypto`, `fx`, `metals`, `indices`) + auto-provider (`binance` vs `bitunix-cfd`).
   - Simbol tunggal, daftar kustom dipisah koma, deduplikasi, dan penolakan `> 5` simbol.
   - Default `prompt_mode == "payload-only"` pada mode Outlook, penerimaan `compact`, dan penolakan `full` dengan `ConfigError`.
   - Pemetaan horizon `daily` (`1d/1h`) & `weekly` (`1w/1d`) serta override `--htf-interval` / `--mtf-interval`.
   - Eksklusivitas flag (`--outlook` + `--validate-setup` / `--review` → `ConfigError`).
2. **Test Renderer & Skill Parity (`tests/test_outlook_renderer.py`):**
   - Verifikasi header protokol `Protocol: smc-outlook/v1 | Mode: OUTLOOK | Horizon: ... | Asset-Class: ... | FlowState-MCP: OPTIONAL|NONE`.
   - Verifikasi jendela CSV `HTF=6c` / `MTF=10c`, tidak ada blok LTF, dan *graceful degradation* saat 1 simbol gagal di basket.
   - **Byte-for-byte parity test:** `render_outlook_skill()` harus 100% identik dengan `integrations/skill/smc-outlook/SKILL.md`.
   - Verifikasi `--export-skill --outlook` dan `--export-skill --outlook --no-frontmatter`.
3. **Test CLI & Wizard (`tests/test_outlook_cli.py`):**
   - `--dry-run` untuk `smc-prompt crypto --otl`, `smc-prompt fx --otl --horizon weekly`, dan `smc-prompt BTCUSDT --otl --prompt-mode compact`.
   - Verifikasi nama file output `<TARGET>-OUTLOOK-<HORIZON>-<TIMESTAMP>.md`.
   - Uji regresi penuh: jalankan seluruh suite `pytest` eksisting untuk memastikan `GOLDEN_SHA256` mode `full` dan `smc-analyst/v1` tidak berubah se-byte pun.
