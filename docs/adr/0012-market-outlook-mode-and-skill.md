# ADR-0012: Mode Market Outlook (`--outlook` / `--otl`), Skill Terpisah `smc-outlook`, & Integrasi Opsional FlowState Vault MCP

Memperkenalkan mode analisis makro/struktural tanpa eksekusi (`--outlook` / `--otl`) untuk *asset-class basket* maupun simbol tunggal pada horizon `daily` dan `weekly`, dengan default `payload-only`, skill kanonis terpisah `smc-outlook` (`smc-outlook/v1`), serta arsitektur *MCP-Optional Two-Layer* untuk pengayaan data derivatif FlowState Vault pada kripto perpetual.

## Status
Accepted

## Konteks
`smc-prompt-cli` selama ini dirancang untuk menghasilkan rencana trading siap eksekusi (`Mode: ANALYSIS` dengan Dual-Entry, SL, TP1/TP2, sizing, dan RRR), memvalidasi limit order (`Mode: VALIDATE`), atau meninjau pasca-trade (`--review`). Pengguna sering membutuhkan **Market Outlook (OTL)** terlebih dahulu — baik untuk satu kelas aset (`crypto`, `fx`, `metals`, `indices`) maupun satu simbol jangkar — untuk membaca bias HTF/MTF, peta likuiditas, rotasi/crowding, dan skenario arah harian/mingguan **sebelum** memilih simbol mana yang layak diturunkan ke setup eksekusi.

Selain itu, terdapat dua kebutuhan teknis yang membedakan Outlook dari alur setup biasa:
1. **Pagar Anti-Setup & Efisiensi Token:** Menyisipkan aturan Outlook ke `smc-analyst/v1` akan mencemari konteks dengan >70% aturan Entry/SL/TP/sizing/RRR (membuat LLM tetap cenderung mengeluarkan setup sekaligus memboroskan token), dan memaksa pembaruan *breaking* pada `smc-analyst`.
2. **Pengayaan Opsional FlowState Vault MCP:** FlowState Vault menyediakan data agregat lintas 5 bursa kripto perpetual (`screener` OI/funding/z-score/taker delta, `liquidations` 5 bursa, serta `levels` PDH/PDL/VWAP/sweep), tetapi hanya mencakup kripto USDT perpetual dan berjalan sebagai MCP server di sisi Agent — bukan REST API yang dipanggil langsung oleh CLI lokal.

## Keputusan
1. **Mode CLI Terpisah (`--outlook` / `--otl`) & Horizon 2-Tier (`--horizon`):**
   - Tambahkan flag `--outlook` (alias `--otl`) pada CLI datar `smc-prompt` sejajar dengan `--validate-setup` dan `--review`, ditambah alur menu tersendiri di interactive wizard (`-i`).
   - Tambahkan `--horizon daily|weekly` (default `daily`) dengan pemetaan **2-tier tanpa LTF eksekusi** (semua 8 provider mendukung `1w`, `1d`, `4h`, `1h`):
     - `daily`: `HTF = 1d`, `MTF = 1h` (dengan konteks Daily QT / Asia Q1 / True Open).
     - `weekly`: `HTF = 1w`, `MTF = 1d` (dengan konteks Weekly QT / PWH–PWL / NWOG).
     - Pengguna tetap dapat meng-override interval melalui `--htf-interval` dan `--mtf-interval`.
   - Nama berkas keluaran dibedakan jelas: `<TARGET>-OUTLOOK-<HORIZON>-<TIMESTAMP>.md` (mis. `CRYPTO-OUTLOOK-DAILY-2026-12-30-12-00-00-UTC.md`).

2. **Dukungan Asset-Class Basket, Simbol Tunggal, Daftar Kustom & Auto-Provider:**
   - Target posisional menerima 4 *Asset-Class Basket* bawaan, simbol tunggal, atau daftar kustom dipisah koma (maksimal 5 simbol per run):
     - `crypto` → `BTCUSDT, ETHUSDT, SOLUSDT` (auto-provider: `binance` + crypto failover chain; `Asset-Class: CRYPTO_PERP`).
     - `fx` → `EURUSD, GBPUSD, USDCHF` (auto-provider: `bitunix-cfd`; `Asset-Class: FX`).
     - `metals` → `XAUUSD, XAGUSD` (auto-provider: `bitunix-cfd`; `Asset-Class: METALS`).
     - `indices` → `NAS100, US500, US30` (auto-provider: `bitunix-cfd`; `Asset-Class: INDICES`).
   - Bila `--provider` tidak diisi pada basket non-kripto, CLI otomatis mengarahkan ke `bitunix-cfd` (bebas API key). Bila satu simbol di dalam basket gagal diambil, CLI melakukan *graceful degradation* (mencatat warning di `stderr` dan menandai simbol gagal pada payload tanpa menggagalkan simbol lainnya).

3. **Default `payload-only`, Fallback `compact`, & Kompresi CSV Khusus Outlook:**
   - Khusus mode Outlook, default `--prompt-mode` langsung dikunci ke **`payload-only`**, dengan **`compact`** sebagai satu-satunya opsi mandiri (tanpa membuat template `full`; jika user meminta `--prompt-mode full` bersama `--outlook`, fallback ke `compact` dengan warning atau ditolak jelas via `ConfigError` — ditetapkan: ditolak/diarahkan jelas ke `payload-only`/`compact` di validasi).
   - *Fetch window* kalkulasi struktur tetap penuh (`90/186`) agar Swings, FVG/IFVG, OB/Breaker, Dealing Range, Range Box, dan ATR(14) 100% akurat, sementara jendela render CSV per simbol dipangkas ke **`HTF=6`**, **`MTF=10`**, tanpa blok LTF.

4. **Skill Kanonis Terpisah `smc-outlook` (`OUTLOOK_PROTOCOL_VERSION = "smc-outlook/v1"`):**
   - SOP Outlook dipisahkan dari `smc-analyst` ke template kanonis `smc_prompt/templates/outlook_skill_template.md.j2` dan salinan siap pakai `integrations/skill/smc-outlook/SKILL.md`.
   - `smc-analyst/v1` tidak mengalami perubahan atau *version bump*.
   - Ekspor CLI memakai kombinasi `--export-skill [PATH] --outlook` (tetap mendukung `--no-frontmatter` dan `--stdout`).
   - Output `smc-outlook` dikunci pada 5 bagian ringkas: (1) Macro/Basket Bias & Regime Matrix, (2) Liquidity & Key Levels Map, (3) Cross-Asset/Rotation & Crowding, (4) Directional Scenarios (Primary vs Alternate), dan (5) Invalidation & Watchlist Focus — dengan **larangan keras** menerbitkan tabel Trading Plan (Entry, SL, TP, sizing, atau RRR).

5. **Arsitektur FlowState Vault MCP-Optional Two-Layer:**
   - CLI tidak memanggil MCP server secara langsung; CLI menyematkan metadata protokol di baris header payload:
     `> Protocol: smc-outlook/v1 | Mode: OUTLOOK | Horizon: DAILY|WEEKLY | Asset-Class: CRYPTO_PERP|FX|METALS|INDICES | FlowState-MCP: OPTIONAL|NONE`
   - Ketika payload dengan `FlowState-MCP: OPTIONAL` ditempel ke Agent yang terhubung ke FlowState Vault MCP, `smc-outlook` menginstruksikan Agent memanggil `screener`, `liquidations`, dan `levels` untuk memperkaya peta VWAP/sweep, crowding OI/funding, dan likuidasi 5 bursa. Ketika dipakai di lingkungan tanpa MCP (atau aset non-kripto dengan `FlowState-MCP: NONE`), analis tetap bekerja penuh secara mandiri dari data OHLC/QT/SSMT di payload.

## Relasi dengan ADR Terdahulu
- **Memperluas ADR-0011** (non-breaking): memakai ulang pola `payload-only` / `compact`, kompresi CSV, conditional volume, dan `skill_exporter.py` tanpa mengubah kontrak `smc-analyst/v1` maupun default `full` pada mode analisis setup.

## Konsekuensi & Kompromi
- **Positif:**
  - Pemisahan tegas antara fase *Market Outlook* (makro/bias/watchlist) dan fase *Trade Setup* (`smc-analyst`), mencegah bias AI memaksakan entry saat struktur belum matang.
  - Payload multi-simbol (2–3 aset × 2 TF × `6c/10c` CSV) tetap sangat hemat token dan cepat dibaca.
  - Kompatibel di semua lingkungan: langsung lebih kaya saat dijalankan di Agent ber-MCP FlowState Vault, namun tetap 100% berguna di chat LLM biasa atau aset FX/Gold/Indeks.
- **Kompromi / Risiko:**
  - Menambah satu skill baru (`smc-outlook`) yang perlu diekspor/dipasang pengguna di samping `smc-analyst` untuk memakai mode default `payload-only`.
  - Pengambilan multi-simbol (hingga 5 simbol × 2 TF) meningkatkan jumlah panggilan HTTP dibanding single-symbol; dibatasi maksimal 5 simbol dan dijalankan dengan *graceful degradation* per simbol.
