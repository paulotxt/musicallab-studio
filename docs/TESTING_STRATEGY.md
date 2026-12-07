# Estratégia de testes

## Camadas

| Camada | Ferramenta | Local | Rodar |
|---|---|---|---|
| Motor Python | pytest + httpx | `engines/ai-engine/tests/` | `npm run test:engine` |
| UI | Vitest + Testing Library (jsdom) | `apps/desktop/src/**/*.test.ts(x)` | `npm run test:ui` |
| Rust | `cargo test` | `apps/desktop/src-tauri/src/` | `npm run test:rust` |
| Integração entre motores | pytest (subprocesso real) e `cargo test` (`real_engine_lifecycle`, Rust supervisionando o motor real) | `engines/ai-engine/tests/test_process_lifecycle.py`, `src-tauri/src/engine/supervisor.rs` ; app real dirigido por CDP: `tests/integration/phase02_acceptance.py` | `npm run test:engine`, `npm run test:rust` |

`npm test` roda motor + UI + Rust.

## Fase 01 — o que é testado

- Autenticação: sem token → 401; token errado → 401; token certo → 200; `Host` externo → recusado.
- Persistência: criar projeto, descartar a aplicação, reabrir o mesmo banco, o projeto continua lá.
- Migrações: banco vazio recebe todas as tabelas; `foreign_keys` ativo; exclusão em cascata funciona.
- Jobs: recuperação marca `processing` como `failed/interrupted`; cancelamento de job terminado → 409.
- Hardware: relatório com o formato do contrato; VRAM via nvidia-smi quando disponível.
- Ciclo de vida (processo real): o motor imprime o handshake, atende com token e **encerra sozinho quando o stdin fecha**.
- Rust: validação do caminho/método do proxy, geração do token, leitura do handshake.
- UI: cliente da API trata erros do motor; store de projetos; formatação de bytes/datas.

## Fase 02 — o que é testado

- Motor (`tests/test_import.py`, áudio sintético gerado pelo FFmpeg no próprio teste, `aevalsrc` com amplitude exata):
  - importação de WAV, MP3, FLAC, OGG/Vorbis, M4A/AAC e M4A/ALAC; metadados da faixa; cópia byte a byte idêntica (SHA-256) e original intacto (hash e mtime antes/depois);
  - cópia FLAC de reprodução só para o ALAC;
  - picos: silêncio dá ~0, senoide de amplitude 0,5 dá máximos ~0,5 e mínimos ~−0,5; progresso monotônico até 1;
  - arquivo corrompido falha sem deixar área de trabalho nem `source/`;
  - caminhos inválidos (relativo, UNC, `//`, inexistente, pasta, extensão errada, vazio, NUL) → 422, nenhum projeto criado;
  - segunda importação no mesmo projeto → 409; importação em projeto existente; projeto inexistente → 404;
  - cancelamento durante os picos → `cancelled`, sem faixa e sem arquivos;
  - excluir projeto apaga as cópias e mantém o original;
  - armazenamento separa o cache do WebView2; `/system/audio-formats`; CRUD de marcadores com validação e cascata;
  - migração 0002 bate com os modelos (`test_migration_matches_models`).
- UI (Vitest): matemática do transporte (âncora, fim, loop com volta); `AudioEngine` contra um grafo Web Audio falso com relógio controlável (offsets de `start`, pontos de loop, seek, fim, ganho); `EngineMediaAdapter` (eventos, `readyState`, seek); atalhos; caminhos de arquivos do projeto (sem `..`); validação do arquivo de picos.
- **No app real** (critério de aceitação): script CDP que dirige o WebView2 com eventos de entrada *confiáveis* (`Input.dispatchMouseEvent`/`dispatchKeyEvent`), para que o `AudioContext` receba um gesto de usuário real. Importa uma música, confere que o `AudioContext` está `running`, que a posição avança com o relógio, que o pico do master (AnalyserNode) é > 0,05 durante a reprodução, clique na waveform, ←/→, Home, seleção arrastando, loop com volta, marcador, zoom e o caminho ALAC → FLAC. Em desenvolvimento o app expõe `window.__mlabDev` (importar pelo mesmo store do diálogo/arrastar e ler o `AudioEngine`); o bloco é removido do build de produção (`import.meta.env.DEV`). O diálogo nativo de arquivo e o arrastar do Explorer são eventos do sistema operacional e são conferidos manualmente. Script: `tests/integration/phase02_acceptance.py` (gera o áudio de teste sozinho; instruções no cabeçalho).

## Fases seguintes

| Recurso | Teste |
|---|---|
| Sincronização | Soma dos stems ≈ original (erro RMS abaixo do limite); offset entre stems = 0 amostras |
| Separação | Música de teste curta com licença livre; stems com duração idêntica à do original |
| Mute/solo/volume | Testes do grafo Web Audio com `OfflineAudioContext` |
| Velocidade/tom | Duração esperada após stretch; pitch medido por autocorrelação |
| BPM/acordes | Sinais sintéticos com BPM e progressão conhecidos |
| Exportação | ffprobe do arquivo exportado: formato, taxa, canais, duração |
| Desempenho | Uso de memória, CPU e VRAM durante separação; reprodução sem underruns durante jobs |

## Material de teste
Somente áudio sintético gerado pelos testes ou faixas com licença que permita uso (ex.: CC0/CC BY). Nenhuma música protegida é versionada no repositório.
