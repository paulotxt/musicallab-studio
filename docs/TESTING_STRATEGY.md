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
- UI (Vitest): todas as camadas começam no mesmo `when`/offset; trocar o modo não recria fontes; adicionar stems tocando reinicia tudo junto.
- **No app real** (`tests/integration/phase03_acceptance.py`, CDP com eventos confiáveis): baixa os três modelos pela tela (cancelamento de download incluído), separa pelo botão na GPU com progresso por segmento, confere o cache, cancela uma separação de 3 min no meio, separa em 6 stems e, no Studio, confere número de amostras, atraso 0 pela correlação cruzada, resíduo da soma, sinal saindo nos modos Stems / Solo / Original e posição avançando sem reinícios. `--song CAMINHO` usa uma música real. A reprodução é medida na janela de 5 s com a voz mais forte, porque músicas reais podem começar em silêncio. Quando a música já foi separada em outro projeto, os stems vêm do cache, e as verificações de GPU e de segmentos aparecem como `[SKIP]`.

## Fase 04 — o que é testado

- Motor: migração 0004 sobre um banco 0003 com uma separação e seus stems (nada se perde, chaves religadas); o executor de migrações sobrevive a uma reconstrução forçada de `tracks` sem cascata (ADR-016); CHECK de `gain_db` e `pan` no banco; `PATCH /tracks/{id}/mix` (salva, valida faixa, NaN, infinito e campo desconhecido, 404), `POST /separations/{id}/mix/reset`, stems copiados do cache começam neutros.
- Antes de rodar no app, a migração foi aplicada numa cópia do banco real (backup pela API de backup do SQLite) e as contagens de projetos, faixas, separações e marcadores foram comparadas.
- UI (Vitest): `mix.ts` (dB ↔ ganho, grade de 0,5 dB, textos "−∞"/"L100", mudo, vários solos, mudo vence solo, compensação `1/output_gain`, pans, leitura de `Track` e patch só do que mudou); `meters.ts` (escala, queda); `AudioEngine` (ganho e pan por rampa sem recriar fontes nem mudar a âncora, pan limitado e NaN ignorado, leitura dos medidores por canal e do master).
- O grafo de áudio **não** é testado com `OfflineAudioContext`: o Vitest roda em jsdom, sem Web Audio. Em vez disso, o grafo real é verificado no WebView2, medindo os próprios `AnalyserNode` do app.
- **No app real** (`tests/integration/phase04_acceptance.py --song CAMINHO`): durante a reprodução de um loop de 4 s onde a voz é mais forte, com cliques e teclas confiáveis, confere:
  - mudo de um canal e de vários;
  - dois solos ao mesmo tempo, e mudo vencendo o solo;
  - fader em −12 dB pelo teclado, que escala o medidor do canal por 0,251 (medido em uma volta inteira do loop) sem mudar os outros canais;
  - pan L100 com o canal direito em silêncio;
  - master a 0 dB;
  - indicador de clipping aceso com todos os faders em +6 dB, e o reset limpando os canais e o indicador;
  - a âncora da reprodução igual do começo ao fim, ou seja, nenhuma fonte reiniciada;
  - o modo Original;
  - o mix voltando ao fechar e reabrir o projeto, e o reset também salvo;
  - as faixas de stems: alinhadas com a forma de onda, todas desenhadas, clique levando ao tempo certo (também com zoom e rolagem), e mudo e volume pela faixa iguais aos do mixer.
- UI (Vitest) das faixas: `laneDraw.ts` (tempo ↔ pixel com rolagem, pico por coluna, cena com ganho, tocado e cursor).
- Regressão: as aceitações das Fases 02 e 03 rodam de novo, porque o mixer muda o grafo e o DOM do Studio.

## Voz refinada (ADR-017) — o que é testado

- Motor (`tests/test_roformer.py`):
  - **manifesto:** entrada fixada, arquivo compartilhado com o `htdemucs`, pipeline desconhecido, pasta inválida, hosts por sufixo (`evilhf.co` e `hf.co.evil.com` recusados);
  - **banco mel:** bandas contíguas e cobrindo tudo, área Slaney;
  - **modelo pequeno:** state dict estrito; outra divisão em bandas não carrega;
  - **arquitetura real:** contagem de parâmetros × 4 bytes igual ao tamanho do arquivo de 913 MB;
  - **trechos:** com um modelo identidade, a saída é igual à entrada em 5 tamanhos (mais curto que um trecho, borda, vários trechos); progresso 1..N; cancelamento entre trechos;
  - **soma:** `refine_stems` soma de volta ao mix;
  - **com fakes:** download que reaproveita o Demucs e remoção que o preserva; job completo com 4 stems que somam o original; parâmetros e chave de cache próprios; falta de VRAM refaz as duas etapas na CPU.
  - Opcional com pesos reais (`MLAB_TEST_MODELS_DIR` contendo `MelBandRoformer.ckpt`): carregamento estrito e separação de 10 s.
- No app real (`tests/integration/vocals_refined_acceptance.py --song CAMINHO`):
  - download pela tela com tamanho e SHA-256 conferidos, Demucs não baixado de novo, sem `.part`;
  - separação pelo seletor e botão, com rótulos "voz" e "instrumentos" e progresso monotônico na GPU;
  - mesmo comprimento do original, resíduo da soma, atraso 0 em relação à voz do `htdemucs`;
  - vazamento comparado nos quadros sem voz (informativo);
  - Studio com as 4 faixas e original intacto.
- Regressão: as aceitações das Fases 03 e 04. A da F03 agora procura os 3 cartões Demucs, e não "exatamente 3 cartões".

## Fase 05 — o que é testado

- Motor (`tests/test_beats.py`):
  - grade: BPM robusto, tempos por compasso, `validate` (fora da música, ordem, 100 ms, tempo forte que não é batida) e `clean`;
  - trechos de 30 s: divisão e junção cobrem todos os quadros;
  - manifesto e `kind`;
  - com um backend falso: job e rotas, cache no projeto, cópia para outro projeto, edição, validação `422`, restauração, falta de VRAM refaz na CPU, pré-condições (`409`, `400` para modelo de outro tipo), chave de cache e chaves do `data_json`;
  - opcional com pesos reais (`MLAB_TEST_MODELS_DIR` contendo `beat_this/final0.ckpt`): padrão de bateria sintético.
  - O teste real do `htdemucs` agora pula quando a pasta não tem os arquivos dele, como os outros testes com pesos reais.
- UI (vitest):
  - `AudioEngine.test.ts`: 10 testes de velocidade e tom com nó de stretch falso (troca de caminho, crossfade, janela de blocos, loop, falha do worklet, limite de camadas);
  - `transport.test.ts`: `rate` e `leadRate`;
  - `metronome.test.ts`: cliques em 1×, 0,5×, antes de uma mudança agendada, antes de começar, no loop; count-in (acentos, primeiro tempo uma batida depois, velocidade, 2 compassos);
  - `gridEdit.test.ts`: ½×, 2×, deslocamento, 1º tempo, compasso, tap;
  - `beatDraw.test.ts`: marcas visíveis com número do compasso e encaixe na batida.
- No app real (`tests/integration/phase05_acceptance.py [--project ID]`, 22 verificações):
  - uma música sintética (bateria 120 BPM a partir de 0,5 s + tom de 440 Hz) é importada e analisada: BPM, erro das batidas contra a grade verdadeira, painel e faixa de batidas na tela;
  - tom por FFT da saída do master e velocidade pelo transporte em 1×/0 st, 1×/+3 st, 0,75×/0 st, 0,75×/+3 st, 1,25×/−2 st e de volta a 1×: tolerância de 10 cents e 0,01×, caminho certo;
  - continuidade da troca direto → stretch → direto, pelos ataques da bateria no áudio capturado (a captura tem atraso constante próprio; o caminho direto é a referência, tolerância de 10 ms);
  - metrônomo e count-in: 4 cliques a cada 0,5 s com acento no 1, primeiro tempo uma batida depois, cliques onde o transporte toca cada batida, espaçamento após mudar para 0,75×, nenhum clique duplicado, edição salva e restaurada. A verificação "pausa cancela os pendentes" lê o `history`, que o próprio replanejamento limpa: ela prova que o código rodou, não que o som parou;
  - count-in **ouvido**, em 1×/0 st e em 0,75×/+2 st (caminho stretch): cliques e bateria capturados juntos do master, então o atraso da captura se cancela. 4 cliques no período certo, e o primeiro bumbo a uma batida do último clique (tolerância 10 ms);
  - `--project ID` (projeto com stems): batidas da música real contra os ataques da bateria separada (≥ 90 % a até 70 ms).
- CSP de produção: `npx tauri build --debug --no-bundle` embute o front com a CSP real e ainda usa o motor do venv. Abrir o exe com a porta CDP, abrir uma música pela UI, mudar velocidade e tom e conferir que o nó do worklet existe, não emite `processorerror` e produz som. Esse build não tem o atalho de desenvolvimento (`__mlabDev`), por isso a verificação usa só a UI.

## Decodificação sob demanda (ADR-019) — o que é testado

- Pytest (`tests/test_playback_cache.py`, 12 testes): taxa e estéreo do arquivo (FFT em 440 Hz), mono duplicado, reuso com `mtime` atualizado, um arquivo por taxa, taxa fora da faixa (422), faixa de outro projeto (404), campo extra ou lista vazia (422), pedidos simultâneos decodificam uma vez, fonte ausente (409), limite de 2 GB preservando o projeto aberto, cache apagado com a separação e com o projeto.
- Vitest:
  - `pcmPlayerCore.test.ts`: saída bit a bit nas emendas de bloco, wrap do loop, início atrasado, bloco ausente (underruns sem deslocar), fim da música, fila de play/stop, drop/clear;
  - `pcmPlayer.test.ts`: janelas (`playRanges`, `blocksFor`), `BlockFeeder` (ordem, descarte, geração, erro), `AssetPcmLayer` (Range, respostas curtas, zeros no fim, recusa de resposta não parcial);
  - `AudioEngine.test.ts`: quadros exatos de play/stop, seek velho descartado, espera do primeiro bloco com reancoragem, janela de blocos, stems num nó só, troca de caminho e liberação de memória, e os testes da F05 adaptados.
- No app real (`tests/integration/ondemand_acceptance.py --project ID --long ID`):
  - um arquivo de cache por camada, com os quadros que o motor toca; PCM na memória contra a música inteira;
  - em 1×, a saída do player e o canal esquerdo do master gravados por um worklet de gravação (`src/dev/recorder.ts`, só no dev) iguais ao PCM, amostra por amostra, por ~10 s e ≥ 3 emendas; também num loop de 2,4 s com uma emenda dentro, por 2 wraps. O `ScriptProcessor` não serve para isso: ele perde buffers quando o thread principal atrasa;
  - latência de seek dentro da janela e lendo do disco;
  - `--long`: música de ~30 min com 6 stems: memória no início, perto do fim, a 0,75×/+2 st e no wrap de um loop da música inteira; fim da música; sem underruns; memória do processo de renderização do WebView2.
- Os roteiros F03, F04 e F05 leem as camadas por `engine.readLayer` e a memória por `engine.memory`.

## Fase 06 — o que é testado

- Motor (`tests/test_chords.py`):
  - rótulos Harte (`parse`) e todos os ~170 rótulos que o decodificador pode emitir;
  - tonalidade das cadências I–IV–V7–vi–IV–V–I e i–iv–V7–i–VI–V–i nas 24 tonalidades; sem acordes, sem tom; modulação Dó → Ré começando exatamente no primeiro acorde de Ré; um acorde emprestado de 2 s não vira modulação;
  - estrutura de um "CQT" sintético A B A B (fronteiras exatas e letras);
  - segmentos e confiança a partir de probabilidades conhecidas; LSTM para a CPU quando o cuDNN recusa (com CUDA);
  - manifesto (5 arquivos, URL com commit fixo, host permitido) e recusa de entrada com menos de 5 arquivos;
  - com um backend falso: job e rotas, cache no projeto, cópia para outro projeto, falta de VRAM refaz na CPU, pré-condições (`409`, `400`, `404`, `422`), chave de cache e chaves do `data_json`;
  - opcional com pesos reais (`MLAB_TEST_MODELS_DIR` contendo `chords/lv_chordia_s0..4.sdict`): acordes tipo piano C, G/B, Am, F, G7, C com raiz e maior/menor certos, trocas a < 150 ms e tom Dó maior.
- UI (vitest, `features/chords/chords.test.ts` e `shortcuts.test.ts`): cifra brasileira, transposição e grafia pelo tom e pelas regiões, compassos da cifra (anacruse, acordes curtos ignorados, dois acordes no compasso), cabeçalho, seções, mudança de tom, nome de arquivo seguro, navegação (acorde atual e próximo pulando `N`, anterior reinicia o atual) e atalhos `, . < >`.
- No app real (`tests/integration/phase06_acceptance.py [--project ID] [--no-save-dialog]`):
  - música sintética em Sol (bateria 120 BPM + acordes tipo piano trocando a cada tempo forte, partes A B A B): download do modelo pelo motor no primeiro uso, acerto de acordes no tempo, atraso das trocas, tom, ausência de modulação falsa, fronteiras e padrão das partes;
  - sincronia: acorde mostrado no painel parado e tocando contra a partitura na posição do transporte; clique na faixa de acordes; `.` `,` `>`; clique na parte seleciona;
  - transposição: nomes seguem o tom da reprodução, ajuste da cifra compensa e soma, opção de não seguir;
  - cifra: cabeçalho, primeiro acorde de cada compasso, seções; o diálogo nativo Salvar (dirigido por SendKeys) grava o arquivo igual ao texto, em UTF-8 com BOM;
  - `--project ID`: análise de uma música real e a cifra gravada na pasta de saída, para conferir de ouvido.

## Fase 07 — o que é testado

- Motor (`tests/test_runtime_pack.py`): manifesto do `torch_cuda` (2 wheels de download.pytorch.org, tamanho e hash); instalar e ativar com o motor empacotado ou não, com e sem driver, driver antigo, torch já importado; nomes perigosos no wheel (`..`, absolutos, com unidade, `\`) recusados sem deixar pasta; caminhos acima de 260 caracteres; remover em uso marca e apaga na partida; rotas (`409` com o motivo, instalação, wheels apagados, `available`/`active`, remoção).
- Build (`infrastructure/scripts/build_engine_runtime.py`): teste de fumaça com o Python embutido (imports, torch CPU, `sys.path` sem nada fora do runtime).
- No app (`tests/integration/phase07_acceptance.py [--install-dir DIR] [--expect-device cpu|cuda] out_dir`): só o que um build de release tem — CDP, o proxy IPC do próprio app (`engine_status`, `engine_request`) e cliques reais na UI, sem `__mlabDev`. Roda com o Python embutido do app instalado. Confere: motor pronto e processo do runtime empacotado; hardware e oferta do pacote GPU; modelos (baixa os que faltam); uma música nova a cada execução (sem cache): importação, batidas, acordes (C G Am F), separação em 4 stems, cache de reprodução, dispositivo de cada job; projeto abre pela biblioteca e o Play anda o relógio.
- Windows Sandbox (`infrastructure/sandbox/run-sandbox-test.ps1`): Windows limpo, sem Python, FFmpeg nem GPU. Instala em modo silencioso, abre o app como um usuário e grava um print da tela (`app-window.png`), depois roda o roteiro com `--direct-engine`: o WebView2 do Sandbox ignora `--remote-debugging-port` (variável de ambiente e chave de registro), então o roteiro abre o motor instalado como o supervisor do Rust faz (mesmo Python, flags, pasta e variáveis; token e pasta de dados próprios) e faz todas as checagens do motor pela API. Resultados em `build/sandbox/results`.
- `test_runtime_pack.py::test_downloads_trust_certifi_roots`: com o repositório do sistema vazio, o downloader ainda tem as raízes do `certifi` e exige certificado e nome do host.

## Exportação (ADR-022) — o que é testado

- Motor (`tests/test_export.py`): pan igual ao `StereoPannerNode`; mixagem só do original bit a bit igual ao cache; soma e contagem de clipping; stretch nativo a 0,75× com ataques no lugar (≤ 6 ms) e +3 st no pico certo; canais sem camada repetem as camadas como no worklet; nomes de arquivo e taxa de saída; pela API: WAV 24 a 1,00× igual ao cache PCM, stems FLAC 16 a 0,75×/+2 st, MP3/M4A a 1,25×, trecho, exportação antiga apagada, erros 400/404/409/422; migração 0005 preserva as linhas.
- Paridade (`tests/integration/stretch_parity.py`, precisa do Node e do `node_modules`): DLL nativa × WASM do pacote npm no mesmo laço, 6 combinações de velocidade e tom.
- No app (`tests/integration/export_acceptance.py OUT [--port 9334] [--long]`, app de dev com CDP): música nova a cada execução (bateria 120 BPM + C G Am F), separada; mixer não neutro (fader, pan, mudo); exportação pelo clique em "Exportar"; 1,00× = saída gravada do master; 0,75×/+2 st com duração exata, espectro de longo prazo igual ao da reprodução, 90 BPM e acordes D A Bm G no arquivo; stems FLAC 16; MP3 e M4A do loop; cancelar; `save_export_files` recusa caminhos fora das exportações; `--long`: música de 30 min a 0,75× com a memória privada do motor limitada.
- No app instalado (`tests/integration/export_installed_check.py OUT [--port 9333]`, depois do `phase07_acceptance.py`, com o Python embutido do app): build sem seam de dev, painel no Studio, mixagem 0,75×/+2 st com a DLL empacotada (duração e sinal), stems FLAC 16, comando de salvar recusa caminho fora das exportações.

## Fases seguintes

| Recurso | Teste |
|---|---|
| Acordes | Sinais sintéticos com progressão conhecida |
| Exportação | ffprobe do arquivo exportado: formato, taxa, canais, duração |
| Desempenho | Uso de memória, CPU e VRAM durante separação; reprodução sem underruns durante jobs |

## Material de teste
Somente áudio sintético gerado pelos testes ou faixas com licença que permita uso (ex.: CC0/CC BY). Nenhuma música protegida é versionada no repositório.
