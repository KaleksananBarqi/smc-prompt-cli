# Plan Implementasi: Optimasi Token Prompt (`compact` / `payload-only`) & Template `SKILL.md`

**Tanggal:** 2026-12-29  
**Status:** Draft Siap Review  
**Rujukan:**
- `docs/research/2026-12-29-prompt-token-optimization.md`
- `smc_prompt/templates/prompt_template.j2`
- `smc_prompt/templates/validate_setup_template.j2`
- `smc_prompt/template_renderer.py`, `smc_prompt/config.py`, `smc_prompt/cli.py`, `smc_prompt/interactive.py`

---

## Ringkasan Masalah & Tujuan

Saat ini `smc-prompt-cli` menghasilkan ~11.000–13.000 input token per run default karena:
1. ~60–65% ukuran prompt adalah prosa instruksi statis (`prompt_template.j2` = 25,6 KB) yang dikirim ulang setiap run, termasuk aturan/rubrik mode yang tidak relevan dengan regime aktual serta duplikasi aturan di Bagian 5.
2. Default render mengirim 90 baris CSV candle mentah (`20 HTF + 30 MTF + 40 LTF`) dengan timestamp panjang `YYYY-MM-DD HH:MM` dan kolom `,0` tetap tercetak pada provider tanpa volume.
3. Belum ada mekanisme pemisahan antara **SOP Analis Statis (`SKILL.md`)** dan **Payload Data Pasar Dinamis (`--prompt-mode payload-only`)**.

**Tujuan:**
- Menghemat **~55–60% token** pada single-prompt mandiri melalui `--prompt-mode compact`.
- Menghemat **~78–82% token** pada pemakaian berulang melalui `--prompt-mode payload-only` yang dipasangkan dengan template **`SKILL.md`** yang dapat diekspor via `--export-skill`.
- Menjaga **100% kompatibilitas mundur** (byte-stability) pada mode default `--prompt-mode full` agar tidak merusak test maupun workflow lama.

---

## Keputusan Desain yang Dikunci

| # | Keputusan | Ketentuan |
|---|---|---|
| **1** | **Flag `--prompt-mode` dengan 3 opsi** | Tambahkan `--prompt-mode [full\|compact\|payload-only]` (default: `full` pada rilis awal demi kompatibilitas mundur; tersedia juga di interactive wizard dan dapat di-set default via env `SMC_PROMPT_MODE`). |
| **2** | **Smart Tiered Candle Windowing untuk `compact` & `payload-only`** | Tanpa mengubah jumlah candle fetch untuk kalkulasi struktur (tetap 90/186/192 agar Swings/FVG/OB/ATR/Range Box 100% identik), jendela render CSV diperkecil hanya saat mode `compact`/`payload-only` (kecuali user override lewat `--full-candles` atau argumen eksplisit): `HTF=8`, `MTF=12`, `LTF=20` (dan `validate=25`). |
| **3** | **Kompresi CSV & Conditional Volume** | Pada mode `compact`/`payload-only`: timestamp intraday dipersingkat menjadi `MM-DD HH:MM` (tahun sudah ada di `GENERATED_AT_UTC`), kolom `volume` dihapus bila `volume_available=False`, dan header metadata 3 TF dipadatkan menjadi key-value ringkas. |
| **4** | **Conditional Regime Pruning pada Mode `compact`** | Template `compact` mengevaluasi `HTF_REGIME` & `MTF_REGIME` untuk hanya merender aturan & rubrik yang relevan (mis. menyembunyikan aturan Range Mean-Reversion saat kedua TF `Trending`), menghapus duplikasi placeholder tabel Bagian 5, dan menyisakan glosarium khusus konvensi `smc-prompt-cli`. |
| **5** | **Single Source of Truth untuk `SKILL.md` (`--export-skill`)** | Simpan template kanonis di `smc_prompt/templates/analyst_skill_template.md.j2` (mencakup YAML frontmatter, Peran, Aturan Integritas, Konvensi Data, Protokol Mode A: Full Analysis, dan Protokol Mode B: Setup Validator) serta salinan siap pakai di `integrations/skill/smc-analyst/SKILL.md`. Sediakan flag CLI `--export-skill [PATH]` (dan `--no-frontmatter` untuk Custom Gem / Claude Project) yang keluar tanpa fetch data (seperti `--qt-schedule`). |
| **6** | **Protocol Version Guard (`SKILL_PROTOCOL_VERSION`)** | Definisikan konstanta `SKILL_PROTOCOL_VERSION = "smc-analyst/v1"`. Payload `--prompt-mode payload-only` mencetak 1 baris header `Protocol: smc-analyst/v1 \| Mode: ANALYSIS\|VALIDATE \| Cost-Model: CRYPTO_PERP\|FX_CFD` agar LLM dapat memperingatkan jika `SKILL.md` user sudah usang. |

---

## Rencana Implementasi Per Workstream

### Workstream 1 — Konfigurasi Mode Prompt & Smart Candle Windowing
**File terdampak:**
- `smc_prompt/config.py`
- `smc_prompt/request.py`
- `smc_prompt/cli.py`
- `smc_prompt/interactive.py`
- `smc_prompt/pipeline.py`

**Langkah:**
1. Di `config.py`:
   - Tambahkan konstanta:
     - `PROMPT_MODE_FULL = "full"`
     - `PROMPT_MODE_COMPACT = "compact"`
     - `PROMPT_MODE_PAYLOAD_ONLY = "payload-only"`
     - `PROMPT_MODES = (PROMPT_MODE_FULL, PROMPT_MODE_COMPACT, PROMPT_MODE_PAYLOAD_ONLY)`
     - `SKILL_PROTOCOL_VERSION = "smc-analyst/v1"`
     - `COMPACT_HTF_RENDER_CANDLES = 8`, `COMPACT_MTF_RENDER_CANDLES = 12`, `COMPACT_LTF_RENDER_CANDLES = 20`, `COMPACT_VALIDATE_CANDLES = 25`.
   - Tambahkan field `prompt_mode: str = PROMPT_MODE_FULL` pada `Config` dan parameter `prompt_mode` pada `build_config()`.
   - Jika `prompt_mode in (PROMPT_MODE_COMPACT, PROMPT_MODE_PAYLOAD_ONLY)` dan user tidak menyalakan `--full-candles` serta tidak memberi override render candles, otomatis pakai `COMPACT_*_RENDER_CANDLES`.
2. Di `request.py`, `cli.py`, dan `pipeline.py`:
   - Tambahkan opsi CLI `--prompt-mode` (`click.Choice(PROMPT_MODES)`, default dari env `SMC_PROMPT_MODE` atau `"full"`).
   - Tambahkan shortcut `--export-skill` (opsional path tujuan, atau `"-" / --stdout` untuk cetak ke stdout) dan `--no-frontmatter` (flag boolean untuk menanggalkan YAML frontmatter saat copy-paste ke Custom Gem / Claude Project).
   - Di `cli.py`, tangani `--export-skill` di cabang early-exit sebelum `acquire_market_snapshot` (mengikuti pola `--qt-schedule`).
3. Di `interactive.py`:
   - Tambahkan pilihan mode prompt (`full` / `compact` / `payload-only`) di wizard interaktif serta tampilkan estimasi ukuran byte & token pada ringkasan output CLI.

### Workstream 2 — Kompresi CSV, Conditional Regime Pruning & Template `compact` / `payload-only`
**File terdampak:**
- `smc_prompt/template_renderer.py`
- `smc_prompt/setup_validator.py`
- `smc_prompt/templates/prompt_template_compact.j2` *(baru)*
- `smc_prompt/templates/prompt_template_payload_only.j2` *(baru)*
- `smc_prompt/templates/validate_setup_payload_only.j2` *(baru)*

**Langkah:**
1. Di `template_renderer.py`:
   - Perluas `render_csv_table()` dengan parameter opsional `compact: bool = False` dan `include_volume: bool = True`:
     - Jika `compact=True` dan `htf=False`, format timestamp `MM-DD HH:MM` (hilangkan `YYYY-`).
     - Jika `include_volume=False`, hilangkan kolom volume dari baris CSV.
   - Tambahkan helper `_compute_regime_flags(htf, mtf, ltf) -> dict[str, bool]` yang menghasilkan flag Jinja:
     - `HAS_RANGE_REGIME` (`Horizontal Range` di HTF atau MTF)
     - `HAS_SQUEEZE_REGIME` (`Contraction/Squeeze` di HTF atau MTF)
     - `HAS_CHOP_REGIME` (`Broadening/Chop` di HTF atau MTF)
     - `HAS_EXTRA_SIGNALS` (apakah ada MSS/CISD/BPR/RB/Gap/VI aktif di payload)
   - Di `render()`, pilih template berdasarkan `prompt_mode`:
     - `full` → `prompt_template.j2` (tidak diubah se-byte pun; byte-stability 100% terjaga).
     - `compact` → `prompt_template_compact.j2` (glosarium khusus `smc-prompt-cli` saja, header 3 TF padat, conditional regime rules/rubrics, Bagian 5 tanpa duplikasi, aturan telegraphic).
     - `payload-only` → `prompt_template_payload_only.j2` (1 baris `Protocol: smc-analyst/v1 | Mode: ANALYSIS | Cost-Model: ...` + metadata + QT/SMT/Derivatif + data 3 TF terkompresi).
2. Di `setup_validator.py`:
   - Dukung `prompt_mode == "payload-only"` menggunakan `validate_setup_payload_only.j2` (1 baris `Protocol: smc-analyst/v1 | Mode: VALIDATE | Order-Status: ...` + Ringkasan Fakta Kuantitatif + `STRUCTURE_BLOCK` + CSV 25 candle terkompresi).
   - Pada `validate_setup_template.j2` (atau varian compact), jadikan poin B.4/B.5 kondisional bila regime bukan `Horizontal Range`.

### Workstream 3 — Template `SKILL.md` (`analyst_skill_template.md.j2`) & Integrasi Repo
**File terdampak:**
- `smc_prompt/templates/analyst_skill_template.md.j2` *(baru)*
- `smc_prompt/skill_exporter.py` *(baru — fungsi `render_analyst_skill(include_frontmatter=True) -> str` dan `export_skill_file(...)`)*
- `integrations/skill/smc-analyst/SKILL.md` *(baru — artefak siap pakai hasil render)*

**Struktur `analyst_skill_template.md.j2`:**
```markdown
---
name: smc-analyst
description: Senior ICT/SMC & Quarterly Theory Trading Analyst dan Setup Validator untuk payload data dari smc-prompt-cli. Aktifkan saat user menempelkan payload dengan header "Protocol: smc-analyst/v1" atau meminta analisa MTF/validasi setup dari smc-prompt-cli.
---

# SMC & Quarterly Theory Analyst (Protocol: {{SKILL_PROTOCOL_VERSION}})

## Peran & Aturan Integritas
- Bertindak sebagai Senior ICT/SMC Trading Analyst (Mode ANALYSIS) atau Risk & Setup Validator (Mode VALIDATE) sesuai header `Mode:` pada payload.
- Perlakukan seluruh angka di payload sebagai `[FAKTA]` terverifikasi (tanpa akses visual chart/order book).
- Wajib beri label `[FAKTA]`, `[INFERENSI]`, atau `[SPEKULASI]` pada Bagian 1–5 (Bagian 6 bersih tanpa tag inline). Hindari klaim absolut; gunakan kalibrasi probabilitas (Low/Medium/High).
- **Version Guard:** Jika header payload menyebut versi protokol berbeda dari `{{SKILL_PROTOCOL_VERSION}}`, tampilkan peringatan singkat di baris pertama agar user menjalankan `smc-prompt --export-skill`.

## Konvensi Data Khusus `smc-prompt-cli`
- `pending_break` = 1 close menembus; `broken` = ≥2 close berturut-turut.
- Sweep segar: `≤5c` (MTF) / `≤8c` (LTF); lebih tua = basi.
- Tag sesi: `[KZ-LDN]`/`[KZ-NYO]`/`[KZ-LC]` = Killzone valid; `[DEAD-ZONE]` = dilarang sebagai pemicu Sweep/Pullback; `[SB-*]` = ICT Silver Bullet.
- `Triad (X/2)` = jumlah peer konfirmasi crack (`2/2` terkuat); `[Invers]` = korelasi terbalik.
- `Cost-Model: FX_CFD` → hitung risk/SL pakai spread aktual + komisi ECN (bukan taker fee 0.10%); `CRYPTO_PERP` → masukkan estimasi round-trip taker fee ~0.10%.

## Mode A — Full MTF Analysis (`Mode: ANALYSIS`)
(Aturan padat Bagian 1–6: Hierarki HTF>MTF>LTF, Resolusi Regime, Filter True Open QT & Hard Filter, Likuiditas/IDM, DOL, Continuation-First, Dual-Entry 40/60 & Blended Entry, Tabel Trading Plan, Rubrik Skor 0–5, Trade Thesis & Invalidasi)

## Mode B — Setup Validator (`Mode: VALIDATE`)
(Guardrail Anti-Halusinasi per status UNFILLED/PARTIAL/FILLED, Evaluasi Front-Run ≥60%, Mitigasi Dual-Entry, DOL & Range Broken, 5 Verdict Baku, dan Checklist Tindakan)
```

### Workstream 4 — Dokumentasi & Panduan Cara Pakai
**File terdampak:**
- `README.md` (tambahkan seksi "Mode Hemat Token (`compact` & `payload-only`) + Integrasi `SKILL.md`")
- `GLOSSARY.md` (tambahkan entri `Prompt Mode`, `Payload-Only`, dan `Analyst Skill Template`)
- `docs/adr/0011-prompt-token-optimization-and-skill-split.md` *(opsional — dokumentasikan keputusan arsitektur split template)*

---

## Rencana Verifikasi & Unit Test

1. **Byte-Stability Regression (`full` mode):**
   - Seluruh suite test eksisting (`pytest`) harus tetap lulus 100% tanpa perubahan pada output default `--prompt-mode full`.
2. **Token & Byte Reduction Benchmark Test (`tests/test_prompt_modes.py`):**
   - Bandingkan ukuran UTF-8 byte dari fixture market snapshot yang sama pada ketiga mode:
     - `len(compact.text) <= 0.55 * len(full.text)` (penghematan minimal 45% byte / ~50–60% token).
     - `len(payload_only.text) <= 0.30 * len(full.text)` (penghematan minimal 70% byte / ~78–82% token).
   - Pastikan **seluruh fakta krusial** (`QT_CONTEXT_BLOCK`, `SMT_CONTEXT_LINE`, `DERIVATIVES_CONTEXT_LINE`, `CURRENT_PRICE`, `HTF/MTF/LTF` Swings, FVG, OB, Dealing Range, Range Box) tetap ada di `compact` dan `payload-only`.
3. **Conditional Regime Pruning Tests:**
   - Fixture `Trending + Trending` → pastikan teks `Mode Range Mean-Reversion` tidak muncul di output `compact`.
   - Fixture `Horizontal Range` → pastikan aturan `Extreme Zone Only` dan `Deviation-First` muncul di output `compact`.
   - Fixture `volume_available=False` → pastikan CSV pada `compact` & `payload-only` memiliki 5 kolom (`stamp,o,h,l,c`), bukan 6 kolom dengan `,0`.
4. **Skill Exporter & Sync Tests (`tests/test_skill_exporter.py`):**
   - Uji `smc-prompt --export-skill <tmp_path>` menghasilkan file valid dengan YAML frontmatter (`name: smc-analyst`) dan memuat `SKILL_PROTOCOL_VERSION`.
   - Uji `smc-prompt --export-skill --no-frontmatter --stdout` mencetak output tanpa blok `--- ... ---`.
   - Uji bahwa salinan `integrations/skill/smc-analyst/SKILL.md` selalu sinkron byte-per-byte dengan hasil `render_analyst_skill(include_frontmatter=True)` (mencegah drift antara template dan file integrasi).
