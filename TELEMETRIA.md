# Telemetria de Execução — `ps2-opl-hub`

Registro consolidado do consumo do Claude Code CLI (`claude --output-format json`) por fase.

| Fase | Esforço | Turnos | Duração | Input Tokens | Cache Creation | Cache Read | Output Tokens | Custo (USD) | Commit |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| Fase 0 — Fundação e Fixtures | `high` | 25 | 330.9s | 24 (+99.506 opus) | 63.794 | 613.504 | 31.101 (+10.047 opus) | $1.2220 | `chore(fase-0): bootstrap do projeto e fixtures iso9660` |

## Detalhamento por Fase

### Fase 0
- **Session ID:** `ab2a43e2-7028-4013-8c87-4233e65daa90`
- **Modelos reportados:**
  - `claude-sonnet-5-6`: input=24, cache_creation=63.794, cache_read=613.504, output=31.101 (thinking=9.394), custo=$0.6231
  - `claude-opus-5-6`: input=99.506, output=10.047, custo=$0.5990
- **Gate de QA:** 47/47 testes `pytest` passando em 0.74s.
