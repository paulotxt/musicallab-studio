# Audio Engine

Estado: **Fases 02, 03 e 04 implementadas** (reprodução de uma música, seek, loop de trecho, volume/mute, waveform, timeline com zoom, marcadores; F03: stems como camadas sincronizadas, escuta Original / Stems; F04: mixer com volume, pan, mudo e solo por canal, master, reset, medidores L/R e indicador de clipping). F05: velocidade e tom em tempo real, batidas com correção, metrônomo e count-in. Etapa seguinte: **decodificação sob demanda** (ADR-019). O WebView não decodifica mais o áudio: toca blocos de um cache PCM do motor. As seções das F02–F04 abaixo descrevem o grafo da época (`AudioBufferSourceNode`); o grafo atual está em "Decodificação sob demanda".

## Divisão de responsabilidades

| Parte | Onde roda | Responsabilidades |
|---|---|---|
| Tempo real | WebView (Web Audio API) | Reprodução, seek, loop de trecho, volume/mute (F02); mixer, medidores (F04); metrônomo, count-in, time-stretch/pitch em tempo real (F05) |
| Offline | Motor Python + FFmpeg | Validação de formato, cópia verificada, conversão, picos de waveform (F02); renderização de exportação com tempo/tom (F05+) |

## Relógio único

- Um `AudioContext` no app (`src/audio/engineInstance.ts`). `audioContext.currentTime` é a referência temporal de tudo.
- A posição é derivada, nunca acumulada: `posição = âncora + (currentTime − relógioDaÂncora)`; em loop, o valor dá a volta de `end` para `start` como o próprio `AudioBufferSourceNode.loop` (`src/audio/transport.ts`, funções puras testadas com relógio falso).
- Seek, pausa e mudança de loop param a fonte e criam outra (fontes do Web Audio são de uso único) no novo offset. Nenhum agendamento usa `setTimeout`/`setInterval` como relógio; o `requestAnimationFrame` só redesenha a UI e detecta o fim.
- Todas as fontes de um trecho de reprodução (original e stems; na F05 também clique e count-in) recebem o mesmo `when` e o mesmo offset.

## Implementação da Fase 02

```
fetch(asset://…/source/original.mp3 | playback/playback.flac)
  → AudioContext.decodeAudioData → AudioBuffer
  → AudioBufferSourceNode (loop/loopStart/loopEnd nativos) → GainNode master (volume, mute com rampa de 10 ms) → destination
                                                                          └→ AnalyserNode (medição de pico; base dos medidores da F04)
```

- `AudioEngine` (`src/audio/AudioEngine.ts`): `load`, `play`, `pause`, `toggle`, `stop` (volta ao início do loop ou a 0), `seek`, `skip`, `setLoop`, `setVolume`, `setMuted`, `measurePeak`; eventos `load/play/pause/seek/timeupdate/ended/volume/loop`.
- Regras do transporte: tocar depois do fim recomeça do 0; ativar loop com a posição fora do trecho leva ao início do trecho; **seek fora do loop desliga o loop** (o trecho continua selecionado); loops menores que 50 ms são recusados.
- `onended` de uma fonte já substituída (por seek/pausa) é ignorado, para não parar a reprodução nova.

## Stems (Fase 03)

```
camada "original" ─ AudioBufferSourceNode → GainNode ┐
camada "drums"    ─ AudioBufferSourceNode → GainNode ├→ GainNode master → destination
camada "vocals"…  ─ AudioBufferSourceNode → GainNode ┘
```

- `AudioEngine.load` cria a camada `original`; `loadStems([{name, encoded}])` decodifica todos os stems e os adiciona como camadas silenciosas (se estiver tocando, todas as fontes recomeçam juntas na posição atual); `unloadStems` remove.
- Cada play/seek/loop cria **uma fonte por camada, todas com o mesmo `when` e o mesmo offset**, então ficam alinhadas na mesma amostra. Escolher o que se ouve só muda ganhos (`setLayerLevels`), com rampa de 5 ms; nenhuma fonte é recriada.
- Modos: **Original** (só a música) e **Stems** (os canais do mixer, F04). Na F03 o solo era exclusivo; na F04 virou solo-in-place com vários solos (abaixo).
- Verificado no app real com MP3: os stems decodificados pelo WebView têm o número de amostras do original (±1) e a correlação cruzada entre a soma dos stems e o original dá atraso **0 amostra** (a diferença de atraso do decoder MP3 entre o WebView e o FFmpeg, considerada um risco, não apareceu).

## Mixer (Fase 04, ADR-015)

```
camada X ─ AudioBufferSourceNode → GainNode (fader × mudo/solo × 1/output_gain) → StereoPannerNode ┬→ GainNode master ┬→ destination
                                                                                                   └→ ChannelSplitter → 2 × AnalyserNode (medidor L/R do canal)
                                                                                     master ───────────────────────────┴→ ChannelSplitter → 2 × AnalyserNode (medidor master)
```

- Toda mudança do mixer é rampa de `AudioParam` (constante de tempo de 5 ms): nenhuma fonte é parada ou recriada, então a sincronia não muda. Verificado no app real: a âncora do trecho de reprodução (`anchorClock`) fica igual durante todas as operações.
- **Ganho do canal** (`features/mixer/mix.ts`, funções puras com testes): `dbToGain(fader) / output_gain` se o canal é ouvido, senão 0. O fader vai de −∞ (−60 dB) a +6 dB, em passos de 0,5 dB; 0 dB em todos os canais soma de volta o original. Fader no teclado: setas (0,5 dB), Page Up/Down, Home/End; duplo clique volta a 0 dB.
- **Mudo e solo**: solo-in-place, vários solos ao mesmo tempo; com algum solo ativo só os canais em solo tocam; **mudo sempre vence**, também sobre o solo (um canal em solo e mudo fica mudo e continua silenciando os demais).
- **Pan**: `StereoPannerNode` (−1 a 1, em %). Com entrada estéreo ele funciona como balanço (em L100 o canal direito vai para o esquerdo e a saída direita fica em silêncio).
- **Master**: é o volume do app (o mesmo da barra de transporte, 0–1 linear), mostrado em dB de −∞ a 0 dB. Um controle só, duas vistas.
- **Modo Original**: os canais ficam em silêncio e a música toca a 1. Mexer em qualquer canal volta para o modo Stems, para a mudança ser ouvida.
- **Medidores**: pós-fader e pós-pan, pico por canal L/R da última janela do `AnalyserNode` (2048 amostras ≈ 43 ms), escala −60 a +6 dBFS, verde abaixo de −6, âmbar até 0 e vermelho acima; o valor mostrado cai a 24 dB/s. Um laço único de `requestAnimationFrame` (`features/mixer/meters.ts`) lê os analisadores e pinta canvases direto, fora do React e do Zustand. Esse laço só desenha; nenhum tempo de áudio depende dele.
- **Clipping**: pico acima de 1,0 (0 dBFS) acende o indicador do canal ou do master, que **fica aceso** até ser clicado ou o mixer ser resetado. Depois de limpar, a detecção espera 80 ms, para o histórico do analisador não reacender o indicador.
- **Persistência**: cada stem guarda `gain_db`, `pan`, `muted` e `soloed` na própria linha de `tracks` (migração 0004). As edições são enviadas 300 ms depois da última mudança (`PATCH /tracks/{id}/mix`); ao fechar ou trocar de projeto o envio é imediato. "Resetar mixer" é uma transação só (`POST /separations/{id}/mix/reset`). Os stems copiados do cache para outro projeto começam neutros.

## Waveform e timeline (ADR-011)

O motor Python gera picos min/max a 200 picos/s a partir de uma decodificação em streaming do FFmpeg (mono, 24 kHz, float32, memória constante) e grava `projects/<id>/peaks/<track>.json`. O WaveSurfer 8 recebe os picos prontos (não decodifica o áudio) e desenha forma de onda, régua de tempo (plugin Timeline), seleção de trecho e marcadores (plugin Regions). Ele não toca áudio: recebe um `EngineMediaAdapter` no lugar do elemento de mídia, que repassa play/pause/seek/volume ao `AudioEngine` e emite os eventos que o WaveSurfer espera. Zoom: nível 0 = música inteira na largura da tela; cada nível multiplica os pixels por segundo por 1,6 (até 10 níveis).

### Faixas de stems na tela (Fase 04)

Com uma separação carregada, cada stem aparece como uma faixa própria, logo abaixo da forma de onda principal, no mesmo eixo de tempo (multipista).
- **Mesma janela de tempo**: o `Waveform` publica `{scrollPx, pxPerSec}` do WaveSurfer em `features/studio/waveView.ts`. Cada faixa (`StemLanes.tsx`) tem um canvas e um laço de `requestAnimationFrame` que só redesenha quando muda a vista, a posição, a seleção, os marcadores ou o mix. Assim as faixas seguem zoom e rolagem da principal.
- **Desenho** (`laneDraw.ts`, funções puras com testes): picos da própria camada (os mesmos JSON de picos do motor), altura escalada pelo ganho do canal, parte já tocada mais forte, seleção, marcadores e cursor de reprodução. Canal sem som aparece apagado ("sem som").
- **Clique** numa faixa vai para `(scrollPx + x) / pxPerSec`, como na forma de onda principal.
- **Cabeçalho** com M, S e volume: usa o mesmo estado do mixer (mesmas ações e o mesmo salvamento), com rótulos próprios ("Mudo da faixa X", "Solo da faixa X", "Volume da faixa X").
- As faixas só desenham. O áudio continua no `AudioEngine`, e nada nas faixas reinicia fontes.

## Velocidade, tom e metrônomo (Fase 05, ADR-018)

- **Controles** na barra de transporte: velocidade de 0,50× a 1,50× (passo 0,05) e tom de −12 a +12 st (passo 1), independentes. O botão de reset volta a 1,00× e 0 st. Abrir outra música também volta.
- **Caminho direto** em 1,00× e 0 st: as fontes de sempre, idênticas à F04. **Caminho stretch** em qualquer outro valor: um nó Signalsmith Stretch (`src/audio/stretch.ts`) com todas as camadas (até 7 estéreo). Ele sai antes de `layer.gain`, então mixer, pan e medidores valem nos dois caminhos.
- **Transporte**: `TransportState` ganhou `rate` (segundos da música por segundo de relógio) e `leadRate` (a velocidade antes de uma mudança agendada à frente; 0 = ainda não começou). A posição continua derivada do relógio: `âncora + (relógio − relógioDaÂncora) × rate`.
- **Troca de caminho** agendada `latência + 30 ms` à frente, crossfade de 20 ms. Medido pelo áudio na música sintética: a mediana do atraso dos ataques da bateria difere no máximo 2,2 ms entre os caminhos (duas rodadas). Batida a batida, a captura varia de 41 a 49 ms, inclusive no caminho direto.
- **Falha do worklet**: volta ao caminho direto na posição atual e mostra o erro no controle (título).
- **Batidas** (`stores/beatsStore.ts`, painel "Tempo" no Studio):
  - "Detectar batidas" baixa o modelo Beat This! na primeira vez e analisa a música na GPU (~2 s para 4 min).
  - O painel mostra BPM, tempos por compasso e número de batidas, e "Grade corrigida" quando há edição.
  - Correções: ½×, 2×, −10 ms / +10 ms, "1º tempo aqui" (a batida mais próxima da posição vira tempo 1), compasso de 2 a 12 tempos e tap tempo (4 toques ou mais durante a reprodução; "Usar" troca a grade por uma fixa). "Restaurar" volta ao detectado.
- **Faixa de batidas** abaixo da forma de onda (`features/tempo/BeatStrip.tsx`): uma marca por batida e marcas numeradas nos compassos, na mesma janela de tempo. O clique vai à batida mais próxima (até 8 px). As faixas de stems mostram linhas fracas nos inícios de compasso.
- **Metrônomo**: clique agudo no tempo 1, grave nos outros, volume próprio. Os cliques são agendados no relógio de áudio, 1,5 s à frente. Eles seguem velocidade, loop e seek e vão direto ao master: o tom do clique não muda.
- **Count-in**: sem contagem, 1 ou 2 compassos. Vale para o Play e para o Espaço. O primeiro tempo da música cai uma batida depois do último clique, na velocidade atual.

## Formatos e cópia de reprodução

Entrada: MP3, WAV, FLAC, M4A, AAC, OGG, validados contra os demuxers/decoders efetivamente presentes no FFmpeg (`GET /system/audio-formats`). Codecs que o Chromium/WebView2 decodifica direto (mp3, aac, flac, vorbis, opus, PCM 8/16/24 bits e float32) tocam a partir da cópia do original. Os demais (ex.: ALAC dentro de M4A, PCM 32 bits inteiro) recebem uma cópia FLAC sem perdas em `playback/playback.flac`, gerada na importação. Saída: WAV, FLAC, MP3 e AAC/M4A pela exportação (ADR-022).

## Exportação (ADR-022)

- Painel "Exportar" no Music Studio (`features/export/ExportPanel.tsx`, `stores/exportStore.ts`): **Mixagem** ou **Stems** (com a escolha de quais), formato (WAV, FLAC, MP3, AAC/M4A), bits nos formatos sem perda (16 ou 24), **Música inteira** ou **Trecho do loop**. A linha de informação mostra velocidade e tom atuais; o volume geral não entra.
- O pedido leva o estado real do `AudioEngine` (`playbackSnapshot`): camadas na ordem do motor de áudio, `layerLevel` e `layerPan` de cada uma, velocidade, tom, taxa do `AudioContext` e o loop.
- O motor renderiza com a DLL nativa do Signalsmith (mesmo commit e mesmo laço do worklet, 14 canais), mistura com o algoritmo do `StereoPannerNode` e codifica com o FFmpeg na taxa original da música. O resultado mostra arquivos, duração, pico (dBFS) e aviso de clipping.
- "Salvar como…" (um arquivo) ou "Salvar na pasta…" (vários) copia de `projects/<id>/exports/<job>/` para onde o usuário escolher. O original da música nunca é tocado.

## Decodificação sob demanda (ADR-019)

```
motor: FFmpeg → projects/<id>/cache/pcm/<track>@<taxa>.v1.f32  (f32le estéreo intercalado, na taxa do AudioContext)
WebView: fetch(asset:… , Range ≤ 1.024.000 bytes) → blocos de 128.000 quadros por camada
  caminho direto:  BlockFeeder → AudioWorkletNode "mlab-pcm-player" (14 canais) → ganho do caminho → splitter ┐
  caminho stretch: StretchWindow → nó Signalsmith (14 canais)               → ganho do caminho → splitter ┴→ ChannelMerger(2) da camada → layer.gain → pan → master
```

- **Abrir**: o Studio mostra "Preparando áudio" e chama `POST /projects/{id}/playback` com a taxa do contexto. A primeira vez decodifica (0,1–0,4 s por camada de 4 min nesta máquina); depois só confere o arquivo. Os stems são preparados junto com os picos.
- **Player** (`pcmPlayerCore.ts`, puro e testado; `pcmPlayer.worklet.ts`): blocos indexados pelo quadro da música. `play {output, input, loopStart, loopEnd, total}` e `stop {output}` valem no quadro exato do relógio. Um evento novo só substitui os pendentes a partir do seu próprio instante. Bloco ausente = silêncio contado em `underruns`, sem deslocar o mapeamento. A cada 1/8 s ele manda `{frame, position, underruns, blocks}`.
- **Janela**: 3 s atrás e 20 s à frente da posição. Em loop a janela segue para o início do loop, e um loop curto fica inteiro. O feeder lê até 3 blocos por vez; o bloco onde a reprodução começa é lido sozinho.
- **Início e seek**: a âncora é marcada na hora em `agora + 20 ms`. Se o bloco já está na memória, o som sai nesse instante. Se não, o motor espera o bloco e reancora no instante em que ele chegou. Medido: 20–28 ms dentro da janela, 60–81 ms lendo do disco.
- **Stretch**: o `StretchWindow` lê os mesmos arquivos, em ordem e de forma assíncrona (2 s × velocidade antes de começar, depois 12 s × velocidade de cada vez, até 30 s × velocidade à frente).
- **Fim da música e reabastecimento** saem das mensagens do worklet, não do `requestAnimationFrame`.
- **Dev seam**: `engine.readLayer(nome, início, segundos)` devolve `[L, R]` do cache; `engine.layerFrames(nome)` e `engine.memory` (`playerBlocks`, `playerBytes`, `stretchFrames`, `stretchBytes`, `underruns`).

## Memória

Desde a ADR-019 o WebView guarda só os blocos em volta da posição. Medido no app real:
- "Laços" (4:09), original e 4 stems: **39 MB** de PCM na memória (F04: 457 MB).
- Música de 29 min com 6 stems (7 camadas; inteira seria 4.476 MB): 61 MB no início, 27 MB perto do fim, 65 MB a 0,75×/+2 st, 61 MB no wrap de um loop da música inteira. Processo de renderização do WebView2: 247–372 MB.
- Limitação: com velocidade ≠ 1 e loop, o nó de stretch guarda a região inteira do loop. A memória fica limitada pelo tamanho do loop (23 MB por minuto por camada), não da música.
- Disco: o cache ocupa 23 MB por minuto por camada (≈ 96 MB por camada de "Laços"). O dos projetos fechados fica limitado a 2 GB, apagando primeiro os menos usados.

Histórico (até a F05): o áudio era decodificado inteiro para um `AudioBuffer` float32 na taxa do `AudioContext` (48 kHz nesta máquina): **23 MB por minuto por camada estéreo**.

Avaliação da F04 (2026-12-07), medida no app real:
- "Laços" (4:09), original e 4 stems: 457 MB de PCM decodificado. No processo do WebView2, a memória privada subiu de 706 para 777 MB nessa medição e de 256 para 941 MB na primeira. O valor de processo varia com o que o coletor de lixo já liberou; o PCM é o número exato.
- Pior caso permitido hoje (30 min, limite da separação; original e 6 stems = 7 camadas): 30 × 23 × 7 ≈ **4,8 GB**. Com 4 stems: ≈ 3,5 GB.

Decisão (F04): a decodificação sob demanda **fica para a F05**, com estes números como requisito. Na F05 o `AudioBufferSourceNode` dá lugar a um processador de time-stretch em `AudioWorklet`, que já precisa ler o áudio em blocos. Fazer o streaming agora e refazê-lo na F05 seria trabalho dobrado. Até lá, músicas longas com 6 stems exigem muita RAM (a máquina de desenvolvimento tem 32 GB).

Atualização da F05: por decisão do usuário, a decodificação sob demanda virou uma **etapa separada**, depois da F05. O stretch lê o PCM já decodificado em blocos de 10 s (StretchWindow), então a troca por blocos vindos do disco fica restrita a esse ponto. Feita na etapa seguinte (seção acima e ADR-019).
