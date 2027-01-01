# smc-prompt

`smc-prompt` adalah **CLI Python sekali-jalan (single-run)** yang mengambil data OHLCV dari provider market data publik maupun lokal (Binance, Bitunix, MEXC, Gate.io, Bitunix CFD, Twelve Data, OANDA, dan MetaTrader 5 Lokal), menghitung **fakta struktural SMC/ICT & Quarterly Theory secara deterministik** (lapisan `[FAKTA]`), merender prompt terstruktur, menulisnya ke `./output/<file>.md`, dan menyalinnya ke clipboard (*best-effort*).

Alat ini murni **data-preparation utility** untuk LLM teks di hilir: **tanpa API AI berbayar, tanpa server/database, dan tanpa penalaran otomatis** — seluruh interpretasi (DOL, bias, konfirmasi entry) didelegasikan ke LLM pilihan Anda.

> Dokumentasi desain lengkap tersedia di [`docs/DESIGN_SPEC.md`](docs/DESIGN_SPEC.md), keputusan arsitektur di [`docs/adr/`](docs/adr/), dan kamus istilah di [`GLOSSARY.md`](GLOSSARY.md).

## Mengapa Repositori Ini Dibuat?

1. **Data publik gratis.** Analisis SMC/ICT mekanis hanya membutuhkan OHLCV — 4 bursa kripto futures (`binance`, `bitunix`, `mexc`, `gate`) dan `bitunix-cfd` (FX/logam/indeks) bekerja langsung **tanpa API key**.
2. **Tanpa biaya API AI.** Cukup jalankan satu perintah lalu paste hasilnya ke LLM gratis maupun berbayar (Gemini, Claude, ChatGPT, atau IDE/Agent via `SKILL.md`).
3. **Sederhana & deterministik.** Satu CLI sekali-jalan tanpa server, tanpa database, dengan mode offline CSV yang *byte-stable*.

## Instalasi & Quickstart

Memerlukan **Python 3.10+** (Windows / macOS / Linux; di Linux headless `xclip`/`xsel` opsional untuk clipboard).

```bash
git clone <URL_REPO_ANDA> smc-prompt
cd smc-prompt
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -e .                   # opsional: pasang command `smc-prompt`
```

Perintah paling sering dipakai:

```bash
# 1. Mode Wizard Interaktif (tanpa perlu hafal flag)
smc-prompt

# 2. Analisis MTF default (BTCUSDT, intraday 1d/1h/15m, auto-failover kripto)
smc-prompt BTCUSDT

# 3. Mode hemat token (~56% lebih hemat untuk chat kosong, ~73,5%+ dengan SKILL.md)
smc-prompt BTCUSDT --preset intraday --prompt-mode compact
smc-prompt BTCUSDT --preset intraday --prompt-mode payload-only

# 4. FX / Gold / Indeks tanpa API key (Bitunix CFD) atau langsung dari MT5 lokal
smc-prompt XAUUSD --provider bitunix-cfd --preset balanced
smc-prompt XAUUSD --provider mt5 --preset sniper

# 5. Cek cheat-sheet jadwal jam pas Quarterly Theory (DST-aware, 0 jaringan)
smc-prompt --qt-schedule
```

## Fitur Utama

- **8 Provider Data + Crypto Failover Chain:** Auto-failover atomik `Binance ➔ Bitunix ➔ MEXC ➔ Gate.io` saat terjadi blokir ISP/error jaringan (bisa dimatikan via `--no-fallback`), ditambah `bitunix-cfd` (tanpa API key), `twelvedata`, `oanda`, dan **MetaTrader 5 Lokal** (`--provider mt5`) agar candle & wick 100% cocok dengan broker.
- **Payload 2 Lapisan (Layer A + Layer B) untuk 3 Timeframe Native:** Menghitung swing Williams Fractal + `enforce_alternation`, status likuiditas 5 level + umur sweep, Market Regime 5 kelas, Dealing Range + `EQ (50%)`, Range Box, FVG/IFVG + `ce`, Order Block + `mt`, Breaker/BPR/CISD/MSS/OTE/NDOG/NWOG, ATR(14), dan volume relatif di atas tabel OHLCV CSV ringkas.
- **Quarterly Theory & Multi-Asset Auto-SSMT:** Menyuntikkan fase siklus QT, Guard Waktu (`NY Equity Open Chaos`, `90m Q1`, `Friday Risk`), True Opens NY (DST-aware), tag sesi `[KZ-*]`/`[SB-*]`/`[DEAD-ZONE]`, dan divergensi Normal/Hidden SSMT + Triad (`--smt-triad`).
- **Pengayaan Konteks Derivatif:** Menarik *Funding Rate*, *Open Interest*, `OI Delta 4H`, *Spot-Perp Basis*, dan rasio *Taker/Top Trader* untuk kripto (prioritas Binance dengan fallback anggun & cache snapshot OI lokal untuk MEXC/Bitunix).
- **Kerangka Analisis SMC/ICT v2 (Continuation-First):** Memisahkan *Inducement* vs *DOL*, 3 mode eksekusi (`Continuation/Breakout`, `Sweep/Pullback`, `Range Mean-Reversion`), skema Dual-Entry, profil biaya adaptif (`Crypto Perp` vs `FX/CFD`), dan rubrik skor konfluensi 0–5 dengan batas `NO VALID SETUP`.
- **Mode Hemat Token & `SKILL.md`:** Pilihan `--prompt-mode compact` dan `payload-only` plus `--export-skill` untuk memisahkan instruksi statis dari payload data dinamis.
- **Mode Offline Deterministik & Pre-Flight Guard:** `--input-csv` (0 panggilan jaringan), `--dry-run`, dan guard ukuran prompt (`--max-prompt-bytes`).

## Non-Goals (Batas Keras)

- **Tidak ada panggilan LLM API apa pun.**
- **Tidak ada penalaran/keputusan trading otomatis** — DOL, bias, dan keputusan entry tetap di tangan LLM & trader (Layer A hanya menghitung fakta mekanis deterministik dari OHLCV, lihat [`docs/adr/0009`](docs/adr/0009-core-ict-breakers-cisd-mss-ote-and-gaps.md)).
- **Tidak ada pemrosesan gambar/vision** dan **tidak ada eksekusi order / auto-trading**.

## 4 Mode Kerja CLI

| Mode | Flag | Fungsi Utama | Contoh Singkat |
| :--- | :--- | :--- | :--- |
| **Analisis MTF** *(default)* | *(tanpa flag mode)* | Menghasilkan prompt analisis SMC/ICT & QT 3-timeframe (`HTF/MTF/LTF`) | `smc-prompt BTCUSDT --preset balanced` |
| **Market Outlook** | `--outlook` / `--otl` | Pemetaan bias makro/struktural 2-tier (`HTF+MTF`) lintas basket/simbol tanpa tabel setup | `smc-prompt crypto --otl --horizon daily` |
| **Validasi Setup** | `--validate-setup` | Mengecek apakah limit order masih `FRESH`, `FRONT_RUNNED`, atau `DOL_REACHED` (wajib sertakan `--unfilled` / `--partial` / `--filled`) | `smc-prompt BTCUSDT --validate-setup --unfilled --entry 83700 --tp 88000 --sl 81700` |
| **Post-Trade Review** | `--review` / `--candles-only` | Ekspor OHLCV, statistik sesi, MFE/MAE, R-Multiple, & struktur Layer A untuk jurnal pasca-trade | `smc-prompt BTCUSDT --review --entry1 83700 --sl 81500 --tp1 88000 --exit 88000 --outcome "Hit TP"` |

### Market Outlook (`--outlook` / `--otl`) & Skill `smc-outlook`

Mode Outlook dirancang untuk membaca bias, peta likuiditas, rotasi/crowding, dan skenario arah **tanpa** mengeluarkan Entry/SL/TP/sizing/RRR:

- **Basket bawaan & auto-provider:**
  - `crypto` → `BTCUSDT, ETHUSDT, SOLUSDT` (`binance` failover, `FlowState-MCP: OPTIONAL`)
  - `fx` → `EURUSD, GBPUSD, USDCHF` (`bitunix-cfd`, `FlowState-MCP: NONE`)
  - `metals` → `XAUUSD, XAGUSD` (`bitunix-cfd`, `FlowState-MCP: NONE`)
  - `indices` → `NAS100, US500, US30` (`bitunix-cfd`, `FlowState-MCP: NONE`)
  - Mendukung juga simbol tunggal maupun daftar kustom dipisah koma (maksimal 5 simbol) dengan *graceful degradation* per simbol.
- **Horizon 2-tier (tanpa LTF):** `--horizon daily` (`1d + 1h`, default) atau `--horizon weekly` (`1w + 1d`), bisa di-override dengan `--htf-interval` / `--mtf-interval`.
- **Default `payload-only`:** CSV diringkas ke `HTF=6c` / `MTF=10c` (fetch window kalkulasi tetap penuh `90/186`), opsi mandiri `--prompt-mode compact` (mode `full` ditolak pada Outlook).
- **Konteks Lintas-Hari (`--outlook-state`) & Tradability Verdict:** Baca file JSON `smc_outlook_state.v1` secara *read-only* sebagai `[FAKTA-STATE]` per simbol agar Outlook tidak lupa kejadian level kemarin. Skill `smc-outlook` juga menyertakan **Tradability Verdict** (`ACTIVE` | `SELECTIVE` | `STAND ASIDE — Tutup Laptop`), dengan izin eksplisit merekomendasikan **0 simbol** saat kondisi pasar tidak layak ditradingkan.
- **FlowState Vault MCP-Optional:** Pada kripto perpetual (`FlowState-MCP: OPTIONAL`), skill `smc-outlook` otomatis memperkaya simbol jangkar via **`coin`** (satu call mencakup `levels` + `volume_zscore_*` + `taker_delta_*` + `oi_change_4h_pct` + `liq_*`), ditambah `liquidations` dan `screener` saat MCP tersedia di Agent, namun tetap bekerja 100% mandiri tanpa MCP maupun di kelas aset TradFi.

```bash
# Ekspor skill kanonis smc-outlook
smc-prompt --export-skill ~/.agents/skills/smc-outlook/SKILL.md --outlook

# Jalankan Outlook harian/mingguan
smc-prompt crypto --otl --horizon daily
smc-prompt crypto --otl --horizon daily --outlook-state state/crypto.json --stdout
smc-prompt fx --otl --horizon weekly
smc-prompt BTCUSDT,ETHUSDT --otl --prompt-mode compact
```

Salinan siap pakai juga tersedia di [`integrations/skill/smc-outlook/SKILL.md`](integrations/skill/smc-outlook/SKILL.md).

## Integrasi AI Harness & Automation (Outlook + Level State)

Bagian ini dirancang agar langsung *actionable* saat dibaca oleh AI harness (mis. cron harian + bot pemantau harga publik 0-token).

### Alur 3 Langkah (0-Token Polling + Context-Aware Outlook)

1. **Tarik payload Outlook dengan state sebelumnya:**
   ```bash
   smc-prompt crypto --otl --horizon daily --outlook-state state/crypto.json --stdout
   ```
   *(Pre-flight tanpa jaringan: tambahkan `--dry-run` untuk memeriksa status file state `ok` | `missing` | `expired`.)*
2. **Terbitkan Outlook & tulis file state `smc_outlook_state.v1`:** AI harness menilai *Tradability Verdict* (`ACTIVE` | `SELECTIVE` | `STAND ASIDE — Tutup Laptop`), mempublikasikan ringkasan outlook, lalu menulis/menimpa `state/crypto.json` berisi level kunci final (`INVALIDATION`, `BSL`, `SSL`, `EQ`, dll.).
3. **Polling harga gratis (0 token LLM):** Script pemantau harga publik memperbarui `status` (`untested` → `touched` → `closed_through`), `touch_count`, serta timestamp UTC secara lokal, dan hanya membangunkan AI harness ketika level penting tersentuh/tertembus.

### Kontrak Minimal `smc_outlook_state.v1`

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
        }
      ]
    }
  }
}
```

### Aturan Wajib untuk AI Harness

- **Format angka internasional (WAJIB):** `price` harus angka JSON atau string angka tanpa pemisah ribuan (`"49627"` atau `"49627.5"`, **bukan** `"49.627"` atau `"49,627"`). CLI akan menolak level yang terpaut `>50%` dari harga sekarang beserta warning `stderr`.
- **TTL & `expires_at_utc`:** Selalu isi `expires_at_utc` (ISO-8601 UTC berakhiran `Z`). Jika kosong, CLI memakai fallback `36 jam` (`daily`) atau `9 hari` (`weekly`) sejak `outlook_at_utc`.
- **Pemisahan status faktual vs notifikasi:** `status` hanya boleh `untested` | `touched` | `closed_through`. Field operasional milik script pemantau (mis. `notified`, `notified_at_utc`, `last_checked_at_utc`) **aman disimpan** di objek yang sama karena diabaikan secara senyap oleh CLI.
- **Enum & batas ringkas:** `kind` ∈ `BSL`, `SSL`, `EQ`, `PDH`, `PDL`, `PWH`, `PWL`, `RANGE_HIGH`, `RANGE_LOW`, `FVG`, `OB`, `VWAP`, `INVALIDATION`, `OTHER`; `direction` ∈ `above` | `below`; `watch_mode` ∈ `touch` | `close`; `prior_bias` ∈ `bullish` | `bearish` | `neutral` | `null`; `note` dipangkas otomatis maks. 60 karakter; maks. 10 level per simbol; ukuran file maks. 256 KB.
- **Perilaku *fail-safe* ramah cron:**
  - File belum ada (`missing`) atau kedaluwarsa (`expired`) → *graceful skip* + warning `stderr` (exit `0`).
  - JSON rusak / `schema_version` salah / tipe invalid → gagal keras `ConfigError` (exit `2`) agar bug format harness langsung terdeteksi.
  - Pencocokan simbol mendukung normalisasi otomatis (`BTC` ↔ `BTCUSDT`, `ETHUSDT.P` ↔ `ETHUSDT`).
- **Flag khusus CLI:** `--outlook-state` tidak memiliki environment variable global agar state tidak bocor antar basket.

### Contoh Cron Harian (Linux)

```cron
30 5 * * * cd /path/to/smc-prompt-cli && .venv/bin/smc-prompt crypto --otl --horizon daily --outlook-state state/crypto.json --stdout > /tmp/outlook_payload.md 2>> /tmp/outlook_cron.log
```

### Saran Format Publikasi Chat untuk AI Harness (Telegram / Discord / WhatsApp)

`smc-outlook` dirancang ketat untuk akurasi analisa, bukan tata letak aplikasi chat. Agar pesan outlook mudah dipindai di layar HP tanpa mengorbankan pagar anti-setup, AI harness disarankan memisahkan **lapisan analisa** dari **lapisan presentasi**:

- **Log internal vs pesan publik:** Simpan draft penuh beserta tag audit (`[FAKTA]`, `[FAKTA-STATE]`, `[FAKTA-MCP]`, `[INFERENSI]`, `[SPEKULASI]`) untuk log/audit internal. Pada pesan akhir ke grup, hilangkan tag audit mentah dan ubah ke bahasa ringkas yang tetap terkalibrasi (tetap tampilkan *Confidence* dan disclaimer; tetap patuhi larangan Entry/SL/TP/RRR).
- **Struktur *mobile-first* (anti *wall of text*):**
  - Letakkan **Tradability Verdict** di blok paling atas dengan penanda warna konsisten (`🔴 STAND ASIDE`, `🟡 SELECTIVE`, `🟢 ACTIVE`).
  - Konversi tabel Markdown Bagian 1 menjadi **daftar vertikal per simbol** (maks. 2 baris per simbol; hindari baris lebar dengan banyak pemisah `|`).
  - Pecah angka level Bagian 2 ke bullet pendek per sisi (`Atas`, `Bawah`, `Zona`, `Acuan`) alih-alih satu paragraf padat.
- **Khusus Telegram (rekomendasi `parse_mode: "HTML"`):**
  - Pilih **`HTML`** dibanding `MarkdownV2` karena angka harga, koma/titik, `+`/`-`, dan kurung pada outlook rawan gagal *escape* di MarkdownV2.
  - Manfaatkan tag native Telegram: `<b>`, `<i>`, `<code>` (membuat angka harga kontras dan bisa di-tap *copy*), `<blockquote>` (kartu Verdict di atas), serta `<blockquote expandable>` (melipat detail teknis seperti *Key Levels* dan *Rotation & Crowding*).
  - **Aturan ketat Telegram HTML:** gunakan `\n` biasa untuk baris baru — **jangan** kirim tag HTML web (`<br>`, `<p>`, `<div>`, `<ul>`, `<li>`, `<table>`) karena ditolak API Telegram. Wajib *escape* karakter `&`, `<`, `>` di luar tag (`&amp;`, `&lt;`, `&gt;`), jaga panjang pesan `≤ 4.096` karakter, dan sediakan *fallback* strip-HTML (plain text) bila `sendMessage` mengembalikan error `400`.
- **Kanal lain:** Discord mendukung Markdown native + *embed*/*code block*; WhatsApp mendukung `*bold*`, `_italic_`, dan `` `monospace` `` tanpa tabel.

## Mode Hemat Token (`compact` & `payload-only`) + `SKILL.md`

| Mode (`--prompt-mode`) | Isi Output | Tail CSV (HTF/MTF/LTF/Val) | Penghematan vs `full` | Cocok Untuk |
| :--- | :--- | :--- | :--- | :--- |
| `full` *(default)* | Template lengkap mandiri | `20 / 30 / 40 / 50` | `0%` (`32.616` B) | Chat kosong sekali pakai & kompatibilitas penuh |
| `compact` | Template telegraphic + *conditional regime pruning* | `8 / 12 / 20 / 25` | **~56%** (`14.316` B) | Chat kosong sekali pakai yang hemat token |
| `payload-only` | Data pasar dinamis + 1 baris header protokol | `8 / 12 / 20 / 25` | **~73,5%+** (`8.627` B) | Pemakaian harian bersama `SKILL.md` / Custom Gem / Claude Project |

*Fetch window kalkulasi Layer A (`90/186/192`) tetap utuh; gunakan `--full-candles` bila ingin mencetak semua baris CSV.*

```bash
# Ekspor SKILL.md kanonis ke agent/IDE (Antigravity, Claude Code, Gemini CLI, Codex)
smc-prompt --export-skill ~/.agents/skills/smc-analyst/SKILL.md

# Ekspor tanpa YAML frontmatter untuk paste sekali ke Custom Gem / Claude Project / Custom GPT
smc-prompt --export-skill --no-frontmatter --stdout
```

Salinan siap pakai juga tersedia di [`integrations/skill/smc-analyst/SKILL.md`](integrations/skill/smc-analyst/SKILL.md) (protokol **`smc-analyst/v2`**).

Protokol **`smc-analyst/v2`** mendukung arsitektur *MCP-Optional Two-Layer* dengan FlowState Vault MCP (`coin`, `hyperliquid`, plus `correlation` kondisional bila tanpa SMT manual) pada **`Mode: ANALYSIS`** dan **`Mode: VALIDATE`** untuk kripto perpetual live (`FlowState-MCP: OPTIONAL`). Untuk FX/CFD, MT5, dan *offline CSV*, penanda bernilai `FlowState-MCP: NONE` sehingga tetap berjalan 100% mandiri tanpa ketergantungan MCP.

## Ringkasan Provider & Preset Gaya Trading

### Provider (`--provider`)

| Provider | Instrumen | Kredensial | Catatan |
| :--- | :--- | :--- | :--- |
| `binance` *(default)*, `bitunix`, `mexc`, `gate` | Kripto USDT-M Futures | Tidak perlu | Auto-failover berurutan + pengayaan derivatif |
| `bitunix-cfd` | FX, Gold, Indeks, Komoditas | Tidak perlu | OHLC-only + spread `Bid/Ask` live |
| `mt5` | Semua simbol broker MT5 lokal | Tanpa API key | Via Service `SmcPromptBridge.mq5` (100% cocok chart, *fail-fast*) |
| `twelvedata`, `oanda` | Spot FX & Logam (`XAUUSD`) | API key / token gratis | `4h` native; volume dinonaktifkan (`n/a`) |

### Preset Gaya Trading (`--preset` / `--style`)

| Preset | HTF / MTF / LTF | Karakter |
| :--- | :--- | :--- |
| `intraday` *(default)* | `1d / 1h / 15m` | Pemetaan PDH/PDL harian, eksekusi sesi London/NY |
| `balanced` | `4h / 1h / 15m` | Rasio fraktal 4× harmonis & sinkron *Daily Sync* |
| `sniper` | `4h / 1h / 5m` | Entri presisi SL ketat pasca True Open & Killzone |
| `swing` | `1d / 4h / 1h` | Holding makro mingguan pasca *True Week Open* |
| `scalp` | `1h / 15m / 5m` | Eksekusi cepat pada session extremes & 90m cycle |

## Konfigurasi Cepat (`.env`)

Kripto publik dan `bitunix-cfd` tidak memerlukan konfigurasi apa pun. Untuk provider berkredensial atau preferensi global, salin [`.env.example`](.env.example) menjadi `.env` (prioritas: **`flag CLI > environment shell > .env`**):

| Variabel | Default | Kegunaan |
| :--- | :--- | :--- |
| `SMC_PROMPT_MODE` | `full` | Default `--prompt-mode` (`full`, `compact`, `payload-only`) |
| `SMC_LOCAL_TZ` | `Asia/Jakarta` | Zona waktu lokal jadwal & peringatan Quarterly Theory |
| `MT5_FILES_DIR` / `MT5_SYMBOL_SUFFIX` | auto Wine / kosong | Path `MQL5/Files` & suffix simbol broker (case-sensitive) untuk `--provider mt5` |
| `TWELVEDATA_API_KEY` / `OANDA_API_TOKEN` | — | Kredensial untuk `--provider twelvedata` / `--provider oanda` |

## Dokumentasi Lanjutan

| Panduan | Isi Utama |
| :--- | :--- |
| [`docs/guides/cli-reference.md`](docs/guides/cli-reference.md) | Daftar lengkap 60+ flag CLI, katalog contoh semua mode, format output, guard ukuran prompt, & troubleshooting |
| [`docs/guides/providers-and-mt5.md`](docs/guides/providers-and-mt5.md) | Detail 8 provider, Crypto Failover Chain, pemetaan simbol/interval, & panduan setup lengkap MetaTrader 5 Lokal |
| [`docs/guides/quarterly-theory-and-pinets.md`](docs/guides/quarterly-theory-and-pinets.md) | Tabel konversi NY/UTC/WIB (DST), jam terbaik per preset, Multi-Asset Auto-SSMT/Triad, & indikator `QuarterlyTheory.pine` |
| [`docs/guides/offline-csv.md`](docs/guides/offline-csv.md) | Skema CSV lokal, aturan deterministik offline, & contoh `--input-csv` / `--smt-csv` |
| [`docs/guides/development-and-internals.md`](docs/guides/development-and-internals.md) | Struktur modul `smc_prompt/`, konstanta `config.py`, ringkasan algoritma Layer A, `pytest`, & golden fixture |
| [`docs/DESIGN_SPEC.md`](docs/DESIGN_SPEC.md) · [`docs/adr/`](docs/adr/) · [`GLOSSARY.md`](GLOSSARY.md) | Spesifikasi desain beku, Architecture Decision Records (ADR-0001–0013), & kamus domain |

## Exit Codes

`0` Sukses · `1` Error internal · `2` Argumen/konfigurasi tidak valid · `3` Simbol tidak ditemukan · `4` API/failover tidak terjangkau · `5` Histori candle tidak cukup · `6` Gagal menulis berkas output.

## Lisensi

Dirilis di bawah **MIT License**.
