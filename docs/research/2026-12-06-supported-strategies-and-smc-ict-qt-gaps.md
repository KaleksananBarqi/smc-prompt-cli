# Riset: Kapabilitas Strategi Saat Ini dan Celah Implementasi Model SMC, ICT, & Quarterly Theory di `smc-prompt-cli`

- **Tanggal:** 2026-12-06
- **Konteks Proyek:** `smc-prompt-cli` (Layer A deterministik Python `[FAKTA]` + Layer B Jinja2 prompt `[INFERENSI]`/`[SPEKULASI]`)
- **Riset Pendahulu:**
  - [2026-12-05-quarterly-theory-prompt-models.md](2026-12-05-quarterly-theory-prompt-models.md)
  - [2026-12-05-quarterly-theory-prompt-timing-and-pinets.md](2026-12-05-quarterly-theory-prompt-timing-and-pinets.md)
- **Sumber Primer yang Diaudit:**
  - Mesin analisis & kontrak data: `smc_prompt/structure_analyzer.py`, `smc_prompt/quarterly_theory.py`, `smc_prompt/market_context.py`, `smc_prompt/market_acquisition.py`, `smc_prompt/trade_plan.py`, `smc_prompt/setup_validator.py`, `smc_prompt/review_renderer.py`, `smc_prompt/template_renderer.py`, `smc_prompt/models.py`, `smc_prompt/config.py`, `smc_prompt/cli.py`, `smc_prompt/interactive.py`
  - Sumber data & integrasi: `smc_prompt/data_fetcher.py`, `smc_prompt/mt5_source.py`, `integrations/pinescript/QuarterlyTheory.pine`, `integrations/mt5/SmcPromptBridge.mq5`
  - Template prompt: `smc_prompt/templates/prompt_template.j2`, `smc_prompt/templates/validate_setup_template.j2`
  - Spesifikasi & keputusan arsitektur: `docs/DESIGN_SPEC.md`, `docs/adr/0008-quarterly-theory-prompt-context-ifvg-and-ssmt.md`, `GLOSSARY.md`, `README.md`

---

## Ringkasan Eksekutif

1. **Apa yang sudah diselesaikan dengan baik saat ini?**
   `smc-prompt-cli` saat ini paling matang untuk **6 kelompok strategi/model paten**:
   - **Liquidity Sweep (IDM) + Pullback FVG/OB Retracement** (inti SMC/ICT *Sweep/Reversal*).
   - **ICT 2022 Mentorship Model** *(parsial-kuat pada level struktur & FVG/IFVG, tetapi masih mengandalkan LLM untuk deteksi MSS dan masih memiliki celah waktu Killzone/PDH-PDL)*.
   - **Quarterly Theory Intraday (`TWO/TDO/TLO/TNYO`, `Asia Q1 Range` + `Q1 Barometer`, `IFVG`, `Clean Turtle Soup`, dan `Auto Normal/Hidden SSMT` pasangan positif 1-on-1)**.
   - **Trend Continuation (Aligned MTF/LTF + Proximity POI $\le 1.5\times\text{ATR}$)**.
   - **Horizontal Range Mean-Reversion (*Deviation-First*) & Post-Range Breakout/Transition** (dukungan Layer A paling deterministik bersama guard `Broadening/Chop`, `Contraction/Squeeze`, `Too Narrow`, `Middle Chop Zone`, dan `Exhaustion Risk`).
   - **Anti-Front-Run Dual-Entry (`40%/60%` Blended `1R`) + Setup Integrity Validator & Post-Trade MFE/MAE Excursion Review**.

2. **Apa yang seharusnya bisa diimplementasikan (data/infrastruktur sudah ada) namun belum didukung?**
   Dengan data OHLCV multi-timeframe, konversi zona waktu `America/New_York` (DST-aware), multi-pair fetcher (`market_context.py`), `real_volume`/`tick_volume` MT5, serta endpoint publik Binance Futures yang sudah dimiliki sistem, ada **11 celah besar** yang secara teknis sangat layak diimplementasikan namun belum tersedia atau belum lengkap:
   1. **ICT Silver Bullet Windows** (`03:00–04:00`, `10:00–11:00`, `14:00–15:00 NY`) & penandaan FVG berbasis jendela waktu.
   2. **ICT Killzones DST-Aware + `08:30`/`09:30 NY Open` + True Opens Lengkap** (`19:30`, `13:30`, `TMO`, `TYO`).
   3. **Ekstraksi Eksplisit `PDH/PDL`, `PWH/PWL`, London/NY Session High-Low, `NDOG`/`NWOG`, dan `Volume Imbalance`** (sekaligus menutup *blind spot* 2-bar lag fractal pada `1d`).
   4. **Deteksi Deterministik `MSS`/`CHoCH` Event & `CISD` (*Change in State of Delivery*)** di Layer A.
   5. **Breaker Block, Mitigation Block, Rejection Block, dan BPR (*Balanced Price Range*)** (saat ini OB `invalidated` justru dibuang dan irisan FVG tidak dihitung).
   6. **Optimal Trade Entry (`OTE 0.618 / 0.705 / 0.786`) & Proyeksi Fibonacci / Standard Deviation (`-1SD` s.d. `-4SD`)** pada `Dealing Range`.
   7. **Siklus QT Lengkap (`Yearly`, `Quarterly`, `Monthly`, `Micro 22.5m`) & `Monthly SSMT` (`4H`)** di mesin Python agar setara dengan `QuarterlyTheory.pine`.
   8. **Korelasi Triad 3-Aset, Pasangan Invers (`DXY`), & 5 Cracks QT Lanjutan (`PSP`, `PC`, `PG`, `SMT Fill`, `SMT MSS`)**.
   9. **Kesenjangan Konteks QT & SSMT pada Mode `--validate-setup`, `--review`, dan `--input-csv`**.
   10. **Pengayaan Basis Spot-Perp & Orderflow Derivatif Publik Binance** (`markPrice` vs `indexPrice` dari `/fapi/v1/premiumIndex`, Taker Buy/Sell Ratio, Long/Short Ratio, serta OI Delta pada Bitunix/MEXC/Gate).
   11. **Jembatan Data Pine Script / TradingView (`QuarterlyTheory.pine`) ↔ CLI** serta perbaikan minor `_INTERVAL_MINUTES` untuk `3d`/`1M`.

---

## Bagian 1 — Strategi & Model Paten yang Bisa Diselesaikan dengan Baik Saat Ini

### 1.1 Arsitektur 2-Lapis: Batas Kemampuan Sistem

Sesuai `docs/DESIGN_SPEC.md:13-22` dan `README.md:57-69`, `smc-prompt-cli` membagi analisis menjadi dua lapisan tegas:
- **Layer A (Python Deterministik — `[FAKTA]`):** Menghitung `ATR(14)`, rasio kompresi volatilitas, volume relatif, swing fraktal berstatus (`untested`, `wick_sweep(Nc)`, `reclaim_sweep(Nc)`, `pending_break`, `broken`), `StructureClass`, `MarketRegime` 5 kelas, `Dealing Range` & `EQ (50%)`, `RangeBox`, `Equal Highs/Lows`, `FVG` (`ce`, `filled`, `inverted`), `OrderBlock` (`mt`, `unmitigated`/`tapped`), `Clean Turtle Soup`, fakta **Quarterly Theory** (`QT_CONTEXT_BLOCK`), serta **Auto-SSMT** (`BTC_BENCHMARK_LINE` & `SMT_CONTEXT_LINE`).
- **Layer B (Template Prompt — `[INFERENSI]` / `[SPEKULASI]`):** Menginstruksikan LLM (`smc_prompt/templates/prompt_template.j2`) untuk menggabungkan fakta Layer A dan tabel candle mentah CSV menjadi narasi HTF DOL, pemetaan Inducement (IDM), mode eksekusi, Dual-Entry, dan skor konfluensi 0–5.

> **Implikasi Penting:** Strategi yang hanya membutuhkan komponen Layer A di atas + penalaran teks LLM berjalan sangat baik. Namun, pola yang tidak dihitung di Layer A dan kebetulan berada di luar jendela render tail CSV (`20` HTF, `30` MTF, `40` LTF di `smc_prompt/config.py:486-488`) berisiko tidak terlihat oleh LLM jika tidak menggunakan `--full-candles`.

---

### 1.2 Katalog Strategi & Model Paten yang Didukung Baik

#### 1. Model Pullback / Reversal Berbasis Liquidity Sweep (IDM → MSS → FVG / OB)
- **Status Dukungan:** **Kuat (Hibrida Deterministik + LLM).**
- **Bukti Implementasi Primer:**
  - Deteksi swing fraktal N-bar (`N=5`), filter pemisahan `0.5 × ATR`, dan post-pass alternasi `H/L/H/L` di `detect_swings()` & `enforce_alternation()` (`smc_prompt/structure_analyzer.py:269-358`, `smc_prompt/config.py:466`).
  - Status likuiditas 5 tingkat + umur sweep (`Nc`) via `compute_level_status_with_age()` (`smc_prompt/structure_analyzer.py:776-829`) yang membedakan manipulasi 1–2 candle (`wick_sweep(Nc)`, `reclaim_sweep(Nc)`) dari penembusan struktural (`pending_break`, `broken` $\ge 2$ close berturut-turut).
  - Kolam likuiditas aktif `EQH/EQL` yang menyaring level `broken` dan memvalidasi sisi harga via `detect_equal_levels()` (`smc_prompt/structure_analyzer.py:467-535`).
  - `Dealing Range` + `EQ (50%)` untuk validasi `DISCOUNT`/`PREMIUM` via `select_dealing_range_bounds()` dan `format_dealing_range_summary()` (`smc_prompt/structure_analyzer.py:1081-1157`).
  - POI mekanis: `detect_fvg()` dengan 50% `ce` (`smc_prompt/structure_analyzer.py:600-665`, `smc_prompt/models.py:183-188`) dan `detect_order_blocks()` (FVG-linked OB) dengan 50% `mt` (`smc_prompt/structure_analyzer.py:673-768`), disaring radius jarak `<= 5.0 × ATR` pada MTF/LTF (`smc_prompt/template_renderer.py:279-298`, `smc_prompt/config.py:478`).
  - Playbook `Mode Sweep / Reversal` & pemetaan IDM (Bagian 2b) vs DOL (Bagian 3) di `smc_prompt/templates/prompt_template.j2:166-192`.
- **Batasan Nyata:** Pemisahan mana swing yang menjadi **Inducement (IDM)** vs **DOL**, serta konfirmasi **MSS/CHoCH** (`prompt_template.j2:31`), masih didelegasikan ke LLM menggunakan status swing + tabel CSV mentah.

#### 2. ICT 2022 Mentorship Model (HTF DOL + Sweep + LTF Displacement FVG + Retracement)
- **Status Dukungan:** **Baik untuk Intraday (`--preset balanced`, `intraday`, `sniper`).**
- **Bukti Implementasi Primer:**
  - Alignment 3-tier `HTF > MTF > LTF` via `TIMEFRAME_PRESETS` (`smc_prompt/config.py:43-49`: `intraday 1d/1h/15m`, `balanced 4h/1h/15m`, `sniper 4h/1h/5m`, `scalp 1h/15m/5m`, `swing 1d/4h/1h`).
  - `detect_fvg()` mewajibkan jarak gap $\ge 0.1 \times \text{ATR}$ (`smc_prompt/config.py:474`, `smc_prompt/structure_analyzer.py:623-641`) sehingga setiap FVG yang muncul sudah menyaring inefisiensi mikro/sub-noise dan merepresentasikan *displacement*.
  - Penambahan **Inverse FVG (`inverted_bull(Nc)` / `inverted_bear(Nc)`)** via `_fvg_inversion()` (`smc_prompt/structure_analyzer.py:580-597`) dan `_render_fvg_table()` (`smc_prompt/template_renderer.py:301-394`) serta `detect_clean_turtle_soup()` (`smc_prompt/structure_analyzer.py:848-897`) memperkuat variasi trigger LTF modern (*sweep + IFVG*).
- **Batasan Nyata:** Belum ada deteksi deterministik MSS event maupun Killzone DST-aware (lihat Bagian 2 poin 1–4).

#### 3. Quarterly Theory (QT) Intraday & Multi-Asset SSMT Model
- **Status Dukungan:** **Baik (Tier 1 & Tier 2 terimplementasi per `ADR-0008`).**
- **Bukti Implementasi Primer:**
  - `describe_qt_moment()` (`smc_prompt/quarterly_theory.py:198-275`): memetakan waktu UTC ke `America/New_York` (otomatis EST/EDT) untuk `Daily (Q1-Q4)`, `90m (Q1-Q4)`, `Weekly (Q1 Sen–Q4 Kam, Jumat Non-Q)`, `Macro Windows` (`09:45–10:15`, `10:45–11:15`, `11:45–12:15 NY`), dan `is_best_ny_90m` (`09:00–10:30 NY`).
  - `extract_qt_price_context()` (`smc_prompt/quarterly_theory.py:912-1020`): mengekstrak harga pembukaan dari *fetch window* penuh (mengatasi pemotongan render tail 40 bar LTF) untuk **`TWO` (Sen 18:00 NY)**, **`TDO` (00:00 NY + `_compute_tdo_cross_note` 684-726)**, **`TLO` (01:30 NY)**, **`TNYO` (07:30 NY)**, dan **`Asia Q1 Range` (`18:00–00:00 NY`)** lengkap dengan **Q1 Barometer** (`Tight <0.40x`, `Normal 0.40x–0.80x`, `Overextended >0.80x` vs `ATR_1d`) serta status sweep High/Low (`801-909`). Hasilnya disuntikkan ke prompt melalui `QT_CONTEXT_BLOCK` (`smc_prompt/templates/prompt_template.j2:19-21`).
  - Instruksi `prompt_template.j2:162-165, 183-184, 225` memisahkan tegas **Manipulation (*Judas Swing* berlawanan HTF Bias → Reversal)** vs **Expansion (tembus TDO searah HTF DOL dengan displacement → Continuation)**, disiplin `PENDING` di Q1, dan *DOL Exhaustion* di Q4.
  - **Auto Normal & Hidden SSMT:** `detect_sequential_smt()` (`smc_prompt/quarterly_theory.py:1107-1215`) membandingkan 2 kuartal berurutan pada Timeframe Sync (`90m` di `5m`, `Daily` di `15m`, `Weekly` di `1h`/`4h`), dijalankan otomatis oleh `fetch_btc_benchmark_context()` (`smc_prompt/market_context.py:493-600`) untuk altcoin vs `BTCUSDT` dan `fetch_smt_correlation_context()` (`679-776`) untuk pasangan `_DEFAULT_SMT_PAIRS` (`40-58`: `XAUUSD↔XAGUSD`, `EURUSD↔GBPUSD`, `BTC↔ETH`, `US100/NAS100/USTEC↔US500/SPX500`) atau `--smt-pair`.
- **Batasan Nyata:** Belum mencakup `Monthly SSMT`, pasangan invers (`DXY`), Triad 3-aset, maupun 5 *cracks* lanjutan (`PSP/PC/PG/SMT Fill/SMT MSS`).

#### 4. Trend Continuation Model (Aligned MTF/LTF + Proximity POI)
- **Status Dukungan:** **Kuat.**
- **Bukti Implementasi Primer:**
  - `Mode Continuation` di `smc_prompt/templates/prompt_template.j2:180-181`: aktif saat MTF searah bias HTF, struktur LTF sudah searah atau mencetak `pending_break`/`broken` (BOS/MSS) searah bias, dan terdapat `Unfilled FVG` / `Unmitigated OB` LTF dekat harga (`<= 1.5 × ATR LTF`).
  - Mendukung pengecualian wajib sweep IDM dalam saat tren kuat (didukung definisi `Inducement (IDM)` di `GLOSSARY.md:31`).
  - Untuk aset kripto, didukung konteks derivatif `Funding Rate`, `Open Interest`, dan `OI Delta 4H` (`smc_prompt/data_fetcher.py:283-340`, `smc_prompt/market_context.py:128-148`) untuk mendeteksi tren sehat vs kondisi *crowded/over-leveraged*.

#### 5. Horizontal Range Mean-Reversion (*Deviation-First*) & Post-Range Breakout/Transition Playbook
- **Status Dukungan:** **Sangat Kuat (Paling Matang Secara Deterministik di Layer A).**
- **Bukti Implementasi Primer:**
  - `detect_range_swings()` (`smc_prompt/structure_analyzer.py:361-390`) menjaga pantulan pada batas datar tanpa ter-merge oleh radius `detect_swings()`.
  - `detect_range_box()` & `_select_boundary_cluster()` (`smc_prompt/structure_analyzer.py:1160-1390`) menghitung batas `RangeBox` (toleransi `0.35 × ATR`), `EQ (50%)`, `position_pct`, klasifikasi zona (`EXTREME LOW <=25%`, `EXTREME HIGH >=75%`, `MIDDLE CHOP ZONE 25%-75%`, `BELOW/ABOVE RANGE`), `is_too_narrow` (`< 2.0 × ATR`), `high_touches`/`low_touches` (`>= 4` memicu `[Exhaustion Risk]` di `smc_prompt/template_renderer.py:525-534`), dan sweep recency batas range (`_resolve_boundary_status`, `1245-1278`).
  - `classify_market_regime()` (`smc_prompt/structure_analyzer.py:1408-1503`) memisahkan otomatis `Trending`, `Horizontal Range`, `Contraction/Squeeze`, `Broadening/Chop`, dan `Breakout/Transition`, dibantu `compute_volatility_compression()` (`172-207`, rasio ATR vs 50 bar) dan `compute_relative_volume()` (`215-261`, spike $\ge 1.5\times$).
  - Aturan ketat di `prompt_template.j2:154-158, 174, 182, 185-187, 226`: memblokir `Broadening/Chop` (`NO VALID SETUP`), melarang mean-reversion di `Contraction/Squeeze` dan `Middle Chop Zone 25%–75%`, mewajibkan *Deviation-First* (`wick_sweep`/`reclaim_sweep` segar `<= 5c` MTF / `<= 8c` LTF) pada `Mode Range Mean-Reversion`, serta mewajibkan syarat kumulatif 3 langkah untuk `Mode Breakout` (`broken >=2 close` + `displacement` FVG/Volume Spike + `pullback/retest`).

#### 6. Anti-Front-Run Dual-Entry Execution, Setup Integrity Validation, & Excursion Review
- **Status Dukungan:** **Kuat & End-to-End Deterministik.**
- **Bukti Implementasi Primer:**
  - Skema Dual-Entry di `prompt_template.j2:193-220` dan `TradePlan` (`smc_prompt/trade_plan.py:25-136`): `Entry 1 (40%, Proximal Edge + 0.10 × ATR_LTF)`, `Entry 2 (60%, ce/mt/post-sweep)`, dan `Blended Entry (0.4×E1 + 0.6×E2)` sebagai basis `1R` & `RRR`.
  - `--validate-setup` via `analyze_setup()` (`smc_prompt/setup_validator.py:171-326`) & `validate_setup_template.j2`: menghitung *Closest Approach*, *Target Travel Ratio* (mendeteksi `FRONT_RUNNED` bila $\ge 60\%$ menuju TP1 di `smc_prompt/config.py:521`), `FRESH`, `DOL_REACHED`, `PARTIAL_IN_PLAY`, `STOPPED_OUT`, `TP1_REACHED`, `TP2_REACHED`, serta `TRIGGERED`.
  - `--review` via `compute_excursion()` (`smc_prompt/trade_plan.py:302-625`) & `render_review_markdown()` (`smc_prompt/review_renderer.py:324-542`): melaporkan `SessionStats`, **MFE/MAE** dalam poin & kelipatan `R`, *First-Touch Sequence* candle-demi-candle, `first_fill_killzone`, dan `structure_block` Layer A opsional (`smc_prompt/market_acquisition.py:553-558`).

---

## Bagian 2 — Strategi & Model Paten (SMC, ICT, QT) yang Seharusnya Bisa Diimplementasikan Namun Belum Didukung

Seluruh gap di bawah ini **tidak memerlukan data berbayar baru** (cukup dengan OHLCV multi-timeframe, timestamp NY DST-aware, multi-pair fetcher di `market_context.py`, tick volume MT5, dan API publik Binance Futures yang sudah tersedia di repo).

### 1. ICT Silver Bullet Time Windows (`03:00–04:00`, `10:00–11:00`, `14:00–15:00 NY`)
- **Aturan Paten:** Mencari *liquidity sweep* (session high/low atau swing terdekat) diikuti pembentukan FVG di LTF (`1m`/`5m`/`15m`) secara eksklusif di dalam jendela 60 menit: London (`03:00–04:00 NY`), NY AM (`10:00–11:00 NY`), atau NY PM (`14:00–15:00 NY`).
- **Mengapa Seharusnya Bisa:** `quarterly_theory.py:210-213` sudah memiliki resolusi waktu `America/New_York` (DST-aware), `detect_fvg()` sudah menyimpan `birth_time` tiap FVG (`structure_analyzer.py:655`), dan preset `sniper`/`scalp` memakai LTF `5m` serta `balanced`/`intraday` memakai `15m`.
- **Celah Konkret di Kode:**
  - `describe_qt_moment()` (`smc_prompt/quarterly_theory.py:240-248`) hanya mengecek `macro_window` (`09:45–10:15`, `10:45–11:15`, `11:45–12:15 NY`) dan `is_best_ny_90m` (`09:00–10:30 NY`). Jendela Silver Bullet (`03:00–04:00`, `10:00–11:00`, `14:00–15:00 NY`) tidak ada.
  - `FVG` (`smc_prompt/models.py:160-182`) dan `_render_fvg_table()` (`smc_prompt/template_renderer.py:319-394`) tidak menandai apakah FVG lahir di dalam Silver Bullet / Killzone window.

### 2. ICT Killzones DST-Aware, `08:30` / `09:30 NY` Open, & True Opens Lengkap (`19:30`, `13:30`, `TMO`, `TYO`)
- **Aturan Paten:** ICT Killzones & NY Open (`08:30 NY` Macro/News Open, `09:30 NY` Equities Open) bergerak mengikuti DST New York (`EST` vs `EDT`), bukan jam UTC tetap. Dalam Quarterly Theory (`docs/research/2026-12-05-quarterly-theory-prompt-timing-and-pinets.md:46-54`), daftar lengkap juga mencakup **True Asia Open (`19:30 NY`)**, **True Afternoon Open (`13:30 NY`)**, **True Month Open (`TMO`, Senin penuh ke-2)**, dan **True Year Open (`TYO`, Senin pertama April)**.
- **Mengapa Seharusnya Bisa:** `ZoneInfo("America/New_York")` sudah dipakai di `quarterly_theory.py:210`, dan `_build_true_open_level()` (`quarterly_theory.py:729-798`) sudah mendukung lookup candle pembukaan untuk `target_ny` mana pun.
- **Celah Konkret di Kode:**
  - `fmt_session_killzone()` (`smc_prompt/config.py:816-830`) masih memakai jam **UTC statis** (`00-07`, `07-10`, `10-12`, `12-15`, `15-20`, `20-00 UTC`), sehingga bergeser 1 jam terhadap waktu pasar London/NY saat musim Summer (`EDT`). Masalah ini sudah dicatat di `docs/research/2026-12-05-quarterly-theory-prompt-models.md:195`, namun belum diperbaiki.
  - `extract_qt_price_context()` (`smc_prompt/quarterly_theory.py:957-997`) baru mengekstrak 4 level (`TWO`, `TDO`, `TLO`, `TNYO`). Level `19:30 NY`, `13:30 NY`, `08:30 NY`, `09:30 NY`, `TMO`, dan `TYO` belum diekstrak.

### 3. `PDH/PDL`, `PWH/PWL`, London/NY Session High-Low, `NDOG`/`NWOG`, & Volume Imbalance
- **Aturan Paten:** Model harian ICT (Daily Bias / ERL-to-IRL) dan setup *SSMT in Gap* (`docs/research/2026-12-05-quarterly-theory-prompt-timing-and-pinets.md:102`) bertumpu pada **Previous Day High/Low (`PDH/PDL`)**, **Previous Week High/Low (`PWH/PWL`)**, **London Q2 High/Low (`00:00–06:00 NY`)**, **NY AM Q3 High/Low (`06:00–12:00 NY`)**, **NDOG** (*New Day Opening Gap*, close `17:00 NY` vs open `18:00 NY`), **NWOG** (*New Week Opening Gap*, close Jumat `17:00 NY` vs open Minggu `18:00 NY`), dan **Volume Imbalance** (celah antar-*body* close-open berurutan yang tidak terisi).
- **Mengapa Seharusnya Bisa:** `cli.py:958-960` sudah memiliki seri tertutup penuh `htf_closed_full` (`1d` 140 hari) dan `mtf_closed_full` (`1h` 236 jam ≈ 9,8 hari).
- **Celah Konkret di Kode:**
  - **Blind Spot Fractal Lag pada `PDH/PDL`:** `detect_swings()` (`smc_prompt/structure_analyzer.py:312`) hanya memindai `range(half, len(candles) - half)`. Dengan `N=5` (`half=2`), **2 candle `1d` tertutup terakhir tidak pernah masuk sebagai `SwingPoint`!** Akibatnya, meski `interactive.py:432` mendeskripsikan preset default `intraday (1d/1h/15m)` sebagai *"Target PDH/PDL"*, nilai `PDH` dan `PDL` **tidak pernah diekstrak ke Layer A** dan bisa absen dari `HTF_SWINGS_TABLE` maupun `Ref HIGH/LOW`.
  - `_extract_asia_q1_range()` (`smc_prompt/quarterly_theory.py:801-909`) hanya memetakan `Asia Q1 Range (18:00–00:00 NY)` — tidak ada ekstraksi `London Q2 High/Low` maupun `NY AM Q3 High/Low`.
  - Tidak ada fungsi deteksi `NDOG`, `NWOG`, maupun `Volume Imbalance` di `smc_prompt/structure_analyzer.py`.

### 4. Deteksi Deterministik `MSS`/`CHoCH` Event & `CISD` (*Change in State of Delivery*)
- **Aturan Paten:**
  - **MSS / CHoCH:** Penembusan *body close* melewati swing berlawanan terakhir **setelah** terjadinya liquidity sweep (sering disyaratkan disertai FVG/displacement).
  - **CISD (*Change in State of Delivery*):** Penembusan *body close* melewati harga **Open** dari rangkaian candle searah terakhir sebelum sweep (*last up-close candle(s)* untuk Bearish CISD, atau *last down-close candle(s)* untuk Bullish CISD) — sinyal konfirmasi terawal ICT modern sebelum MSS klasik terbentuk.
- **Mengapa Seharusnya Bisa:** `structure_analyzer.py` sudah menghitung `swings_with_status` (`wick_sweep`/`reclaim_sweep`) dan memegang seluruh deret OHLC tertutup.
- **Celah Konkret di Kode:**
  - `docs/DESIGN_SPEC.md:45-46` dan `prompt_template.j2:31` masih menyerahkan MSS/CHoCH ke pembacaan visual tabel CSV oleh LLM.
  - Tidak ada detektor `MSS`/`CHoCH` event maupun `CISD` di `smc_prompt/structure_analyzer.py`. Pada preset `sniper`/`scalp` (`5m`), render tail 40 bar hanya mencakup 3 jam 20 menit, sehingga jika sweep + CISD/MSS terjadi sedikit lebih awal, informasi pemicunya tidak tampil terstruktur di Layer A.

### 5. Breaker Block, Mitigation Block, Rejection Block, & BPR (*Balanced Price Range*)
- **Aturan Paten:**
  - **Breaker Block:** Order Block yang gagal menahan harga setelah membentuk sweep swing ekstrem, lalu ditembus penuh oleh *body close* dan berbalik fungsi menjadi zona entry retest.
  - **Mitigation Block:** Order Block gagal yang ditembus setelah kegagalan mencetak HH/LL baru (*failure swing*).
  - **BPR (*Balanced Price Range*):** Irisan harga antara Bullish FVG dan Bearish FVG berlawanan yang saling tumpang-tindih.
  - **Rejection Block:** Zona *wick* panjang pada swing high/low yang menolak likuiditas sebelum displacement.
- **Mengapa Seharusnya Bisa:** `detect_fvg()` sudah menyimpan seluruh `FVG` (`lower`, `upper`, `direction`, `index`) dan `detect_order_blocks()` (`smc_prompt/structure_analyzer.py:739-752`) sudah mencatat status `"invalidated"` beserta `invalidated_index`.
- **Celah Konkret di Kode:**
  - `_is_relevant_ob()` (`smc_prompt/template_renderer.py:397-399`) membuang seluruh OB berstatus `"invalidated"` (`return ob.status in ("unmitigated", "tapped")`), padahal OB terinvalidasi pasca-sweep adalah definisi mekanis **Breaker Block**. Menariknya, `prompt_template.j2:182, 226` sudah menyebut *"Breaker/Flip"* dan *"Breaker pasca-reclaim"*, tetapi Layer A belum memproduksinya.
  - Belum ada detektor **BPR**, **Mitigation Block**, maupun **Rejection Block** di `smc_prompt/structure_analyzer.py`.

### 6. Optimal Trade Entry (`OTE 0.618 / 0.705 / 0.786`) & Proyeksi Standard Deviation / Fibonacci TP
- **Aturan Paten:**
  - **OTE:** Zona retracement Fibonacci `0.618 – 0.786` (titik manis `0.705`) dari impulse leg (*Dealing Range* aktif) untuk memilih `Entry 2` atau menyaring POI di *Deep Discount/Premium*.
  - **Standard Deviation (`-1.0`, `-2.0`, `-2.5`, `-4.0 SD`):** Proyeksi target dari *manipulation leg* (atau *Asia Q1 / Judas Swing*) untuk menetapkan TP1/TP2 saat harga menembus ATH/ATL atau tidak ada EQH/EQL jelas.
- **Mengapa Seharusnya Bisa:** `select_dealing_range_bounds()` (`smc_prompt/structure_analyzer.py:1081-1133`) sudah menetapkan `range_low` dan `range_high` aktif per timeframe.
- **Celah Konkret di Kode:**
  - `format_dealing_range_summary()` (`smc_prompt/structure_analyzer.py:1136-1157`) **hanya menghitung `EQ (50%)`**. Tidak ada kalkulasi level `0.618`, `0.705`, `0.786` maupun proyeksi ekstensi SD/Fibonacci di seluruh `smc_prompt/`.

### 7. Siklus QT Lengkap (`Yearly`, `Quarterly`, `Monthly`, `Micro 22.5m`) & `Monthly SSMT` (`4H`) di Python
- **Aturan Paten:** `integrations/pinescript/QuarterlyTheory.pine:61-83` menghitung 7 lapisan siklus QT (`Yearly`, `Quarterly`, `Monthly`, `Weekly`, `Daily`, `90m`, `Micro 22.5m`), sedangkan riset QT Video 2 (`docs/research/2026-12-05-quarterly-theory-prompt-timing-and-pinets.md:90-96`) menetapkan **`Monthly SSMT` pada Timeframe Sync `4H`** dan `Weekly SSMT` pada `1H`.
- **Mengapa Seharusnya Bisa:** Logika 7 siklus sudah ada di `QuarterlyTheory.pine`, dan `4H` sudah tersedia di preset `sniper`, `balanced`, dan `swing`.
- **Celah Konkret di Kode:**
  - `QuarterlySnapshot` & `describe_qt_moment()` (`smc_prompt/quarterly_theory.py:61-81, 198-275`) hanya menghitung `Weekly`, `Daily`, dan `90m`. Lapisan `Yearly`, `Quarterly`, `Monthly` (Q1–Q4 minggu penuh), dan `Micro (22.5m)` tidak ada di Python.
  - `_ssmt_cycle_for_interval()` (`smc_prompt/market_context.py:351-358`) memetakan `4h` ke `"Weekly"` (bukan `"Monthly"`), dan `detect_sequential_smt()` (`smc_prompt/quarterly_theory.py:1107-1115`) hanya menerima `cycle: Literal["90m", "Daily", "Weekly"]` sehingga **`Monthly SSMT` tidak pernah dihitung**.

### 8. Triad 3-Aset, Korelasi Invers (`DXY`), & 5 Cracks QT Lanjutan (`PSP`, `PC`, `PG`, `SMT Fill`, `SMT MSS`)
- **Aturan Paten (QT Video 2):**
  - **Triad & Korelasi Invers:** Membaca Triad 3 aset (`DXY` invers terhadap `EURUSD`/`GBPUSD`; `ES/NQ/YM`; `BTC/ETH/SOL`) untuk mencari konfluensi minimal 2 *cracks*.
  - **5 Cracks Lanjutan:** *Precision Swing Point* (`PSP`), *Precision Candle* (`PC`), *Precision Gap* (`PG`), *SMT Fill* (FVG filled di satu aset namun unfilled di pasangan), dan *SMT MSS*.
- **Mengapa Seharusnya Bisa:** `market_context.py` (`603-776`) sudah mampu menarik `Candle` untuk aset pembanding di semua provider (Crypto, MT5, OANDA, Twelve Data).
- **Celah Konkret di Kode:**
  - `--smt-pair` (`smc_prompt/cli.py:1499-1508`) hanya menerima 1 simbol, dan `_DEFAULT_SMT_PAIRS` (`smc_prompt/market_context.py:40-58`) hanya memetakan pasangan **positif 1-on-1** tanpa dukungan `DXY` atau parameter invers.
  - `detect_sequential_smt()` (`smc_prompt/quarterly_theory.py:1160-1214`) mengasumsikan korelasi positif (`a_swept_hi != b_swept_hi`). Jika pengguna memasukkan `--smt-pair DXY` pada `EURUSD`/`XAUUSD`, hasil arah SSMT akan **terbalik**.
  - `PSP`, `PC`, `PG`, `SMT Fill`, dan `SMT MSS` belum ada di modul mana pun.

### 9. Kesenjangan Konteks QT & SSMT pada Mode `--validate-setup`, `--review`, dan `--input-csv`
- **Celah Konkret di Kode:**
  - **Mode `--validate-setup`:** Di `smc_prompt/market_acquisition.py:562-568`, `_enrich_crypto_context()` dipanggil tanpa `asset_mtf_raw`/`asset_ltf_raw` sehingga **SSMT tidak dihitung**, `fetch_smt_correlation_context()` tidak dipanggil untuk aset non-altcoin, dan `extract_qt_price_context()` tidak dijalankan. Di `smc_prompt/setup_validator.py:341-475` serta `smc_prompt/templates/validate_setup_template.j2:29-34`, belum ada variabel `SMT_CONTEXT_LINE` maupun `QT_CONTEXT_BLOCK`.
  - **Mode `--review`:** Di `smc_prompt/cli.py:734-810` dan `smc_prompt/review_renderer.py:324-542`, output review tidak memuat konteks QT (`Daily Q1–Q4` / `90m` / `True Open`), `DERIVATIVES_CONTEXT_LINE`, maupun `SMT_CONTEXT_LINE`, dan `first_fill_killzone` memakai `fmt_session_killzone()` yang masih UTC statis.
  - **Mode Offline (`--input-csv`):** Belum ada flag seperti `--smt-csv` sehingga analisis & pengujian **SSMT** tidak dapat dijalankan secara offline.

### 10. Pengayaan Basis Spot-Perp & Orderflow Derivatif Publik Binance
- **Aturan/Model:** Konfirmasi *short squeeze*, *long flush*, dan *absorption* dengan memadukan **Spot-Perp Basis** (`(markPrice - indexPrice) / indexPrice`), **Taker Buy/Sell Volume Ratio**, dan **Top Trader Long/Short Ratio** bersama Funding Rate dan Open Interest.
- **Mengapa Seharusnya Bisa:** `DataFetcher` sudah mengakses endpoint publik `fapi.binance.com` tanpa API key (`smc_prompt/data_fetcher.py:38-40, 293-336`).
- **Celah Konkret di Kode:**
  - `DataFetcher.fetch_derivatives_info()` (`smc_prompt/data_fetcher.py:293-336`) sudah memanggil `/fapi/v1/premiumIndex`, tetapi hanya membaca `lastFundingRate` (`line 332`) dan **mengabaikan `markPrice` serta `indexPrice`** yang ada di respons JSON yang sama.
  - Belum menarik endpoint publik Binance Futures seperti `/futures/data/takerlongshortRatio` atau `/futures/data/topLongShortPositionRatio`, dan adapter fallback kripto (`BitunixSource`, `MexcSource`, `GateSource`) belum menghitung `OI Delta 4H`.

### 11. Jembatan Data Pine Script (`QuarterlyTheory.pine`) ↔ CLI & Ketidakkonsistenan `_INTERVAL_MINUTES`
- **Celah Konkret di Kode:**
  - `integrations/pinescript/QuarterlyTheory.pine` bekerja murni sebagai indikator visual di TradingView/PineTS tanpa mekanisme ekspor/impor state ke `smc-prompt-cli` (berbeda dari `integrations/mt5/SmcPromptBridge.mq5` yang memiliki jembatan file JSON dua arah).
  - Di `smc_prompt/quarterly_theory.py:586-601`, kamus `_INTERVAL_MINUTES` berakhir di `"1w": 10080` dan tidak mendefinisikan `"1M"` (sehingga `_interval_minutes("1M")` di `line 654` jatuh ke nilai fallback `10080` yang sama dengan `1w`).

---

## Bagian 3 — Matriks Prioritas Pengembangan yang Disarankan

| Prioritas | Item Gap | Dampak ke Akurasi SMC/ICT/QT | Kompleksitas Teknis | Alasan |
| :--- | :--- | :--- | :--- | :--- |
| **P0 (Quick Win)** | **Ekstraksi `PDH/PDL`, `PWH/PWL`, London/NY H/L, & perbaikan `fmt_session_killzone` DST-aware** | **Sangat Tinggi** | Rendah | Menutup *blind spot* 2-bar fractal lag pada `1d` dan bug pergeseran 1 jam saat EDT (`Summer`). |
| **P0 (Quick Win)** | **ICT Silver Bullet Windows (`03-04`, `10-11`, `14-15 NY`) + `08:30`/`09:30 NY` & `19:30`/`13:30` True Opens** | **Tinggi** | Rendah | Zona waktu NY DST-aware & `_find_open_candle()` sudah tersedia; tinggal menambah lookup dan tagging FVG. |
| **P1 (Core Engine)** | **Breaker Block (dari OB `invalidated`) + BPR (irisan FVG) + `OTE (0.618/0.705/0.786)`** | **Sangat Tinggi** | Sedang | Data `OrderBlock.invalidated_index`, `FVG`, dan `Dealing Range` sudah dihitung, saat ini terbuang atau hanya 50% EQ. |
| **P1 (Core Engine)** | **Deteksi Deterministik `CISD` & `MSS/CHoCH` Event + `NDOG`/`NWOG`** | **Sangat Tinggi** | Sedang | Menghilangkan ketergantungan pada LLM untuk membaca pola candle kecil yang berisiko terpotong render tail 40 bar. |
| **P1 (QT & Korelasi)** | **`Monthly SSMT` (`4H`), Mode Invers `DXY`, & Sinkronisasi QT/SSMT ke `--validate-setup` & `--review`** | **Tinggi** | Sedang | Menyelaraskan kapabilitas validasi & review dengan mode `prompt`, serta mengaktifkan korelasi FX/XAU vs `DXY`. |
| **P2 (Lanjutan)** | **`PSP` / `PC` / `PG` / `SMT Fill` + Triad 3-Aset + Spot-Perp Basis & Taker Flow Binance** | **Sedang–Tinggi** | Sedang–Tinggi | Melengkapi 6 *Cracks in Correlation* QT Video 2 dan konteks orderflow futures secara fail-open. |
