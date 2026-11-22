# ADR-0006: Deteksi Market Regime Otomatis, Range Box, Sweep Recency, dan Playbook Sideways/Range

Memperkenalkan deteksi **Market Regime** mekanis secara otomatis (tanpa flag CLI tambahan) di Layer A beserta fakta **Range Box**, **Sweep Recency**, dan **Volatility Compression**, serta merombak Layer B menjadi arsitektur **Dual-Playbook** (*Range Mean-Reversion* + *Breakout/Continuation*) lengkap dengan Rubrik Skor Konfluensi Adaptif dan penjagaan *Regime Shift* pada mode validasi.

## Status
Accepted

## Konteks
Pasar bergerak *sideways* sekitar 80% waktu, namun audit arsitektur sebelumnya menunjukkan bahwa `smc-prompt` masih sangat *trend-biased*:
1. **`Ranging/Mixed` Mencampur Kondisi Sehat dan Berbahaya:** `classify_structure` melebur *Horizontal Range* (layak di-trade), *Contraction/Squeeze* (`LH+HL`), *Broadening/Chop* (`HH+LL`), dan fase transisi *Breakout* ke dalam satu label `Ranging/Mixed`. Sementara `Equal Highs/Lows` menuntut kedua sisi sekaligus dalam toleransi sempit `0.1 × ATR`.
2. **Benturan ATR-Merge `detect_swings` pada Range Datar:** `detect_swings` (`merge_mult = 0.5 × ATR`) membandingkan fractal baru terhadap swing bertipe sama terakhir meskipun terdapat swing berlawanan di tengahnya. Akibatnya, pantulan berulang yang rapi pada support/resistance horizontal dalam radius `< 0.5 × ATR` tergabung menjadi hanya dua titik swing dan gagal terbaca sebagai range multi-touch.
3. **Absennya Geometri Range Box & Umur Sweep (*Sweep Recency*):** `Dealing Range (Recent)` mudah menyempit ke swing internal, sistem tidak memberi tahu apakah harga berada di zona ekstrem atau di tengah range (*Middle Chop*), dan status `wick_sweep` / `reclaim_sweep` tidak mencatat berapa candle lalu sapuan terjadi.
4. **Rubrik & Playbook Menghukum Sideways:** Poin pertama rubrik konfluensi mensyaratkan `HTF DOL searah`, sehingga analisis otomatis kehilangan skor saat HTF sedang sideways. Target TP dan syarat transisi ke Breakout juga belum memisahkan *deviation/fakeout* dari ekspansi riil.

## Keputusan
1. **Deteksi Otomatis 100% Tanpa Flag CLI Baru & Kompatibilitas `Trawangan`:**
   - Seluruh deteksi regime berjalan otomatis di Layer A tanpa opsi override manual agar bebas dari bias konfirmasi pengguna.
   - Output tetap mempertahankan **1 Tabel Trading Plan tunggal** beserta seluruh kunci baris (`Bias`, `Entry 1 (Aggressive)`, `Entry 2 (Moderate)`, `Entry`, `Stop Loss`, `TP1`, `TP2`) demi kompatibilitas 100% dengan parser aplikasi charting `Trawangan` dan mode `validate`/`review`.
2. **Pemisahan `detect_range_swings` dari `detect_swings` di Layer A (`structure_analyzer.py`):**
   - `detect_swings(..., merge_mult=0.5)` dipertahankan utuh agar kontrak `DESIGN_SPEC.md`, `StructureClass`, `SWINGS_TABLE`, dan `detect_equal_levels` tidak berubah.
   - Menambahkan fungsi murni `detect_range_swings` berbasis fractal bergantian yang menyaring *noise* mikro memakai ekskursi leg berlawanan (`>= 0.5 × ATR`), sehingga pantulan berulang pada batas *Horizontal Range* datar tetap terpelihara utuh bagi `detect_range_box` dan `classify_market_regime`.
3. **Fakta Mekanis Baru per Timeframe (`models.py`, `config.py`, `structure_analyzer.py`):**
   - **`MarketRegime` (terpisah dari `StructureClass`):** Mengklasifikasikan setiap timeframe ke dalam `Trending`, `Horizontal Range`, `Contraction/Squeeze`, `Broadening/Chop`, atau `Breakout/Transition`.
   - **`RangeBox`:** Mengklaster batas konsolidasi terbaru dengan toleransi terpisah `0.35 × ATR` (syarat `Horizontal Range`: `≥ 2` touch atas dan `≥ 2` touch bawah), menghitung `EQ (50%)`, posisi harga `0%–100%` (*Extreme Zone* `≤ 25%` / `≥ 75%` vs *Middle Chop* `25%–75%`), lebar (`%` & `×ATR`, dengan guard `Too Narrow` bila `< 2.0 × ATR`), dan tanda `[Exhaustion Risk]` bila touch `≥ 4`.
   - **Sweep Recency `(Nc)`:** `compute_level_status_with_age` melacak umur `wick_sweep` dan `reclaim_sweep` dalam jumlah candle tertutup (`0c` = baru terjadi di candle tertutup terakhir) untuk tabel swing, summary referensi, dan batas Range Box, sementara `compute_level_status` tetap mengembalikan string kanonikal demi kompatibilitas hilir.
   - **Volatility Compression (`ATR Ratio`):** `compute_volatility_compression` menghitung rasio `ATR(14)` terkini terhadap rata-rata 50 bar dari *Fetch Window* yang sudah ada (`< 0.75x Compressed`, `0.75x–1.25x Normal`, `> 1.25x Expanding`) tanpa tambahan request API.
4. **Dual-Playbook, Rubrik Adaptif, dan Guard Validasi di Layer B (`prompt_template.j2`, `validate_setup_template.j2`, `review_renderer.py`):**
   - **Resolusi HTF vs MTF:** Jika *HTF Trending + MTF Horizontal Range*, hanya boleh entry searah tren HTF; *fade* dua arah hanya diizinkan saat HTF sendiri sedang Range. `Broadening/Chop` wajib `NO VALID SETUP`; `Contraction/Squeeze` melarang *mean-reversion* dan hanya mengizinkan `PENDING Breakout` atau `NO VALID SETUP`.
   - **3 Mode Eksekusi:** `Mode Continuation / Mode Breakout`, `Mode Sweep / Reversal`, dan `Mode Range Mean-Reversion`.
   - **Aturan `Mode Range Mean-Reversion`:** Hanya valid di `Horizontal Range` (`Width ≥ 2.0×ATR`), hanya pada *Extreme Zone* (`≤ 25%` / `≥ 75%`, larang entry *fresh* di `25%–75%`), wajib **Deviation-First** (tunggu `wick_sweep`/`reclaim_sweep` segar `≤ 5c` MTF / `≤ 8c` LTF + reclaim + MSS/CHoCH LTF), dengan target `TP1 = EQ (50%)` dan `TP2 = Opposite Range Boundary`.
   - **Aturan `Mode Breakout`:** Wajib 3 syarat kumulatif (`broken` ≥ 2 close + *displacement* FVG/Volume Spike + entry di *pullback/retest*).
   - **Rubrik Skor Konfluensi Adaptif (0–5):** Menyediakan cabang rubrik khusus *Range Mean-Reversion* agar kondisi HTF sideways tetap dinilai adil tanpa mengurangi standar RRR (`Blended TP2 ≥ 1:2`, `E1 TP1 ≥ 1:1.2`).
   - **Validator & Review:** `validate_setup_template.j2` menambahkan cek **Regime Shift / Range Broken** dan **Boundary Exhaustion (`≥ 4` touch)** sambil mempertahankan `Target Travel Ratio ≥ 60%`.

## Relasi dengan ADR Terdahulu (Amandemen ADR-0003)
Keputusan ini **mengamandemen [ADR-0003](0003-anti-front-run-dual-entry-and-poi-proximity-filter.md)** pada:
- **Bagian 4 template prompt:** memperluas 2 Mode Eksekusi menjadi 3 Mode Eksekusi (`Mode Continuation / Mode Breakout`, `Mode Sweep / Reversal (Pullback/Counter)`, dan `Mode Range Mean-Reversion`).
- **Bagian 6 template prompt:** memperluas rubrik skor konfluensi tunggal menjadi rubrik adaptif 2 cabang (*Trend / Breakout / Sweep* vs *Range Mean-Reversion*) dengan batas tegas `Low ≤ 2 poin → wajib NO VALID SETUP`.
Seluruh fondasi `ADR-0003` lainnya (skema Dual-Entry `Entry 1`/`Entry 2`/`Entry` Blended, FVG `ce`, filter jarak POI `<= 5.0 × ATR` MTF/LTF, dan kompatibilitas parser `Trawangan`) dipertahankan utuh.

## Konsekuensi
- Sistem dapat secara deterministik membedakan sideways sehat (`Horizontal Range`) dari pasar liar (`Broadening/Chop`) maupun kompresi pra-ledakan (`Contraction/Squeeze`), sehingga aman dijalankan di major maupun altcoin tanpa intervensi manual.
- Setiap placeholder tier bertambah dari 16 menjadi 19 (`{TF}_REGIME`, `{TF}_RANGE_BOX`, `{TF}_VOLATILITY_RATIO`), dan kontrak *golden render* (`tests/conftest.py`) diperbarui mengikuti penambahan baris ringkasan Layer A dan instruksi Layer B.
- Seluruh antarmuka CLI, opsi preset, dan ekstraktor `Trawangan` tetap kompatibel 100% tanpa perubahan skema tabel Trading Plan.
