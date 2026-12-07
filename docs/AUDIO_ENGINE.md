# Audio Engine

Estado: **Fase 02 implementada** (reprodução de uma música, seek, loop de trecho, volume/mute, waveform, timeline com zoom, marcadores). Mixer de stems (F04), velocidade/tom, metrônomo e count-in (F05) ainda **não implementados**.

## Divisão de responsabilidades

| Parte | Onde roda | Responsabilidades |
|---|---|---|
| Tempo real | WebView (Web Audio API) | Reprodução, seek, loop de trecho, volume/mute (F02); mixer, medidores (F04); metrônomo, count-in, time-stretch/pitch em tempo real (F05) |
| Offline | Motor Python + FFmpeg | Validação de formato, cópia verificada, conversão, picos de waveform (F02); renderização de exportação com tempo/tom (F05+) |

## Relógio único

- Um `AudioContext` no app (`src/audio/engineInstance.ts`). `audioContext.currentTime` é a referência temporal de tudo.
- A posição é derivada, nunca acumulada: `posição = âncora + (currentTime − relógioDaÂncora)`; em loop, o valor dá a volta de `end` para `start` como o próprio `AudioBufferSourceNode.loop` (`src/audio/transport.ts`, funções puras testadas com relógio falso).
- Seek, pausa e mudança de loop param a fonte e criam outra (fontes do Web Audio são de uso único) no novo offset. Nenhum agendamento usa `setTimeout`/`setInterval` como relógio; o `requestAnimationFrame` só redesenha a UI e detecta o fim.
- A partir da F04 todas as fontes (stems, clique, count-in) recebem o mesmo `when`.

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

## Waveform e timeline (ADR-011)

O motor Python gera picos min/max a 200 picos/s a partir de uma decodificação em streaming do FFmpeg (mono, 24 kHz, float32, memória constante) e grava `projects/<id>/peaks/<track>.json`. O WaveSurfer 8 recebe os picos prontos (não decodifica o áudio) e desenha forma de onda, régua de tempo (plugin Timeline), seleção de trecho e marcadores (plugin Regions). Ele não toca áudio: recebe um `EngineMediaAdapter` no lugar do elemento de mídia, que repassa play/pause/seek/volume ao `AudioEngine` e emite os eventos que o WaveSurfer espera. Zoom: nível 0 = música inteira na largura da tela; cada nível multiplica os pixels por segundo por 1,6 (até 10 níveis).

## Formatos e cópia de reprodução

Entrada: MP3, WAV, FLAC, M4A, AAC, OGG, validados contra os demuxers/decoders efetivamente presentes no FFmpeg (`GET /system/audio-formats`). Codecs que o Chromium/WebView2 decodifica direto (mp3, aac, flac, vorbis, opus, PCM 8/16/24 bits e float32) tocam a partir da cópia do original. Os demais (ex.: ALAC dentro de M4A, PCM 32 bits inteiro) recebem uma cópia FLAC sem perdas em `playback/playback.flac`, gerada na importação. Saída (F05+): WAV, FLAC, MP3.

## Memória

O áudio é decodificado inteiro para um `AudioBuffer` float32: uma música estéreo de 5 min a 44,1 kHz ocupa ~106 MB; quatro stems de 5 min, ~420 MB. Aceitável com 32 GB. **Limitação conhecida:** arquivos muito longos (ex.: 2 h de WAV) ocupariam vários GB; decodificação sob demanda fica para avaliação na F04, quando os stems multiplicam o consumo.
