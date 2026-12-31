# Riset: Integrasi Data FlowState Vault MCP untuk Optimasi `smc-analyst` & Fitur Setup `smc-prompt-cli`

- **Tanggal:** 2026-12-31
- **Objek Riset:** FlowState Vault MCP (11 tools, diuji empiris live pada `2026-12-31T14:03Z`) vs `smc-prompt-cli` (`Mode: ANALYSIS`, `Mode: VALIDATE`, `analyst_skill_template.md.j2`, `prompt_template_payload_only.j2`, `validate_setup_payload_only.j2`)
- **Sumber Primer:**
  - Respons live & skema deklarasi 11 tool FlowState Vault MCP (`coin`, `levels`, `candles`, `screener`, `sectors`, `liquidations`, `hyperliquid`, `correlation`, `journal_stats`, `journal_trades`, `trade_plans`).
  - Source code & dokumen domain `smc-prompt-cli`: `smc_prompt/templates/analyst_skill_template.md.j2`, `smc_prompt/templates/outlook_skill_template.md.j2`, `smc_prompt/templates/prompt_template_payload_only.j2`, `smc_prompt/templates/validate_setup_payload_only.j2`, `smc_prompt/config.py`, `smc_prompt/template_renderer.py`, `smc_prompt/setup_validator.py`, `GLOSSARY.md`, `docs/adr/0011-prompt-token-optimization-and-skill-split.md`, `docs/adr/0012-market-outlook-mode-and-skill.md`, dan `docs/adr/0013-outlook-level-state-and-tradability-gate.md`.

---

## Ringkasan Eksekutif

**Ya — ada data bernilai sangat tinggi di FlowState Vault MCP yang saat ini belum dimanfaatkan oleh `smc-analyst` (`Mode: ANALYSIS` & `Mode: VALIDATE`), dan secara langsung menutup celah struktural terbesar pada fitur pembuatan & validasi setup kripto perpetual.**

Saat ini:
- Mode `--outlook` (`smc-outlook/v1`) sudah mengadopsi pola **MCP-Optional Two-Layer** (`FlowState-MCP: OPTIONAL|NONE` pada header payload) dan memakai `coin`, `liquidations`, serta `screener` (`ADR-0012`, `ADR-0013`, `smc_prompt/templates/outlook_skill_template.md.j2:20-29`).
- Sebaliknya, `Mode: ANALYSIS` dan `Mode: VALIDATE` (`smc-analyst/v1`) **belum memiliki penanda `FlowState-MCP:` di header payload** (`smc_prompt/templates/prompt_template_payload_only.j2:1`, `smc_prompt/templates/validate_setup_payload_only.j2:1`) dan **belum memiliki protokol `[FAKTA-MCP]`** di `analyst_skill_template.md.j2`. Data derivatif yang ada di payload saat ini hanya berasal dari Binance tunggal (`DERIVATIVES_CONTEXT_LINE`), tanpa order flow (`taker_delta`), tanpa peta likuidasi nyata, tanpa volume z-score lintas bursa, tanpa rasio Long/Short ritel, dan tanpa anchored VWAP.

Dari 11 tool FlowState Vault MCP yang diaudit secara empiris:
1. **Tier 1 (Wajib / High Impact — 2 tool):** **`coin`** (order flow `taker_delta` 8 jendela, OI agregat 5 bursa & delta 8 jendela, `volume_zscore`, `liq_long/short` per koin, `long_short_account_ratio_binance`, `funding_8h_pct`, anchored VWAP, dan status sweep PDH/PDL) dan **`hyperliquid`** dengan parameter `symbol` (peta klaster likuidasi wallet besar ±20% per bucket 1% + 15 posisi likuidasi terdekat beserta harga eksak dan leverage).
2. **Tier 2 (Opsional / Situasional untuk Altcoin — 2 tool):** **`sectors`** (rotasi sektor RRG `Leading/Improving/Weakening/Lagging` + money flow sektor 24h) dan **`correlation`** (korelasi terhadap BTC & tetangga terdekat di *Minimum Spanning Tree* / MST).
3. **Tier 3 (Redundan / Tidak Cocok untuk Setup Single-Coin — 7 tool):** `levels` (100% subset dari `coin`), `candles` (berisiko menggeser kalkulasi deterministik Layer A), `screener` (domain pre-setup/outlook), `liquidations` (market-wide; kebutuhan per-koin sudah dicakup `coin`), serta `journal_stats`, `journal_trades`, `trade_plans` (akses nonaktif di Vault dan pengguna memakai `nitirekso`).

---

## 1. Audit Empiris 11 Tool FlowState Vault MCP

Hasil pengujian langsung pada `2026-12-31T14:03Z` (sampel `BTC` / `BTCUSDT` & market-wide):

| Tool MCP | Field Empiris Utama yang Terverifikasi | Celah `smc-prompt-cli` (`ANALYSIS` / `VALIDATE`) yang Ditutup | Relevansi untuk Setup | Tier |
|---|---|---|---|---|
| **`coin(symbol)`** | `oi_usd`, `oi_change_{5m..7d}_pct` (5 bursa), `taker_delta_{5m..7d}_usd`, `volume_zscore_{1m..24h}`, `liq_long/short_{5m..24h}_usd`, `funding_8h_pct`, `long_short_account_ratio_binance`, `prev_day_high/low_status` (`swept`/`broken`/`untouched`), `liquidity_sweep_today`, `vwap_{day,prev_day,week,prev_week,month,prev_month}` + `dist_to_vwap_*_pct`, `news_24h`, `sector` | Menutup kekosongan **order flow (taker delta)**, **partisipasi relatif (z-score)**, **konfirmasi forced liquidation pada sweep**, **counter-retail crowd ratio (L/S)**, **OI multi-window 5 bursa** (vs Binance-only + cache lokal), dan **anchored VWAP**. | **Sangat Tinggi** (1 call mencakup seluruh derivatif + level PDH/PDL/VWAP) | **Tier 1** |
| **`hyperliquid(symbol)`** | `wallets_tracked` (4.846 wallet pada sampel BTC), `liquidation_map` (bucket 1% dari `-20%` s.d. `+20%` berisi `position_usd`), `nearest` (15 posisi besar terdekat: `side`, `position_usd`, `liquidation_price`, `distance_pct`, `leverage`, `entry`). Tanpa `symbol`: `most_bought`/`most_sold` whale trades `≥$100k` & `liquidations_near` (±5%). | Menutup keterbatasan Bagian 2a `analyst_skill_template.md.j2:46` yang sebelumnya hanya mengandalkan proxy mekanis. Memberikan **klaster likuidasi nyata** untuk validasi **DOL / TP magnet** dan **proteksi SL** agar tidak ditaruh tepat di depan magnet likuidasi. | **Sangat Tinggi** (khusus kripto likuid yang ditracking Hyperliquid) | **Tier 1** |
| **`sectors(timeframe)`** | `quadrant` (`Leading`, `Improving`, `Weakening`, `Lagging`), `relative_strength`, `relative_momentum` (basis 100), `return_pct`, `vs_market_pct`, `taker_delta_24h_usd`, `oi_change_24h_usd`. | Memberi konteks *tailwind vs headwind* sektoral untuk setup altcoin (mis. hindari Long agresif di sektor `Lagging` ber-taker delta negatif). | **Sedang** (paling berguna saat setup altcoin, bukan BTC) | **Tier 2** |
| **`correlation(symbol, timeframe)`** | `correlation_with_btc`, `return_pct`, `sector`, `closest` (tetangga di *Minimum Spanning Tree* / MST beserta koefisien korelasi *shrunk 20%*). | Menunjukkan apakah altcoin sedang mengikuti BTC atau *decoupled*, serta mengidentifikasi peer MST terdekat untuk konfirmasi SSMT/korelasi. | **Sedang** (berguna bila `--smt-symbol` tidak dipasang manual) | **Tier 2** |
| **`liquidations(window)`** | `market_longs_liquidated_usd`, `market_shorts_liquidated_usd`, `recent_large` (`≥$5k`), `top_coins`. | Konteks market-wide flush. Untuk single-coin setup, metrik `liq_long/short_{5m..24h}_usd` sudah ada di `coin(symbol)`. | **Rendah** (cukup di `smc-outlook`) | **Tier 3** |
| **`levels(symbol)`** | PDH/PDL, `today_high/low_utc`, `liquidity_sweep_today`, `prev_day_*_status`, `vwap_*` + `dist_to_vwap_*_pct`. | **100% subset dari `coin(symbol)`** (terverifikasi field-by-field). Memanggil keduanya hanya memboroskan 1 round-trip dan token. | **Redundan** | **Tier 3** |
| **`screener(...)`** | Ranking 517 koin USDT perp berdasarkan OI, funding, volume z-score, taker delta, jarak VWAP/PDH/PDL. | Domain penemuan kandidat (*pre-setup* / `smc-outlook`), bukan eksekusi 1 simbol yang sudah dipilih. | **Tidak Relevan** untuk setup single-coin | **Tier 3** |
| **`candles(symbol, interval)`** | OHLCV Binance USDT perp mentah (max 300 bar). | `smc-prompt-cli` sudah menghitung seluruh struktur SMC/ICT Layer A secara deterministik dari OHLCV live (`structure_analyzer.py`). Membaca candle mentah lewat LLM justru membuka celah halusinasi. | **Dilarang / Redundan** | **Tier 3** |
| **`journal_stats`, `journal_trades`, `trade_plans`** | Saat diuji mengembalikan error `INVALID_REQUEST`: *"Journal access is off. The member can turn it on in FlowState Vault..."*. | Membutuhkan aktivasi izin khusus di Vault, sedangkan jurnal trading aktif pengguna dikelola di `nitirekso`. | **Out of Scope** (kecuali opt-in di masa depan) | **Tier 3** |

---

## 2. Pemetaan Dampak Data FlowState Vault pada `smc-analyst`

### A. Dampak pada `Mode: ANALYSIS` (Pembuatan Setup)

1. **Bagian 1 (MTF Alignment & Partisipasi Pasar):**
   - `volume_zscore_15m/1h/4h` + `oi_change_1h/4h_pct` dari `coin` memverifikasi apakah struktur LTF/MTF sedang ditopang partisipasi institusional atau sedang *dead market* (`volume_zscore_4h < -0.5` & OI datar).
   - `vwap_day` / `vwap_week` (`dist_to_vwap_*_pct`) memberi jangkar nilai wajar (*mean value*): membantu menilai apakah harga sedang terlalu *overextended* jauh dari VWAP saat ingin mengejar Continuation, atau justru sedang retest sehat tepat di pertemuan FVG/OB + VWAP.

2. **Bagian 2 (Pemetaan Likuiditas & Inducement — Upgrade Signifikan):**
   - Saat ini `analyst_skill_template.md.j2:46` hanya memetakan proxy mekanis (*"bukan data DOM asli"*).
   - Dengan `hyperliquid(symbol)` (`liquidation_map` & `nearest`), analis memperoleh `[FAKTA-MCP]` posisi klaster likuidasi wallet besar yang bisa dibandingkan langsung dengan swing/EQH/EQL Layer A.
   - Dengan `coin(symbol)` (`liq_long/short_15m/1h/4h_usd` + `liquidity_sweep_today`), analis dapat memverifikasi apakah sebuah `wick_sweep`/`reclaim_sweep` pada payload benar-benar diiringi *forced liquidation* (stop hunt valid) atau sekadar wick kering.

3. **Bagian 3 (Draw on Liquidity = Target TP1/TP2):**
   - Klaster `liquidation_map` besar di sisi target (mis. pada sampel BTC: `$9.84M` di `+1%..+2%` dan `$12.33M` di `+2%..+3%`, serta posisi individual `$2.04M` di `51,592.1` dan `$2.09M` di `51,669.7`) memperkuat seleksi TP1/TP2 ketika berimpit dengan BSL/SSL/PDH/PDL/EQH Layer A.

4. **Bagian 4 (Mode Eksekusi: Continuation vs Sweep/Reversal):**
   - **Validasi Breakout / Continuation:** Breakout Range Box (`broken` ≥2 close) menjadi jauh lebih kredibel jika disertai `taker_delta_15m/1h` searah + `oi_change_1h/4h_pct > 0` (posisi baru masuk searah). Sebaliknya, jika harga naik tetapi `taker_delta` negatif tajam dan `oi_change` turun (*short covering* semata), itu sinyal peringatan *exhaustion / fakeout*.
   - **Validasi Sweep / Reversal (Counter-Retail):** Kombinasi `long_short_account_ratio_binance` ekstrem + `funding_8h_pct` timpang + `liq_long/short_15m/1h` melonjak + pembalikan `taker_delta_15m` searah HTF menjadi bukti kuantitatif *Counter-Retail Logic*.

5. **Bagian 5 (Trading Plan — Proteksi Stop Loss & Penyesuaian Risk):**
   - **SL Magnet Check:** Jika SL struktural dari OHLC berada tipis di depan klaster likuidasi besar `hyperliquid.nearest` (mis. selisih `<0.3%` sebelum klaster jutaan USD), analis dapat memberi peringatan tegas agar SL dilebarkan ke balik klaster (jika RRR masih `≥1:2`) atau menolak setup jika menjadi tidak efisien.
   - **Headline Risk:** Jika `news_24h` melonjak tinggi, analis dapat mencatat risiko volatilitas berita secara singkat di alasan SL/catatan risiko.

6. **Bagian 6 (Rubrik Skor 0–5):**
   - Poin ke-4 pada rubrik (`analyst_skill_template.md.j2:71-74`) saat ini sudah mencakup *"SSMT/Funding"*. Data `[FAKTA-MCP]` (`taker_delta`, `oi_change`, `volume_zscore`, `L/S ratio`, `hyperliquid` liquidation alignment) dapat masuk secara alami sebagai penguat atau penurun *confidence* (mis. konfluensi penuh mendukung High `4–5/5`, sedangkan divergensi order flow / crowding melawan arah setup menurunkan skor atau menahan status di `PENDING`).

---

### B. Dampak pada `Mode: VALIDATE` (Validasi Limit Order & Posisi Berjalan)

Data `coin(symbol)` + `hyperliquid(symbol)` ternyata juga sangat kuat untuk `Mode: VALIDATE` (`validate_setup_payload_only.j2`):
- **Saat `Order-Status: UNFILLED` (Pending Limit):**
  - Jika harga belum menyentuh E1 tetapi `taker_delta_15m/1h` sudah agresif menjauh searah TP1 dan `liq` sisi lawan sudah terpicu → memperkuat diagnosis **Front-Run / Exhaustion** (jangan kejar, siap batalkan limit).
  - Jika `oi_change` dan `volume_zscore` anjlok drastis (*dead market*), peluang jemput E2 (`ce`/`mt`) menurun atau butuh waktu lebih lama.
- **Saat `Order-Status: PARTIAL` atau `FILLED` (Trade Management):**
  - Cek apakah masih ada klaster likuidasi besar (`hyperliquid.nearest`) di jalur menuju TP1/TP2 (alasan kuat *hold* menuju TP) atau justru terbentuk klaster likuidasi besar di belakang harga dekat SL + `taker_delta` berbalik melawan posisi (alasan kuat geser SL ke BE / *partial close*).

---

## 3. Keselarasan Arsitektur & Batasan Kritis

1. **Tetap Mematuhi `MCP-Optional Two-Layer` (`ADR-0012`, `GLOSSARY.md:237-239`):**
   - `smc-prompt-cli` lokal **tidak** memanggil MCP server secara langsung (tanpa *hard dependency*).
   - CLI cukup menyematkan penanda `FlowState-MCP: OPTIONAL` (untuk `Cost-Model: CRYPTO_PERP`) atau `FlowState-MCP: NONE` (untuk `FX_CFD` / `offline-csv`) pada baris header payload — persis seperti `outlook_payload_only.j2:1`.
   - Di lingkungan tanpa MCP (chat web biasa, FX/Gold/MT5, atau offline CSV), `smc-analyst` tetap bekerja 100% mandiri tanpa pesan error.

2. **Kewajiban Label `[FAKTA-MCP]` & Batasan Data Hyperliquid:**
   - Seluruh angka dari FlowState Vault wajib diberi label **`[FAKTA-MCP]`** (konsisten dengan `smc-outlook/v1`), terpisah dari `[FAKTA]` OHLC Layer A.
   - **Caveat Wajib Hyperliquid:** `hyperliquid(symbol)` hanya melacak posisi wallet besar publik di bursa **Hyperliquid** (tidak mencakup seluruh CEX dan bukan *full DOM/order book*), serta beberapa altcoin kecil/baru mungkin tidak tersedia di Hyperliquid (harus *graceful skip* bila kosong/tidak ditemukan).

3. **Kompatibilitas Protokol (`smc-analyst/v1` vs `v2`):**
   - Menambahkan `FlowState-MCP: OPTIONAL|NONE` di header payload bersifat **non-breaking** bagi parser lama jika diperlakukan opsional (serupa bagaimana `ADR-0013` memperluas `smc-outlook/v1` tanpa *version bump*), **kecuali** jika kontrak output atau struktur header berubah signifikan dan pengguna menginginkan *Version Guard* memaksa ekspor ulang `SKILL.md`. Ini perlu diputuskan saat sesi `/grill-with-docs`.

4. **Efisiensi Token & Jumlah Call MCP:**
   - Untuk menjaga latensi rendah dan hemat token pada setup single-coin, protokol MCP sebaiknya dibatasi ketat ke **2 call inti (`coin` + `hyperliquid`)** sebagai default, dan membatasi `sectors`/`correlation` hanya bila kondisi tertentu terpenuhi (mis. altcoin non-BTC atau `--smt-symbol` kosong) — atau tidak dipanggil sama sekali jika ingin ultra-ringkas.
