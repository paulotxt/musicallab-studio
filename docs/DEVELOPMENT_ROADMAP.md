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
- Velocidade e tom: **não implementados** (botão desabilitado com "F05").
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
- Studio: só Original / Stems com liga/desliga e solo. Volume e pan por stem, medidores e mixer completo ficam para a F04. A forma de onda principal continua sendo a do original.
- Exportação de stems **não implementada** (F04/F05); os FLAC ficam em `projects/<id>/stems/`.
- Licença dos pesos do Demucs: VERIFICAR antes da distribuição (F07).

## Fase 04 — Mixer ⬜
Canais com volume, pan, mute/solo múltiplos, master, reset, medidores e indicação de clipping.

## Fase 05 — Ferramentas musicais ⬜
Time-stretch e pitch-shift em tempo real (Signalsmith Stretch, após validar licença), BPM e batidas com correção manual, metrônomo no relógio de áudio, count-in.

## Fase 06 — Inteligência musical ⬜
Acordes com timestamps e confiança, tonalidade, transposição de cifras, navegação, exportação de cifras, estrutura.

## Fase 07 — Distribuição ⬜
Sidecar PyInstaller, FFmpeg LGPL, instalador NSIS/MSI, download de modelos, testes em Windows limpo, auditoria final de licenças.
