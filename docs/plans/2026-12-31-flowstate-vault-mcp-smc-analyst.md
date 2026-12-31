# Plan Implementasi: Integrasi FlowState Vault MCP (`[FAKTA-MCP]`) pada `smc-analyst` (`smc-analyst/v2`)

**Tanggal:** 2026-12-31  
**Status:** Disetujui via `/grill-with-docs` — Siap Implementasi di IDE Lokal  
**Rujukan:**
- `docs/research/2026-12-31-flowstate-vault-mcp-smc-analyst-optimization.md`
- `docs/adr/0014-flowstate-vault-mcp-smc-analyst-v2.md`
- `docs/adr/0011-prompt-token-optimization-and-skill-split.md`
- `docs/adr/0012-market-outlook-mode-and-skill.md`
- `docs/adr/0013-outlook-level-state-and-tradability-gate.md`
- `GLOSSARY.md`
- `smc_prompt/config.py`, `smc_prompt/template_renderer.py`, `smc_prompt/setup_validator.py`
- `smc_prompt/templates/analyst_skill_template.md.j2`, `smc_prompt/templates/prompt_template_payload_only.j2`, `smc_prompt/templates/validate_setup_payload_only.j2`, `smc_prompt/templates/prompt_template_compact.j2`, `smc_prompt/templates/prompt_template.j2`, `smc_prompt/templates/validate_setup_template.j2`
- `integrations/skill/smc-analyst/SKILL.md`, `README.md`, `docs/guides/cli-reference.md`

---

## Ringkasan Masalah & Tujuan

1. **Tutup Celah Order Flow & Likuidasi pada Setup Kripto:** `Mode: ANALYSIS` dan `Mode: VALIDATE` sebelumnya belum memiliki protokol FlowState Vault MCP (`[FAKTA-MCP]`), sehingga hanya mengandalkan OHLC Layer A dan derivatif Binance tunggal tanpa `taker_delta`, `volume_zscore`, likuidasi per koin, rasio Long/Short ritel, anchored VWAP, maupun peta klaster likuidasi Hyperliquid.
2. **Standarisasi *MCP-Optional Two-Layer* di Seluruh Pipeline:** Menyematkan penanda `FlowState-MCP: OPTIONAL|NONE` secara deterministik dari CLI lokal tanpa *hard dependency* MCP (FX/CFD dan *offline CSV* tetap `NONE` dan berjalan mandiri).
3. **Aktivasi *Version Guard* (`smc-analyst/v2`):** Menaikkan `SKILL_PROTOCOL_VERSION` menjadi `smc-analyst/v2` agar environment Agent lama otomatis menampilkan pengingat untuk menjalankan `smc-prompt --export-skill`.

---

## Keputusan Desain yang Dikunci

| # | Keputusan | Ketentuan |
|---|---|---|
| **Q1** | **Ruang Lingkup Mode & Template** | Terapkan ke **`Mode: ANALYSIS`** dan **`Mode: VALIDATE`**. Header `FlowState-MCP: OPTIONAL\|NONE` masuk ke `payload-only`, sedangkan `compact` & `full` menampilkan 1 baris instruksi ringkas *FlowState-MCP* **secara kondisional hanya saat `FLOWSTATE_MCP_HINT == "OPTIONAL"`** (menjaga `GOLDEN_SHA256` offline CSV tetap 100% utuh). |
| **Q2** | **Paket Call MCP (Opsi A)** | Saat `FlowState-MCP: OPTIONAL`: wajib panggil **`coin(symbol)`** + **`hyperliquid(symbol)`**, ditambah **`correlation(symbol)` kondisional hanya bila `SMT_CONTEXT_LINE` kosong** (altcoin tanpa `--smt-symbol`). Skip `levels`, `candles`, `screener`, `liquidations`, `sectors`, dan `journal_*`. |
| **Q3** | **Peran `[FAKTA-MCP]`** | **Confluence Modifier (MCP) & Soft Risk Guardrail** — bukan *hard gate* tunggal; *graceful skip* saat MCP offline atau simbol tidak ada di Hyperliquid. |
| **Q4** | **Versioning Protokol** | Upgrade `SKILL_PROTOCOL_VERSION` dari `smc-analyst/v1` → **`smc-analyst/v2`** agar *Version Guard* aktif. |
| **Q5** | **Guardrail `Mode: ANALYSIS`** | (1) **SL Magnet Check:** SL tipis (`≤0,35%`) di depan klaster signifikan `hyperliquid.nearest` → tandai `[SL Magnet Risk]` di Alasan SL + sarankan pelebaran (jika RRR `≥1:2`) atau turunkan confidence; (2) **Order Flow & Dead Market Soft Downgrade:** `volume_zscore_4h < -0.5` & `\|oi_change_4h_pct\| < 0.5%`, atau breakout/continuation divergen melawan `taker_delta_15m/1h` → tahan maks `PENDING` & turunkan skor Poin ke-4; (3) **Hyperliquid Caveat** eksplisit (wallet besar Hyperliquid, bukan full CEX DOM). |
| **Q6** | **Guardrail `Mode: VALIDATE`** | **`UNFILLED`:** gunakan `taker_delta_15m/1h` + `liq_long/short_15m/1h` untuk konfirmasi front-run/exhaustion & `volume_zscore` untuk peluang jemput E2. **`PARTIAL`/`FILLED`:** gunakan `hyperliquid.nearest` + `taker_delta` untuk keputusan hold ke TP vs geser SL ke BE / *partial*. |

---

## Rencana Implementasi Per Workstream

### Workstream 1 — Protocol Version Bump & Helper `FLOWSTATE_MCP_HINT`
1. **`smc_prompt/config.py`:**
   - Ubah `SKILL_PROTOCOL_VERSION: str = "smc-analyst/v2"` (sebelumnya `"smc-analyst/v1"`).
   - Tambahkan helper murni `resolve_flowstate_mcp_hint(cost_model: str, provider_name: str) -> str` (atau pakai konvensi yang sama dengan `outlook_pipeline.py`):
     - Kembalikan `"OPTIONAL"` jika `cost_model == "CRYPTO_PERP"` dan `provider_name.lower() != "offline-csv"` (serta bukan mode offline CSV).
     - Kembalikan `"NONE"` untuk `FX_CFD`, `offline-csv`, atau sumber non-kripto perpetual lainnya.
2. **`smc_prompt/template_renderer.py`:**
   - Hitung `flowstate_mcp_hint = cfg.resolve_flowstate_mcp_hint(cost_model, provider_name)` di fungsi render utama.
   - Kirim `"FLOWSTATE_MCP_HINT": flowstate_mcp_hint` ke konteks Jinja2 (`template.render(...)`).
3. **`smc_prompt/setup_validator.py`:**
   - Hitung `flowstate_mcp_hint = cfg.resolve_flowstate_mcp_hint(cost_model, provider_name)` di `render_validation_prompt(...)`.
   - Kirim `"FLOWSTATE_MCP_HINT": flowstate_mcp_hint` ke `context` template validasi.

### Workstream 2 — Update Template Payload (`ANALYSIS` & `VALIDATE`)
1. **`smc_prompt/templates/prompt_template_payload_only.j2`:**
   - Perbarui baris 1 menjadi:
     ```jinja2
     > Protocol: {{SKILL_PROTOCOL_VERSION}} | Mode: ANALYSIS | Cost-Model: {{COST_MODEL}} | FlowState-MCP: {{FLOWSTATE_MCP_HINT}}
     ```
2. **`smc_prompt/templates/validate_setup_payload_only.j2`:**
   - Perbarui baris 1 menjadi:
     ```jinja2
     > Protocol: {{SKILL_PROTOCOL_VERSION}} | Mode: VALIDATE | Order-Status: {{ORDER_STATUS_CODE}} | Cost-Model: {{COST_MODEL}} | FlowState-MCP: {{FLOWSTATE_MCP_HINT}}
     ```
3. **`smc_prompt/templates/prompt_template_compact.j2`, `smc_prompt/templates/prompt_template.j2`, dan `smc_prompt/templates/validate_setup_template.j2`:**
   - Sisipkan blok kondisional **hanya saat `FLOWSTATE_MCP_HINT == "OPTIONAL"`** (tepat di bawah metadata `QT_CONTEXT_BLOCK` / blok konvensi):
     ```jinja2
     {% if FLOWSTATE_MCP_HINT == "OPTIONAL" %}
     > **FlowState-MCP (OPTIONAL):** Jika MCP tersedia, panggil `coin` dan `hyperliquid` untuk {{PAIR}}{% if not SMT_CONTEXT_LINE %} (plus `correlation` karena tanpa SMT manual){% endif %} sebagai `[FAKTA-MCP]` (*Confluence Modifier*, cek *SL Magnet Risk*, *order flow* `taker_delta`, & `volume_zscore`). Jika tidak tersedia, lanjutkan 100% dari payload.
     {% endif %}
     ```
   - **Invariant Penting:** Karena blok ini dibungkus `{% if FLOWSTATE_MCP_HINT == "OPTIONAL" %}`, render mode `full` pada *offline CSV* (`FLOWSTATE_MCP_HINT == "NONE"`) tidak berubah se-byte pun sehingga `GOLDEN_SHA256` tetap lulus 100%.

### Workstream 3 — Upgrade Kanonis `analyst_skill_template.md.j2` & Artefak `SKILL.md`
1. **`smc_prompt/templates/analyst_skill_template.md.j2`:**
   - **Peran & Aturan Integritas:** Tambahkan label **`[FAKTA-MCP]`** (data langsung dari FlowState Vault MCP bila aktif) sejajar dengan `[FAKTA]`, `[INFERENSI]`, dan `[SPEKULASI]`.
   - **Tambahkan Seksi Baru: `## Protokol FlowState Vault MCP (FlowState-MCP: OPTIONAL|NONE)`** (ditempatkan tepat setelah `## Peran & Aturan Integritas`, sejajar pola `outlook_skill_template.md.j2`):
     - Jika `FlowState-MCP: OPTIONAL` DAN lingkungan Agent memiliki akses FlowState Vault MCP:
       1. Panggil **`coin(symbol)`** (order flow `taker_delta`, OI agregat 5 bursa & delta, `volume_zscore`, `liq_long/short`, `long_short_account_ratio_binance`, `funding_8h_pct`, anchored VWAP, status sweep PDH/PDL, `news_24h`).
       2. Panggil **`hyperliquid(symbol)`** (`liquidation_map` & `nearest` untuk magnet DOL/TP dan *SL Magnet Check*). Catat bahwa data hanya mewakili wallet besar publik Hyperliquid (bukan full CEX DOM), dan *graceful skip* bila koin tidak tersedia.
       3. Panggil **`correlation(symbol)`** **hanya jika** payload tidak memuat baris `SMT` (`SMT_CONTEXT_LINE` kosong) untuk mengecek `correlation_with_btc` dan peer MST terdekat.
       4. **Jangan panggil** `levels` (sudah tercakup `coin`), `candles` (jangan timpa Layer A), `screener`, `liquidations` market-wide, atau `sectors`.
       5. Tandai seluruh angka hasil MCP sebagai **`[FAKTA-MCP]`** dan perlakukan sebagai **Confluence Modifier & Soft Risk Guardrail** (bukan hard gate bila MCP offline).
     - Jika MCP tidak tersedia ATAU header bernilai `FlowState-MCP: NONE`: lewati senyap dan jalankan analisis 100% dari payload.
   - **Mode A (`Mode: ANALYSIS`) — Integrasi Ringkas ke Bagian 2, 3, 4, 5, 6:**
     - **Bagian 2 & 3:** Gabungkan klaster `hyperliquid.liquidation_map`/`nearest` + `liq_long/short` (`[FAKTA-MCP]`) dengan level mekanis Layer A untuk memverifikasi *forced liquidation* pada sweep dan magnet DOL TP1/TP2.
     - **Bagian 4:** Tambahkan *Soft Downgrade* — bila `volume_zscore_4h < -0.5` & `|oi_change_4h_pct| < 0.5%` (*dead market*) atau breakout/continuation divergen melawan `taker_delta_15m/1h`, tahan status maksimal `PENDING` (jangan `ACTIVE`).
     - **Bagian 5:** Tambahkan **SL Magnet Check** — jika SL struktural berada tipis (`≤0,35%`) di depan klaster signifikan `hyperliquid.nearest`, tulis catatan **`[SL Magnet Risk]`** di Alasan SL dan sarankan pelebaran SL ke balik klaster (selama RRR `Blended → TP2 ≥ 1:2`) atau turunkan confidence. Catat `news_24h` tinggi bila relevan.
     - **Bagian 6 (Rubrik Skor 0–5):** Perluas Poin ke-4 agar secara eksplisit menyebut konfluensi `[FAKTA-MCP]` (`taker_delta`, `oi_change`, `volume_zscore`, `L/S ratio`, `hyperliquid` alignment) sebagai penguat atau penurun skor.
   - **Mode B (`Mode: VALIDATE`) — Integrasi Ringkas ke Guardrail & Kerangka Evaluasi:**
     - **`UNFILLED`:** Bila `[FAKTA-MCP]` tersedia, pakai `taker_delta_15m/1h` + `liq_long/short_15m/1h` untuk menguatkan deteksi front-run/exhaustion, serta `volume_zscore` untuk menilai peluang harga menjemput E2.
     - **`PARTIAL` / `FILLED`:** Pakai `hyperliquid.nearest` + `taker_delta` untuk *trade management* (hold menuju magnet TP vs geser SL ke BE / *partial* jika klaster likuidasi lawan menumpuk dekat SL disertai pembalikan `taker_delta`).
2. **Regenerasi Artefak Kanonis:**
   - Jalankan `smc-prompt --export-skill integrations/skill/smc-analyst/SKILL.md` (atau pastikan isi `integrations/skill/smc-analyst/SKILL.md` 100% sinkron dengan hasil render `analyst_skill_template.md.j2`).

### Workstream 4 — Dokumentasi Pengguna
1. **`README.md` & `docs/guides/cli-reference.md`:**
   - Perbarui referensi `smc-analyst/v1` → `smc-analyst/v2` pada bagian skill export / payload-only.
   - Tambahkan catatan ringkas bahwa `smc-analyst/v2` kini mendukung *MCP-Optional Two-Layer* dengan FlowState Vault (`coin`, `hyperliquid`, dan `correlation` kondisional) pada `Mode: ANALYSIS` dan `Mode: VALIDATE` untuk kripto perpetual.

---

## Rencana Verifikasi & Unit Test (`pytest`)

1. **Test Helper `resolve_flowstate_mcp_hint`:**
   - `("CRYPTO_PERP", "binance")` → `"OPTIONAL"`
   - `("CRYPTO_PERP", "bitunix")` → `"OPTIONAL"`
   - `("CRYPTO_PERP", "offline-csv")` → `"NONE"`
   - `("FX_CFD", "mt5")` → `"NONE"`
   - `("FX_CFD", "bitunix-cfd")` → `"NONE"`
2. **Test Header & Hint Template (`ANALYSIS` & `VALIDATE`):**
   - `payload-only` (`ANALYSIS` & `VALIDATE`): memverifikasi header persis memuat `Protocol: smc-analyst/v2` dan `FlowState-MCP: OPTIONAL` (crypto live) atau `FlowState-MCP: NONE` (FX/CFD & offline CSV).
   - `compact` & `full`: memverifikasi baris `FlowState-MCP (OPTIONAL)` **muncul** untuk crypto live (dengan/tanpa fragmen `correlation` sesuai ada/tidaknya `SMT_CONTEXT_LINE`), dan **tidak muncul** untuk FX/CFD & offline CSV.
3. **Test Skill Exporter (`skill_exporter.py`):**
   - Verifikasi `render_analyst_skill()` memuat `smc-analyst/v2`, label `[FAKTA-MCP]`, `coin`, `hyperliquid`, `correlation`, `[SL Magnet Risk]`, dan aturan `Mode: VALIDATE` (`UNFILLED` / `PARTIAL` / `FILLED`).
   - Verifikasi `integrations/skill/smc-analyst/SKILL.md` identik dengan hasil `render_analyst_skill(include_frontmatter=True)`.
4. **Uji Regresi Penuh & Golden Lock:**
   - Jalankan `pytest` penuh di repo lokal dan pastikan **`tests/test_golden_render.py` (`GOLDEN_SHA256`) tetap 100% lulus tanpa perubahan hash**.
5. **Tindakan Pasca-Implementasi (User):**
   - Jalankan `smc-prompt --export-skill` dan perbarui salinan skill `@smc-analyst` di environment Agent (Antigravity / Gemini / Claude) ke `smc-analyst/v2`.
