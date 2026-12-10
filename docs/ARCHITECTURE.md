# Arquitetura

## Visão geral

```
┌──────────────────────── Processo Tauri (Rust) ───────────────────────┐
│  WebView2 (React/TS)                                                 │
│   ├─ UI, stores (Zustand)                                            │
│   ├─ Audio Engine tempo real (Web Audio, AudioContext único)         │
│   └─ invoke("engine_request") ──► comando Rust                       │
│                                    │ adiciona token, valida rota      │
│  EngineSupervisor (Rust) ──────────┼──────────────────────────────┐   │
│   spawn + stdin pipe + handshake   │ HTTP 127.0.0.1:<porta>       │   │
└────────────────────────────────────┼──────────────────────────────┼───┘
                                     ▼                              │
┌──────────────── Processo Python (AI Engine / sidecar) ──────────────┐
│  FastAPI (uvicorn) — só loopback, token Bearer obrigatório          │
│   ├─ api/        rotas e contratos (Pydantic)                       │
│   ├─ db/         SQLAlchemy 2 + Alembic, SQLite (WAL)               │
│   ├─ jobs/       fila local, workers, cancelamento, recuperação     │
│   ├─ hardware/   detecção de CPU/RAM/GPU/CUDA/MPS/disco             │
│   ├─ audio/      decodificação/exportação offline (FFmpeg)  [F02+]  │
│   └─ ai/         separação, BPM, batidas, acordes          [F03+]   │
└─────────────────────────────────────────────────────────────────────┘
```

## Decisões arquiteturais (ADR)

### ADR-001 — Python é o único escritor do banco
O SQLite é aberto apenas pelo motor Python. Rust e React acessam dados exclusivamente pela API. Isso elimina disputa de locks, mantém as migrações num único lugar (Alembic) e deixa a regra de negócio fora da UI.

### ADR-002 — Comunicação local autenticada via proxy Rust
- O Rust gera um token aleatório de 256 bits a cada inicialização e o entrega ao Python pela variável de ambiente `MLAB_SESSION_TOKEN` (nunca por argumento de linha de comando, que aparece na lista de processos).
- O Python escuta somente em `127.0.0.1`, numa porta escolhida pelo sistema (porta 0), e informa a porta real numa linha JSON de handshake no stdout.
- Toda rota exige `Authorization: Bearer <token>`; sem ele a resposta é 401. A comparação é em tempo constante.
- O token nunca chega ao JavaScript. O React chama o comando Tauri `engine_request(method, path, body)`; o Rust valida método (GET/POST/PATCH/DELETE) e caminho (prefixo `/api/v1/`, sem `..`, sem esquema/host) e encaminha. A interface não consegue alcançar outro host nem executar comandos.

### ADR-003 — Áudio não passa pelo proxy
Stems e arquivos importados podem ter centenas de MB. Transferi-los por IPC JSON seria lento. A partir da Fase 02 o WebView lê os arquivos pelo protocolo de assets do Tauri, com escopo restrito a `$APPLOCALDATA/projects/**` (negando `*/.staging/**`) em `tauri.conf.json`. A CSP libera `asset:`/`http://asset.localhost` só em `connect-src` e `media-src`. O proxy carrega apenas JSON. O banco e os logs ficam fora do escopo.

### ADR-004 — Ciclo de vida do motor Python
- Em desenvolvimento o Rust executa o Python do venv do projeto por **caminho absoluto** (nunca pelo PATH: nesta máquina `python` pode cair no stub da Microsoft Store). Em produção executa o Python embutido do instalador (ADR-021).
- O stdin do filho fica num pipe aberto pelo Rust. O Python encerra quando lê EOF — isso acontece quando o Rust fecha o pipe ou quando o processo Rust morre, inclusive por crash.
- Redundância: o Python também monitora o PID pai (`MLAB_PARENT_PID`) e encerra se ele desaparecer.
- No fechamento normal o Rust fecha o stdin, aguarda até 5 s e então força o término.

### ADR-005 — Áudio em tempo real no WebView, áudio offline no Python
A reprodução, o mixer, o metrônomo e o time-stretch em tempo real rodam na Web Audio API, com um único `AudioContext` como relógio de referência. Todas as fontes de um projeto são iniciadas com o mesmo instante `when`, o que garante sincronia amostra a amostra. Processamento pesado (decodificação, separação, análise, renderização de exportação) roda no Python, fora da thread da UI.

### ADR-006 — Fila de jobs local, sem Redis/Celery
Jobs ficam na tabela `processing_jobs`. Um `JobManager` em Python mantém um pool limitado de workers (threads para I/O e um worker exclusivo para GPU), com cancelamento cooperativo. Na inicialização, jobs que estavam em `preparing`/`processing` quando o app caiu são marcados como `failed` com motivo `interrupted`, e podem ser reenviados pelo usuário. Redis/Celery só seriam avaliados com necessidade real (por exemplo, multiprocesso entre máquinas), o que não está no escopo.

### ADR-007 — Detecção de GPU por fonte confiável
A VRAM vem de `nvidia-smi`/NVML ou do PyTorch, nunca do WMI: `Win32_VideoController.AdapterRAM` é um inteiro de 32 bits e informa 4 GB para a RTX 4060 de 8 GB. A disponibilidade de CUDA/MPS é decidida por `torch.cuda.is_available()`/`torch.backends.mps.is_available()` mais uma operação real no dispositivo, não pelo nome da GPU.

### ADR-008 — Dados do usuário fora do diretório de instalação
Banco, logs, projetos, stems e modelos ficam no diretório de dados local do app (`%LOCALAPPDATA%\com.musicallab.studio` no Windows, via `app_local_data_dir`), passado ao Python por `MLAB_DATA_DIR`. Usa-se o diretório local, e não o Roaming, porque stems e modelos ocupam gigabytes e não devem sincronizar com o perfil de rede. O banco guarda caminhos **relativos** a esse diretório, o que permite mover a pasta de dados. Os logs do Rust (`app.log`) e do Python (`engine.log`) ficam juntos em `logs\`.

### ADR-009 — Job Object do Windows como rede de segurança
Descoberto nos testes: o `python.exe` de um venv no Windows é um *launcher* que executa o interpretador real como processo **filho**. Matar só o PID do launcher deixaria o motor órfão. Por isso há três camadas:
1. Fechamento do stdin (o pipe é herdado pelo interpretador real), testado em `test_process_lifecycle.py`. No Windows o watchdog **não** faz `ReadFile` bloqueante: um read síncrono pendente no pipe trava qualquer outra operação sobre o handle de stdin no processo, como a inicialização do runtime C de DLLs (o import do numpy/torch travou) e a herança de handles no `CreateProcess`. O watchdog sonda o pipe com `PeekNamedPipe` a cada 250 ms e detecta `ERROR_BROKEN_PIPE`. Por precaução, todo subprocesso do motor usa `stdin=DEVNULL`. Regressão coberta por `test_hardware_probe_does_not_deadlock_with_stdin_watch`.
2. Monitoramento do PID pai.
3. O processo do app entra, na inicialização, num Job Object com `KILL_ON_JOB_CLOSE`: todo processo filho ou neto herda o job, e o Windows encerra todos se o app morrer. O job permite *breakaway*, para que uma função futura que precise sobreviver ao app possa optar por sair explicitamente.

O encerramento forçado usa `taskkill /T` (árvore de processos) com argumentos fixos. O PID informado no handshake é o do interpretador real. Em produção o processo é o `python.exe` embutido (ADR-021), sem processo intermediário.

### ADR-010 — Sem telemetria
O FastAPI traz ganchos OpenTelemetry opcionais, ativados por variáveis `OTEL_*`. O supervisor remove essas variáveis do ambiente do motor, e o próprio motor também as remove, definindo `OTEL_SDK_DISABLED=true` antes de criar a aplicação. Nenhum componente do produto envia dados para fora da máquina.

### ADR-011 — WaveSurfer só desenha; o AudioEngine é o único player
O WaveSurfer, deixado por conta própria, toca o áudio com o próprio `<audio>`/WebAudioPlayer. Isso criaria um segundo relógio, incompatível com a sincronia de stems da F04. Por isso: (1) o WaveSurfer recebe picos pré-computados e a duração, sem decodificar nada; (2) no lugar do elemento de mídia recebe um `EngineMediaAdapter`, que implementa exatamente a superfície de `HTMLMediaElement` que o `Player` do WaveSurfer 8.1 usa (documentada em `wavesurfer.js/dist/player.js`) e repassa tudo ao `AudioEngine`. O único *cast* (`as unknown as HTMLMediaElement`) fica em `Waveform.tsx`. Risco: mudanças nessa superfície em versões futuras do WaveSurfer; mitigação: versão fixada e teste do adaptador (`AudioEngine.test.ts`). Alternativa descartada: desenhar a forma de onda num canvas próprio (mais código para régua, zoom, regiões e rolagem).

### ADR-012 — Importação por job com cópia verificada
O arquivo do usuário é só lido. O job `import_audio` valida o caminho (absoluto, local, sem UNC/dispositivo, arquivo comum, extensão permitida, 0 < tamanho ≤ 2 GiB), sonda com `ffprobe`, copia para uma área de trabalho `projects/<id>/.staging/<job>/` calculando o SHA-256, relê a cópia e compara o hash, gera a cópia FLAC de reprodução quando o codec não é seguro para o WebView, calcula os picos e só então move os arquivos para o lugar final e grava a `Track` numa única transação. Falha ou cancelamento removem a área de trabalho; áreas órfãs de um crash são apagadas na inicialização. Todo FFmpeg roda com lista fixa de argumentos (sem shell), `-nostdin`, `stdin=DEVNULL` e o protocolo `file:` na entrada, para que um nome de arquivo nunca seja lido como opção ou URL. Excluir um projeto cancela seus jobs, apaga as linhas e depois a pasta `projects/<id>`; o original do usuário nunca é tocado.

### ADR-013 — Modelos: manifesto fixo, download restrito e carga segura
Os pesos não vêm no repositório nem no instalador. O manifesto `engines/ai-engine/musicallab_engine/ai_models/manifest.json` (empacotado com o motor) fixa, para cada modelo, URL, tamanho e **SHA-256 completo** de cada arquivo, licença e stems. Os hashes foram calculados sobre os arquivos baixados do servidor oficial em 2026-12-07 e conferidos contra o prefixo de 8 hex que o próprio Demucs põe no nome (`<assinatura>-<sha256[:8]>.th`). O job `download_model` é o **único acesso à rede** do motor: só HTTPS, só hosts do manifesto (inclusive em redirecionamentos), GET simples sem dados do usuário, confere espaço livre antes, grava em `.part`, recusa conteúdo maior que o fixado, confere tamanho e SHA-256 e só então renomeia; cancelamento ou falha não deixam `.part` (e `.part` órfãos são apagados na inicialização). Pastas: `<data_dir>/models/<família>/`; a linha em `installed_models` guarda um hash combinado dos arquivos.

Carga: o `demucs.states.load_model(caminho)` do Demucs 4.0.1 usa `torch.load` com o padrão antigo (pickle irrestrito), que o torch ≥ 2.6 recusa. O motor confere o SHA-256 (memorizado por caminho/tamanho/mtime) e carrega cada arquivo com `torch.load(weights_only=True)` dentro de `torch.serialization.safe_globals` com uma lista fechada: `HTDemucs`, `HDemucs`, `Fraction`, `numpy.dtype` e classes de dtype, e o `scalar` do numpy (nomes numpy 1 e 2). Nenhum código arbitrário de pickle é executado — teste `test_safe_loader_refuses_arbitrary_code`. O dicionário resultante vai para `states.load_model(pacote)`; `htdemucs_ft` vira um `BagOfModels` com a matriz de pesos do manifesto.

Alternativas descartadas: `weights_only=False` depois do hash (funcionaria, mas executa pickle); fork do Demucs com o carregador corrigido (mais código para manter); baixar pelo `torch.hub` (sem controle de host, de `.part` nem de cancelamento).

### ADR-014 — Separação: fila de GPU, progresso por segmento e cache
O `JobManager` tem duas filas: `default` (importação, download; 2 workers) e `gpu` (1 worker): duas separações nunca disputam a VRAM, e uma separação esperando fica `pending` ("Na fila (aguardando a GPU)"). O job `separate_stems` decodifica o original com o FFmpeg para float32 estéreo a 44,1 kHz, normaliza como o CLI do Demucs e chama `demucs.apply.apply_model(split=True, overlap=0.25, shifts=1)` passando um `pool` próprio. O Demucs envia cada segmento por `pool.submit` e depois lê os resultados em ordem; o `.result()` do nosso pool confere o cancelamento e informa o progresso ("segmento i de N", N = segmentos × modelos do bag × shifts). Assim a soma com sobreposição e janelas triangulares é exatamente a do Demucs (teste compara com `apply_model` sem pool: diferença < 1e-5), e o cancelamento acontece entre segmentos. Falta de VRAM (`torch.OutOfMemoryError`) refaz na CPU. Depois do modelo, a VRAM é liberada (modelo volta à CPU e `empty_cache`); um modelo fica em cache na RAM para a próxima separação.

Saída: um FLAC 24 bits por stem em `projects/<id>/stems/<separação>/<stem>.flac`, na taxa do original (reamostrado pelo FFmpeg e cortado/preenchido para o número exato de amostras quando o original não é 44,1 kHz), mais picos. Se algum stem passaria de 0,999, todos recebem o mesmo ganho e `separations.output_gain` guarda o valor; a reprodução multiplica por `1/output_gain`, de modo que a soma dos stems continua igual ao original. Tudo é gravado numa transação no fim; falha ou cancelamento removem a área de trabalho.

Cache: `cache_key` = SHA-256 de (SHA-256 do original, modelo, versão, hash dos pesos, parâmetros, versão do Demucs, versão do código de separação, formato de saída). O mesmo pedido no mesmo projeto responde na hora com a separação existente (sem job); em outro projeto com o mesmo arquivo, o job copia os stems em vez de rodar o modelo (`device = "cache"`). Limite: 30 min de música por separação (memória: ~60 MB por minuto por stem em float32).

### ADR-015 — Mixer: ganho em dB separado da compensação, medidores fora do estado
Cada camada do `AudioEngine` tem `GainNode → StereoPannerNode → master`, mais um medidor L/R (splitter + 2 `AnalyserNode`) depois do pan; o master tem o seu. O usuário controla um fader em dB **relativo ao original**. A compensação anti-clipping (`1/output_gain`, ADR-014) é aplicada à parte, numa função pura (`features/mixer/mix.ts`): 0 dB em todos os canais soma de volta a música, e o valor salvo não depende do arquivo de stem. Mudo e solo seguem a regra de console: solo-in-place com vários solos, mudo vence o solo. Toda mudança é rampa de `AudioParam`; o mixer nunca para nem recria fontes (a sincronia da F03 não muda).

Os medidores são lidos num laço de `requestAnimationFrame` que pinta canvases direto. Os valores não passam pelo Zustand, para o React não renderizar 60 vezes por segundo. O indicador de clipping fica aceso até ser limpo: um pisca de um quadro não seria visto. O master do mixer é o volume do app, o mesmo da barra de transporte, para não haver dois controles disputando o mesmo ganho.

O estado de cada canal fica na linha do stem em `tracks` (some junto com a separação, por cascata). As edições são agrupadas por 300 ms e enviadas na hora ao fechar ou trocar de projeto. Descartado: tabela própria de mixer (mais uma junção, sem ganho enquanto há um mix por separação) e salvar no `localStorage` (os dados do projeto ficariam fora do banco).

### ADR-016 — Migrações com chaves estrangeiras desligadas
O SQLite não altera colunas no lugar: o modo batch do Alembic recria a tabela (cria a nova, copia, apaga a antiga, renomeia). Com `foreign_keys=ON`, apagar a tabela antiga executa o `ON DELETE CASCADE` de quem a referencia. Recriar `tracks` apagaria todas as separações (`source_track_id`) e, por elas, todos os stems. A primeira versão da migração 0004 fez exatamente isso numa **cópia** do banco real (95 → 19 faixas, 16 → 0 separações) antes de chegar ao banco de verdade.

Desde então, `upgrade_to_head` desliga as chaves estrangeiras na conexão antes da transação de migração (o `PRAGMA` só vale fora de transação), roda as migrações, confere tudo com `PRAGMA foreign_key_check` antes do commit (violação aborta sem gravar) e religa as chaves. As migrações também evitam reconstruir tabelas quando um `ALTER TABLE ADD COLUMN` basta (a 0004 usa só isso). Testes: dados de uma separação sobrevivem à 0004 e a uma reconstrução forçada de `tracks`. Regra: toda migração nova é testada numa cópia do banco real antes de rodar no app.

### ADR-017 — "Voz refinada": voz de um modelo especialista, resto do HT Demucs, soma exata
Pedido do usuário: voz mais limpa que a do HT Demucs. Escolha do usuário entre as opções com licença verificada nas fontes primárias: **Mel-Band RoFormer de Kimberley Jensen**. SDR de voz 10,98 contra 8,38 do `htdemucs_ft` (tabela do ZFTurbo, Multisong). Pesos marcados "License: mit" no model card do Hugging Face. O repositório de código da autora não declara licença (registrado em LICENSE_AUDIT).

Pipeline `vocals_refined`:
- `voz = RoFormer(mix)` em trechos de 8 s, passo de 4 s e fade de 0,8 s, igual ao `demix` do ZFTurbo; float16 automático na GPU.
- `instrumental = mix − voz`.
- HT Demucs separa o instrumental em bateria, baixo, outros e voz residual.
- **`outros = instrumental − bateria − baixo`**. O que o Demucs ainda chamaria de voz no instrumental vai para "outros", e a soma dos 4 stems é o original por construção.

Na GPU, um modelo de cada vez: o RoFormer volta para a CPU antes de o Demucs rodar. Falta de VRAM em qualquer etapa refaz tudo na CPU.

Manifesto:
- Um arquivo pode morar na pasta de outra família (`"family": "demucs"`). O `htdemucs` já instalado é reaproveitado: o download baixa só o RoFormer, e remover um modelo não apaga um arquivo que outro modelo instalado usa.
- Hosts permitidos aceitam sufixo (`.hf.co`), porque o Hugging Face redireciona para CDNs regionais (`us.aws.cdn.hf.co`). O SHA-256 completo continua obrigatório.
- O checkpoint é um state dict puro: `torch.load(weights_only=True)` e `load_state_dict(strict=True)`.

Código:
- A arquitetura foi copiada do ZFTurbo (MIT, com o aviso no cabeçalho) só com a inferência.
- O banco de filtros mel do librosa foi reimplementado em NumPy, para não trazer o librosa e suas dependências.
- O carregamento estrito confere a divisão em bandas: qualquer banda com outro número de bins muda a forma dos pesos.
- Dependência nova: `rotary-embedding-torch` 0.9.2 (MIT), só no venv.

Descartados:
- BS-RoFormer viperx: nenhuma licença declarada nos pesos.
- MDX23C: os pesos não declaram licença.
- `htdemucs_ft` como fonte da voz: licença clara, mas ganho pequeno.

### ADR-018 — Velocidade e tom em tempo real: dois caminhos, Signalsmith só quando preciso
Escolha do usuário: **Signalsmith Stretch 1.3.2** (npm, MIT), em `AudioWorklet`. A CSP ganhou só `'wasm-unsafe-eval'` em `script-src`. O worklet é servido como arquivo do próprio app (`/signalsmith-stretch.worklet.js`), sem `blob:` nem `data:`.

Dois caminhos no `AudioEngine`:
- **Direto** (1,00× e 0 st): saída idêntica ao PCM, bit a bit. Na F05 eram `AudioBufferSourceNode`; desde a ADR-019 é o worklet `mlab-pcm-player`.
- **Stretch** (qualquer outro valor): um único nó Signalsmith com 14 canais (até 7 camadas estéreo). Rota: nó → ganho do caminho → splitter(14) → um `ChannelMerger(2)` por camada → `layer.gain`. Mixer, medidores e pan continuam iguais.
- Cada camada tem um `GainNode` "direto" que escolhe o caminho. A troca é agendada `latência + 30 ms` à frente, com crossfade de potência constante de 20 ms. A âncora do transporte muda no mesmo instante de relógio.

Alimentação do nó (`StretchWindow`):
- Blocos de 10 s, `addBuffers` com transferência.
- Base = posição − 0,25 s; primeira carga de 12 s × velocidade.
- O reabastecimento vem do callback de tempo do próprio worklet (`setUpdateInterval(0.25)`), não do `requestAnimationFrame`: até 30 s × velocidade à frente, descarta o que ficou mais de 5 s para trás.
- Em loop, a região inteira fica no nó.

Fatos da biblioteca que moldaram o código (medidos):
- `schedule` com `output` compensa a latência (0,12 s). Erro medido: 0–3 ms, sem atraso constante.
- Cada `schedule` apaga as mudanças pendentes a partir de `currentTime`. Só cabe uma mudança futura: o motor sempre passa `input` explícito, e uma mudança nova substitui a pendente no mesmo `anchorClock`.
- O nó não pode ser liberado (`process()` sempre devolve `true`). Parado, ele custa ~3 % de um núcleo. Por isso há um nó por `AudioContext`, criado só na primeira mudança de velocidade ou tom.
- Ele precisa de `numberOfInputs: 1`: com 0 entradas, o `process()` lança erro enquanto está inativo.
- **Bug da 1.3.2:** com mais de um buffer na fila, o `process()` publicado lança `RangeError` e o nó morre. Um plugin do Vite (`signalsmithWorklet.ts`) corrige duas linhas do laço de leitura ao servir e ao gerar o worklet. A build falha se o trecho não for encontrado exatamente uma vez, então uma versão nova do pacote não passa sem revisão.
- `onprocessorerror` volta ao caminho direto na posição atual, zera velocidade e tom e mostra o erro no controle.

Metrônomo e count-in (`src/audio/metronome.ts`):
- Cliques são `AudioBufferSourceNode` em instantes exatos do relógio de áudio, calculados da âncora do transporte. Eles seguem velocidade, loop e seek.
- Um `setInterval` de 100 ms só acorda o agendador. Ele planeja 1,5 s à frente, mais que o atraso de 1 s dos timers numa janela oculta.
- Os eventos `anchor`, `pause`, `ended` e `load` do motor cancelam os cliques ainda não ouvidos e replanejam.
- Os cliques vão para o master, sem passar pelo nó de stretch: o tom do clique não muda.
- Count-in: intervalo mediano local das batidas ÷ velocidade. A reprodução é agendada (`play({ at })`) para o primeiro tempo da música cair uma batida depois do último clique.

Batidas: Beat This! `final0` (CPJKU, MIT), na fila de GPU, com cache por hash do original. O resultado fica em `analyses` (`analysis_type = "beats"`). Correções na UI (½×, 2×, ±10 ms, "1º tempo aqui", compasso, tap) mandam a grade inteira. O motor valida (`grid.validate`) e recalcula o BPM. "Restaurar" volta ao detectado.

Descartados:
- Rubber Band: GPL ou licença comercial.
- SoundTouch em WASM: qualidade inferior no tom.
- Um nó de stretch por camada: 7 nós parados custariam ~20 % de um núcleo para sempre.
- Agendar cliques por `requestAnimationFrame`: para quando a janela fica oculta.

A **decodificação sob demanda** foi uma etapa separada, por decisão do usuário: ver ADR-019.

### ADR-019 — Decodificação sob demanda: cache PCM no disco, blocos por Range, player em worklet
Problema: até a F05 o WebView decodificava cada camada inteira (≈ 23 MB por minuto por camada). Uma música de 30 min com 6 stems passava de 4,4 GB.

Decisões do usuário: cache em **float 32 bits** (bit a bit igual ao que se ouve) e limite de **2 GB** para o cache dos projetos que não estão abertos.

Cache no motor (`audio/pcm_cache.py`):
- Rota `POST /projects/{id}/playback` com a taxa do `AudioContext` e os `track_ids` (API_CONTRACTS).
- O motor decodifica a fonte de cada faixa (`relative_path`, a mesma que a separação lê) com FFmpeg para `f32le` estéreo intercalado na taxa pedida. O arquivo é `projects/<id>/cache/pcm/<track>@<taxa>.v1.f32`, sem cabeçalho: quadros = tamanho ÷ 8.
- Escrita em `.part` e `os.replace`, com trava por caminho: pedidos simultâneos decodificam uma vez só. Até 4 camadas em paralelo.
- Arquivo existente: só atualiza o `mtime` (uso recente).
- Depois de cada preparo, os arquivos de **outros** projetos acima de 2 GB são apagados do menos usado ao mais usado. O projeto aberto nunca perde cache. Apagar uma separação apaga o cache dos seus stems; apagar o projeto apaga tudo.
- Validações: taxa 8000–192000, faixas do próprio projeto (404), fonte dentro de `projects_dir`, corpo com campos extras recusado (422).

Leitura no WebView (`pcmSource.ts`):
- `asset:` do Tauri com `Range`. Respostas 206 de no máximo 1.024.000 bytes, por isso um bloco tem 128.000 quadros (2,67 s a 48 kHz). Resposta que não seja 206 é erro.
- Respostas curtas são continuadas; depois do fim, zeros. Os stems têm 1 quadro a mais que o original.

Caminho direto (`pcmPlayer.worklet.ts`, `pcmPlayerCore.ts`):
- Um `AudioWorkletNode` `mlab-pcm-player` com 14 saídas discretas (7 camadas estéreo), carregado como arquivo do próprio app (`?worker&url`): sem mudança na CSP.
- Blocos indexados pelo quadro da música. `play` e `stop` são eventos com quadro de saída exato: o início cai no quadro pedido, o wrap do loop é exato, e um início atrasado mantém o mapeamento quadro de saída → quadro da música.
- Bloco ausente toca silêncio e conta `underruns`, sem perder a sincronia.
- O worklet manda a posição 8 vezes por segundo. Os reabastecimentos e o fim da música saem dessas mensagens.
- `BlockFeeder` mantém só os blocos de 3 s atrás até 20 s à frente (no loop, a janela segue para o início do loop; loop curto fica inteiro). No máximo 3 leituras ao mesmo tempo. O bloco onde a reprodução começa é lido sozinho, com o disco todo para ele.

Caminho stretch: o `StretchWindow` lê os mesmos arquivos de forma assíncrona. Leituras em paralelo, anexadas em ordem; um contador de geração descarta leituras velhas. Primeira carga de 2 s × velocidade (aguardada), depois 12 s × velocidade em segundo plano.

Transporte (`AudioEngine`):
- A âncora é marcada na hora, em `agora + avanço` (direto 20 ms; stretch latência + 30 ms). O motor espera o primeiro bloco; se ele chegou tarde, a âncora passa a ser o instante da chegada.
- Um contador de operações cancela passos assíncronos velhos (seek sobre seek).
- Parado, o motor já busca os blocos em volta da posição.
- Cada caminho libera seus blocos quando o outro se firma.

Medido ("Laços" com 4 stems; música de 29 min com 6 stems): PCM na memória 39 MB contra 457 MB (F04); 27–65 MB contra 4.476 MB; seek de 20–28 ms dentro da janela e 60–81 ms lendo do disco; processo de renderização do WebView2 com 247–372 MB. Saída bit a bit igual ao arquivo também depois do quadro 2^24 e no wrap de um loop que termina no último quadro.

Descartados:
- Decodificar no WebView com `decodeAudioData` por trechos: MP3/AAC não decodificam em pedaços arbitrários sem atraso e emendas.
- Cache em int16: perde a identidade bit a bit com o que a F04 tocava e com os stems em float.
- Um servidor HTTP próprio para o PCM: o `asset:` com `Range` já existe, com escopo limitado a `$APPLOCALDATA/projects/**`.
- `AudioBufferSourceNode` por bloco: emendas dependem do agendamento no thread principal.

Limitação: com velocidade ≠ 1 e loop, o nó de stretch guarda a região inteira do loop (memória limitada pelo tamanho do loop, não da música).

### ADR-020 — Acordes com lv-chordia, tonalidade pelos acordes, estrutura por novidade
Problema: a F06 pede acordes com tempo e confiança, tonalidade, transposição, navegação, exportação de cifra e estrutura, tudo local. Os caminhos prontos com bom resultado estavam bloqueados por licença (madmom: modelos CC BY-NC-SA; Chordino: GPL; Essentia: AGPL).

Decisões do usuário (2026-12-09): motor **lv-chordia**; exportação **texto por compasso (.txt)** com tom e BPM no cabeçalho; nomes que **seguem o tom da reprodução + um ajuste só da cifra** (capotraste).

Acordes (`analysis/chords_backend.py`, `analysis/lv_chordia/`):
- lv-chordia (ISMIR 2019, Jiang et al.; código MIT, Music X Lab): conjunto de 5 redes ChordNet (CNN + BiLSTM, 6 saídas: tríade, baixo, 7ª, 9ª, 11ª, 13ª), probabilidades em média, Viterbi sobre o vocabulário "submission" (~170 acordes, com inversões).
- Só o núcleo de inferência foi copiado (rede, álgebra de acordes, decodificador), com a licença. Não usamos o pacote: ele traz o framework `mir` (cache em pickle, subprocessos, download por URL, `torch.load` sem `weights_only`).
- Entrada: FFmpeg → 22 050 Hz mono → `librosa.hybrid_cqt` (F#0, 36 bins por oitava, 288 bins, hop 512 ≈ 43 quadros/s). Confere com o resultado de referência do repositório (`yellow.wav`): 11 segmentos idênticos em CPU e GPU; pela decodificação do FFmpeg, 100 % dos quadros iguais.
- Pesos: 5 arquivos de 5,7 MB do próprio repositório no GitHub, por URL com commit fixo (`raw.githubusercontent.com`, host novo na lista do manifesto), tamanho e SHA-256 fixados, `torch.load(weights_only=True)`, `strict=True`.
- Confiança por segmento: média, nos quadros do segmento, da probabilidade a posteriori do acorde escolhido entre todos os do vocabulário.
- GPU: a rede inteira de uma vez (o InstanceNorm usa a música toda; cortar em trechos mudaria o resultado). Em músicas de ~30 min o cuDNN recusa o LSTM (`CUDNN_STATUS_NOT_SUPPORTED`): as convoluções ficam na GPU e o LSTM roda na CPU, mesma conta. Falta de VRAM refaz tudo na CPU.
- Medido (RTX 4060): "Laços" (4:09) em 4 s, pico de 528 MB de VRAM; 29 min em 17 s, pico de 3,5 GB.

Tonalidade (`analysis/harmony.py`): perfis de Krumhansl-Kessler correlacionados com um histograma de classes de altura feito dos **acordes detectados** (notas do acorde ponderadas pela duração, baixo contado mais uma vez), não do croma bruto: o modelo de acordes já separou harmonia de melodia e bateria.
- Regiões de tom: a mesma correlação numa janela de 24 s a cada 1 s, suavizada por Viterbi entre as 24 tonalidades com custo fixo de troca; regiões de menos de 12 s são absorvidas.
- A fronteira de uma modulação vai para a troca de acorde que deixa mais tempo de acordes diatônicos de cada lado; em empate (acordes pivô), a mais tardia: a nova tonalidade começa no primeiro acorde que só cabe nela.
- Tom global = o que ocupa mais tempo. A média da música inteira daria uma terceira tonalidade "entre" as duas ("Laços", Dó → Ré, dava Sol).
- Confiança = quanto a correlação do tom escolhido supera a segunda colocada.

Estrutura (`analysis/structure.py`): fronteiras por novidade de Foote (kernel em tabuleiro sobre a autossimilaridade de croma empilhado e timbre) em blocos de 0,37 s; picos a ≥ 8 s, compensados pelo atraso do empilhamento e levados à troca de acorde próxima (≤ 2,5 s) que mais separa os acordes de antes e de depois. Letras por agrupamento hierárquico dos histogramas de acordes de cada trecho: letras iguais = mesmo material harmônico. Sem nomes como "refrão": não dá para inferir com segurança.
- Descartado: segmentação espectral pelo laplaciano (McFee & Ellis, galeria do librosa). Em "Laços" só isolou introdução e final; o corpo da música virou uma seção só.

Job, cache e API: `analyze_chords` na fila de GPU, chave de cache = SHA-256 do original + modelo + pesos + parâmetros + versão do código; resultado em `analyses` (`analysis_type = "chords"`) com acordes, tom, regiões, seções. Mesma música em outro projeto: cópia. Rotas `GET/POST /projects/{id}/chords` (API_CONTRACTS).

Interface: faixa de seções e acordes sob a faixa de batidas (mesmo eixo da forma de onda; clique num acorde vai até ele, numa seção a seleciona); painel "Harmonia" com tom e regiões, acorde atual e próximo, navegação (`,` `.` acordes; `<` `>` partes), "Repetir esta parte", nomes transpostos e grafados pelo tom (sustenidos em tons de sustenido, bemóis em tons de bemol; Dó/Lá menor com bemóis), cifra brasileira (C7M, Bm7(b5), B°, G/B).

Exportação: o texto é montado no WebView (`chordChart.ts`, o mesmo código de nomes da tela) com os compassos da grade de batidas em uso (tempos fortes, inclusive corrigidos), 4 compassos por linha, seções e mudanças de tom abrindo linhas. O comando Rust `save_text_file` abre o diálogo nativo **Salvar** e grava UTF-8 com BOM: o WebView manda só um nome sugerido e o texto, nunca um caminho; extensão forçada para `.txt`, até 2 MB. Nenhum plugin de sistema de arquivos foi liberado.

Limitações: acordes e estrutura são estimativas (a UI esmaece acordes com confiança < 50 % e pede conferência de ouvido); a exportação exige a grade de batidas; os pesos do lv-chordia não têm licença própria (LICENSE_AUDIT).

### ADR-021 — Distribuição: Python embutido, torch CPU no instalador, aceleração GPU baixada
Problema: a F07 pede um instalador que funcione num Windows limpo, sem ambiente de desenvolvimento. O ambiente de desenvolvimento tem 3,3 GB (1,7 GB comprimidos), quase todo do PyTorch CUDA (2,9 GB). O NSIS do Tauri não passa de ~2 GB (mmap de 32 bits, tauri#7372). A EULA do CUDA só permite redistribuir uma lista de bibliotecas "para uso em sistemas com GPU NVIDIA", e o wheel cu130 traz bibliotecas fora dessa lista.

Decisões do usuário (2026-12-09): **CPU no instalador + pacote GPU baixado**; FFmpeg **LGPL shared** (FFmpeg-Builds, build datado com SHA-256); teste limpo no **Windows Sandbox**; **sem assinatura** por enquanto (o SmartScreen avisa).

Motor empacotado (`infrastructure/scripts/build_engine_runtime.py` → `build/engine/`, recurso `engine/` do Tauri):
- `python/`: CPython 3.12.10 *embeddable* oficial (python.org, SHA-256 do bundle sigstore). `python312._pth` fixa `sys.path` em `python312.zip`, `.`, `..\app`, `..\site-packages`, sem `import site`. Executado com `-I -m musicallab_engine` (isolado: ignora `PYTHON*` e o site do usuário).
- `site-packages/`: cópia do venv sem torch/torchaudio CUDA, ferramentas de teste e o pacote editável; torch 2.14.1+cpu e torchaudio 2.11.0+cpu instalados dos wheels oficiais (download.pytorch.org, tamanho e SHA-256 fixados) com `pip --target --no-deps --no-index`. Cabeçalhos C++, CMake e `.lib` do torch saem (só servem para compilar extensões). `compileall` com o próprio Python embutido.
- Runtime do Visual C++ *app-local* em `python/` (decisão do usuário, 2026-12-09): torch, torchaudio, numba e scikit-learn importam `msvcp140.dll`, `vcruntime140_threads.dll`, `msvcp140_atomic_wait.dll` e `vcomp140.dll`, que um Windows limpo não tem. As DLLs vêm da pasta de redistribuíveis do VS 2022 (14.44, "Distributable Code"). A pasta do `python.exe` vem antes do System32 na busca de DLLs; o teste de fumaça falha se alguma delas for carregada de fora do runtime. Achado numa varredura das importações de todos os PE do runtime antes do teste limpo.
- `ffmpeg/`: build LGPLv3 shared (`ffmpeg.exe`, `ffprobe.exe`, DLLs, LICENSE e BUILD com URL e hash). Sem libgsm, libspeex e avisynth, que o app não usa.
- `THIRD_PARTY_NOTICES.txt`: cada componente, sua licença e os textos completos.
- Teste de fumaça no fim do build: importa torch, librosa, demucs, beat_this e o servidor com o Python embutido; exige torch CPU e nenhum caminho fora do runtime.
- Rust: em release, `resource_dir/engine` (confere `python.exe`, `app/musicallab_engine` e `ffmpeg.exe`). Em debug, `MLAB_ENGINE_DIR` aponta para um runtime empacotado (para testar sem instalar). Variáveis passadas: `MLAB_ENGINE_PACKAGED=1`, `MLAB_FFMPEG_DIR`.

Pacote de aceleração GPU (`runtime_pack.py`, item `torch_cuda` do manifesto, tipo `runtime`):
- Baixado pelo mesmo downloader verificado dos modelos: wheels oficiais torch 2.14.1+cu130 (1,99 GB) e torchaudio 2.11.0+cu130, `download.pytorch.org`, tamanho e SHA-256 fixados. O app não redistribui DLLs da NVIDIA: o usuário baixa do servidor oficial, como um modelo.
- Instalação: extração para `runtime/torch_cuda-<versão>.tmp` (nomes conferidos contra *zip-slip*; caminhos no formato `\\?\` porque as licenças dentro do wheel passam de 260 caracteres), `READY.json` com o hash, renomeação atômica, wheels apagados. Falha não deixa pasta.
- Ativação no início do motor (antes de importar torch), só no modo empacotado: pasta pronta + driver com CUDA ≥ 13.0 (`cuDriverGetVersion` do `nvcuda.dll` de System32, por caminho absoluto) → a pasta vai para o início de `sys.path`. Sem driver ou driver antigo: segue o torch CPU. Vale depois de reiniciar o motor (botão no cartão).
- A rota `/models` diz se o pacote está disponível, o motivo quando não está (sem NVIDIA, driver antigo, motor de desenvolvimento) e se está ativo. Remover em uso marca a pasta, apagada na próxima partida.
- Medido nesta máquina (RTX 4060, driver 610.88, CUDA 13.3): download + instalação em ~60 s; depois do reinício, `2.14.1+cu130`, dispositivo `cuda`; batidas, acordes e separação na GPU.

Downloads e certificados: um Windows recém-instalado baixa as raízes de certificado sob demanda, quando o CryptoAPI monta uma cadeia; o OpenSSL do Python nunca dispara isso. No teste limpo (Windows Sandbox) o download do Beat This! e do lv-chordia falhou com `CERTIFICATE_VERIFY_FAILED`. O downloader verifica contra o repositório do Windows **e** o pacote `certifi` (Mozilla), já embutido; a verificação continua obrigatória (`downloader.tls_context`).

Limitações: instalador não assinado (aviso do SmartScreen); pasta de instalação com caminho longo (> ~120 caracteres) pode passar do limite de 260 em arquivos de licença do torch; só Windows x64; sem atualização automática.

### ADR-022 — Exportação de áudio: render offline com o mesmo Signalsmith da reprodução
Problema: exportar a mixagem e os stems com a velocidade e o tom que o usuário ouve. A reprodução usa o Signalsmith Stretch 1.3.2 em WASM dentro de um AudioWorklet (ADR-018); o motor Python não roda WASM, e o `python-stretch` do PyPI traz uma versão 42 commits mais velha (`ffa45981`) e processa a música inteira na memória.

Decisões do usuário (2026-12-10): exportar **mixagem e stems**; velocidade e tom entram **"igual ao que se ouve"**; formatos **WAV, FLAC, MP3 e AAC/M4A**.

Decisões de implementação:
- **DLL nativa do mesmo código** (`engines/ai-engine/native/mlab_stretch.cpp`, construída por `infrastructure/scripts/build_stretch.py`): Signalsmith Stretch no commit `222093b4` (o mesmo do pacote npm 1.3.2) e signalsmith-linear 0.1.2, ambos MIT, baixados com tamanho e SHA-256 fixados; MSVC `/O2 /fp:precise /MT` (sem dependência do runtime do VC++: só importa `KERNEL32.dll`). `/fp:fast` divergia muito mais do WASM.
- A API C reproduz o laço do worklet em modo buffer bloco a bloco: blocos de 128 quadros; `outputTime = t + outLat/sr`, `inputTime = início + outputTime × rate + inLat/sr`, fim da janela `floor(inputTime × sr + 0,5)` (o `Math.round` do JS); janela de `inLat + outLat` quadros, `seek(janela, rate)`, `process(0, 128)`; a cada bloco `setTransposeSemitones(st, 8000/sr)`, `setFormantSemitones(0, false)`, `setFormantBase(0)`.
- **Mesmo leiaute de canais**: sempre 14 canais (7 camadas estéreo: original + stems), porque a detecção de picos do Signalsmith soma a energia de todos os canais. O worklet lê o canal c do array `c % arrays` (o app enfileira 2 arrays por camada), então com 5 camadas os canais 10–13 repetem original e 1º stem; a exportação preenche igual (`read_window`).
- Ganho e pan depois do stretch, com o algoritmo do `StereoPannerNode` (entrada estéreo) e os ganhos que o `AudioEngine` aplica de fato (`layerLevel`, `layerPan`: fader, mudo, solo, modo de escuta). O volume geral (de audição) não entra. Stems saem no nível do arquivo do stem, sem fader/pan, mas com velocidade/tom.
- Render na taxa do `AudioContext` a partir do cache PCM (ADR-019), mapeado em memória e processado em blocos de 1024 × 128 quadros; o FFmpeg converte para a taxa original da música e codifica (WAV 16/24, FLAC 16/24 com dither triangular em 16 bits, MP3 320k até 48 kHz, AAC 256k em M4A). Em 1,00× / 0 st não há stretch: cópia direta do cache.
- Job na fila `export` (1 trabalhador), cancelável; arquivos em `projects/<id>/exports/<job>/` com `export.json` (formato, taxa, pico e amostras acima de 0 dBFS por arquivo); só a exportação mais recente de cada projeto fica guardada. "Salvar como…" / "Salvar na pasta…" copia pelo comando Tauri `save_export_files`, que só aceita arquivos de áudio em `projects/<id>/exports/<job>/`.

Medido: nativo × WASM (mesmas entradas, `tests/integration/stretch_parity.py`) com SNR de forma de onda de 88–90 dB sem mudança de tom; com tom a fase deriva (seno/cosseno da libm diferem), SNR de magnitude ≥ 46 dB (+12 st) e ≥ 58 dB nos casos comuns. Nos stems reais da música de aceitação a +2 st a diferença de espectro médio por banda foi 0,00 dB. No app, o arquivo exportado a 1,00× é a saída do master gravada (resíduo −114 dB, quantização de 24 bits); a 0,75×/+2 st o espectro de longo prazo difere 0,14 dB da reprodução, o mesmo que a reprodução difere dela mesma começando de outro ponto (0,13 dB).

Limitações: a reprodução e a exportação não são idênticas amostra a amostra com stretch (a grade de 128 quadros cai em pontos diferentes conforme onde o Play começou); AAC tem patentes (ver `LICENSE_AUDIT.md`); só a última exportação fica no projeto.

## Estrutura de diretórios

```
musicallab-studio/
  apps/desktop/                React + Vite + Tailwind (UI)
    src/app/                   shell, rotas, layout
    src/components/common/     componentes reutilizáveis
    src/features/<feature>/    telas por domínio (dashboard, library, settings…)
    src/services/              cliente da API (via Tauri)
    src/stores/                Zustand
    src/types/                 tipos da UI
    src/styles/                tokens e CSS global
    src-tauri/                 Rust: supervisor do motor, proxy, capabilities
  engines/ai-engine/           motor Python (pacote musicallab_engine)
  packages/shared-types/       tipos TS dos contratos da API
  infrastructure/              scripts de desenvolvimento e de empacotamento (FFmpeg LGPL, runtime do motor)
  tests/                       testes de integração entre motores
  docs/                        esta documentação
```

Diretórios de fases futuras (por exemplo `engines/audio-engine`, `packages/ui-components`) são criados quando receberem código real, para não manter pastas vazias.

## Fluxo de inicialização

1. Tauri inicia, entra no Job Object (ADR-009), resolve o diretório de dados e cria `logs/`.
2. `EngineSupervisor` gera o token, executa o Python com `MLAB_SESSION_TOKEN`, `MLAB_DATA_DIR`, `MLAB_PARENT_PID`.
3. Python configura logs, aplica migrações Alembic, recupera jobs interrompidos, abre o socket em `127.0.0.1:0` e imprime `{"event":"ready","port":…,"pid":…,"version":…}`.
4. Rust lê o handshake (timeout de 30 s), guarda a porta e marca o motor como `ready`.
5. A UI consulta `engine_status` e passa a chamar a API por `engine_request`.
