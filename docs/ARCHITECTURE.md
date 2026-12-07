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
- Em desenvolvimento o Rust executa o Python do venv do projeto por **caminho absoluto** (nunca pelo PATH: nesta máquina `python` pode cair no stub da Microsoft Store). Em produção executa o sidecar PyInstaller.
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

O encerramento forçado usa `taskkill /T` (árvore de processos) com argumentos fixos. O PID informado no handshake é o do interpretador real. Em produção, o sidecar PyInstaller deve usar o modo *onedir*: o *onefile* também cria um processo filho.

### ADR-010 — Sem telemetria
O FastAPI traz ganchos OpenTelemetry opcionais, ativados por variáveis `OTEL_*`. O supervisor remove essas variáveis do ambiente do motor, e o próprio motor também as remove, definindo `OTEL_SDK_DISABLED=true` antes de criar a aplicação. Nenhum componente do produto envia dados para fora da máquina.

### ADR-011 — WaveSurfer só desenha; o AudioEngine é o único player
O WaveSurfer, deixado por conta própria, toca o áudio com o próprio `<audio>`/WebAudioPlayer. Isso criaria um segundo relógio, incompatível com a sincronia de stems da F04. Por isso: (1) o WaveSurfer recebe picos pré-computados e a duração, sem decodificar nada; (2) no lugar do elemento de mídia recebe um `EngineMediaAdapter`, que implementa exatamente a superfície de `HTMLMediaElement` que o `Player` do WaveSurfer 8.1 usa (documentada em `wavesurfer.js/dist/player.js`) e repassa tudo ao `AudioEngine`. O único *cast* (`as unknown as HTMLMediaElement`) fica em `Waveform.tsx`. Risco: mudanças nessa superfície em versões futuras do WaveSurfer; mitigação: versão fixada e teste do adaptador (`AudioEngine.test.ts`). Alternativa descartada: desenhar a forma de onda num canvas próprio (mais código para régua, zoom, regiões e rolagem).

### ADR-012 — Importação por job com cópia verificada
O arquivo do usuário é só lido. O job `import_audio` valida o caminho (absoluto, local, sem UNC/dispositivo, arquivo comum, extensão permitida, 0 < tamanho ≤ 2 GiB), sonda com `ffprobe`, copia para uma área de trabalho `projects/<id>/.staging/<job>/` calculando o SHA-256, relê a cópia e compara o hash, gera a cópia FLAC de reprodução quando o codec não é seguro para o WebView, calcula os picos e só então move os arquivos para o lugar final e grava a `Track` numa única transação. Falha ou cancelamento removem a área de trabalho; áreas órfãs de um crash são apagadas na inicialização. Todo FFmpeg roda com lista fixa de argumentos (sem shell), `-nostdin`, `stdin=DEVNULL` e o protocolo `file:` na entrada, para que um nome de arquivo nunca seja lido como opção ou URL. Excluir um projeto cancela seus jobs, apaga as linhas e depois a pasta `projects/<id>`; o original do usuário nunca é tocado.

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
  infrastructure/              empacotamento, instaladores, manifestos de modelos [F07]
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
