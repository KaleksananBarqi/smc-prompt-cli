# Plan Implementasi: Optimasi Prompt Forex/MT5, Konteks Eksekusi MT5, Glosarium SSMT/Cracks & Fallback Triad

**Tanggal:** 2026-12-22  
**Status:** Siap Eksekusi (Disetujui via `/grill-with-docs`)  
**Domain Docs Terkait:** `GLOSSARY.md`, `docs/adr/0007-mt5-local-provider-and-tick-volume-context.md`, `docs/adr/0008-quarterly-theory-prompt-context-ifvg-and-ssmt.md`, `docs/adr/0009-core-ict-breakers-cisd-mss-ote-and-gaps.md`

---

## Ringkasan Masalah & Tujuan

Mesin analisis `smc-prompt-cli` sudah mendukung `EURUSD` di MT5 lengkap dengan **Sequential SMT (Normal & Hidden)** dan 5 *Cracks in Correlation* (`PSP`, `PG`, `PC`, `SMT Fill`, `SMT MSS`). Namun, masih ada 5 celah fungsional dan prompt yang membuat kualitas output untuk Forex/CFD/MT5 belum optimal:

1. Aturan fee & buffer SL di `prompt_template.j2` masih *hardcoded* gaya kripto perpetual (`~0.10%` notional = ~10.5–11.7 pips di `EURUSD`).
2. Informasi `Bid/Ask/spread` dan keterangan fallback `tick_volume` MT5 hanya masuk ke `warnings` (stderr) dan tidak ikut masuk ke isi prompt maupun template `validate-setup`.
3. `Definisi Tabel` dan rubrik skor Bagian 6 belum menjelaskan istilah SSMT/Cracks/Triad sehingga LLM tidak punya panduan baku membaca `SMT_CONTEXT_LINE`.
4. `resolve_smt_peers()` di `market_context.py` menempelkan suffix MT5 secara kaku ke seluruh anggota Triad (mis. `EURUSDm` → `DXYm`) tanpa fallback ke nama tanpa suffix atau alias indeks broker (`DXY`/`USDX`/`USDOLLAR`, `US100`/`NAS100`/`USTEC`, dsb.), dan gagal diam-diam (*fail-open* tanpa warning).
5. `interactive.py` belum menyediakan opsi memilih mode korelasi SMT (`Auto 1-pair`, `Triad 3-aset`, `Custom pair`, `Nonaktif`).

---

## Keputusan Desain yang Dikunci

| # | Keputusan | Ketentuan |
|---|---|---|
| **1** | **Profil Biaya Eksekusi Berbasis Provider** | `binance`, `bitunix`, `mexc`, `gate` (`CRYPTO_FAILOVER_CHAIN`) → profil **Crypto Perp** (taker fee `~0.10%` notional, buffer `~0.05%–0.10%`). `mt5`, `oanda`, `twelvedata` → profil **FX/CFD** (spread aktual + komisi broker/ECN dalam pip/poin, `BEP + spread/komisi`). Dikendalikan via variabel Jinja opsional (`IS_FX_CFD_COST_MODEL` atau `EXECUTION_COST_PROFILE`) agar `REQUIRED_PLACEHOLDERS` tetap 62 kunci dan golden render offline (`--provider binance`) tetap identik byte-demi-byte. |
| **2** | **Injeksi Konteks Eksekusi MT5 (`MARKET_EXECUTION_NOTE_LINE`)** | Tambah field `execution_note_line: str = ""` di `AuxiliaryContext` dan variabel render opsional `MARKET_EXECUTION_NOTE_LINE` di `prompt_template.j2` **dan** `validate_setup_template.j2` (tidak di `candles_only`). Berisi ringkasan terstruktur dari MT5: kuotasi `Bid/Ask/spread` aktual dan/atau keterangan bahwa kolom `volume` memakai `tick_volume` broker (bukan volume riil terpusat). Warning teknis lain tetap di stderr. |
| **3** | **Glosarium SSMT/Cracks Kondisional & Rubrik Bagian 6** | Di `prompt_template.j2`, tambahkan butir definisi ringkas **SSMT & Cracks in Correlation** di `Definisi Tabel` yang dirender **hanya saat** `SMT_CONTEXT_LINE` atau `BTC_BENCHMARK_LINE` terisi. Pertajam wording poin ke-4 rubrik Bagian 6 agar LLM membobot konfirmasi `Triad Correlation (2/2)` / `Normal|Hidden SSMT` / `Cracks` (dan waspada jika bertentangan) tanpa mengubah skala `0–5` maupun struktur Tabel Trading Plan Bagian 5 (menjaga kompatibilitas parser `Trawangan`). |
| **4** | **Fallback Alias Simbol MT5 Generik + Warning Non-Fatal** | Tambah peta alias terpusat `_MT5_SYMBOL_ALIASES` di `market_context.py` (`DXY` ↔ `USDX`/`USDOLLAR`/`DXYUSD`, `US100` ↔ `NAS100`/`USTEC`, `US500` ↔ `SPX500`, `US30` ↔ `DJ30`/`WS30`). Untuk tiap peer MT5, bangun kandidat berurutan: `<target><suffix>` → `<target>` → `<alias><suffix>` → `<alias>` (deduplicated). Bila seluruh kandidat gagal divalidasi, tetap *fail-open* tetapi kembalikan/kirim **warning non-fatal** ke terminal agar pengguna tahu peer Triad tidak ditemukan. |
| **5** | **Pilihan Mode SMT di Interactive Wizard** | Di `interactive.py`, khusus aksi `analyze` live (bukan offline CSV), tambahkan 1 langkah opsional pemilihan mode SMT dengan default `Auto 1-pair` (tekan Enter langsung lanjut): (1) Auto 1-pair [default], (2) Triad 3-aset (`--smt-triad`), (3) Custom pair (`--smt-pair` + tanya invers opsional), (4) Nonaktif (`--no-smt`). |

---

## Rencana Implementasi Per Workstream

### Workstream 1 — Profil Biaya Eksekusi (Crypto Perp vs FX/CFD)
**File terdampak:**
- `smc_prompt/template_renderer.py`
- `smc_prompt/templates/prompt_template.j2`
- `smc_prompt/pipeline.py`

**Langkah:**
1. Tambahkan konstanta variabel render opsional di `smc_prompt/template_renderer.py`, mis. `IS_FX_CFD_COST_MODEL_VAR = "IS_FX_CFD_COST_MODEL"` (default `False` untuk backward-compatibility & golden render).
2. Di `render()` (`template_renderer.py`), terima parameter opsional `is_fx_cfd_cost_model: bool = False` dan suntikkan ke konteks Jinja.
3. Di `pipeline.py` (`_render_prompt_mode`), hitung `is_fx_cfd_cost_model = config.provider not in cfg.CRYPTO_FAILOVER_CHAIN` dan teruskan ke `render(...)`.
4. Di `smc_prompt/templates/prompt_template.j2` (baris ~207, 218, 219):
   - Saat `{% if IS_FX_CFD_COST_MODEL %}`:
     - **Definisi R & Biaya Eksekusi:** `R = |Entry − Stop Loss|`. Kalkulasi *position sizing* wajib memperhitungkan **spread aktual broker + komisi ECN (dalam pip/poin)** — **bukan** persentase *taker fee* kripto `0.10%` — agar kerugian saat SL tidak melampaui `-1.00R`.
     - **Jarak Risiko (1R):** `[|Entry - SL| = nominal poin/pip → Pos Size (lot) = Risk($) / ((Jarak SL + estimasi spread & komisi) × nilai per poin)]`
     - **Alasan SL:** `[invalidasi struktur di luar swing/wick deviation + buffer spread aktual broker; geser SL ke BEP + buffer spread/komisi saat mengamankan posisi, bukan tepat di harga entry]`
   - Saat `{% else %}` (default Crypto Perp):
     - Pertahankan teks eksisting **100% identik karakter-demi-karakter** agar `GOLDEN_SHA256` & `GOLDEN_BYTES` untuk profil default (Binance) tidak berubah.

---

### Workstream 2 — Injeksi `MARKET_EXECUTION_NOTE_LINE` untuk MT5
**File terdampak:**
- `smc_prompt/mt5_source.py`
- `smc_prompt/models.py`
- `smc_prompt/market_acquisition.py`
- `smc_prompt/template_renderer.py`
- `smc_prompt/setup_validator.py`
- `smc_prompt/templates/prompt_template.j2`
- `smc_prompt/templates/validate_setup_template.j2`

**Langkah:**
1. Di `smc_prompt/mt5_source.py`, sediakan properti terstruktur `execution_context_note(self) -> str` (atau `market_execution_note`) yang merangkum hanya dua fakta eksekusi MT5 jika tersedia:
   - Kuotasi `Bid`, `Ask`, dan `spread_points` terkini (simpan di field internal saat `fetch_current_price()` sukses).
   - Catatan `tick_volume` broker (dari `self._volume_note` saat `real_volume == 0`).
   - Format keluaran 1 baris markdown siap render, mis.:  
     `- **Konteks Eksekusi MT5:** Bid=1.08450 | Ask=1.08458 | Spread=8 pts; kolom volume memakai tick_volume broker (bukan volume transaksi terpusat).`
2. Di `smc_prompt/models.py`, tambahkan `execution_note_line: str = ""` ke `AuxiliaryContext` dan dukung di `AuxiliaryContext.resolve(...)`.
3. Di `smc_prompt/market_acquisition.py`, ambil `getattr(selected_fetcher, "execution_context_note", "")` pada mode `prompt` dan `validate_setup`, lalu isi ke `AuxiliaryContext(execution_note_line=...)`.
4. Di `smc_prompt/template_renderer.py` (`render()`) dan `smc_prompt/setup_validator.py` (`render_validate_prompt()`), teruskan `MARKET_EXECUTION_NOTE_LINE = aux.execution_note_line` ke konteks Jinja.
5. Di `prompt_template.j2` (setelah `Current price` / sebelum `QT_CONTEXT_BLOCK`) dan `validate_setup_template.j2` (setelah `Data Sumber` / sebelum `QT_CONTEXT_BLOCK`), tambahkan blok:
   ```jinja2
   {% if MARKET_EXECUTION_NOTE_LINE %}
   {{MARKET_EXECUTION_NOTE_LINE}}
   {% endif %}
   ```

---

### Workstream 3 — Glosarium Kondisional SSMT/Cracks & Rubrik Bagian 6
**File terdampak:**
- `smc_prompt/templates/prompt_template.j2`
- `tests/conftest.py` (cek apakah `GOLDEN_SHA256` berubah karena edit rubrik Bagian 6; perbarui secara terencana hanya jika memang berubah sesuai kontrak ADR-0008).

**Langkah:**
1. Di `prompt_template.j2` blok `Definisi Tabel`, tambahkan butir kondisional:
   ```jinja2
   {% if SMT_CONTEXT_LINE or BTC_BENCHMARK_LINE %}
   > - **SSMT & Cracks in Correlation (QT):** `Normal SSMT` (satu aset menyapu high/low kuartal sebelumnya, pasangan gagal), `Hidden SSMT` (keduanya menyapu wick, hanya satu yang body-close menembus close ekstrem kuartal sebelumnya), `[Invers]` (korelasi terbalik, mis. EURUSD vs DXY). *Cracks*: `PSP` (Precision Swing Point 3-candle berlawanan arah close), `PG` (Point of Gapping — satu aset cetak FVG, pasangan tidak), `PC` (Point of Convergence), `SMT Fill` (satu aset isi FVG, pasangan memantul sebelum isi), `SMT MSS` (satu aset cetak MSS lebih dulu). `Korelasi Triad (X/2 konfirmasi crack)` menandakan jumlah peer yang mengonfirmasi divergensi (`2/2` = konfluensi terkuat).
   {% endif %}
   ```
2. Di `prompt_template.j2` Bagian 6 (Rubrik Skor 0–5), pertajam poin ke-4 pada *Mode Continuation/Breakout*, *Mode Sweep/Pullback*, dan *Mode Range Mean-Reversion* agar menyebut secara eksplisit: konfluensi `SSMT` / *Cracks* (`Triad 2/2` atau `Normal/Hidden SSMT` searah = penguat konfluensi; bila berlawanan arah setup → turunkan confidence).
3. **Invariant wajib:** Jangan mengubah jumlah kolom/baris Tabel Trading Plan Bagian 5 maupun batas `REQUIRED_PLACEHOLDERS` (62 kunci).

---

### Workstream 4 — Fallback Alias Simbol MT5 Generik + Warning Non-Fatal
**File terdampak:**
- `smc_prompt/market_context.py`
- `smc_prompt/market_acquisition.py`

**Langkah:**
1. Tambahkan peta alias terpusat di `smc_prompt/market_context.py`:
   ```python
   _MT5_SYMBOL_ALIASES: dict[str, tuple[str, ...]] = {
       "DXY": ("USDX", "USDOLLAR", "DXYUSD"),
       "USDX": ("DXY", "USDOLLAR", "DXYUSD"),
       "US100": ("NAS100", "USTEC"),
       "NAS100": ("US100", "USTEC"),
       "USTEC": ("US100", "NAS100"),
       "US500": ("SPX500",),
       "SPX500": ("US500",),
       "US30": ("DJ30", "WS30"),
   }
   ```
2. Tambahkan helper `build_mt5_symbol_candidates(peer_symbol: str, *, suffix: str = "") -> list[str]` yang menghasilkan kandidat berurutan tanpa duplikat:
   - `<base><suffix>` (jika ada suffix)
   - `<base>` (tanpa suffix)
   - untuk setiap `alias` di `_MT5_SYMBOL_ALIASES.get(base, ())`: `<alias><suffix>` lalu `<alias>`
3. Di `enrich_smt_context()` (`market_context.py`):
   - Tambahkan parameter opsional `warn_callback: Callable[[str], None] | None = None` (atau kembalikan tuple / kumpulkan warning ke list yang diteruskan dari `market_acquisition.py`).
   - Saat `config.provider == cfg.PROVIDER_MT5`, iterasi kandidat dari `build_mt5_symbol_candidates(...)` dan berhenti pada kandidat pertama yang lolos `validate_symbol()`.
   - Jika semua kandidat gagal, panggil `warn_callback` dengan pesan non-fatal yang jelas, mis.:  
     `SMT peer MT5 'DXYm' tidak ditemukan (kandidat dicoba: DXYm, DXY, USDXm, USDX, USDOLLARm, USDOLLAR); evaluasi dilanjutkan dengan peer lain yang tersedia.`
4. Pastikan `market_acquisition.py` meneruskan `warnings.append` (atau callback) agar pesan muncul di output warning CLI.

---

### Workstream 5 — Dukungan Opsi SMT/Triad di Interactive Wizard
**File terdampak:**
- `smc_prompt/interactive.py`

**Langkah:**
1. Tambah field di `_ModeOptionsChoice` (`interactive.py`):
   - `smt_triad: bool = False`
   - `smt_pair: str | None = None`
   - `smt_inverse: bool = False`
   - `no_smt: bool = False`
2. Tambah helper `_prompt_smt_options(io: WizardIO, *, provider: str, symbol: str) -> tuple[bool, str | None, bool, bool]` yang dipanggil khusus saat `action == "analyze"` dan `input_csv is None`:
   - Pilihan 1 (default): `Auto 1-pair (bawaan)`
   - Pilihan 2: `Triad 3-aset (--smt-triad)`
   - Pilihan 3: `Custom pair (--smt-pair)` → prompt nama simbol (bisa dipisah koma maks. 2) + konfirmasi `Mode invers (mis. DXY)? [y/N]`
   - Pilihan 4: `Nonaktif (--no-smt)`
3. Teruskan keempat field tersebut ke konstruktor `RunRequest(...)` pada alur `analyze` di `interactive.py`.

---

## Rencana Verifikasi & Unit Test

Jalankan `pytest` penuh dan tambahkan/perbarui test berikut:

1. **Test Profil Biaya Eksekusi (`tests/test_template_renderer.py` / `tests/test_phase5_features.py`):**
   - `is_fx_cfd_cost_model=False` (default Binance) → mempertahankan wording `~0.10%` taker fee dan lolos cek golden render.
   - `is_fx_cfd_cost_model=True` (MT5/OANDA/Twelve Data) → tidak mengandung `0.10%` taker fee kripto, melainkan aturan `spread aktual` & `komisi ECN`.
   - `REQUIRED_PLACEHOLDERS` tetap 62 kunci.
2. **Test `MARKET_EXECUTION_NOTE_LINE` (`tests/test_mt5_source.py`, `tests/test_template_renderer.py`, `tests/test_setup_validator.py`):**
   - `Mt5Source.execution_context_note` memuat `Bid`, `Ask`, `Spread`, dan catatan `tick_volume` saat `real_volume=0`.
   - Masuk ke hasil render `prompt_template.j2` dan `validate_setup_template.j2`, tetapi tidak muncul saat kosong (non-MT5 / offline).
3. **Test Glosarium Kondisional SSMT (`tests/test_template_renderer.py`):**
   - Saat `smt_context_line=""` dan `btc_benchmark_line=""`, baris definisi `SSMT & Cracks in Correlation` tidak dirender.
   - Saat salah satu terisi, baris definisi dirender lengkap (`Normal SSMT`, `Hidden SSMT`, `PSP`, `PG`, `PC`, `SMT Fill`, `SMT MSS`, `Triad`).
4. **Test Fallback Alias MT5 (`tests/test_market_context.py` / `tests/test_ssmt_detector.py`):**
   - `build_mt5_symbol_candidates("DXYm", suffix="m")` menghasilkan `["DXYm", "DXY", "USDXm", "USDX", "USDOLLARm", "USDOLLAR", "DXYUSDm", "DXYUSD"]`.
   - Simulasi broker MT5 yang menolak `DXYm` tetapi menerima `USDX` → `enrich_smt_context()` berhasil memvalidasi `USDX` dengan mode `[Invers]` aktif dan membentuk `Korelasi Triad (X/2)`.
   - Simulasi semua kandidat gagal → tetap *fail-open* dan memancarkan warning non-fatal.
5. **Test Interactive Wizard (`tests/test_interactive.py`):**
   - Default Enter pada langkah SMT menghasilkan `smt_triad=False, smt_pair=None, no_smt=False`.
   - Memilih Triad, Custom Pair (dengan/tanpa invers), dan Nonaktif memetakan field `RunRequest` dengan benar.
6. **Cek Golden Render & Regresi Penuh:**
   - Jalankan `pytest -q` untuk memastikan seluruh suite (termasuk parser/struktur Bagian 5) hijau.
