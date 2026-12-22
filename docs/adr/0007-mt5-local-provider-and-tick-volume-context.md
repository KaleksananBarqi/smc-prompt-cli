# ADR-0007: Provider MetaTrader 5 Lokal (`--provider mt5`) dan Kebijakan Volume Broker

Menambahkan provider `mt5` (`MetaTrader 5 (Local)`) berbasis *file-based bridge* MQL5 Service untuk menarik data candlestick dan kuotasi Bid langsung dari terminal MetaTrader 5 lokal pengguna, serta menetapkan pengecualian terarah atas kebijakan `volume_available` pada `docs/DESIGN_SPEC.md` §3.9.4.

## Status
Accepted

## Konteks
1. **Variasi Wick & Batas Candle OTC:** Pada instrumen forex dan logam mulia (seperti `XAUUSD`), setiap broker/liquidity provider memiliki spread, panjang *wick*, serta jam penutupan candle `D1`/`H4` yang berbeda dibanding API pihak ketiga (`twelvedata`, `oanda`). Hal ini membuat posisi *liquidity sweep*, *Order Block*, dan *FVG* di prompt kadang bergeser beberapa pip dari chart tempat pengguna mengeksekusi order.
2. **Lingkungan Linux + Wine:** Paket Python resmi `MetaTrader5` hanya berjalan pada Windows native. Terminal MT5 milik pengguna berjalan di Linux melalui Wine (portable mode), sehingga dibutuhkan mekanisme komunikasi tanpa ketergantungan pada Python Windows atau izin DLL eksternal.
3. **Konteks Volume Broker (`DESIGN_SPEC.md` §3.9.4):** Spesifikasi awal (§3.9.4) mewajibkan `volume_available=False` untuk seluruh provider FX/logam karena OANDA hanya menyediakan *tick count* dan Twelve Data mengembalikan `0`. Namun untuk MT5 lokal, pengguna secara eksplisit membutuhkan `tick_volume` tetap ditampilkan sebagai konteks tambahan aktivitas pasar bagi LLM.

## Keputusan
1. **Arsitektur File-Based Bridge (`integrations/mt5/SmcPromptBridge.mq5` ↔ `smc_prompt/mt5_source.py`):**
   - Menggunakan **MQL5 Service** yang berjalan di background MT5 (`MQL5/Files/smc_bridge/`) dengan skema tulis atomik (`.tmp` → rename/`FileMove(..., FILE_REWRITE)`), *heartbeat* berkala, auto-`SymbolSelect`, dan retry sinkronisasi history.
   - Mendukung semua simbol di broker MT5 dengan resolusi **exact match → `MT5_SYMBOL_SUFFIX`** (*case-sensitive*, mis. `EURUSDm`; `build_config` mempertahankan kapitalisasi input khusus untuk `PROVIDER_MT5`).
2. **Fail-Fast & Konsistensi Chart Broker:**
   - `--provider mt5` **tidak masuk** `CRYPTO_FAILOVER_CHAIN`; bila MT5 tidak aktif, Service berhenti, atau timeout, CLI gagal seketika (`NetworkError`) tanpa diam-diam berpindah ke Twelve Data/OANDA.
   - Bar `D1`/`H4`/`H1`/`M15` diambil **native 1:1** dari MT5 dan dinormalisasi ke UTC aware memakai `TimeTradeServer() - TimeGMT()` yang dibulatkan ke kelipatan 15 menit (tetap akurat saat akhir pekan).
   - `fetch_current_price()` memakai **Bid** (identik dengan OHLC chart MT5) dengan catatan Ask & spread di `price_notes`.
3. **Amandemen `DESIGN_SPEC.md` §3.9.4 Khusus `PROVIDER_MT5`:**
   - `build_config()` menyetel `volume_available=True` untuk `PROVIDER_MT5`.
   - `Mt5Source.fetch_klines()` menggunakan `real_volume` bila tersedia (`> 0`), dan bila seluruh bar bernilai `0` (instrumen forex/CFD) menggunakan `tick_volume` broker sambil menyematkan catatan eksplisit di `price_notes` bahwa kolom volume tersebut merupakan *tick_volume broker* agar LLM tidak salah menganggapnya volume transaksi terpusat.
   - Kebijakan `volume_available=False` untuk `twelvedata` dan `oanda` pada `DESIGN_SPEC.md` §3.9.4 tetap dipertahankan tanpa perubahan.

## Konsekuensi
- **Positif:** Akurasi *body*, *wick*, spread, dan timestamp candle 100% cocok dengan terminal eksekusi pengguna tanpa dependensi tambahan di Wine.
- **Risiko yang dimitigasi:** Catatan eksplisit pada `price_notes` mencegah salah tafsir antara `real_volume` dan `tick_volume`, sementara *heartbeat check* menjamin fail-fast saat MT5 tertutup.
- **Catatan Sinkronisasi (2026-12-22):** Agar konteks `Bid/Ask/spread` dan keterangan `tick_volume` broker benar-benar terbaca oleh LLM (bukan hanya tercetak sebagai warning terminal), ringkasan eksekusi MT5 disuntikkan ke header prompt utama dan template validasi melalui variabel render opsional `MARKET_EXECUTION_NOTE_LINE` pada `AuxiliaryContext`.
