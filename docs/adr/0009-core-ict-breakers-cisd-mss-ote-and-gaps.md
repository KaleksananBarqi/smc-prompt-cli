# ADR-0009: Promosi Fitur Inti ICT/SMC (Breaker, BPR, OTE, CISD, MSS, NDOG/NWOG), DST Killzones, dan Triad/Cracks QT ke Layer A

Memperluas mesin deterministik Layer A (`[FAKTA]`) dan sinkronisasi lintas-mode (`prompt`, `--validate-setup`, `--review`, `--input-csv`) berdasarkan matriks prioritas P0–P2 pada `docs/research/2026-12-06-supported-strategies-and-smc-ict-qt-gaps.md`.

## Status
Accepted

## Konteks
1. **Pergeseran DST & Blind Spot Level Kunci (`P0`):** `fmt_session_killzone()` sebelumnya memakai jam UTC statis sehingga bergeser 1 jam saat EDT (*Summer*), sementara `detect_swings()` dengan `N=5` (`half=2`) melewatkan 2 candle `1d` tertutup terakhir sehingga `PDH/PDL` dan `PWH/PWL` tidak selalu terekstrak.
2. **Pola Inti ICT Masih Terbuang atau Bergantung pada Render Tail (`P1 Core`):** `OrderBlock` berstatus `"invalidated"` pasca-sweep sebelumnya dibuang seluruhnya padahal merupakan definisi mekanis **Breaker Block**; irisan Bullish+Bearish FVG (**BPR**), zona **OTE (`0.618/0.705/0.786`)** & proyeksi **Standard Deviation**, **CISD**, **MSS/CHoCH** event, dan **NDOG/NWOG/Volume Imbalance** belum dihitung di Layer A.
3. **Paritas Siklus QT, Korelasi Invers (`DXY`), & Sinkronisasi Mode (`P1/P2`):** Python baru mendukung 3 dari 7 siklus `QuarterlyTheory.pine`, `_ssmt_cycle_for_interval("4h")` masih memetakan `4H` ke `Weekly` alih-alih `Monthly`, korelasi invers (`DXY`) belum didukung, mode `--validate-setup` / `--review` / `--input-csv` belum menerima konteks QT/SSMT penuh, serta 5 *Cracks in Correlation* (`PSP`, `PC`, `PG`, `SMT Fill`, `SMT MSS`), Triad 3-Aset, dan Basis/Taker Flow Binance belum diekspos.

## Keputusan
1. **Amandemen Layer A (`DESIGN_SPEC.md §2`):**
   - Menambahkan ekstraksi mekanis dan bebas-interpretasi (`[FAKTA]`, tanpa label bias/DOL) untuk: **DST-aware Killzones** (`America/New_York`), **Silver Bullet Windows & FVG Tagging (`[SB-LDN]`/`[SB-AM]`/`[SB-PM]`)**, **True Opens Lengkap** (`TAO 19:30`, `NY 08:30/09:30`, `TPMO 13:30`, `TMO`, `TYO`), **`PDH/PDL` & `PWH/PWL`**, **`London Q2` & `NY AM Q3` H/L**, **Breaker Block** (`BULL_BREAKER`/`BEAR_BREAKER`), **BPR**, **OTE (`0.618/0.705/0.786`) & SD Projections (`-1/-2/-2.5/-4`)**, **`CISD`**, **`MSS/CHoCH` event**, serta **`NDOG`/`NWOG`/`Volume Imbalance`**.
   - Seluruh kontrak `REQUIRED_PLACEHOLDERS` (62 kunci) dan Tabel Trading Plan tunggal Bagian 5 (`Trawangan`) dipertahankan utuh dengan menyisipkan ringkasan OTE/SD/CISD/MSS/BPR/Gap ke `*_DEALING_RANGE` / tabel OB / `QT_CONTEXT_BLOCK`.
2. **Siklus QT 7-Lapisan, `Monthly SSMT` (`4H`), Invers `DXY`, & Triad Cracks:**
   - Menyelaraskan 7 lapisan siklus QT (`Yearly`, `Quarterly`, `Monthly`, `Weekly`, `Daily`, `90m`, `Micro 22.5m`) di `quarterly_theory.py`, memetakan `4h → Monthly SSMT`, mendukung korelasi invers (`--smt-inverse` / otomatis untuk `DXY`/`USDX`), Triad 3-Aset (`--smt-triad` atau `--smt-pair A,B`), dan 5 *cracks* lanjutan (`PSP`, `PC`, `PG`, `SMT Fill`, `SMT MSS`).
3. **Sinkronisasi Lintas-Mode & Pengayaan Derivatif Fail-Open:**
   - Menyuntikkan `QT_CONTEXT_BLOCK` dan `SMT_CONTEXT_LINE` ke `--validate-setup` dan `--review`, serta menambah `--smt-csv` untuk uji SSMT offline tanpa jaringan.
   - Menambahkan **Spot-Perp Basis** (`markPrice` vs `indexPrice`), **Taker Buy/Sell Ratio**, dan **Top Trader L/S Ratio** Binance secara *fail-open* penuh di luar jalur inti OHLCV.

## Relasi dengan ADR Terdahulu (Amandemen ADR-0008 & DESIGN_SPEC §2)
Keputusan ini **mengamandemen [ADR-0008](0008-quarterly-theory-prompt-context-ifvg-and-ssmt.md)** pada:
- **Pemetaan Timeframe Sync `4h`:** diubah dari `Weekly` menjadi **`Monthly SSMT`** (sedangkan `1h` tetap `Weekly`).
- **Kebijakan Twelve Data:** tetap opt-in, diperluas dari hanya `--smt-pair` menjadi `--smt-pair` atau `--smt-triad`.
Selain itu, promosi `Breaker Block`, `Mitigation Block`, `Rejection Block`, `BPR`, `CISD`, `MSS/CHoCH`, `OTE/SD`, dan `NDOG/NWOG/VI` ke Layer A `[FAKTA]` dicatat sebagai amandemen resmi pada `docs/DESIGN_SPEC.md` §2.

## Konsekuensi
- `GOLDEN_SHA256` dan `GOLDEN_BYTES` di `tests/conftest.py` diperbarui terencana mengikuti pembaruan blok QT, OTE/SD, dan DST Killzone.
- Seluruh jalur offline (`--input-csv` dan `--smt-csv`) tetap 100% deterministik dan zero-network.
