# Telemetria de Execução — `ps2-opl-hub`

Registro consolidado do consumo do Claude Code CLI (`claude --output-format json`) por fase.

| Fase | Esforço | Turnos | Duração | Input Tokens | Cache Creation | Cache Read | Output Tokens | Custo (USD) | Commit |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| Fase 0 — Fundação e Fixtures | `high` | 25 | 330.9s | 24 (+99.506 opus) | 63.794 | 613.504 | 31.101 (+10.047 opus) | $1.2220 | `chore(fase-0): bootstrap do projeto e fixtures iso9660` |
| Fase 1 — Motor ISO9660 e Watcher | `high` | 21 | 785.6s | 38 (+181.096 opus) | 148.508 | 1.796.804 | 88.150 (+18.779 opus) | $2.7501 | `feat(fase-1): motor iso9660, conversao e watcher inbox` |
| Fase 2 — Artes OPL e Gerador CFG | `medium` | 18 | 706.7s | 32 (+342.738 opus / 195.753 haiku) | 139.291 (+238.012 haiku) | 1.528.342 (+558.432 haiku) | 49.047 (+19.784 opus / 30.121 haiku) | $3.1348 | `feat(fase-2): pipeline de artes opl e gerador de cfg` |
| Fase 3 — Cliente FTP e Backups MC/OPL | `high` | 30 | 909.6s | 38 (+171.390 opus / 27.870 haiku) | 142.781 (+168.752 haiku) | 1.607.455 (+437.780 haiku) | 83.931 (+14.457 opus / 19.051 haiku) | $2.5950 | `feat(fase-3): cliente ftp wlaunchelf, backup mc e update opl` |
| Fase 4 — API FastAPI, SSE e MX4SIO | `medium` | 17 | 738.3s | 26 (+265.995 opus) | 137.498 | 1.347.439 | 59.703 (+21.992 opus) | $2.7798 | `feat(fase-4): api fastapi, eventos sse e sync seguro mx4sio` |
| Fase 5 — Dashboard Web React + Tailwind | `medium` | 36 | 827.2s | 52 (+268.947 opus / 9.696 haiku) | 170.408 (+133.721 haiku) | 3.108.548 (+101.914 haiku) | 58.763 (+14.111 opus / 7.121 haiku) | $2.9552 | `feat(fase-5): dashboard web completo` |
| Fase 6 — Docker SMBv1, Docs e Entrega | `high` | 34 | 872.8s | 52 (+228.377 opus / 34.131 haiku) | 174.842 (+188.424 haiku) | 2.782.078 (+354.868 haiku) | 67.884 (+23.069 opus / 15.212 haiku) | $3.1516 | `chore(fase-6): stack docker smbv1, docs e entrega v1.0.0` |
| **Total (Fases 0–6)** | — | **181** | **5.171.1s** | **262** (+1.558.049 opus / 267.450 haiku) | **977.122** (+728.909 haiku) | **12.784.170** (+1.452.994 haiku) | **438.579** (+122.239 opus / 71.505 haiku) | **$18.5886** | **7 commits** |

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

### Fase 4
- **Session ID:** `c45d67a0-0c5a-4393-9874-7fad8f6993fd`
- **Modelos reportados:**
  - `claude-sonnet-5-6`: input=26, cache_creation=137.498, cache_read=1.347.439, output=59.703 (thinking=7.649), custo=$1.2760
  - `claude-opus-5-6`: input=265.995, output=21.992, custo=$1.5038
- **Gate de QA:** 547 passed, 1 skipped (symlink no Windows) em 40.17s.

### Fase 5
- **Session ID:** `37fb0788-f393-477e-9a0b-c5b456db853f`
- **Modelos reportados:**
  - `claude-sonnet-5-6`: input=52, cache_creation=170.408, cache_read=3.108.548, output=58.763 (thinking=6.513), custo=$1.5749
  - `claude-opus-5-6`: input=268.947, output=14.111, custo=$1.3580
  - `claude-haiku-5-5`: input=9.696, cache_creation=133.721, cache_read=101.914, output=7.121 (thinking=1.923), custo=$0.0223
- **Gate de QA:** `tsc --noEmit` (0 erros), `vite build` (883ms), 565 passed + 1 skipped em 41.91s.

### Fase 6
- **Session ID:** `58e38fc8-9f2c-4aa9-8d69-fb6d437903fc`
- **Modelos reportados:**
  - `claude-sonnet-5-6`: input=52, cache_creation=174.842, cache_read=2.782.078, output=67.884 (thinking=26.544), custo=$1.6412
  - `claude-opus-5-6`: input=228.377, output=23.069, custo=$1.3749
  - `claude-haiku-5-5`: input=34.131, cache_creation=188.424, cache_read=354.868, output=15.212 (thinking=8.279), custo=$0.1356
- **Gate de QA:** `tsc --noEmit` (0 erros), `vite build` (869ms), **597 passed, 1 skipped** (567 testes core/API/frontend + 30 testes da stack Docker/Samba/smoke test HTTP real).
