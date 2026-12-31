# Plan Implementasi: Outlook Level State (`--outlook-state`), Tradability Verdict ("Tutup Laptop Gate"), & Panduan Harness di README

**Tanggal:** 2026-12-31  
**Status:** Disetujui via `/grill-with-docs` — Siap Implementasi  
**Rujukan:**
- `docs/adr/0013-outlook-level-state-and-tradability-gate.md`
- `docs/adr/0012-market-outlook-mode-and-skill.md`
- `GLOSSARY.md`
- `smc_prompt/qt_bridge.py` *(preseden kontrak JSON bridge offline-safe)*
- `smc_prompt/outlook_pipeline.py`, `smc_prompt/config.py`, `smc_prompt/request.py`, `smc_prompt/pipeline.py`, `smc_prompt/cli.py`
- `smc_prompt/templates/outlook_payload_only.j2`, `smc_prompt/templates/outlook_compact.j2`, `smc_prompt/templates/outlook_skill_template.md.j2`
- `integrations/skill/smc-outlook/SKILL.md`, `README.md`, `docs/guides/cli-reference.md`

---

## Ringkasan Masalah & Tujuan

1. **Kontinuitas Peta Bias Harian/Mingguan (`--outlook-state`):** Memungkinkan `smc-prompt-cli` membaca file JSON state kejadian level harga (`smc_outlook_state.v1`) yang diperbarui secara gratis (0 token LLM) oleh script pemantau harga eksternal, lalu menyisipkan ringkasan faktualnya (`[FAKTA-STATE]`) per simbol ke dalam payload `--outlook`.
2. **Tradability Verdict ("Tutup Laptop Gate"):** Menambahkan gerbang penilaian kelayakan pasar (`ACTIVE` | `SELECTIVE` | `STAND ASIDE`) di `smc-outlook` berbasis `[FAKTA]` Layer A, `[FAKTA-STATE]`, dan pengayaan FlowState Vault MCP (`coin` untuk simbol jangkar), dengan izin eksplisit merekomendasikan **0 simbol / Tutup Laptop** saat kondisi pasar tidak layak ditradingkan.
3. **Dokumentasi Ramah AI Harness di `README.md`:** Menambahkan bagian khusus di `README.md` yang dirancang agar langsung mudah dibaca, dipahami, dan diikuti oleh AI harness (kontrak JSON `smc_outlook_state.v1`, alur 3 langkah, contoh perintah cron, dan aturan format angka/TTL).

---

## Keputusan Desain yang Dikunci

| # | Keputusan | Ketentuan |
|---|---|---|
| **Q1** | **Peran CLI (Read-Only + Guard)** | `smc-prompt-cli` bersifat *read-only* (`--outlook-state <PATH>`), tanpa flag ekspor dua arah di fase ini, dilengkapi validasi ketat + *price magnitude sanity check* (`>50%` deviasi dari harga sekarang → skip level + warning `stderr` untuk menangkap bug pemisah ribuan Indonesia seperti `49.627` vs `49627`). |
| **Q2** | **Cakupan Mode** | Khusus mode `--outlook` / `--otl` terlebih dahulu (`smc-analyst/v1` tidak disentuh), dengan modul mandiri `smc_prompt/outlook_state.py` agar mudah dibuka ke `Mode: ANALYSIS` di masa depan. |
| **Q3** | **Status Faktual & Multi-Sentuh** | Status faktual murni: `untested` \| `touched` \| `closed_through`, mendukung transisi progresif + `touch_count`, terpisah tegas dari istilah Layer A (`wick_sweep`/`broken`) dan flag `notified` bot Telegram. |
| **Q4** | **Fail-Safe Ramah Cron** | File belum ada → *graceful skip* + warning `stderr`; file kedaluwarsa (`expires_at_utc` lewat atau usia `>36h` DAILY / `>9d` WEEKLY) → *skip* blok state + warning `stderr`; simbol parsial → filter & normalisasi otomatis (`BTC` ↔ `BTCUSDT`). |
| **Q5** | **Versi Protokol** | Tetap non-breaking di `smc-outlook/v1`. Tanpa `--outlook-state`, output payload 100% identik dengan sebelumnya. |
| **Q6** | **Skema Isi Level** | Sertakan `prior_bias` (`bullish` \| `bearish` \| `neutral` \| `null`) per simbol; per level memuat `kind`, `price`, `direction` (`above` \| `below`), `watch_mode` (`touch` \| `close`), `close_timeframe` (opsional), `status`, `touch_count`, `first_touched_at_utc`, `closed_through_at_utc`, dan `note` opsional singkat (maks 60 karakter). |
| **Q7** | **Penempatan di Payload** | Per-simbol inline tepat di bawah `## <SYMBOL>` (setelah baris `Price` / derivatif), hemat ~25–45 token/simbol dan mencegah tertukar angka antar simbol. |
| **Q8** | **Flag CLI & Dry-Run** | `--outlook-state <PATH>` khusus via CLI flag (tanpa env var global agar tidak bocor lintas basket), tampil di `--dry-run`, tidak menambah pertanyaan wajib di wizard `-i`. |
| **Q9** | **Tradability Verdict + FlowState `coin`** | Tambah **Tradability Verdict** (`ACTIVE` \| `SELECTIVE` \| `STAND ASIDE — Tutup Laptop`) di `smc-outlook` dengan izin eksplisit **0 simbol** di Bagian 5; upgrade FlowState MCP simbol jangkar dari `levels` ke **`coin`** agar 1 call langsung membawa `volume_zscore_*`, `taker_delta_*`, `oi_change_*`, `dist_to_vwap_*`, `prev_day_*_status`, dan `liq_long/short`. |
| **Q10** | **Dokumentasi & Harness Guide** | Buat Plan + `ADR-0013` + update `GLOSSARY.md` + tambahkan bagian khusus **Integrasi AI Harness & Automation** di `README.md`. |

---

## Kontrak Skema JSON Final (`smc_outlook_state.v1`)

File JSON ini ditulis oleh AI harness setelah menerbitkan outlook, diperbarui statusnya oleh script pemantau harga (0 token), dan dibaca secara *read-only* oleh `smc-prompt-cli --outlook-state <PATH>`.

```json
{
  "schema_version": "smc_outlook_state.v1",
  "target": "crypto",
  "horizon": "daily",
  "outlook_at_utc": "2026-12-30T05:30:00Z",
  "expires_at_utc": "2026-12-31T17:30:00Z",
  "symbols": {
    "BTCUSDT": {
      "prior_bias": "bullish",
      "levels": [
        {
          "kind": "INVALIDATION",
          "price": "49627",
          "direction": "below",
          "watch_mode": "close",
          "close_timeframe": "1h",
          "status": "untested",
          "touch_count": 0,
          "first_touched_at_utc": null,
          "closed_through_at_utc": null,
          "note": "batal bias bullish"
        },
        {
          "kind": "BSL",
          "price": "51723",
          "direction": "above",
          "watch_mode": "touch",
          "close_timeframe": null,
          "status": "touched",
          "touch_count": 2,
          "first_touched_at_utc": "2026-12-30T14:20:00Z",
          "closed_through_at_utc": null,
          "note": "sweep likuiditas atas"
        },
        {
          "kind": "EQ",
          "price": "49943",
          "direction": "below",
          "watch_mode": "touch",
          "close_timeframe": "1h",
          "status": "closed_through",
          "touch_count": 3,
          "first_touched_at_utc": "2026-12-30T16:05:00Z",
          "closed_through_at_utc": "2026-12-30T17:00:00Z",
          "note": null
        }
      ]
    }
  }
}
```

### Aturan Validasi Kontrak
- `schema_version`: wajib `"smc_outlook_state.v1"`.
- `price`: terima string angka internasional (`"49627.5"`) atau number JSON valid tanpa pemisah ribuan (tolak boolean, NaN, Infinity, atau nilai `<= 0`).
- `kind`: enum `BSL`, `SSL`, `EQ`, `PDH`, `PDL`, `PWH`, `PWL`, `RANGE_HIGH`, `RANGE_LOW`, `FVG`, `OB`, `VWAP`, `INVALIDATION`, `OTHER` (case-insensitive, dinormalisasi ke UPPER).
- `direction`: `"above"` | `"below"`.
- `watch_mode`: `"touch"` | `"close"` (default `"touch"` bila kosong).
- `status`: `"untested"` | `"touched"` | `"closed_through"`.
- `prior_bias`: `"bullish"` | `"bearish"` | `"neutral"` | `null`.
- `note`: string opsional, dipangkas otomatis ke maksimal 60 karakter & strip newline agar tidak merusak format markdown payload.
- Field ekstra milik script pemantau (mis. `notified: true`, `notified_at_utc`, `last_checked_at_utc`) **diabaikan secara senyap** (forward-compatible) agar script pemantau bebas menyimpan metadata operasionalnya di file yang sama.
- Batas ukuran file: `MAX_OUTLOOK_STATE_BYTES = 262_144` (256 KB, selaras dengan `qt_bridge.py`).

---

## Rencana Implementasi Per Workstream

### Workstream 1 — Modul Baru `smc_prompt/outlook_state.py`
**File terdampak:**
- `smc_prompt/outlook_state.py` *(baru)*

**Langkah:**
1. Definisikan konstanta & enum baku:
   - `OUTLOOK_STATE_SCHEMA_VERSION = "smc_outlook_state.v1"`
   - `MAX_OUTLOOK_STATE_BYTES = 262_144`
   - `MAX_LEVELS_PER_SYMBOL = 10` *(guard agar payload tetap hemat token)*
   - `MAX_NOTE_LENGTH = 60`
   - `PRICE_SANITY_MAX_DEVIATION_RATIO = Decimal("0.50")` *(50% deviasi dari `current_price`)*
   - `DEFAULT_TTL_HOURS_BY_HORIZON = {"daily": 36, "weekly": 216}` *(36 jam untuk daily, 9 hari untuk weekly bila `expires_at_utc` tidak diisi)*
2. Definisikan dataclass *frozen*:
   - `TrackedLevelEvent`: `kind`, `price: Decimal`, `direction`, `watch_mode`, `close_timeframe`, `status`, `touch_count: int`, `first_touched_at_utc`, `closed_through_at_utc`, `note`.
   - `SymbolOutlookState`: `symbol`, `prior_bias`, `levels: tuple[TrackedLevelEvent, ...]`.
   - `OutlookLevelState`: `schema_version`, `target`, `horizon`, `outlook_at_utc: datetime`, `expires_at_utc: datetime | None`, `symbols: dict[str, SymbolOutlookState]`.
3. Implementasikan `load_outlook_state_json(path: str | Path, *, now_utc: datetime, expected_horizon: str | None = None) -> tuple[OutlookLevelState | None, list[str]]`:
   - **Missing file (`FileNotFoundError`)**: kembalikan `(None, ["Outlook state file tidak ditemukan (...); dilewati."])` tanpa melempar error.
   - **File terlalu besar / JSON rusak / skema salah**: kembalikan `(None, [warning jelas])` atau lempar `ConfigError` hanya bila JSON corrupt? **Ketentuan ramah cron:** untuk JSON rusak/schema mismatch kembalikan `ConfigError` agar bug format dari harness langsung ketahuan saat testing/cron alert, sedangkan *missing file* & *expired* dikembalikan sebagai `(None, [warning])`.
   - **TTL / Expired check**: bandingkan `now_utc` dengan `expires_at_utc` (jika ada) atau `outlook_at_utc + timedelta(hours=DEFAULT_TTL_HOURS_BY_HORIZON[horizon])`. Jika lewat, kembalikan `(None, ["Outlook state sudah kedaluwarsa (...); dilewati."])`.
   - **Horizon mismatch**: jika `state.horizon` berbeda dengan `expected_horizon` (mis. state `weekly` dipakai ke run `daily`), tambahkan warning ringan.
4. Implementasikan helper pencocokan simbol & sanity check harga:
   - `resolve_symbol_state(state: OutlookLevelState, symbol: str, *, current_price: Decimal, price_format: cfg.PriceFormat) -> tuple[str, list[str]]`:
     - Cocokkan kunci simbol secara case-insensitive + alias kripto (`BTC` ↔ `BTCUSDT`, `ETH` ↔ `ETHUSDT`, `SOL` ↔ `SOLUSDT`, buang `.P`/pemisah).
     - Untuk tiap level, cek `abs(level.price - current_price) / current_price > PRICE_SANITY_MAX_DEVIATION_RATIO`. Jika melampaui 50%, **skip level tersebut** dan keluarkan warning spesifik: `"Level <kind> <price> pada <symbol> terpaut >50% dari harga sekarang (<current_price>); kemungkinan typo pemisah ribuan (mis. 49.627 vs 49627); dilewati."`
     - Format output ringkas per simbol (compact UTC `HH:MMZ` bila hari sama atau `MM-DD HH:MMZ` bila beda tanggal):
       ```text
       - Prior Outlook (2026-12-30 05:30Z, bias: bullish):
         - INVALIDATION 49627 (below, close 1h): untested [batal bias bullish]
         - BSL 51723 (above, touch): touched @ 14:20Z (2x)
         - EQ 49943 (below, touch): touched @ 16:05Z (3x), closed_through @ 17:00Z
       ```

### Workstream 2 — Integrasi CLI, Request, Pipeline, & Dry-Run
**File terdampak:**
- `smc_prompt/request.py`
- `smc_prompt/pipeline.py`
- `smc_prompt/outlook_pipeline.py`
- `smc_prompt/cli.py`

**Langkah:**
1. Di `request.py`: tambahkan field `outlook_state: str | None = None` pada `RunRequest`.
2. Di `pipeline.py`:
   - Validasi bahwa `--outlook-state` hanya valid dipakai bersama `--outlook` (jika dipakai tanpa `--outlook`, lempar `ConfigError` yang jelas).
   - Teruskan `request.outlook_state` ke `acquire_outlook_basket(...)`.
3. Di `outlook_pipeline.py`:
   - Tambahkan field `prior_state_block: str = ""` pada `OutlookSymbolSnapshot`.
   - Di `acquire_outlook_basket(...)`: jika `request.outlook_state` diisi, panggil `load_outlook_state_json(..., now_utc=generated_at, expected_horizon=horizon)`.
   - Jika state valid, panggil `resolve_symbol_state(...)` untuk tiap `OutlookSymbolSnapshot` yang berhasil diambil, simpan ke `prior_state_block`, dan kumpulkan seluruh warning ke `warnings` + `warn_callback`. Jika 0 simbol di basket cocok dengan isi state file, catat 1 warning ringan.
   - Teruskan `prior_state_block` ke `symbol_contexts` di `render_outlook_prompt(...)`.
4. Di `cli.py`:
   - Tambahkan `@click.option("--outlook-state", "outlook_state", type=str, default=None, help="File JSON state kejadian level Outlook sebelumnya (skema smc_outlook_state.v1) untuk konteks lintas-hari.")`.
   - Teruskan ke `run(...)` → `RunRequest(...)`.
   - Di blok `--dry-run` mode outlook: cetak baris `[smc-prompt] outlook_state=<path> (<status: ok|missing|expired>)`.

### Workstream 3 — Template Outlook, Skill `smc-outlook`, Tradability Verdict, & Upgrade FlowState MCP (`coin`)
**File terdampak:**
- `smc_prompt/templates/outlook_payload_only.j2`
- `smc_prompt/templates/outlook_compact.j2`
- `smc_prompt/templates/outlook_skill_template.md.j2`
- `integrations/skill/smc-outlook/SKILL.md` *(sinkronkan ulang via `--export-skill`)*

**Langkah:**
1. **`outlook_payload_only.j2` & `outlook_compact.j2`:**
   - Tepat di bawah blok `derivatives_line` (sebelum `### HTF`), sisipkan kondisional:
     ```jinja2
     {% if item.prior_state_block %}
     {{item.prior_state_block}}
     {% endif %}
     ```
   - Di `outlook_compact.j2`, tambahkan 1 baris instruksi ringkas soal pembacaan `Prior Outlook` sebagai `[FAKTA-STATE]` dan penilaian **Tradability Verdict (`ACTIVE` | `SELECTIVE` | `STAND ASIDE — Tutup Laptop`)** di Bagian 1/5 (dengan izin **0 simbol** saat `STAND ASIDE`), serta ubah rekomendasi tool FlowState simbol jangkar dari `levels` ke `coin`.
2. **`outlook_skill_template.md.j2` (`smc-outlook/v1`):**
   - **Label Integritas Wajib:** tambahkan **`[FAKTA-STATE]`** (kejadian level harga dari blok `Prior Outlook` hasil `--outlook-state`).
   - **Upgrade Protokol FlowState Vault MCP (`FlowState-MCP: OPTIONAL`):**
     1. Ubah langkah 1 dari `levels` menjadi **`coin`** untuk simbol jangkar di basket (1 call langsung menyediakan `prev_day_high/low_status`, `liquidity_sweep_today`, `vwap_day/week` + `dist_to_vwap_*_pct`, **sekaligus** `volume_zscore_1h/4h/24h`, `taker_delta_1h/4h/24h_usd`, `oi_change_4h_pct`, `funding_8h_pct`, `long_short_account_ratio_binance`, dan `liq_long/short_4h_usd`). Tetap boleh memanggil `levels` untuk simbol pendukung lain di basket bila perlu.
     2. Tetap panggil `liquidations` (`4h` untuk `DAILY`, `24h` untuk `WEEKLY`) dan `screener` (`oi_change_4h` / `funding_8h`).
   - **Aturan Interpretasi `[FAKTA-STATE]`:**
     - Jika blok `Prior Outlook` hadir pada suatu simbol, evaluasi secara eksplisit di Bagian 1/4: apakah bias kemarin **terkonfirmasi** (mis. BSL/SSL tersapu sesuai arah & `INVALIDATION` masih `untested`), **melemah** (mis. EQ dites berulang `touch_count >= 3` / `closed_through`), atau **batal** (`INVALIDATION` berstatus `closed_through`). Jangan menebak ulang bias kemarin.
   - **Tradability Verdict ("Tutup Laptop Gate"):**
     - Tambahkan sub-blok wajib **Tradability Verdict** di awal Bagian 1 (`ACTIVE` | `SELECTIVE` | `STAND ASIDE — Tutup Laptop`) + alasan 1–2 baris berbasis fakta:
       - **`STAND ASIDE` (Tutup Laptop)** dipicu bila mayoritas/seluruh basket memenuhi kombinasi:
         - `[FAKTA]` Layer A: `Broadening/Chop`, `Too Narrow (<2.0x ATR)`, `Middle Chop (25%–75%)`, `VolRatio Compressed (<0.75x)` tanpa sweep segar, atau QT `NON-Q` / akhir pekan / `Asia Q1 Overextended`.
         - `[FAKTA-STATE]`: seluruh level kunci kemarin masih `untested` (harga mati di tengah) **atau** `INVALIDATION` baru saja `closed_through` sehingga struktur sedang transisi kacau tanpa arah baru yang matang.
         - `[FAKTA-MCP]` *(bila aktif)*: partisipasi sepi (`volume_zscore_4h < -0.5` & `|oi_change_4h_pct| < 0.5%`), harga lengket di rata-rata (`|dist_to_vwap_day_pct| <= 0.35%` & `|dist_to_vwap_week_pct| <= 0.5%` sementara `prev_day_high_status` & `prev_day_low_status` keduanya `untouched`), atau *two-sided whipsaw* (`taker_delta_4h_usd` tipis + `liq_long_4h_usd` & `liq_short_4h_usd` berimbang).
       - **`SELECTIVE`**: ada potensi bias valid, tapi harga masih di tengah range atau menunggu *sweep*/reaksi di level kunci terlebih dahulu.
       - **`ACTIVE`**: ada ≥1 simbol dengan bias HTF–MTF selaras, ruang likuiditas lapang, regime bersih, dan (bila MCP aktif) didukung `volume_zscore`/aliran `taker_delta` & `oi_change` searah.
     - Di **Bagian 5 (`Invalidation & Watchlist Focus`)**: ubah aturan agar **jika Verdict = `STAND ASIDE`, wajib merekomendasikan 0 simbol ("Tutup Laptop — jangan turunkan ke `smc-prompt <SYMBOL>` hari ini")** daripada memaksakan 1–2 koin.
3. Render ulang `integrations/skill/smc-outlook/SKILL.md` dari `outlook_skill_template.md.j2` dan pastikan 100% sinkron.

### Workstream 4 — Update `README.md` (Khusus Dibaca AI Harness) & Panduan CLI
**File terdampak:**
- `README.md`
- `docs/guides/cli-reference.md`
- `docs/guides/development-and-internals.md`

**Langkah:**
1. Di **`README.md`**, tambahkan sub-bagian khusus di bawah `### Market Outlook` (atau bagian tersendiri **`## Integrasi AI Harness & Automation (Outlook + Level State)`**) yang ditulis lugas, terstruktur, dan langsung *actionable* saat dibaca oleh AI harness:
   - **Ringkasan Alur 3 Langkah (0-Token Polling + Context-Aware Outlook):**
     1. Run `smc-prompt crypto --otl --horizon daily --outlook-state state/crypto.json --stdout`
     2. Harness menerbitkan Outlook (termasuk *Tradability Verdict* `ACTIVE`/`SELECTIVE`/`STAND ASIDE`) lalu menulis file JSON `state/crypto.json` sesuai kontrak `smc_outlook_state.v1`
     3. Script pemantau harga publik memperbarui `status` (`untested` → `touched` → `closed_through`), `touch_count`, dan timestamp UTC secara gratis (0 token), lalu membangunkan harness hanya saat level tersentuh.
   - **Kontrak Ringkas `smc_outlook_state.v1` (Aturan Wajib untuk Harness):**
     - Contoh JSON minimal yang langsung bisa disalin harness.
     - **Peringatan eksplisit untuk harness:** harga **wajib** angka/string internasional tanpa pemisah ribuan (`"49627"`, **bukan** `"49.627"`), `expires_at_utc` wajib diisi agar level basi otomatis di-skip, dan field operasional script (seperti `notified`) boleh disimpan di objek level yang sama karena diabaikan oleh CLI.
   - Update daftar ADR di tabel Dokumentasi Lanjutan (`ADR-0001–0013`).
2. Di **`docs/guides/cli-reference.md`**: dokumentasikan flag `--outlook-state <PATH>`, contoh pemakaian cron, dan aturan fail-safe.
3. Di **`docs/guides/development-and-internals.md`**: tambahkan `smc_prompt/outlook_state.py` ke peta modul.

### Workstream 5 — Rencana Verifikasi & Unit Test
**File terdampak:**
- `tests/test_outlook_state.py` *(baru)*
- `tests/test_outlook.py` *(update)*

**Skenario uji wajib (`pytest`):**
1. **Validasi skema & parsing (`test_outlook_state.py`):**
   - Load JSON valid lengkap (`untested`, `touched`, `closed_through`, `touch_count`, `prior_bias`, `note`) + field ekstra script pemantau (`notified: true`) diabaikan tanpa error.
   - Missing file → `(None, [warning])` tanpa exception.
   - File kedaluwarsa (`expires_at_utc` lewat, dan fallback `>36h` daily / `>9d` weekly) → `(None, [warning])`.
   - JSON rusak / `schema_version` tidak dikenal / `price <= 0` / boolean price → `ConfigError`.
   - Normalisasi simbol (`BTC` cocok ke `BTCUSDT`, `ETHUSDT.P` cocok ke `ETHUSDT`) dan filter parsial (basket state 3 simbol dipakai untuk run tunggal `BTCUSDT`).
   - **Price sanity check (`>50%`):** level `49.627` saat `current_price = 50894` otomatis di-skip + memancarkan warning typo pemisah ribuan.
   - Pemangkasan `note` >60 karakter dan sanitasi newline.
2. **Integrasi pipeline & template (`test_outlook.py`):**
   - Tanpa `--outlook-state`: output payload `outlook_payload_only.j2` dan `outlook_compact.j2` tetap 100% identik (*regression check*).
   - Dengan `--outlook-state`: blok `Prior Outlook (...)` muncul tepat di bawah `## <SYMBOL>` yang cocok dan tidak muncul di simbol lain.
   - `--outlook-state` tanpa `--outlook` → `ConfigError`.
   - `--dry-run` dengan `--outlook-state` mencetak status file (`ok` / `missing` / `expired`) tanpa panggilan jaringan.
   - Sinkronisasi `integrations/skill/smc-outlook/SKILL.md` memuat `[FAKTA-STATE]`, `coin`, `Tradability Verdict`, dan `STAND ASIDE` (0 simbol).
3. Jalankan seluruh suite `pytest` untuk memastikan 0 regresi.
