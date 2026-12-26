# Telemetria de Execução — `ps2-opl-hub`

Registro consolidado do consumo do Claude Code CLI (`claude --output-format json`) por fase.

| Fase | Esforço | Turnos | Duração | Input Tokens | Cache Creation | Cache Read | Output Tokens | Custo (USD) | Commit |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| Fase 0 — Fundação e Fixtures | `high` | 25 | 330.9s | 24 (+99.506 opus) | 63.794 | 613.504 | 31.101 (+10.047 opus) | $1.2220 | `chore(fase-0): bootstrap do projeto e fixtures iso9660` |
| Fase 1 — Motor ISO9660 e Watcher | `high` | 21 | 785.6s | 38 (+181.096 opus) | 148.508 | 1.796.804 | 88.150 (+18.779 opus) | $2.7501 | `feat(fase-1): motor iso9660, conversao e watcher inbox` |
| Fase 2 — Artes OPL e Gerador CFG | `medium` | 18 | 706.7s | 32 (+342.738 opus / 195.753 haiku) | 139.291 (+238.012 haiku) | 1.528.342 (+558.432 haiku) | 49.047 (+19.784 opus / 30.121 haiku) | $3.1348 | `feat(fase-2): pipeline de artes opl e gerador de cfg` |
| Fase 3 — Cliente FTP e Backups MC/OPL | `high` | 30 | 909.6s | 38 (+171.390 opus / 27.870 haiku) | 142.781 (+168.752 haiku) | 1.607.455 (+437.780 haiku) | 83.931 (+14.457 opus / 19.051 haiku) | $2.5950 | `feat(fase-3): cliente ftp wlaunchelf, backup mc e update opl` |

## Detalhamento por Fase

### Fase 0
- **Session ID:** `ab2a43e2-7028-4013-8c87-4233e65daa90`
- **Modelos reportados:**
  - `claude-sonnet-5-6`: input=24, cache_creation=63.794, cache_read=613.504, output=31.101 (thinking=9.394), custo=$0.6231
  - `claude-opus-5-6`: input=99.506, output=10.047, custo=$0.5990
- **Gate de QA:** 47/47 testes `pytest` passando em 0.74s.

### Fase 1
- **Session ID:** `3c31122e-ca5f-42d2-8e91-637acf346b0a`
- **Modelos reportados:**
  - `claude-sonnet-5-6`: input=38, cache_creation=148.508, cache_read=1.796.804, output=88.150 (thinking=29.901), custo=$1.6502
  - `claude-opus-5-6`: input=181.096, output=18.779, custo=$1.1000
- **Gate de QA:** 235/235 testes `pytest` passando em 17.64s.

### Fase 2
- **Session ID:** `4115e032-1eda-4c24-96b9-79bd1de15f9e`
- **Modelos reportados:**
  - `claude-sonnet-5-6`: input=32, cache_creation=139.291, cache_read=1.528.342, output=49.047 (thinking=8.108), custo=$1.1953
  - `claude-opus-5-6`: input=342.738, output=19.784, custo=$1.7666
  - `claude-haiku-5-5`: input=195.753, cache_creation=238.012, cache_read=558.432, output=30.121 (thinking=18.026), custo=$0.1728
- **Gate de QA:** 343 passed, 1 skipped (symlink no Windows) em 19.72s.

### Fase 3
- **Session ID:** `5b312c56-4ec1-479e-9477-5161cd480db2`
- **Modelos reportados:**
  - `claude-sonnet-5-6`: input=38, cache_creation=142.781, cache_read=1.607.455, output=83.931 (thinking=30.007), custo=$1.5657
  - `claude-opus-5-6`: input=171.390, output=14.457, custo=$0.9747
  - `claude-haiku-5-5`: input=27.870, cache_creation=168.752, cache_read=437.780, output=19.051 (thinking=9.000), custo=$0.0546
- **Gate de QA:** 479 passed, 1 skipped (symlink no Windows) em 30.34s.
