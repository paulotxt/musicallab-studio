# Roadmap de desenvolvimento

Estados: ✅ concluída (critérios executados), 🟡 em andamento, ⬜ não iniciada.

## Fase 01 — Fundação ✅ (2026-12-04)
- [x] Análise do ambiente e estratégia (ver `MASTER_PLAN.md`, `TECH_STACK.md`)
- [x] Documentação inicial
- [x] Rust 1.100.1, VS Build Tools 2022 17.14.45 (Windows SDK 10.0.26100) e PyTorch 2.14.1+cu130 validado no venv
- [x] Monorepo npm workspaces
- [x] Motor Python: config, logs, SQLite + Alembic, API autenticada, hardware, jobs (recuperação/cancelamento), ciclo de vida — 39 testes pytest
- [x] UI inicial: shell, dashboard com projetos, status do motor, diagnóstico de hardware — typecheck limpo, 14 testes vitest, `vite build` OK
- [x] Tauri: supervisor do motor, proxy autenticado, capabilities mínimas, logs, Job Object — compilou sem warnings; 10 testes `cargo test`, incluindo `real_engine_lifecycle`
- [x] Critério de aceitação, executado no app real (`tauri dev`), operando o WebView por depuração remota (CDP):
  - o app abre, o motor responde ao handshake em < 1 s e a UI mostra "Motor conectado";
  - um projeto criado pela UI aparece na lista e é gravado no SQLite;
  - o diagnóstico mostra a RTX 4060 com CUDA funcional e o dispositivo selecionado = CUDA;
  - fechar a janela normalmente encerra o motor de forma graciosa (engine.log: "Application shutdown complete");
  - reabrir o app mostra o projeto persistido;
  - `taskkill /F` no app encerra o launcher e o interpretador do motor em 0,08 s (Job Object), sem WebView2 remanescente.

Observações:
- Lançado de dentro do app Claude (pacote MSIX), o MusicalLab grava em `%LOCALAPPDATA%\Packages\Claude_…\LocalCache\Local\com.musicallab.studio` por virtualização do Windows. Lançado de um terminal comum, usa o `%LOCALAPPDATA%` real.
- O WebView2 guarda o cache (`EBWebView\`) dentro do diretório de dados. Separado na Fase 02 (`webview_cache_bytes`).

## Fase 02 — Importação e player ✅ (2026-12-04)
- [x] Motor: FFmpeg localizado (`MLAB_FFMPEG_DIR` → `vendor/ffmpeg` → PATH), formatos conferidos contra os decoders reais, validação de caminho, job `import_audio` (cópia verificada por SHA-256, cópia FLAC para codecs fora do WebView, picos em streaming, cancelamento, limpeza), migração 0002 (colunas de faixa + marcadores), rotas de importação/faixas/marcadores/formatos, exclusão de projeto apagando as cópias — 63 testes pytest (24 novos, incluindo nome com acentos e símbolos)
- [x] Tauri: plugin de diálogo (só `dialog:allow-open`), eventos de arrastar e soltar, protocolo de assets restrito a `$APPLOCALDATA/projects/**`, CSP ajustada; leitura dos pipes do motor tolerante a UTF-8 inválido (antes, uma linha inválida parava a drenagem do stderr e podia travar o motor) — 11 testes `cargo test`
- [x] UI: `AudioEngine` (Web Audio, relógio único), adaptador de mídia para o WaveSurfer (ADR-011), Music Studio com waveform, régua, zoom, seleção/loop, marcadores, volume/mute, atalhos; importação por botão e por arrastar com progresso real e cancelamento; biblioteca com informações da música e ordenação "Abertos recentemente" — typecheck limpo, 35 testes vitest (21 novos), `vite build` OK
- [x] Critério de aceitação — "o usuário importa uma música e consegue reproduzi-la e navegar pela timeline" — executado no app real (`tauri dev`, WebView2 via CDP com eventos de entrada confiáveis), 21/21 verificações:
  - MP3 de 40 s importado e Studio pronto em 0,6 s; original intacto (SHA-256 e mtime); duração decodificada 40,00 s; waveform desenhada;
  - Play pelo botão: `AudioContext` `running`, posição 0,31 → 2,32 s em 2 s, pico do master 0,67 (há sinal saindo);
  - Espaço pausa; clique na waveform posiciona em 20,00 s; → avança para 25,00 s; Home volta a 0;
  - arrastar cria a seleção, L liga o loop (10,0–15,2 s) e a reprodução fica dentro do trecho e dá a volta;
  - M cria "Marcador 1"; zoom 3× alarga a timeline de 894 para 3662 px; Esc limpa a seleção;
  - M4A/ALAC importado usa a cópia FLAC e toca (pico 0,45);
  - a migração 0001 → 0002 rodou sobre o banco real da Fase 01 sem erro.
- [x] Verificações adicionais no app real:
  - importação de `Canção — Ação ♫.mp3` (pasta e nome com acentos e símbolos): Studio pronto, motor responde 5/5 requisições depois, log em UTF-8 correto;
  - permissões em tempo de execução: escutar `tauri://drag-drop` é permitido; `dialog:save` é negado; o plugin `fs` não existe para a UI;
  - `plugin:dialog|open` abre o diálogo nativo "Importar música" (fechado por WM_CLOSE, retorna `null`);
  - fechar a janela encerra o motor de forma graciosa ("Application shutdown complete"), sem processos remanescentes.

Limitações conhecidas da Fase 02:
- Escolher um arquivo clicando no diálogo nativo e soltar um arquivo arrastado do Explorer não são exercitados pela automação (ela usa o mesmo caminho de código, `useImportStore.start`, pelo gancho `window.__mlabDev`). **Conferidos manualmente pelo usuário em 2026-12-07: funcionam.**
- A música é decodificada inteira na memória (~106 MB para 5 min estéreo). Arquivos muito longos (horas) consumiriam vários GB; avaliar decodificação sob demanda na F04.
- Velocidade e tom: **não implementados** naquela fase (botão desabilitado com "F05"; feitos na F05).
- Uma música por projeto; reimportar no mesmo projeto responde 409.
- FFmpeg de desenvolvimento é GPL (só DEV); o build LGPL entra na F07.

## Fase 03 — Separação ✅ (2026-12-07)
- [x] Motor: manifesto com SHA-256 completo dos 6 arquivos de pesos (ADR-013); job `download_model` (só HTTPS no host oficial, `.part`, tamanho e hash conferidos, cancelável); carga segura com `torch.load(weights_only=True)` e lista fechada de classes; fila `gpu` de 1 worker no `JobManager`; job `separate_stems` sobre o `apply_model` do Demucs com pool próprio (progresso por segmento, cancelamento entre segmentos, queda para CPU sem VRAM); FLAC 24 bits na taxa do original + picos; ganho anti-clipping registrado; cache por hash do original + modelo + pesos + parâmetros + versões (ADR-014); migração 0003 (`separations`, `tracks.separation_id`); rotas de modelos e separações — 88 testes pytest (+1 com pesos reais, opcional), 25 novos
- [x] UI: tela Separação (hardware, modelos com download/cancelar/remover, escolha de música e modelo, progresso real, cancelar, lista de separações); Studio com painel Stems (escuta Original / Stems, liga/desliga e solo por stem, mini forma de onda); `AudioEngine` com camadas que começam no mesmo `when` — typecheck limpo, 40 testes vitest (5 novos)
- [x] Corrigido de passagem: três arquivos da F02 (`importer.py`, `routes.py`, `test_import.py`) tinham acentos com codificação dupla ("Ã¡udio") nas mensagens ao usuário
- [x] Teste descartável com pesos reais antes de escrever o código: o carregador do Demucs 4.0.1 falha no torch 2.14 (`weights_only`), corrigido pelo ADR-013; 30 s separados em 1,5 s na RTX 4060, pico de 551 MB de VRAM
- [x] No app real (`tauri dev`, CDP com eventos confiáveis, `tests/integration/phase03_acceptance.py`), com uma música **sintética** (MP3, 30 s) — 23/23 verificações:
  - download dos três modelos pela tela (453 MB; cancelamento de um download não deixa arquivo; nenhum `.part`);
  - separação pelo botão na GPU: 2,5 s, rótulos "Separando: segmento i de 6", progresso monotônico, 4 stems de 30,000 s a 44,1 kHz;
  - mesmo pedido de novo: resposta do cache, sem job; arquivo idêntico em outro projeto: stems copiados (`device = cache`);
  - cancelamento de uma separação `htdemucs_ft` de 3 min aos 17 %: sem stems, sem staging, sem linha;
  - `htdemucs_6s`: 6 stems; no Studio, 7 camadas com exatamente 1.440.000 amostras cada (48 kHz no WebView), **atraso 0 amostra** entre a soma dos stems e o original (correlação cruzada), resíduo RMS da soma 0,071;
  - sinal saindo em Stems (pico 0,74), Solo Voz (0,25, só a camada de voz com ganho), Original (0,74); a posição avançou 4,9 s em ~4,9 s de reprodução sem reinício; original intacto.
- [x] Critério de aceitação — "uma música real vira stems reproduzíveis e sincronizados" — executado no app real com músicas da pasta indicada pelo usuário:
  - **Nando Reis e Ana Vilela – "Laços"** (MP3, 4:09, 48 kHz), separação do zero — **23/23**: `htdemucs` na GPU em 12,7 s com 43 segmentos e progresso monotônico; cache e cancelamento ok; `htdemucs_6s` em 14,7 s; 7 camadas com o comprimento do original (±1 amostra), **atraso 0**, resíduo RMS da soma 0,052; reprodução a partir de 3:55 (janela de voz mais forte): Stems pico 0,34, Solo Voz 0,25, Original 0,27; posição 235,45 → 240,42 s sem reinício; original intacto.
  - **Daft Punk – "Instant Crush"** (MP3, 5:40, 48 kHz): `htdemucs` na GPU em 13,9 s com 59 segmentos, ganho anti-clipping 0,823, atraso 0, resíduo 0,099, cancelamento e `htdemucs_6s` (15,9 s) ok. Na 1ª execução, as verificações de reprodução mediam o 0–2 s, que é silêncio nessa música (falha do teste, não do motor); o teste passou a medir na janela de voz mais forte e, na 2ª execução, Stems 0,48 / Solo Voz 0,29 / Original 0,48. Nessa 2ª execução os stems vieram do cache entre projetos (`device = cache`), e as verificações de GPU e de segmentos foram puladas, como manda o teste.
- [ ] Audição pelo usuário (qualidade subjetiva da separação) — não faz parte do critério automático.

Limitações conhecidas da Fase 03:
- Parâmetros fixos (`shifts=1`, `overlap=0.25`, segmento do modelo); perfis de recursos e escolha manual de dispositivo **não implementados**.
- Uma separação por vez (fila de GPU); até 30 min de música por separação; os stems são decodificados inteiros na memória do WebView (~23 MB por minuto por stem a 48 kHz).
- Studio: só Original / Stems com liga/desliga e solo (o mixer veio na F04). A forma de onda principal continua sendo a do original.
- Exportação de stems **não implementada** (F04/F05); os FLAC ficam em `projects/<id>/stems/`. Feita depois, na etapa "Exportação" (2026-12-10).
- Licença dos pesos do Demucs: VERIFICAR antes da distribuição (F07).

## Fase 04 — Mixer ✅ (2026-12-07)
Canais com volume, pan, mute/solo múltiplos, master, reset, medidores e indicação de clipping.
- [x] Motor: colunas `gain_db`, `pan`, `muted` e `soloed` em `tracks` (migração 0004, só `ADD COLUMN`, com CHECK de faixa); `PATCH /tracks/{id}/mix` e `POST /separations/{id}/mix/reset`; stems copiados do cache começam neutros.
- [x] **Corrigido antes de chegar ao banco real** (ADR-016): a 1ª versão da 0004, em modo batch, recriava `tracks`. Numa **cópia** do banco real, isso apagou por cascata todas as separações e stems (95 → 19 faixas). O `upgrade_to_head` passou a migrar com as chaves estrangeiras desligadas e a conferir `foreign_key_check` antes do commit. A 0004 foi reescrita com `ADD COLUMN`. Na cópia: 20 projetos, 95 faixas e 16 separações preservados, integridade ok. O banco real (com backup antes) migrou igual.
- [x] Testes do motor: 95 pytest (+1 opcional com pesos reais; 7 novos).
- [x] UI: painel Mixer no Studio. Cada stem tem medidor L/R com indicador de clipping, fader vertical de −∞ a +6 dB (0,5 dB por tecla; duplo clique volta a 0 dB), pan, M, S e "restaurar". O master usa o volume do app, também na barra de transporte. Há o botão "Resetar mixer".
- [x] Regras do mixer: vários solos; mudo vence o solo; mexer num canal no modo Original volta aos stems; o painel Stems passou a mostrar só o estado (os botões ficaram no mixer).
- [x] Grafo: `GainNode → StereoPannerNode → master` por camada, com medidores por `ChannelSplitter` + `AnalyserNode`. As mudanças são rampas, sem recriar fontes. Os medidores rodam num laço de `requestAnimationFrame` fora do Zustand (ADR-015).
- [x] Persistência: edições agrupadas por 300 ms e enviadas na hora ao fechar ou trocar de projeto.
- [x] Typecheck limpo e 61 testes vitest (21 novos).
- [x] Corrigido na revisão:
  - Com um fader ou pan focado, os atalhos paravam (todo `input` contava como digitação). Agora um slider só segura as próprias teclas (setas, Home/End, PageUp/Down); Espaço, L, M, Esc e zoom funcionam. Verificado no app: Espaço toca e pausa com o fader focado, e a seta move o fader sem mexer na reprodução.
  - Em 1366×768 e 1280×720, o topo da coluna podia ficar inalcançável (`justify-center-safe`), e o painel de marcadores era espremido até sumir (`*:shrink-0` na lateral). Os dois foram verificados por CDP com o viewport emulado.
  - O executor de migrações só abre a janela sem FKs quando há migração pendente, então uma partida normal não faz a checagem. Confirmado que o executor antigo perde os dados no mesmo teste (1 faixa, 0 separações), ou seja, o teste protege.
- [x] Critério de aceitação — "usuário controla instrumentos independentemente durante a reprodução" — executado no app real com **"Laços"** (pasta do usuário), em loop de 4 s na janela de voz mais forte, com cliques e teclas confiáveis: **36/36**.
  - Mudo de um e de vários canais (medidor < 1e-4, os outros tocando).
  - Solo Voz + Baixo (só os dois tocam). Mudo vence o solo.
  - Fader −12 dB pelo teclado: medidor do canal × **0,2512** (esperado 0,2512); os outros canais não mudam (< 2 %).
  - Pan L100: canal direito 0,000000.
  - Master a 0 dB pelo teclado.
  - Todos a +6 dB acendem e mantêm o clipping do master; o reset neutraliza os canais e apaga os indicadores.
  - **Âncora da reprodução igual do começo ao fim (nenhuma fonte reiniciada)** e posição dentro do loop.
  - Modo Original silencia os stems.
  - O mix (−6 dB, L30, mudo, solo) volta ao fechar e reabrir o projeto; o reset também é salvo. Original intacto.
  - Regressão: Fase 02 com 21/21 e Fase 03 com 21/21 (2 verificações puladas porque os stems vieram do cache).
- [x] **Faixas de stems na tela** (pedido do usuário): cada stem vira uma faixa com forma de onda própria abaixo da principal, no mesmo eixo de tempo. As faixas seguem zoom e rolagem, aceitam clique para ir ao ponto e têm M, S e volume ligados ao mixer (AUDIO_ENGINE.md). Vitest: 65 testes (4 novos em `laneDraw.test.ts`). Na aceitação (seção 10, 7 verificações a mais):
  - faixas alinhadas com a forma de onda (0 px de diferença em posição e largura);
  - as 4 faixas desenhadas;
  - clique leva a 62,366 s (esperado 62,366);
  - no zoom 4 com rolagem, clique leva a 105,988 s (esperado 105,988);
  - mudo pela faixa é o mesmo do mixer;
  - volume pela faixa (−3 dB) é o mesmo do fader.
  - Total **43/43** em 3 rodadas, uma delas depois de recarregar a página. A 1ª rodada, logo após o recarregamento automático por uma edição de `main.tsx`, deu 39/43. As falhas não foram registradas e não se repetiram.
  - Regressão depois das faixas: Fase 02 com 21/21 e Fase 03 com 21/21.
- [x] Memória avaliada (promessa da F02): 23 MB por minuto por camada; "Laços" com 4 stems dá 457 MB de PCM; o pior caso hoje (30 min, 6 stems) ≈ 4,8 GB. A decodificação sob demanda fica para a F05, junto com o time-stretch em `AudioWorklet` (AUDIO_ENGINE.md).
- [ ] Audição pelo usuário: ouvir o mixer com uma música (e a separação da F03).

Limitações conhecidas da Fase 04:
- Um mix por separação; trocar de separação troca o mix. Não há mix do canal "original" (ele só toca no modo Original, a 0 dB).
- Pan de stem estéreo é balanço (`StereoPannerNode`), não panorâmico com largura.
- Sem automação, sem efeitos/EQ por canal e sem exportação da mixagem (exportação: F05+).
- Músicas longas com 6 stems ocupam muita RAM no WebView até a F05 (acima).
- Medidores de pico de amostra (não true-peak nem LUFS); o clipping do master é medido antes da conversão de saída do sistema.

## Extra — Voz refinada ✅ (2026-12-07, pedido do usuário)
Separação com voz de um modelo especialista: o Mel-Band RoFormer de Kimberley Jensen, escolhido pelo usuário depois da verificação de licenças (ADR-017).
- [x] Motor:
  - modelo `vocals_refined` no manifesto (913 MB do Hugging Face, SHA-256 fixado, arquivo do `htdemucs` reaproveitado);
  - arquitetura copiada do ZFTurbo (MIT), só inferência, sem librosa;
  - carregamento com `weights_only=True` e `strict=True`;
  - trechos com progresso e cancelamento;
  - "outros" = instrumental − bateria − baixo (soma exata);
  - remover um modelo preserva arquivos usados por outro;
  - hosts por sufixo (`.hf.co`).
- [x] Testes do motor: 111 pytest + 2 opcionais com pesos reais (17 novos em `test_roformer.py`). Cobrem:
  - banco mel;
  - modelo pequeno com state dict estrito;
  - contagem de parâmetros igual ao tamanho do arquivo;
  - sobreposição de trechos reconstruindo a entrada em 5 tamanhos;
  - cancelamento;
  - soma exata;
  - download que reaproveita o Demucs, e remoção que o preserva;
  - job completo com fakes;
  - falta de VRAM.
- [x] Aceitação no app real (`tests/integration/vocals_refined_acceptance.py`) com **"Laços"**: **19/19**.
  - O download pela tela levou 48 s, com progresso monotônico e sem baixar o Demucs de novo.
  - A separação pelo botão levou 42,6 s na GPU: 65 trechos de voz e depois os segmentos do Demucs.
  - Os 4 stems têm o comprimento do original (±1 amostra). O resíduo da soma é 0,0013 e a voz tem atraso 0 em relação ao `htdemucs`.
  - **Vazamento na voz em trechos sem canto: −82,8 dB contra −55,6 dB do `htdemucs`.**
  - O Studio carrega as 4 faixas. O original fica intacto.
- [ ] Audição pelo usuário.

Limitações:
- Cerca de 3,4 vezes mais lento que o `htdemucs` (42,6 s contra 12,7 s em 4:09).
- O motor mantém o RoFormer em RAM depois do 1º uso (cerca de 0,9 GB) até trocar de modelo.
- Só a voz é refinada. Bateria, baixo e outros continuam com a qualidade do HT Demucs.
- Licença dos pesos: só a etiqueta MIT do Hugging Face; o repositório de código da autora não declara licença (VERIFICAR antes da F07).

## Fase 05 — Ferramentas musicais ✅ (2026-12-07)
Time-stretch e pitch-shift em tempo real, BPM e batidas com correção manual, metrônomo no relógio de áudio, count-in (ADR-018).
- [x] Decisões do usuário: Signalsmith Stretch 1.3.2 (MIT) com só `'wasm-unsafe-eval'` a mais na CSP e o worklet servido como arquivo do app; Beat This! `final0` (MIT); decodificação sob demanda numa **etapa separada**; commit antes de começar (93d9092).
- [x] Motor: modelo `beat_this_final0` no manifesto (`kind = "beats"`), job `beats` na fila de GPU com cache por hash do original, tabela `analyses`, rotas de leitura, análise, edição validada e restauração (API_CONTRACTS). Pytest: tudo passa, inclusive o teste com pesos reais do Beat This! (2 testes de pesos de separação pulados por falta dos arquivos).
- [x] UI:
  - velocidade 0,50–1,50× e tom ±12 st na barra de transporte;
  - caminho direto em 1×/0 st e um nó Signalsmith com até 7 camadas no resto, troca agendada com crossfade;
  - painel "Tempo" (detectar, BPM, compasso, ½×, 2×, ±10 ms, 1º tempo, tap, restaurar, metrônomo com volume, count-in de 0/1/2 compassos);
  - faixa de batidas numerada sob a forma de onda; linhas de compasso nas faixas de stems;
  - Play e Espaço passam pelo count-in.
- [x] Corrigido no caminho:
  - **bug do Signalsmith 1.3.2**: com mais de um buffer na fila, o worklet lança `RangeError` e morre. Corrigido por um plugin do Vite que aplica 2 linhas ao servir o worklet e falha a build se o trecho mudar;
  - o nó precisa de 1 entrada (com 0, o worklet lança erro parado);
  - **crash do Studio** (pré-existente): o `zoom` do WaveSurfer rodava antes de ele receber os picos ("No audio loaded") e a tela ficava em branco. Agora espera o evento `decode`.
- [x] Vitest: 97 testes. Typecheck limpo. Cargo: 11 testes.
- [x] Critério de aceitação — "ferramentas produzem resultado real junto com a reprodução" — no app real: **22/22** (`phase05_acceptance.py --project` com "Laços"):
  - música sintética: 120,0 BPM; batidas a 9,9 ms em média (máx. 20 ms) da grade verdadeira;
  - tom pela FFT do master: +3 st = 524,60 Hz (esperado 523,25; +4,5 cents); 0,75×/+3 st = +5,6 cents; 1,25×/−2 st = +4,1 cents; 0,75×/0 st = 440,44 Hz. Velocidade medida exata (0,7500, 1,2500): velocidade e tom independentes;
  - troca direto → stretch → direto: medianas do atraso dos ataques na captura de 42,7 / 44,9 / 44,0 ms (2ª rodada: 42,0 / 44,0 / 42,7), ou seja, até 2,2 ms de diferença entre os caminhos; batida a batida a captura varia de 41 a 49 ms;
  - count-in de 4 cliques a cada 0,500 s, acento no 1, primeiro tempo 0,500 s depois do último clique; cliques exatamente onde o transporte toca cada batida, também depois de mudar para 0,75×; pausa cancela os cliques pendentes;
  - count-in ouvido no áudio do master: em 1× o primeiro bumbo vem 0,5000 s depois do último clique; em 0,75×/+2 st (stretch), 0,6720 s (esperado 0,6667, +5,3 ms);
  - "Laços": 137,95 BPM, 98,6 % das 424 batidas num ataque da bateria separada.
- [x] CSP de produção: build com o front embutido (`tauri build --debug --no-bundle`). Pela UI, a 0,75× e +1 st, o worklet roda sem `processorerror` e produz som. O painel Tempo e a faixa de batidas aparecem.
- [x] Regressão: Fase 02 com 21/21, Fase 03 com 23/23, Fase 04 com 43/43.
- [ ] Audição pelo usuário: velocidade e tom, metrônomo e count-in.

Limitações conhecidas da Fase 05:
- O tom do Signalsmith fica ~+4 a +6 cents acima do pedido nas medições (abaixo de 10 cents).
- O modelo de batidas pode escolher o dobro ou a metade do andamento ("Laços" talvez seja contada a 69 BPM) e erra o compasso quando o bumbo marca 1 e 3 (a música sintética 4/4 veio como 2 tempos). Corrige-se com ½×, 2× e o seletor de compasso.
- Batidas com resolução de 20 ms: num ritmo perfeitamente regular, o metrônomo segue a grade detectada e pode alternar ±20 ms entre batidas.
- O nó de stretch, uma vez criado, fica ativo até fechar o app (~3 % de um núcleo parado).
- Sem exportação com tempo ou tom (offline, F05+).
- A memória do PCM continua como na F04 (≈ 23 MB por minuto por camada) até a etapa de decodificação sob demanda.

## Etapa — Decodificação sob demanda ✅ (2026-12-09, separada da F05 por decisão do usuário)
Requisito herdado da F04: o PCM ocupava 23 MB por minuto por camada; o pior caso permitido (30 min, original + 6 stems) passava de 4,4 GB. Agora o motor mantém um cache PCM no disco e o WebView toca só blocos em volta da posição (ADR-019).
- [x] Decisões do usuário: cache em float 32 bits; cache dos projetos fechados limitado a 2 GB (apaga o menos usado; o projeto aberto nunca perde cache).
- [x] Motor: `audio/pcm_cache.py` e `POST /projects/{id}/playback` (FFmpeg → `f32le` estéreo na taxa do `AudioContext`, `.part` + `replace`, trava por arquivo, até 4 camadas em paralelo, limite de 2 GB). Apagar uma separação apaga o cache dos stems. Pytest: 146 passam, 3 pulados (12 testes novos).
- [x] WebView:
  - leitura por `Range` no `asset:` (blocos de 128.000 quadros, ≤ 1.024.000 bytes por resposta);
  - worklet próprio `mlab-pcm-player` no caminho direto: blocos por quadro da música, início e wrap de loop exatos, bloco ausente = silêncio sem perder a sincronia;
  - janela de 3 s atrás a 20 s à frente; o bloco do início é lido sozinho;
  - `StretchWindow` lê os mesmos arquivos, de forma assíncrona e em ordem;
  - início e seek assíncronos com reancoragem e cancelamento de passos velhos.
- [x] Vitest: 118 testes. Typecheck limpo.
- [x] Critério de aceitação no app real: **18/18** (`ondemand_acceptance.py` com "Laços" 4 stems e uma música de 29 min com 6 stems):
  - PCM na memória: "Laços" 39 MB (F04: 457 MB); 29 min com 7 camadas: 61 MB no início, 27 MB perto do fim, 65 MB a 0,75×/+2 st, 61 MB no wrap de um loop da música inteira (inteira seria 4.476 MB);
  - em 1×, saída do player e master esquerdo iguais ao arquivo PCM **amostra por amostra**: 479.552 amostras (9,99 s) seguidas, passando pelas emendas de 61,33, 64,00, 66,67 e 69,33 s; num loop de 70,5–72,9 s com emenda em 72,0 s, 6,98 s exatos passando por 2 wraps;
  - na música de 29 min, também amostra por amostra: 9,98 s a partir de 1700 s (quadro 81.600.000, acima de 2^24), passando por 4 emendas; e um loop de 2,4 s que termina no último quadro (último bloco parcial de 107.764 quadros), 5,98 s passando por 2 wraps;
  - seek até o som: 20–28 ms dentro da janela; 60–81 ms lendo do disco (161 ms antes de priorizar o bloco do início);
  - fim da música detectado; 0,75×/+2 st toca perto do fim; nenhum underrun;
  - processo de renderização do WebView2 com a música de 29 min aberta: 247–372 MB.
- [x] Limite do cache nos dados reais: os projetos fora o último preparado somam 2040 MB (limite 2048 MB); nenhum `.part` sobrando.
- [x] Regressão no app real: Fase 02 com 21/21, Fase 03 com 21/21, Fase 04 com 43/43, Fase 05 com 22/22, Voz refinada com 17/17. F03 e Voz refinada vieram do cache de separação, que pula as verificações de GPU e de segmentos (antes 23 e 19). A F05 falhou 1 vez no projeto 76db9629, cuja grade salva estava editada (425,6 BPM), e passou 22/22 num projeto "Laços" novo (137,95 BPM, 98,6 %). Os roteiros F03–F05 agora leem as camadas por `engine.readLayer`.
- [x] CSP de produção (`tauri build --debug --no-bundle`): pela UI, os worklets `mlab-pcm-player` e `signalsmith-stretch` rodam sem `processorerror` e sem violação de CSP; som em 1× (pico 0,54) e a 0,95×/+2 st (pico 0,73). O gravador de teste e o `__mlabDev` não entram nesse build.
- [ ] Audição pelo usuário: abrir uma música longa, seek, loop, velocidade e tom.

Limitações conhecidas:
- Com velocidade ≠ 1 e loop, o nó de stretch guarda a região inteira do loop (memória limitada pelo tamanho do loop, não da música).
- O cache ocupa disco: 23 MB por minuto por camada (≈ 96 MB por camada de "Laços"; ≈ 4,4 GB para 30 min com 6 stems, enquanto o projeto está aberto).
- A primeira abertura decodifica cada camada (0,1–0,4 s por camada de 4 min nesta máquina); depois é imediata.
- O teste da grade de uma música real (F05) usa a grade salva: uma grade editada na UI (½×, 2×) faz o teste falhar. Rodar com um projeto sem edição.

## Fase 06 — Inteligência musical ✅ (2026-12-09)
Decisões do usuário: motor lv-chordia; cifra em texto por compasso (.txt) com tom e BPM; nomes seguem o tom da reprodução + ajuste só da cifra; seções com letras A/B/C (ADR-020).
- [x] Motor: núcleo de inferência do lv-chordia copiado (MIT) e conferido contra o resultado de referência do repositório (idêntico em CPU e GPU); job `analyze_chords` na fila de GPU com cache por SHA-256 + modelo + pesos + parâmetros, cópia entre projetos, falta de VRAM refaz na CPU, LSTM na CPU quando o cuDNN recusa sequências longas; tonalidade pelos acordes (Krumhansl-Kessler) com regiões de modulação; estrutura por novidade de Foote + agrupamento de acordes; rotas `GET/POST /projects/{id}/chords`; modelo no manifesto (5 arquivos, commit e SHA-256 fixados); librosa 0.11 no lock — `test_chords.py` 39 testes + 1 com pesos reais (acordes tipo piano: raiz e maior/menor certos, trocas a < 150 ms)
- [x] UI: faixa de seções e acordes sob a faixa de batidas, painel Harmonia (tom e regiões, acorde atual/próximo, navegação, `,` `.` `<` `>`, "Repetir esta parte", seguir o tom + ajuste da cifra), cifra brasileira com grafia pelo tom, exportação por compasso; comando Rust `save_text_file` (diálogo nativo Salvar, só `.txt`, até 2 MB, WebView não passa caminho) — vitest com 129 testes, `tsc` limpo, `cargo test` do nome de arquivo seguro
- [x] Critério de aceitação — "informação musical sincronizada com o áudio" — no app real: **29/29** (`phase06_acceptance.py --project` com "Laços"):
  - música sintética em Sol (bateria 120 BPM, acordes trocando a cada compasso, partes A B A B): modelo baixado pelo app no primeiro uso, análise em 12,3 s com o download; acordes certos (raiz e maior/menor) em 100 % de 1122 pontos; trocas com atraso mediano de 13 ms e máximo de 37 ms; tom Sol maior sem modulação falsa; fronteiras das partes a ≤ 0,02 s; padrão A B A B;
  - sincronia: o painel mostra o acorde sob o cursor parado (11/11) e tocando (46/46 amostras fora de ±200 ms das trocas); clique no acorde vai ao início dele; `.` `,` `>` e clique na parte;
  - transposição: +2 st mostra A; ajuste −2 volta a G; sem seguir o tom fica G; +2 e +5 dá D; nome do arquivo com o tom;
  - cifra: cabeçalho, 33/33 compassos com o acorde certo, 4 seções; o diálogo nativo Salvar gravou o arquivo igual ao texto, UTF-8 com BOM;
  - "Laços": 71 acordes em 2,4 s no motor (GPU), confiança mediana 0,85, Dó maior com modulação para Ré maior a 2:14, 16 seções.
- [x] Regressão no app real: Fase 02 com 21/21, Fase 03 com 21/21 (cache de separação), Fase 04 com 43/43, Voz refinada com 17/17, Fase 05 com 22/22 e decodificação sob demanda com 18/18. Na primeira rodada a F05 deu 21/22 (bumbo do count-in ouvido 21 ms depois do esperado em 1×) e a sob demanda falhou em 3 execuções seguidas, cada vez num ponto diferente: loop 70,5–72,9 s; trecho 1× com o player divergindo a partir de +1,0 s (430.592 de 479.040 amostras, 0 underruns, fora de uma emenda de bloco); master que não alinhou com o PCM na captura do loop, com o player certo na mesma gravação. Reexecutadas, passaram, inclusive a sequência F06 → sob demanda. Não reproduzida em 24 capturas diretas de 10 s (12 com a faixa de acordes desenhando, 12 sem a análise) nem depois de mudar o tom com o transporte parado (master = player, 0 amostras diferentes). Fica registrada como instabilidade a investigar.
- [x] Conferência pelo usuário dos acordes de "Laços" na cifra exportada: conferem (2026-12-09). O critério automático usa uma música sintética de gabarito conhecido.

Limitações conhecidas:
- Acordes e estrutura são estimativas. O vocabulário do modelo não tem 6ª nem add9; inversões podem sair erradas.
- Duas partes seguidas com a mesma letra (ex.: B em 1:33 e B em 1:43 em "Laços") indicam que a parte se repete logo em seguida; não são juntadas.
- Letras de seção indicam material harmônico parecido; não distinguem refrão de verso com os mesmos acordes, e um refrão repetido em outro tom recebe outra letra.
- A cifra exige a grade de batidas (compassos). Uma grade com o dobro ou a metade do andamento gera compassos com metade ou o dobro do tamanho.
- Pesos do lv-chordia sem licença própria: aprovado para uso local, rever antes da F07.
- O numba (librosa) compila na primeira análise de cada execução do motor; o cache dele e o empacotamento ficam para a F07.

## Fase 07 — Distribuição ✅ (2026-12-10)
Escopo previsto: sidecar PyInstaller, FFmpeg LGPL, instalador NSIS/MSI, download de modelos, testes em Windows limpo, auditoria final de licenças.

Decisões do usuário (2026-12-09): instalador com torch CPU + pacote GPU baixado pelo app; FFmpeg LGPL shared do FFmpeg-Builds; teste limpo no Windows Sandbox; sem assinatura de código por enquanto (ADR-021). O PyInstaller foi trocado pelo Python *embeddable* oficial.
- [x] FFmpeg LGPLv3 shared (n8.1.4, build datado, SHA-256 fixado; `setup-ffmpeg-lgpl.ps1`). Regressões com ele no app: Fase 02 21/21 (também com o FFmpeg GPL escondido), Fase 03 21/21, sob demanda 8/8, Fase 06 27/27; suíte do motor verde
- [x] Runtime do motor (`build_engine_runtime.py`): CPython 3.12.10 embeddable, `site-packages` do lock com torch 2.14.1+cpu, FFmpeg LGPL, `THIRD_PARTY_NOTICES.txt`, `compileall`, teste de fumaça — 1141 MB, 22 mil arquivos. Rust: `resource_dir/engine` em release, `MLAB_ENGINE_DIR` em debug. Regressões com esse motor (CPU): Fase 02 21/21, Fase 03 22/23 (a única falha é "rodou na GPU", esperada com o torch CPU), Fase 05 21/21, Fase 06 27/27, sob demanda 8/8
- [x] Pacote GPU `torch_cuda` (`runtime_pack.py`): download verificado de 1,99 GB, extração atômica com proteção contra *zip-slip* e caminhos longos (`\?\`; a primeira instalação falhou com `WinError 206` e virou teste), ativação antes de importar o torch se o driver tem CUDA ≥ 13.0, reinício pelo cartão, remoção em uso na próxima partida — `test_runtime_pack.py` 11 testes
- [x] Runtime do Visual C++ *app-local*: a varredura das importações de todos os PE do runtime achou `msvcp140.dll`, `vcruntime140_threads.dll`, `msvcp140_atomic_wait.dll` e `vcomp140.dll` vindo do System32 desta máquina (VC++ redistribuível instalado); num Windows limpo o motor não abriria. Decisão do usuário: copiar as DLLs do VS 2022 para `engine/python`. O teste de fumaça agora exige que todas venham do runtime
- [x] Instalador NSIS por usuário, LZMA: **247,3 MiB** (`MusicalLab Studio_0.1.0_x64-setup.exe`), sem a seam de dev no bundle. Ferramentas do NSIS baixadas pelo próprio Tauri (GitHub tauri-apps, hash conferido) para `%LOCALAPPDATA%\tauri`
- [x] Critério nesta máquina, app instalado pelo instalador (`phase07_acceptance.py`, perfil sem dados anteriores):
  - CPU, do zero: **16/16** — instalação silenciosa em 43 s; processo do motor = Python embutido da pasta instalada; modelos baixados e verificados pelo app (htdemucs 2 s, Beat This! 10 s, lv-chordia 6 s); música nova: batidas 120 BPM em 1,0 s, acordes 36/36 em 21 s, separação em 4 stems em 14,7 s, tudo em `cpu`; projeto abre pela biblioteca e o Play anda o relógio;
  - pacote GPU pelo app instalado: download + instalação em 46 s, reinício do motor em 3,2 s, `2.14.1+cu130` em `cuda`; **16/16** com batidas 1,5 s, acordes 3,6 s e separação 3,1 s, tudo em `cuda`;
  - remover o pacote em uso: marcado, apagado na partida seguinte, motor volta ao torch CPU;
  - desinstalação silenciosa: pasta e registro removidos, dados do usuário (projetos, modelos) preservados.
- [x] Auditoria de licenças fechada para o instalador (`LICENSE_AUDIT.md`): tudo OK ou OK com ressalva (LGPL dinâmica), exceto a Intel OpenMP do wheel do PyTorch (VERIFICAR). Pesos e pacote GPU não vão no instalador
- [x] Critério num **Windows limpo** (Windows Sandbox, 2026-12-10; `infrastructure\sandbox\run-sandbox-test.ps1`): sem Python, sem FFmpeg, sem GPU, sem VC++ redistribuível. Instalação silenciosa em 93 s; o app abre e mostra "Motor local: Conectado" (print `app-window.png`); **14/14** no roteiro com `--direct-engine`: Python embutido da pasta instalada, motor pronto em 2,6 s, pacote GPU não oferecido ("Nenhum driver NVIDIA encontrado"), os três modelos baixados e verificados, batidas 120 BPM em 1,6 s, acordes 36/36 em 21 s, separação em 4 stems em 17,9 s, tudo em `cpu`. O teste limpo achou dois defeitos, corrigidos antes do resultado final:
  - downloads do Beat This! e do lv-chordia com `CERTIFICATE_VERIFY_FAILED`: um Windows novo baixa as raízes de certificado sob demanda e o OpenSSL não dispara isso. O downloader passou a confiar também no `certifi` (ADR-021), com teste;
  - o WebView2 do Sandbox ignora `--remote-debugging-port` (variável de ambiente e chave de registro): o roteiro ganhou o modo `--direct-engine` (motor instalado aberto como o supervisor do Rust abre) e a interface é conferida por print.
- [x] Instalador final de novo nesta máquina (pelo Explorer, CDP, interface completa): **16/16**
- [x] Tela "Análise" removida do menu: era um aviso "Ainda não implementado · Fase 06", mas tempo, acordes, tom e estrutura já estão nos painéis do Music Studio

Limitações conhecidas:
- Instalador sem assinatura de código: o SmartScreen avisa na primeira execução.
- Arquivos de licença do torch têm caminhos de até 141 caracteres: pasta de instalação com mais de ~115 caracteres passa do limite de 260 do Windows.
- Só Windows x64; sem atualização automática; pacote GPU exige driver com CUDA ≥ 13.0.
- O motor de desenvolvimento roda dentro da virtualização do app Claude quando iniciado por ele: dados em `%LOCALAPPDATA%\Packages\Claude_…\LocalCache`. O app instalado pelo Explorer usa `%LOCALAPPDATA%\com.musicallab.studio`.

## Etapa — Exportação ✅ (2026-12-10)
Decisões do usuário: mixagem e stems; velocidade e tom "igual ao que se ouve" (Signalsmith, MIT); WAV, FLAC, MP3 e AAC/M4A (ADR-022).
- [x] DLL nativa do Signalsmith Stretch (mesmo commit do npm 1.3.2) com o laço do worklet, `build_stretch.py` com fontes fixadas por SHA-256; paridade com o WASM: 88–90 dB de forma de onda sem tom, ≥ 46 dB de magnitude com tom
- [x] Job `export_audio` (fila própria, cancelável): render em blocos a partir do cache PCM, mixagem com os ganhos reais do mixer, FFmpeg na taxa original, pico e clipping por arquivo, `export.json`, `export_history` (migração 0005 para `m4a`)
- [x] Painel "Exportar" no Studio e comando Tauri `save_export_files` (só arquivos das exportações)
- [x] Critério no app de dev (`export_acceptance.py`): **15/15** — clique em "Exportar": mixagem WAV 24 a 1,00× em 0,4 s, igual à saída gravada do master (resíduo −114,2 dB); 0,75×/+2 st em 4,4 s com 34,000 s (= 25,5 s ÷ 0,75), espectro de longo prazo 0,14 dB da reprodução (reprodução contra ela mesma: 0,13 dB), o próprio app acha 90 BPM e 36/36 acordes D A Bm G (tom D maior) no arquivo; 4 stems FLAC 16 com os nomes certos em 4,4 s; MP3 e M4A do loop de 8 s com 10,667 s; cancelar não deixa exportação; `save_export_files` recusa o banco e o original
- [x] Música de 30 min a 0,75× (`--long`): 257 s, memória privada do motor +23 MB (o RSS sobe ~680 MB pelas páginas do PCM mapeado, que são do arquivo)
- [x] Instalador novo gerado localmente (247,40 MiB, ainda com a versão 0.1.0) e instalado por cima nesta máquina, em silêncio, em 43 s: `phase07_acceptance.py` **14/14** (motor empacotado sobe no banco já migrado para 0005; batidas, acordes e separação na CPU) e `export_installed_check.py` **5/5** (build sem seam de dev; painel no Studio; mixagem 0,75×/+2 st em 4,1 s com 34,000 s; 4 stems FLAC 16; o comando de salvar recusa o banco)
- [x] Regressões: suíte do motor 213 testes (2 pulados), front 133 testes, `tsc` limpo, `cargo test` 13
- [x] Runtime empacotado leva `engine/stretch/` (DLL + licenças), com teste de fumaça da DLL pelo caminho de release e verificação de que ela só importa `KERNEL32.dll`. Aceitação repetida com esse runtime no app de dev (`MLAB_ENGINE_DIR`, torch CPU): **15/15**

Achados no caminho:
- A primeira comparação de espectro falhou (1,1 dB): a música de teste repete a cada 8 s e a correlação cruzada casava a gravação com a repetição errada. Com a busca limitada em volta da posição esperada, a diferença ficou em 0,14 dB; o render offline bate com a gravação em ≤ 0,2 dB por banda e o arquivo do job é igual ao render offline (1,2 × 10⁻⁷).

Limitações conhecidas:
- Com velocidade/tom, exportação e reprodução não coincidem amostra a amostra (a grade de 128 quadros depende de onde o Play começou); o som é o mesmo (espectro).
- Só a exportação mais recente de cada projeto fica guardada no app; os arquivos salvos pelo usuário não são afetados.
- O instalador da v0.1.0 não tem a exportação. O motor dele só conhece as migrações até 0004: num perfil que já passou pela 0005 ele não sobe (`Can't locate revision identified by '0005_export_m4a'`). Resolvido para quem atualiza com a v0.2.0 (abaixo); voltar da 0.2.0 para a 0.1.0 continua sem funcionar.

## Release v0.2.0 ✅ (2026-12-10)
- [x] Versão 0.2.0 nos manifestos (npm, Cargo, Tauri, motor Python) e no README, que passa a listar a exportação (`281016a`)
- [x] Runtime do motor e instalador gerados de novo: `MusicalLab Studio_0.2.0_x64-setup.exe`, 247,39 MiB, SHA-256 `8c2a1f6fd69f477b7581fab28fe82c88ea33282ea59dd2fb33373444f32ce157`
- [x] Instalado por cima nesta máquina, pelo Explorer, em 38 s: `phase07_acceptance.py` **14/14** (motor empacotado informa 0.2.0) e `export_installed_check.py` **5/5**
- [x] `git push` da `main` (`9cbc35c..281016a`) e Release v0.2.0 publicada como a mais recente, com o instalador `MusicalLab.Studio_0.2.0_x64-setup.exe` (digest do GitHub igual ao local; download conferido)
- Suítes pytest, vitest e cargo não rodadas de novo: a mudança foi só o número da versão, e nenhum teste depende dele
