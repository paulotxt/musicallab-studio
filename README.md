# MusicalLab Studio

Aplicativo desktop de estudo e processamento musical com IA local: separação de stems, mixer, velocidade e tonalidade, BPM, acordes, metrônomo e exportação, tudo no seu computador e sem enviar áudio para servidores.

**Estado:** Fases 01 (Fundação), 02 (Importação e player), 03 (Separação de stems) e 04 (Mixer) concluídas. Próxima: Fase 05 (Ferramentas musicais). Veja `docs/DEVELOPMENT_ROADMAP.md`.

## Estrutura

| Pasta | Conteúdo |
|---|---|
| `apps/desktop` | UI React + TypeScript e shell Tauri 2 (`src-tauri`) |
| `engines/ai-engine` | Motor Python local (FastAPI, SQLite, jobs, hardware, IA) |
| `packages/shared-types` | Tipos TypeScript dos contratos da API |
| `docs` | Plano, arquitetura, contratos, licenças, testes |

## Comandos

```powershell
npm run dev          # abre o app em modo desenvolvimento
npm test             # pytest + vitest + cargo test
npm run typecheck
```

Preparação do ambiente: `docs/development/SETUP.md`.
