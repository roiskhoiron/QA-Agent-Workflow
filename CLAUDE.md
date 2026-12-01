# Pengembangan qa-agent-workflow

Repo ini berisi **spec** workflow QA (skill, peran, aturan) dan **runtime agentic** `agent` (`src/agent/`, Python, DDD) yang menjalankan spec itu tanpa harness. Pemasangan ke coding agent (opsional) ada di `adapters/claude-code/`. Panduan pemakai: `README.md` dan `docs/`; runtime: `docs/runtime.md`.

## Susunan

| Lokasi | Isi |
| --- | --- |
| `skills/<flow>/` | 5 skill flow: `validate-tiket`, `develop-tiket`, `rilis-tiket`, `branch-manager`, `audit-issue` |
| `skills/<internal>/` | 26 skill internal (skill set); peta flow → skill set di `skills/_shared/rules.md` |
| `skills/_shared/` | Aturan bersama: `rules.md`, `tools.md`, `credentials.md`, `report-format.md` |
| `agents/qa-*.md` | 11 peran agen, berawalan `qa-` supaya tidak bentrok dengan workflow delivery |
| `bin/qa-check.py` | Pemeriksa dokumen QA (pustaka standar Python saja); dipakai juga oleh runtime |
| `src/agent/<context>/{domain,application,infrastructure}` | Runtime: `workflow`, `execution`, `governance`, `integration`; `interfaces/cli` |
| `config/` | `runtime.yaml`, `policies.yaml` (cermin aturan guard), `flows.yaml` (cermin peta di `rules.md`) |
| `evals/<role>/` | Eval runtime dengan model tiruan |
| `adapters/claude-code/` | Opsional: `install.sh`, `hooks/qa-guard.sh`, `bin/qa-mode.sh` (stub di `bin/`), template harness, tes bash-nya |
| `bin/device-*.sh`, `bin/annotate.py` | Disalin dari mobiledev-agent-workflow; kunci dipakai bersama |
| `templates/` | Template dokumen QA (format = `report-format.md`) |

## Aturan saat mengubah repo ini

- Skill internal **tidak saling memanggil**; urutan ada di skill flow. Skill internal baru → tambahkan ke peta di `rules.md` dan ke `docs/alur-kerja.md`.
- Format dokumen di `report-format.md`, template di `templates/`, dan aturan di `bin/qa-check.py` harus berubah bersama. Template mentah harus selalu ditolak `qa-check.py`.
- Jangan melemahkan tiga aturan independensi (mode buta di guard, `Test case disusun tanpa diff: ya`, Reviewer ≠ Penguji) dan larangan Done/merge/push selain `qa/<KODE>`.
- Guard harus tetap dorman tanpa mode QA: sesi Coder workflow delivery di komputer yang sama tidak boleh terblokir.
- Path workflow di skill/agen ditulis `~/.agent-workflow/qa-repo/...` dan `$QA_WORKFLOW_DIR/bin/...`, bukan path workflow Mobile.
- Setiap perintah, skill, atau skrip `bin/` baru wajib disebut di `README.md` atau `docs/`.
- Aturan izin ada dua tempat: `adapters/claude-code/hooks/qa-guard.sh` (harness) dan `config/policies.yaml` (runtime). Ubah keduanya bersama.
- Peta skill flow di `rules.md` dan `config/flows.yaml` harus selaras (`agent validate-config` memeriksanya).
- Domain (`src/agent/*/domain`) tanpa I/O; nama mengikuti `docs/glossary.md` (dites). Jangan menambah agent framework; SDK provider hanya di `integration/infrastructure`.
- Setelah mengubah apa pun, semua harus lulus: `ruff check src tests`, `ruff format --check src tests`, `mypy`, `mypy tests`, `lint-imports`, `pytest`, `agent validate-config`, `agent eval`, `bash tests/run.sh`.
