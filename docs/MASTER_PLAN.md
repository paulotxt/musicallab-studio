# MusicalLab Studio — Master Plan

## Visão

MusicalLab Studio é um aplicativo desktop de estudo e processamento musical que roda inteiramente no computador do usuário. Ele importa uma música, separa voz e instrumentos com IA local, reproduz os stems sincronizados num mixer, altera velocidade e tonalidade de forma independente, detecta BPM, batidas e acordes, oferece metrônomo e count-in, e exporta stems ou mixagens.

## Princípios inegociáveis

1. Funcionalidade real antes de visual. Nenhum botão sem ação, nenhum resultado simulado.
2. Processamento 100% local. Nenhum áudio do usuário sai da máquina; não há telemetria de conteúdo.
3. O arquivo original nunca é modificado. Todo derivado (stems, análises, exportações) é gravado em diretórios do projeto.
4. Funcionalidade ainda não implementada aparece como tal na interface e na documentação.
5. Interface, áudio e IA ficam em motores separados, com contratos documentados (`API_CONTRACTS.md`).
6. Toda fase só é declarada concluída depois que seus critérios de aceitação forem executados e passarem.

## Os três motores

| Motor | Tecnologia | Papel |
|---|---|---|
| Desktop Application | Tauri 2 (Rust) + React/TypeScript | Janela, navegação, telas, ciclo de vida do motor Python, proxy autenticado |
| Audio Engine | Web Audio API (tempo real, no WebView) + FFmpeg/Python (offline) | Reprodução sincronizada, mixer, tempo/pitch em tempo real, decodificação, exportação |
| AI Engine | Python + FastAPI + PyTorch | Separação de stems, BPM, batidas, acordes, tonalidade, hardware, fila de jobs, banco de dados |

Detalhes em `ARCHITECTURE.md`.

## Fases

| Fase | Entrega | Critério de aceitação |
|---|---|---|
| 01 Fundação | Monorepo, Tauri+React, motor Python, SQLite com migrações, comunicação local autenticada, ciclo de vida, logs, UI inicial | App abre, detecta o motor Python, comunica-se com ele e salva dados localmente |
| 02 Importação e player | Importação com validação FFmpeg, biblioteca, player, timeline, waveform | Usuário importa uma música, reproduz e navega pela timeline |
| 03 Separação | Gerenciamento de modelos, Demucs em CUDA/CPU, fila de jobs com progresso real, cache | Uma música real vira stems reproduzíveis e sincronizados |
| 04 Mixer | Canais com volume, mute, solo, pan, master, medidores | Usuário controla instrumentos independentemente durante a reprodução |
| 05 Ferramentas | Time-stretch, pitch-shift, BPM, beat tracking, metrônomo, count-in | Ferramentas produzem resultado real junto com a reprodução |
| 06 Inteligência musical | Acordes, tonalidade, transposição harmônica, estrutura | Informação musical sincronizada com o áudio |
| 07 Distribuição | Python embutido + torch CPU (pacote GPU baixado), FFmpeg LGPL, instalador NSIS, download/verificação de modelos, auditoria de licenças (ADR-021) | Funciona num Windows limpo, sem ambiente de desenvolvimento |

Cronograma e tarefas detalhadas em `DEVELOPMENT_ROADMAP.md`.

## Hardware-alvo inicial (máquina de desenvolvimento)

Windows 11 Pro x64, Intel i5-12400F (6 núcleos/12 threads), 32 GB de RAM, NVIDIA RTX 4060 com 8 GB de VRAM (compute capability 8.9), driver 610.88 (CUDA UMD 13.3). O produto precisa funcionar também só com CPU.

## Riscos principais

| Risco | Impacto | Mitigação |
|---|---|---|
| Licenças GPL/AGPL/NC em dependências de áudio | Bloqueia distribuição comercial | `LICENSE_AUDIT.md`; preferir MIT/BSD/LGPL; decisões registradas antes de integrar |
| Tamanho do instalador (PyTorch CUDA ~3 GB + modelos) | Instalação lenta | Modelos baixados sob demanda com verificação de hash; avaliar runtime CPU-only + pacote CUDA opcional |
| Dessincronização entre stems | Quebra a proposta do produto | Relógio único do `AudioContext`; todas as fontes iniciadas com o mesmo `when` |
| Processo Python órfão | Consumo de recursos e porta presa | Encerramento por EOF do stdin e por monitoramento do PID pai; teste automatizado |
| Caminhos longos desativados no Windows | Falha de build/instalação | Projeto em caminho curto (`D:\dev\musicallab-studio`); dados do app em `%LOCALAPPDATA%\com.musicallab.studio` |
