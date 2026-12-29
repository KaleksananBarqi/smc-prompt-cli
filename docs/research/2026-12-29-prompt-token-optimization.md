# Riset: Optimasi Token Payload `smc-prompt-cli` dan Arsitektur Template `SKILL.md`

**Tanggal:** 2026-12-29  
**Status:** Final Riset (Dasar Penyusunan Plan Implementasi)  
**Sumber Primer yang Diaudit:**
- `smc_prompt/templates/prompt_template.j2` (252 baris, 25.616 byte)
- `smc_prompt/templates/validate_setup_template.j2` (150 baris, 9.003 byte)
- `smc_prompt/template_renderer.py` (1.127 baris)
- `smc_prompt/config.py` (651 baris)
- `smc_prompt/cli.py` (entri CLI Click & pola flag `--qt-schedule` / `--export-qt-json`)

---

## Ringkasan Eksekutif

Audit terhadap kode sumber `smc-prompt-cli` menunjukkan temuan yang berlawanan dengan asumsi umum: **penyumbang token terbesar bukanlah data candle mentah, melainkan teks instruksi statis di dalam template Jinja2.**

Pada run standar (`--preset intraday`, `full_candles=False`), satu prompt penuh menghabiskan sekitar **11.000–13.000 input token** (dengan asumsi tokenizer BPE rata-rata ~3,3–3,5 karakter/token untuk prosa Indonesia dan ~25 token/baris untuk CSV numerik). Dari total tersebut, **~60–65% (~6.800–7.700 token)** adalah prosa instruksi, glosarium, dan rubrik statis yang dikirim ulang setiap kali generate.

Riset ini memetakan dua jalur penghematan yang **tidak mengurangi ketajaman analisa SMC/ICT/Quarterly Theory**:
1. **Single-Prompt Optimization (`--prompt-mode compact`):** memangkas duplikasi, glosarium dasar, aturan mode yang tidak relevan dengan regime aktual, serta jendela candle mentah HTF/MTF — menghemat **~55–60%** (turun ke **~4.500–5.800 token**).
2. **Split Architecture (`SKILL.md` + `--prompt-mode payload-only`):** memisahkan `Peran + Aturan Integritas + Metodologi + Rubrik` menjadi file **`SKILL.md`** yang dipasang sekali di Agent/IDE atau *System Instructions* (Custom Gem / Claude Project), sehingga CLI hanya mengirim data pasar dinamis — menghemat **~78–82%** per analisa (turun ke **~2.000–2.800 token**).

---

## Bagian 1 — Audit Empiris Konsumsi Token Saat Ini

### 1.1 Breakdown Prompt Utama (`prompt_template.j2`)

| Komponen | Lokasi di Codebase | Ukuran / Volume | Estimasi Token | Porsi |
|---|---|---|---|---|
| **Instruksi Analisis Bagian 1–6 + Tabel Plan + Rubrik 3 Mode** | `prompt_template.j2` baris 146–252 | ~16,5 KB | ~4.500–5.200 | ~41% |
| **Blok `Definisi Tabel` (Glosarium Statis)** | `prompt_template.j2` baris 26–39 | ~4,8 KB | ~1.350–1.500 | ~12% |
| **Header & Label Berulang 3 Timeframe (HTF/MTF/LTF)** | `prompt_template.j2` baris 41–144 | ~3,5 KB | ~950–1.050 | ~8% |
| **CSV Candle Mentah** (`HTF=20, MTF=30, LTF=40`) | `config.py` baris 226–228 (`DEFAULT_*_RENDER_CANDLES`) | 90 baris OHLCV | ~2.200–2.600 | ~20% |
| **Tabel Struktur Mekanis** (Swings 3×12, FVG 3×8, OB 3×5) | `config.py` baris 236, 247–248; `template_renderer.py` | maks. 75 baris | ~1.100–1.500 | ~12% |
| **Konteks QT, SSMT/Triad, Derivatif, & Ringkasan Layer A** | `qt_context.py`, `market_context.py`, `template_renderer.py` | ~2,0–3,0 KB | ~600–1.000 | ~7% |
| **Total Default (`full_candles=False`)** | — | **~36–42 KB** | **~11.000–13.000** | **100%** |

> **Catatan `--full-candles`:** Jika flag `--full-candles` aktif (`90 HTF + 186 MTF + 192 LTF = 468 baris CSV`), komponen CSV saja melonjak menjadi **~11.500–13.000 token**, mendorong total prompt ke **~21.000–25.000+ token**.

### 1.2 Breakdown Prompt Validasi Setup (`validate_setup_template.j2`)

| Komponen | Lokasi di Codebase | Ukuran / Volume | Estimasi Token |
|---|---|---|---|
| **Peran, Header Setup, Guardrail Anti-Halusinasi, Kerangka A–C & Tabel Verdict** | `validate_setup_template.j2` (150 baris) | 9.003 byte (~9,0 KB) | ~2.500–2.700 |
| **Blok `STRUCTURE_BLOCK`** (1 TF: Swings, FVG, OB, Dealing Range, Range Box) | `template_renderer.py` baris 869–920 | ~1,5–2,0 KB | ~450–650 |
| **CSV Candle Mentah Validasi** (`DEFAULT_VALIDATE_CANDLES = 50`) | `config.py` baris 346 | 50 baris OHLCV | ~1.200–1.400 |
| **Total Mode Validasi** | — | **~14–16 KB** | **~4.200–4.800** |

### 1.3 Multiplier Tersembunyi: Output Token

Struktur prompt saat ini yang meminta 6 bagian panjang, tabel 15 baris dengan kolom alasan panjang, serta penandaan `[FAKTA]`/`[INFERENSI]`/`[SPEKULASI]` per kalimat juga mendorong LLM menghasilkan **1.500–2.500 output token** per analisa (di API, output token berharga 3×–5× lebih mahal dibanding input token; di web chat, ini cepat memenuhi context window jika dilanjutkan dengan diskusi follow-up).

---

## Bagian 2 — Lima Tuas Penghematan Tanpa Mengurangi Ketajaman Analisa

### Tuas 1: Conditional Rendering Berbasis Regime & Fitur Aktif (Hemat ~2.000–2.500 token)

**Temuan:** `structure_analyzer.py` sudah menghitung `HTF_REGIME`, `MTF_REGIME`, dan `LTF_REGIME` secara deterministik sebelum rendering. Namun `prompt_template.j2` tetap mencetak seluruh aturan untuk semua regime di setiap run:
- Saat `HTF_REGIME == Trending` dan `MTF_REGIME == Trending`, aturan `Mode Range Mean-Reversion` (Bagian 1, 3, 4, dan rubrik ke-3 di Bagian 6), aturan `Contraction/Squeeze`, dan aturan `Broadening/Chop` tetap tercetak.
- Di `validate_setup_template.j2` baris 124–125, poin `B.4 (Regime Shift / Range Broken)` dan `B.5 (Boundary Exhaustion)` tetap dicetak meski struktur bukan `Horizontal Range`.

**Optimasi:**
- Terapkan blok kondisional Jinja2 berbasis regime aktual (`{% if HAS_RANGE_REGIME %}`, `{% if HAS_CHOP_REGIME %}`, `{% if HAS_SQUEEZE_REGIME %}`) — identik dengan pola `{% if SMT_CONTEXT_LINE %}` dan `{% if IS_FX_CFD_COST_MODEL %}` yang sudah ada di template.
- Di `Definisi Tabel`, hanya cetak definisi sinyal lanjutan (`CISD`, `BPR`, `Rejection`, `NDOG/NWOG/VI`, `MITIGATION`, `Exhaustion Risk`) jika sinyal tersebut benar-benar muncul pada data payload run tersebut.

### Tuas 2: Hapus Duplikasi Bagian 5 & Pangkas Glosarium SMC Dasar (Hemat ~1.500–2.000 token)

**Temuan:**
1. **Duplikasi di Bagian 5 (`prompt_template.j2` baris 207–241):** Aturan `Entry 1 (+0.10x ATR)`, `Entry 2 (ce/mt/OTE)`, `Blended Entry (0.4×E1 + 0.6×E2)`, `Stop Loss + buffer fee/spread`, `TP1`, dan `TP2` dijelaskan penuh di bullet list pengantar (baris 207–217), lalu **diulang hampir identik** sebagai teks placeholder panjang di dalam 15 baris tabel Markdown (baris 219–241).
2. **Glosarium konsep standar (baris 28–39):** LLM modern (Gemini, Claude, GPT) sudah memahami secara native istilah umum SMC/ICT (`SH`=Swing High, `SL`=Swing Low, `HH/HL/LH/LL`, `BULL/BEAR` FVG, `ce`=50%, `mt`=50%, `OTE` 0.618–0.786, `MSS`, `CISD`, `BPR`).

**Optimasi:**
- Pertahankan aturan lengkap **satu kali saja** di bullet ringkas Bagian 5; ganti placeholder tabel menjadi token singkat (`[harga]`, `[alasan + tag]`).
- Di `Definisi Tabel`, **hanya pertahankan konvensi mekanis spesifik `smc-prompt-cli`** yang tidak mungkin ditebak LLM tanpa diberi tahu:
  - `pending_break` (1 close tembus) vs `broken` (≥2 close berturut-turut)
  - Batas kesegaran sweep (`≤5c` MTF / `≤8c` LTF)
  - Tag `[KZ-LDN]`/`[KZ-NYO]`/`[KZ-LC]` vs `[DEAD-ZONE]` dan `[SB-*]`
  - Arti `inverted_bull(Nc)` / `inverted_bear(Nc)` dan `Triad (X/2)`

### Tuas 3: Smart Tiered Candle Windowing & Kompresi CSV (Hemat ~1.200–1.600 token)

**Temuan:** Default `config.py` mengirim 90 baris OHLCV mentah (`HTF=20, MTF=30, LTF=40`), padahal seluruh struktur penting dari 90–192 candle sudah diekstrak secara deterministik ke tabel Swings, FVG/IFVG, OB/Breaker, Ref High/Low, Dealing Range, Range Box, OTE/SD, MSS, CISD, dan Relative Volume.

**Optimasi yang aman untuk ketajaman analisa:**
- **Smart Tiered Windowing (pada mode `compact` / `payload-only`):**
  - **HTF:** `20` → **`8` candle** (cukup untuk momentum body-close & wick rejection terbaru; struktur makro sudah penuh di tabel Swings/FVG/OB/Ref).
  - **MTF:** `30` → **`12` candle** (cukup untuk membaca transisi 12 jam/sesi terakhir).
  - **LTF:** `40` → **`20` candle** (tetap cukup panjang untuk membaca micro-sweep, reclaim, displacement, dan candle close terbaru).
  - **Validate Mode:** `50` → **`25` candle** (karena `Closest Approach`, `Post-Approach Extreme`, `Target Travel Ratio`, dan `STRUCTURE_BLOCK` sudah dihitung secara deterministik oleh Python).
- **Kompresi format CSV di `render_csv_table()`:**
  - Gunakan format timestamp ringkas `MM-DD HH:MM` (tanpa mengulang `YYYY-` di 40–90 baris; tahun sudah tercatat di `GENERATED_AT_UTC`).
  - Saat `config.volume_available == False` (OANDA, Twelve Data, Bitunix CFD OHLC-only), **hilangkan kolom `volume`** alih-alih mencetak `,0` di setiap baris.
  - Ringkas label metadata berulang 3× pada setiap timeframe (contoh: `- Volume candle terakhir (relatif thd rata-rata N candle, spike bila ≥ ambang): 1.8x, spike: yes` → `- Vol: 1.8x (spike:yes)`).

### Tuas 4: Pemadatan Gaya Bahasa ke Notasi Telegraphic (Hemat ~800–1.200 token)

Prosa Indonesia dengan banyak kata sambung formal membutuhkan ~20–30% lebih banyak token dibanding gaya direktif padat/simbolik. Mengubah aturan operasional ke notasi ringkas (`HTF > MTF > LTF`, `E1 = ProxEdge ± 0.10×ATR_LTF`, `Blended = 0.4×E1 + 0.6×E2`, `TP1 ≥ 1.2R (E1) | ≥ 1.5R (Blended)`, `TP2 ≥ 2.0R`) meningkatkan rasio *signal-to-noise* dan membuat kepatuhan aturan numerik LLM lebih konsisten.

### Tuas 5: Arsitektur Split — Template `SKILL.md` Statis vs `--prompt-mode payload-only` (Hemat ~78–82% per run!)

Ini adalah penghematan paling signifikan secara arsitektural.

**Mengapa `Peran + Aturan Integritas + Metodologi` ekuivalen dengan `SKILL.md`?**
Dalam ekosistem Agent Skills (Antigravity, Claude Code, Gemini CLI, Codex) maupun fitur *System Instructions* di chat web (Gemini Custom Gem, Claude Project, ChatGPT Custom GPT), seluruh bagian statis `smc-prompt-cli` adalah **SOP/Protokol Analis** yang jarang berubah antar-run. Mengirim ulang 7.500 token SOP yang sama setiap kali analisa `BTCUSDT`, `ETHUSDT`, atau `EURUSD` memboroskan kuota, konteks, dan biaya token.

Dengan memisahkan keduanya:
1. **Static Layer (`SKILL.md`):** Berisi satu sumber kebenaran (*single source of truth*) untuk:
   - YAML Frontmatter (`name: smc-analyst`, `description: ...`) agar langsung terdeteksi sebagai Agent Skill.
   - `Peran` (Senior ICT/SMC Trading Analyst & Setup Validator).
   - `Aturan Integritas Analisis` (`[FAKTA]`/`[INFERENSI]`/`[SPEKULASI]`, kalibrasi probabilitas, larangan klaim absolut).
   - `Konvensi Data smc-prompt-cli` (arti `pending_break` vs `broken`, recency `≤5c/≤8c`, tag `[KZ-*]`/`[DEAD-ZONE]`/`[SB-*]`, `Triad X/2`, model biaya Crypto Perp vs FX/CFD).
   - **Protokol Mode A — Full MTF Analysis** (Bagian 1–6: Hierarki HTF/MTF/LTF, Resolusi Regime, Filter True Open QT, Likuiditas & IDM, DOL, Mode Eksekusi Continuation-First, Dual-Entry Blended R, Rubrik Skor 0–5, dan Format Output).
   - **Protokol Mode B — Setup Validator** (Evaluasi Front-Run ≥60%, Partial Fill, DOL Reached, Range Broken, dan 5 Verdict Baku).
2. **Dynamic Layer (`--prompt-mode payload-only`):** Hanya berisi:
   - Header sinkronisasi protokol (`Protocol: smc-analyst/v1 | Mode: ANALYSIS | Cost-Model: CRYPTO_PERP|FX_CFD`)
   - Metadata Pair, Harga, Sesi, ATR%, Derivatif, SMT/Triad, Catatan Eksekusi, dan `QT_CONTEXT_BLOCK`
   - Ringkasan & Tabel 3 Timeframe (HTF/MTF/LTF) dengan smart candle windowing dan CSV terkompresi.

---

## Bagian 3 — Yang TIDAK Boleh Dikurangi (Inti Ketajaman Analisa)

Untuk memastikan optimasi tidak menurunkan kualitas sinyal maupun disiplin risiko, elemen berikut bersifat **wajib dipertahankan utuh**:
1. **`QT_CONTEXT_BLOCK`** (siklus Q1–Q4, True Opens `TDO/TLO/TNYO/TWO`, Asia Q1 Barometer, serta *Hard Filter* `Daily Q1`, `90m Q1`, `NY Equity Open Chaos 09:30–10:00 NY`, dan `Friday Reversal Risk`).
2. **`SMT_CONTEXT_LINE` / Triad Cracks** (`Normal/Hidden SSMT`, `PSP/PG/PC/SMT Fill/SMT MSS`, skor `Triad X/2`, `[Invers]`) dan **`DERIVATIVES_CONTEXT_LINE`** (Funding Rate & OI delta).
3. **Status mekanis & recency** pada Swings/Range Box/FVG/OB (`wick_sweep(Nc)`, `reclaim_sweep(Nc)`, `pending_break`, `broken`, `inverted_bull/bear(Nc)`, `breaker(Nc)`, `[KZ-*]` vs `[DEAD-ZONE]`).
4. **Guardrail disiplin:** tag `[FAKTA]`/`[INFERENSI]`/`[SPEKULASI]`, prioritas `Continuation-First`, Dual-Entry `40/60` + Blended Entry + Fee/Spread model, serta izin eksplisit menjawab `NO VALID SETUP`.

---

## Bagian 4 — Panduan Cara Pakai Template `SKILL.md` di Berbagai Lingkungan

Setelah fitur ekspor `SKILL.md` diimplementasikan (via `smc-prompt --export-skill` atau dari salinan kanonis di `integrations/skill/smc-analyst/SKILL.md`), pengguna dapat memakainya di 3 skenario utama:

### Skenario A — Agent / IDE / CLI (Antigravity, Claude Code, Gemini CLI, Codex)
1. Ekspor skill ke folder skill global atau workspace:
   ```bash
   smc-prompt --export-skill ~/.agents/skills/smc-analyst/SKILL.md
   # atau untuk Claude Code:
   smc-prompt --export-skill ~/.claude/skills/smc-analyst/SKILL.md
   ```
2. Saat ingin menganalisa pair, generate payload ringan (otomatis ter-copy ke clipboard):
   ```bash
   smc-prompt BTCUSDT --preset intraday --prompt-mode payload-only
   ```
3. Di chat agent, cukup ketik `/smc-analyst` lalu paste payload dari clipboard. Agent otomatis membaca SOP dari `SKILL.md` dan hanya memproses ~2.000–2.800 token data baru.

### Skenario B — Web Chat (Gemini Custom Gem, Claude Project, ChatGPT Custom GPT)
1. Jalankan ekspor tanpa YAML frontmatter untuk *System Instructions*:
   ```bash
   smc-prompt --export-skill --no-frontmatter --stdout
   ```
2. Paste hasilnya **satu kali saja** ke kolom *Instructions* pada Gemini Gem ("SMC Analyst") atau *Project Instructions* di Claude.
3. Setiap kali mau analisa (baik analisa baru maupun `--validate-setup`), jalankan CLI dengan `--prompt-mode payload-only` lalu paste langsung ke chat Gem/Project tersebut.

### Skenario C — API Automation dengan Prompt Caching
- Kirim konten `SKILL.md` sebagai `system` message dengan flag cache (mis. Anthropic `cache_control: {"type": "ephemeral"}` atau Gemini Context Caching) dan kirim output `--prompt-mode payload-only` sebagai `user` message. Bagian sistem mendapat diskon hingga 75–90% pada pemanggilan berulang.

### Mekanisme Guard Versi (Anti-Drift)
- Setiap `SKILL.md` yang diekspor mencantumkan `Skill Protocol Version: smc-analyst/v1` (diturunkan dari konstanta `SKILL_PROTOCOL_VERSION` di Python).
- Setiap payload `--prompt-mode payload-only` menyertakan baris 1-kalimat di bagian atas:
  `> Protocol: smc-analyst/v1 | Mode: ANALYSIS | Cost-Model: CRYPTO_PERP`
- Jika suatu saat metodologi di `smc-prompt-cli` diperbarui (mis. menjadi `v2`), LLM dapat langsung memperingatkan user apabila `SKILL.md` yang terpasang masih versi lama sehingga user tahu harus menjalankan ulang `smc-prompt --export-skill`.

---

## Bagian 5 — Matriks Perbandingan Estimasi Token

| Mode | Cakupan Konten | Estimasi Input Token | Penghematan vs Baseline | Cocok Untuk |
|---|---|---|---|---|
| **`full` (Baseline / Default lama)** | Template lengkap + 90 candle CSV | ~11.000–13.000 | 0% | Chat kosong sekali pakai (kompatibilitas mundur 100%) |
| **`compact`** | Template terkompresi + conditional regime + dedup Bagian 5 + 40 candle CSV | ~4.500–5.800 | **~55–60%** | Chat kosong sekali pakai yang ingin hemat token |
| **`payload-only` (+ `SKILL.md`)** | Data pasar dinamis + header protokol + 40 candle CSV | ~2.000–2.800 | **~78–82%** | Penggunaan harian via Agent Skill, Custom Gem, Claude Project, atau API Caching |
