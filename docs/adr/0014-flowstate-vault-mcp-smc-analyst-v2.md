# ADR-0014: Integrasi FlowState Vault MCP (`[FAKTA-MCP]`) pada `smc-analyst` (`Mode: ANALYSIS` & `VALIDATE`) & Bump Protokol `smc-analyst/v2`

Memperluas arsitektur *MCP-Optional Two-Layer* (`ADR-0012`) dari mode `--outlook` ke `smc-analyst` (`Mode: ANALYSIS` dan `Mode: VALIDATE`) dengan paket call terukur (`coin`, `hyperliquid`, plus `correlation` kondisional), peran *Confluence Modifier (MCP)* & *SL Magnet Risk*, serta pembaruan protokol dari `smc-analyst/v1` menjadi **`smc-analyst/v2`** agar *Version Guard* aktif memperingatkan lingkungan yang belum mengekspor ulang `SKILL.md`.

## Status
Accepted

## Konteks
Setelah `ADR-0012` dan `ADR-0013` memanfaatkan FlowState Vault MCP di `smc-outlook/v1`, riset empiris terhadap seluruh 11 tool FlowState Vault (`docs/research/2026-12-31-flowstate-vault-mcp-smc-analyst-optimization.md`) menunjukkan bahwa `smc-analyst` (`Mode: ANALYSIS` & `Mode: VALIDATE`) masih mengalami 4 celah utama pada pasar kripto perpetual:
1. Payload derivatif saat ini hanya berasal dari Binance tunggal (`DERIVATIVES_CONTEXT_LINE`), tanpa order flow (`taker_delta`), tanpa `volume_zscore`, tanpa likuidasi per koin untuk memvalidasi *sweep*, tanpa rasio Long/Short ritel, dan tanpa *anchored VWAP*.
2. Pemetaan likuiditas Bagian 2a dan penempatan SL Bagian 5 hanya mengandalkan proxy mekanis OHLC tanpa mengetahui apakah ada klaster likuidasi besar tepat di belakang SL (*SL Magnet Risk*) atau di jalur TP1/TP2.
3. Altcoin yang dijalankan tanpa `--smt-symbol` tidak memiliki gambaran korelasi terhadap BTC maupun peer terdekatnya di *Minimum Spanning Tree* (MST).
4. `Mode: VALIDATE` hanya membaca candle historis tanpa memverifikasi apakah tekanan `taker_delta` dan klaster likuidasi terkini masih mendukung posisi `UNFILLED` / `PARTIAL` / `FILLED`.

Di sisi lain, `smc-prompt-cli` harus tetap 100% bebas *hard dependency* MCP (tetap bekerja untuk FX/CFD, MT5, offline CSV, dan chat web tanpa MCP) serta menjaga agar golden fixture `GOLDEN_SHA256` untuk mode `full` (offline CSV) tidak rusak.

## Keputusan
1. **Cakupan Mode & Penanda `FlowState-MCP: OPTIONAL|NONE`:**
   - Terapkan arsitektur *MCP-Optional Two-Layer* pada **`Mode: ANALYSIS`** dan **`Mode: VALIDATE`**.
   - Aturan penentuan hint: `FlowState-MCP: OPTIONAL` ketika `Cost-Model == "CRYPTO_PERP"` dan bukan *offline CSV* (`provider != "offline-csv"`); selainnya (`FX_CFD` atau `offline-csv`) bernilai **`NONE`**.
   - Pada template `payload-only` (`prompt_template_payload_only.j2` dan `validate_setup_payload_only.j2`), sematkan `| FlowState-MCP: {{FLOWSTATE_MCP_HINT}}` di baris header protokol.
   - Pada template `compact` dan `full` (`prompt_template_compact.j2`, `prompt_template.j2`, `validate_setup_template.j2`), tampilkan 1 baris instruksi ringkas *FlowState-MCP (OPTIONAL)* **secara kondisional hanya ketika `FLOWSTATE_MCP_HINT == "OPTIONAL"`**. Desain kondisional ini menjaga agar output mode `full` untuk offline CSV (`GOLDEN_SHA256`) tetap 100% identik secara byte-for-byte.

2. **Paket Call MCP Default (Opsi A — Hemat Token & Tajam):**
   - Ketika `FlowState-MCP: OPTIONAL` dan Agent memiliki akses FlowState Vault MCP, `smc-analyst` memanggil:
     1. **`coin(symbol)` (Wajib):** 1 call untuk `taker_delta` multi-window, OI agregat 5 bursa & delta, `volume_zscore`, `liq_long/short` per koin, `long_short_account_ratio_binance`, `funding_8h_pct`, anchored VWAP, status sweep PDH/PDL, dan `news_24h`.
     2. **`hyperliquid(symbol)` (Wajib):** peta klaster likuidasi wallet besar (`liquidation_map` & `nearest`) untuk validasi magnet DOL/TP dan *SL Magnet Check*.
     3. **`correlation(symbol)` (Kondisional):** dipanggil **hanya jika** payload tidak memiliki `SMT_CONTEXT_LINE` (mis. altcoin tanpa `--smt-symbol`) guna mengecek `correlation_with_btc` dan peer MST terdekat.
   - **Dilarang / Dilewati:** `levels` (100% subset `coin`), `candles` (mencegah halusinasi terhadap Layer A deterministik), `screener`, `liquidations` market-wide, `sectors`, serta `journal_*`/`trade_plans`.

3. **Peran *Confluence Modifier (MCP)* & *Soft Risk Guardrail*:**
   - Seluruh angka dari FlowState Vault wajib diberi label **`[FAKTA-MCP]`** (terpisah dari `[FAKTA]` OHLC Layer A).
   - Data `[FAKTA-MCP]` tidak pernah menjadi *hard gate* tunggal yang menolak setup ketika MCP offline atau simbol tidak tersedia di Hyperliquid (*graceful skip*).
   - **Aturan Operasional `Mode: ANALYSIS`:**
     - **SL Magnet Check:** Jika SL struktural berada tipis (`≤0,35%`) di depan klaster likuidasi signifikan pada `hyperliquid.nearest`, tandai **`[SL Magnet Risk]`** di Alasan SL dan sarankan pelebaran SL ke balik klaster (selama RRR `Blended → TP2 ≥ 1:2`) atau turunkan *confidence*.
     - **Order Flow & Dead Market Soft Downgrade:** Jika `volume_zscore_4h < -0.5` & `|oi_change_4h_pct| < 0.5%` (*dead market*), atau breakout/continuation berlawanan dengan `taker_delta_15m/1h` (divergen melawan arah setup), tahan status maksimal **`PENDING`** (jangan `ACTIVE`) dan turunkan skor Poin ke-4 rubrik `0–5`.
     - **Hyperliquid Caveat:** Wajib dicatat secara ringkas bahwa peta likuidasi hanya mewakili wallet besar publik di Hyperliquid (bukan *full CEX DOM*).
   - **Aturan Operasional `Mode: VALIDATE`:**
     - **`UNFILLED`:** Gunakan `taker_delta_15m/1h` + `liq_long/short_15m/1h` untuk memperkuat diagnosis front-run/exhaustion, serta `volume_zscore` untuk menilai peluang harga menjemput E2.
     - **`PARTIAL` / `FILLED`:** Gunakan `hyperliquid.nearest` + `taker_delta` untuk *trade management* (alasan hold bila magnet likuidasi searah TP1/TP2 masih utuh, atau dorongan geser SL ke BE / *partial* jika klaster likuidasi lawan menumpuk dekat SL disertai pembalikan `taker_delta`).

4. **Upgrade Versi Protokol ke `smc-analyst/v2`:**
   - Naikkan `SKILL_PROTOCOL_VERSION` di `smc_prompt/config.py` dari `"smc-analyst/v1"` menjadi **`"smc-analyst/v2"`**.
   - Alasan: menambahkan perilaku *tool-calling* MCP yang sebelumnya tidak ada di `v1`; dengan menaikkan versi, *Version Guard* di `SKILL.md` lama akan otomatis memperingatkan pengguna di baris pertama agar menjalankan ulang `smc-prompt --export-skill` dan menyinkronkan skill `@smc-analyst`.

## Relasi dengan ADR Terdahulu
- **Memperluas ADR-0011** (*breaking protocol version bump* `smc-analyst/v1` → `smc-analyst/v2`): mempertahankan 6 bagian `Mode: ANALYSIS`, 5 verdict `Mode: VALIDATE`, dan golden fixture `GOLDEN_SHA256` mode `full` offline CSV.
- **Memperluas ADR-0012 & ADR-0013:** menyamakan pola *MCP-Optional Two-Layer* dan label `[FAKTA-MCP]` antara `smc-outlook/v1` dan `smc-analyst/v2`.

## Konsekuensi & Kompromi
- **Positif:**
  - Setup dan validasi kripto perpetual kini menggabungkan struktur OHLC/QT/SSMT deterministik (`[FAKTA]`) dengan order flow 5 bursa, crowding ritel, dan peta magnet likuidasi Hyperliquid (`[FAKTA-MCP]`).
  - *Version Guard* menjamin pengguna tidak diam-diam memakai `SKILL.md` v1 yang usang tanpa menyadarinya.
  - Tetap 100% aman untuk FX/CFD, MT5, offline CSV, dan lingkungan LLM tanpa MCP.
- **Kompromi / Risiko:**
  - Pengguna perlu menjalankan ulang `smc-prompt --export-skill` dan memperbarui salinan skill `@smc-analyst` di semua Agent/IDE yang dipakai.
  - Menambah 2–3 tool call MCP per analisis kripto di sisi Agent (ditahan tetap ringkas oleh Opsi A).
