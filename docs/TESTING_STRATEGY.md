# Estratégia de testes

## Camadas

| Camada | Ferramenta | Local | Rodar |
|---|---|---|---|
| Motor Python | pytest + httpx | `engines/ai-engine/tests/` | `npm run test:engine` |
| UI | Vitest + Testing Library (jsdom) | `apps/desktop/src/**/*.test.ts(x)` | `npm run test:ui` |
| Rust | `cargo test` | `apps/desktop/src-tauri/src/` | `npm run test:rust` |
| Integração entre motores | pytest (subprocesso real) e `cargo test` (`real_engine_lifecycle`, Rust supervisionando o motor real) | `engines/ai-engine/tests/test_process_lifecycle.py`, `src-tauri/src/engine/supervisor.rs` ; app real dirigido por CDP: `tests/integration/phase02_acceptance.py`, `tests/integration/phase03_acceptance.py` | `npm run test:engine`, `npm run test:rust` |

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

## Fase 03 — o que é testado

- Motor (`tests/test_separation.py`; o pytest **nunca** acessa a rede):
  - manifesto: todo arquivo é HTTPS no host oficial, com SHA-256 completo cujo prefixo bate com o nome do arquivo;
  - download com servidor falso: instala e verifica; recusa SHA errado, conteúdo maior que o fixado, `Content-Length` errado, download incompleto, host não permitido e `http://` (também em redirecionamento); cancelamento e falta de espaço não deixam arquivos; remoção;
  - adulteração de um peso instalado é detectada antes da carga;
  - carregador seguro: restaura um HTDemucs pequeno de pesos aleatórios salvo no formato do Demucs (com escalares numpy nas métricas) e **recusa** um pickle que executaria `os.system`;
  - separação por segmentos com o pool próprio = `apply_model` do Demucs (diferença < 1e-5), progresso 1…N sem saltos, N = número de segmentos; bag de 2 modelos conta 2 passadas; cancelamento entre segmentos;
  - job ponta a ponta com modelo falso (stems = frações conhecidas do original): 4 FLAC com o mesmo número de amostras do original e soma igual ao original (erro < 1e-4); cache no mesmo projeto (200 sem job), reaproveitamento entre projetos (`device = cache`, mesmos hashes); exclusão; ganho anti-clipping registrado e reversível; original a 48 kHz gera stems a 48 kHz com o mesmo número de amostras (±1); falta de VRAM cai para CPU; cancelamento não deixa stems, staging nem linhas; pré-condições (sem música, modelo não instalado, id inválido) e chave de cache;
  - fila de GPU nunca roda dois jobs ao mesmo tempo;
  - opcional: `MLAB_TEST_MODELS_DIR` apontando para pesos reais roda o `htdemucs` de verdade (10 s, resíduo da soma < 0,2).
- UI (Vitest): todas as camadas começam no mesmo `when`/offset; trocar o modo não recria fontes; adicionar stems tocando reinicia tudo junto; `layerLevels` (modos, toggles, `1/output_gain`).
- **No app real** (`tests/integration/phase03_acceptance.py`, CDP com eventos confiáveis): baixa os três modelos pela tela (cancelamento de download incluído), separa pelo botão na GPU com progresso por segmento, confere o cache, cancela uma separação de 3 min no meio, separa em 6 stems e, no Studio, confere número de amostras, atraso 0 pela correlação cruzada, resíduo da soma, sinal saindo nos modos Stems / Solo / Original e posição avançando sem reinícios. `--song CAMINHO` usa uma música real.

## Fases seguintes

| Recurso | Teste |
|---|---|
| Mute/solo/volume (mixer F04) | Testes do grafo Web Audio com `OfflineAudioContext` |
| Velocidade/tom | Duração esperada após stretch; pitch medido por autocorrelação |
| BPM/acordes | Sinais sintéticos com BPM e progressão conhecidos |
| Exportação | ffprobe do arquivo exportado: formato, taxa, canais, duração |
| Desempenho | Uso de memória, CPU e VRAM durante separação; reprodução sem underruns durante jobs |

## Material de teste
Somente áudio sintético gerado pelos testes ou faixas com licença que permita uso (ex.: CC0/CC BY). Nenhuma música protegida é versionada no repositório.
