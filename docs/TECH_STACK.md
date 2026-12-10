# Stack tecnológica

Versões registradas na máquina de desenvolvimento em 2026-12-04. As versões exatas das bibliotecas ficam fixadas em `package-lock.json`, `Cargo.lock` e `engines/ai-engine/requirements.lock`. O lock do Python fixa os builds **CUDA 13.0** do PyTorch (`+cu130`) e já declara o índice `download.pytorch.org/whl/cu130`. Uma variante só-CPU precisará de um lock próprio.

## Ferramentas de desenvolvimento

| Ferramenta | Versão | Observação |
|---|---|---|
| Windows | 11 Pro 22631 x64 | Alvo inicial |
| Node.js | 26.14.0 | npm 11.21.3 |
| Rust | 1.100.1 (stable, msvc) | Instalado via rustup-init oficial |
| MSVC Build Tools | **pendente** | Necessário para linkar o Tauri; instalação pelo usuário |
| Python | 3.12.10 | Venv do projeto em `engines/ai-engine/.venv` |
| WebView2 | 158.0 | Runtime do Tauri |
| FFmpeg (dev) | 8.0.1 essentials (gyan.dev, **GPL**) | Do pacote `static_ffmpeg`; só para desenvolvimento |

## Desktop e UI

| Camada | Escolha | Por quê |
|---|---|---|
| Shell | Tauri 2 | Binário pequeno, WebView do sistema, modelo de permissões por capability |
| UI | React 19 + TypeScript (strict) + Vite | Ecossistema, tipagem rigorosa |
| Estilo | Tailwind CSS 4 + tokens CSS | Tokens em `src/styles/tokens.css` (ver `UI_DESIGN_SYSTEM.md`) |
| Estado | Zustand | Simples, sem boilerplate, fácil de testar |
| Ícones | lucide-react | ISC |
| Waveform | WaveSurfer.js 8.1.1 + plugins Regions e Timeline | Só desenha: picos pré-computados pelo motor Python; o áudio toca no `AudioEngine` (ADR-011) |
| Diálogo de arquivos | tauri-plugin-dialog 2.9 | Só a permissão `dialog:allow-open`; o caminho escolhido é validado pelo motor |
| Áudio tempo real | Web Audio API (`AudioEngine`, F02); metrônomo e count-in agendados no próprio relógio do `AudioContext` (F05, sem Tone.js) | Relógio único do `AudioContext` |
| Time-stretch/pitch tempo real | Signalsmith Stretch 1.3.2 (MIT, WASM em `AudioWorklet`, F05, ADR-018) | Ver `LICENSE_AUDIT.md`; alternativa ao Rubber Band (GPL) |

## Motor Python

| Camada | Escolha |
|---|---|
| API | FastAPI + Uvicorn + Pydantic 2 |
| Banco | SQLite (WAL) + SQLAlchemy 2 + Alembic |
| Sistema | psutil (CPU, RAM, disco, PID pai) |
| IA | PyTorch 2.14.1+cu130, **validado** em 2026-12-04: `cuda_available` e `cuda_functional` verdadeiros na RTX 4060. Demucs 4.0.1 (F03), instalado com `--no-deps` (ver `requirements.lock`) |
| Atenção | torchaudio 2.11.0 não acompanha o torch 2.14.1. O caminho de separação o importa (via openunmix/Demucs) e funcionou na GPU e na CPU nos testes da F03, mas não chama operações do torchaudio diretamente. Reavaliar ao atualizar o torch |
| Análise | NumPy, SciPy; beat-this 1.1.0 para batidas (F05); librosa 0.11.0 (CQT, F06), scikit-learn (agrupamento das seções, F06); núcleo de inferência do lv-chordia copiado (acordes, F06) |
| Áudio offline | FFmpeg via subprocesso com argumentos fixos [F02] |
| Testes | pytest + httpx |
| Empacotamento | CPython 3.12.10 *embeddable* + `site-packages` próprio + torch CPU (ADR-021), gerado por `infrastructure/scripts/build_engine_runtime.py` e levado como recurso do Tauri; instalador NSIS (por usuário, LZMA). PyInstaller não é usado |
| Aceleração GPU | torch 2.14.1+cu130 baixado pelo app como pacote (`torch_cuda`), não vai no instalador (ADR-021) |
| FFmpeg de distribuição | n8.1.4 LGPL shared (FFmpeg-Builds), `infrastructure/scripts/setup-ffmpeg-lgpl.ps1` |

## Por que não Redis/Celery
Um app desktop de usuário único não precisa de broker externo. A fila em SQLite com workers em processo é mais simples, não exige serviço extra e sobrevive a reinícios (ADR-006).
