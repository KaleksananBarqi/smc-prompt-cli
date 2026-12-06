# ADR-0008: Integrasi Konteks Quarterly Theory (`QT_CONTEXT_BLOCK`), IFVG, Clean Turtle Soup, dan Auto-SSMT ke Payload Prompt

Menambahkan ekstraksi deterministik fakta **Quarterly Theory** (True Opens, Asia Q1 Range, Q1 Barometer, siklus aktif NY DST-aware), deteksi **Inverse FVG (IFVG)** dan **Clean Turtle Soup**, serta **Auto-Sequential SMT (Normal & Hidden SSMT)** lintas-aset (altcoin-vs-BTC maupun pair non-altcoin seperti `XAUUSD ↔ XAGUSD`, `EURUSD ↔ GBPUSD`, `BTCUSDT → ETHUSDT`, dan indeks mayor) ke dalam payload prompt melalui variabel render opsional `QT_CONTEXT_BLOCK`, `BTC_BENCHMARK_LINE`, dan `SMT_CONTEXT_LINE`.

## Status
Accepted

## Konteks
1. **Keterbatasan Render Tail LTF (40 Bar):** `template_renderer.py` hanya mencetak 40 candle terakhir pada tabel CSV LTF (`3 jam 20 menit` di `5m`, `10 jam` di `15m`). Ketika prompt digenerate pada sesi NY AM (`09:30 NY`), harga pembukaan `TDO (00:00 NY)`, `TLO (01:30 NY)`, serta awal `Asia Q1 Range (18:00–00:00 NY)` sudah terpotong dari tabel CSV LTF sehingga LLM tidak dapat memverifikasinya tanpa menebak.
2. **Risiko Aturan Naif *Counter-Trend* pada True Day Open:** Menulis instruksi bahwa setiap penembusan `TDO` adalah manipulasi/reversal berbahaya ketika harga sedang mengalami *Expansion* searah HTF DOL. Filter True Open harus ditempatkan di bawah hierarki HTF DOL dan Market Regime.
3. **Konfirmasi Eksekusi & Korelasi QT Video 2:** Sumber primer QT memprioritaskan dua trigger entry (*Displacement + Inverse FVG* serta *Clean Turtle Soup*) dan *Sequential SMT (Normal & Hidden SSMT)* pada Timeframe Sync.
4. **Kontrak Golden Render & Parser Hilir:** `REQUIRED_PLACEHOLDERS` dikunci pada 62 kunci (`tests/test_phase5_features.py`), dan parser `Trawangan` menuntut satu tabel Trading Plan tunggal pada Bagian 5.

## Keputusan
1. **Tier 1 — Ekstraksi Level & Konteks QT Deterministik (`QT_CONTEXT_BLOCK`):**
   - `extract_qt_price_context()` di `smc_prompt/quarterly_theory.py` membaca seluruh seri candle tertutup (`fetch_limit` 140/236/242 bar, sebelum pemotongan render tail) menggunakan seri terhalus yang memenuhi resolusi waktu: `TWO` (Senin `18:00 NY`), `TDO` (`00:00 NY`), `TLO` (`01:30 NY`, butuh `<=30m`), `TNYO` (`07:30 NY`, butuh `<=30m`), serta `Asia Q1 Range` (`18:00–00:00 NY`, dengan fallback ke `1h` pada preset `sniper` di NY PM), lengkap dengan `Barometer Q1` (`Tight`/`Normal`/`Overextended` terhadap `ATR_1d`) dan status sweep High/Low via `compute_level_status_with_age`.
   - Blok fakta dirender ke `prompt_template.j2` via variabel render opsional `QT_CONTEXT_BLOCK` (`trim_blocks=True`) mengikuti pola ADR-0002, sehingga `REQUIRED_PLACEHOLDERS` tetap 62 kunci dan `emit_qt_warning=True/False` tetap menghasilkan output prompt identik byte-demi-byte.
   - Aturan di `prompt_template.j2` Bagian 1, 4, dan 6 membedakan tegas **Manipulation (*Judas Swing* berlawanan HTF Bias → cari Reversal)** vs **Expansion (tembus TDO searah HTF DOL dengan displacement → ikuti tren)**, serta disiplin `PENDING` di `Q1` dan kewaspadaan *DOL Exhaustion* di `Q4`.
2. **Tier 2A — Inverse FVG (IFVG) & Clean Turtle Soup (`models.py`, `structure_analyzer.py`, `template_renderer.py`):**
   - `FVG` menambah field opsional `inverted` dan `inverted_index` untuk melacak penembusan *body close* penuh berlawanan arah, yang dirender pada tabel FVG sebagai `inverted_bull(Nc)` atau `inverted_bear(Nc)` selama masih segar (`<= 5c` HTF / `<= 8c` MTF & LTF).
   - `TimeframeAnalysis` menambah `turtle_soup_signal` (opsional) via `detect_clean_turtle_soup()` untuk sweep segar (`<= 3c`) dengan candle close penolakan kuat searah reversal.
3. **Tier 2B — Multi-Asset Auto Normal & Hidden SSMT (`quarterly_theory.py`, `market_context.py`, `market_acquisition.py`, `cli.py`):**
   - `detect_sequential_smt()` mendukung siklus **`90m` (`5m`)**, **`Daily` (`15m`)**, dan **`Weekly` (`1h`/`4h`, termasuk Senin–Jumat)** untuk mendeteksi **Normal SSMT** (1 aset sweep, 1 gagal) dan **Hidden SSMT** (keduanya sweep wick, hanya 1 yang *close* menembus ekstrem close kuartal sebelumnya) dengan `benchmark_label` dinamis.
   - **Altcoin vs BTCUSDT:** terintegrasi ke `BTC_BENCHMARK_LINE` secara **fail-open** penuh.
   - **Non-Altcoin (`SSMT-Focused` via `SMT_CONTEXT_LINE`):** memakai peta pasangan 1-on-1 positif default (`XAUUSD ↔ XAGUSD`, `EURUSD ↔ GBPUSD`, `BTCUSDT → ETHUSDT`, `US100/NAS100/USTEC ↔ US500/SPX500`) lewat `resolve_default_smt_pair()`, mendukung flag `--smt-pair <SIMBOL>` dan `--no-smt`. Hanya menarik 1–2 timeframe sinkron aktif (`5m`/`15m`/`1h`/`4h`) tanpa `analyze()` HTF/MTF penuh agar latensi tetap rendah.
   - **Kebijakan Provider:** otomatis untuk Crypto, MT5 (otomatis mengikuti `MT5_SYMBOL_SUFFIX`), dan OANDA; **opt-in** untuk Twelve Data (hanya saat `--smt-pair` diberikan agar menghindari rate limit 8 req/menit); **0 panggilan jaringan** pada mode offline (`--input-csv`) atau saat `--no-smt` aktif.

## Konsekuensi
- **Positif:** LLM menerima fakta waktu & harga QT yang presisi dari jendela fetch penuh tanpa memperbesar tabel CSV; trigger IFVG/Turtle Soup serta korelasi SSMT altcoin-BTC maupun pair non-altcoin tersedia otomatis tanpa mengubah struktur Tabel Trading Plan Bagian 5.
- **Terkendali:** `GOLDEN_SHA256` & `GOLDEN_BYTES` pada `tests/conftest.py` diperbarui terencana mengikuti perubahan template dan injeksi `QT_CONTEXT_BLOCK`, sedangkan `SMT_CONTEXT_LINE` kosong pada mode offline sehingga tidak mengubah *golden hash*.

## Relasi dengan ADR Lanjutan
- Keputusan pemetaan `4h → Weekly` dan kebijakan opt-in Twelve Data (`--smt-pair` saja) pada butir 3 di atas **diamandemen oleh [ADR-0009](0009-core-ict-breakers-cisd-mss-ote-and-gaps.md)**: `4h` dipetakan ke **`Monthly SSMT`** sesuai tabel *Timeframe Sync*, dan Twelve Data juga menerima opt-in eksplisit via `--smt-triad`.
