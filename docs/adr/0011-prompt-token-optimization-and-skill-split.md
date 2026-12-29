# ADR-0011: Optimasi Token Prompt (`compact` / `payload-only`) & Split Template `SKILL.md`

Memperkenalkan tiga mode rendering prompt (`full`, `compact`, dan `payload-only`), *Smart Tiered Candle Windowing* khusus mode ringkas, *conditional regime pruning*, penghapusan kolom volume saat feed OHLC-only, serta pemisahan SOP analis statis ke template kanonis `SKILL.md` yang dijaga sinkron melalui `SKILL_PROTOCOL_VERSION`.

## Status
Accepted

## Konteks
Audit terhadap `smc_prompt/templates/prompt_template.j2` (25,6 KB) dan `validate_setup_template.j2` (9,0 KB) menunjukkan bahwa sekitar 60–65% input token pada run standar berasal dari prosa instruksi, glosarium dasar, duplikasi Bagian 5, serta aturan regime yang tidak selalu aktif. Selain itu, default render mencetak 90 baris CSV (`20 HTF + 30 MTF + 40 LTF`) termasuk kolom `,0` pada provider tanpa volume (OANDA, Twelve Data, Bitunix CFD). Untuk pemakaian harian di Agent/IDE maupun *Custom Gem / Claude Project*, mengirim ulang SOP statis yang sama di setiap analisa memboroskan kuota dan konteks.

## Keputusan
1. **Tiga Mode Prompt dengan Kompatibilitas Mundur Penuh (`--prompt-mode` / `SMC_PROMPT_MODE`):**
   - `full` (default): tetap menggunakan `prompt_template.j2` tanpa perubahan se-byte pun (`GOLDEN_SHA256` tetap utuh).
   - `compact`: memakai `prompt_template_compact.j2` bergaya telegraphic, glosarium khusus `smc-prompt-cli`, dedup Bagian 5, dan *conditional regime pruning* (`HAS_RANGE_REGIME`, `HAS_SQUEEZE_REGIME`, `HAS_CHOP_REGIME`, `HAS_EXTRA_SIGNALS`).
   - `payload-only`: memakai `prompt_template_payload_only.j2` / `validate_setup_payload_only.j2` yang hanya mengirim 1 baris header protokol dan data pasar dinamis terkompresi.
2. **Smart Tiered Candle Windowing Tanpa Mengubah Fetch Window:**
   - Pada mode `compact`/`payload-only` (kecuali `--full-candles` aktif atau override eksplisit), jendela render CSV diperkecil menjadi `HTF=8`, `MTF=12`, `LTF=20`, dan `validate=25`.
   - *Fetch Window* (`90/186/192`) tetap tidak berubah sehingga perhitungan Swings, FVG/IFVG, OB/Breaker, ATR(14), dan Range Box 100% identik di ketiga mode.
3. **Kompresi CSV & Conditional Volume:**
   - Timestamp intraday memakai `MM-DD HH:MM` (tahun sudah tercantum pada `GENERATED_AT_UTC`).
   - Saat `volume_available=False`, kolom volume dihilangkan dari CSV (5 kolom `stamp,o,h,l,c`) pada mode `compact`/`payload-only`.
4. **Single Source of Truth `SKILL.md` & Version Guard:**
   - SOP Mode A (`ANALYSIS`) dan Mode B (`VALIDATE`) dipusatkan pada `smc_prompt/templates/analyst_skill_template.md.j2` dan diekspor via `smc_prompt/skill_exporter.py` serta flag CLI `--export-skill [PATH]` (dan `--no-frontmatter` untuk *System Instructions*).
   - Artefak siap pakai disimpan di `integrations/skill/smc-analyst/SKILL.md` dan diverifikasi sinkron byte-per-byte lewat unit test.
   - Konstanta `SKILL_PROTOCOL_VERSION = "smc-analyst/v1"` disematkan di `SKILL.md` maupun header payload `payload-only` (`> Protocol: smc-analyst/v1 | Mode: ... | Cost-Model: ...`) agar LLM dapat memperingatkan saat `SKILL.md` user sudah usang.

## Konsekuensi & Kompromi
- **Positif:**
  - Penghematan terukur pada golden fixture offline: `compact` turun dari `32.616` byte menjadi `14.316` byte (**-56,1%**); `payload-only` turun menjadi `8.627` byte (**-73,5%**, dan ~78–82% pada prompt live ber-konteks panjang).
  - Default `full` tetap 100% byte-stable sehingga tidak memutus workflow maupun test eksisting.
  - Satu sumber kebenaran `SKILL.md` mencegah drift antara dokumentasi skill dan aturan di kode.
- **Kompromi / Risiko:**
  - Mode `payload-only` tidak mandiri: pengguna wajib memasang `SKILL.md` yang cocok versi protokolnya sebelum menempel payload.
  - Menambah 4 file template Jinja2 baru yang perlu dijaga konsisten setiap kali metodologi SMC/QT diperbarui (dengan menaikkan `SKILL_PROTOCOL_VERSION` saat perubahan kontrak protokol).
