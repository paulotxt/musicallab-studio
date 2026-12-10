# Ambiente de desenvolvimento (Windows)

## Pré-requisitos

| Ferramenta | Como obter | Observação |
|---|---|---|
| Node.js ≥ 22 | nodejs.org | Testado com 26.14 |
| Python 3.12 x64 | python.org | Não use o alias da Microsoft Store |
| Rust (MSVC) | `rustup-init.exe` de rustup.rs | Testado com 1.100.1 |
| Visual Studio Build Tools 2022 | Workload "Desenvolvimento para desktop com C++" (MSVC + Windows SDK) | Obrigatório para linkar o Tauri. Verifique a licença para uso organizacional |
| WebView2 | Já vem no Windows 11 | |

O projeto deve ficar num caminho curto e sem espaços (ex.: `D:\dev\musicallab-studio`): caminhos longos estão desativados por padrão no Windows.

## Primeira configuração

```powershell
cd D:\dev\musicallab-studio
npm install
```

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv engines\ai-engine\.venv
```

```powershell
engines\ai-engine\.venv\Scripts\python.exe -m pip install --no-deps -r engines\ai-engine\requirements.lock
```

```powershell
engines\ai-engine\.venv\Scripts\python.exe -m pip install -e "engines\ai-engine[dev]" --no-deps
```

FFmpeg de desenvolvimento (copia `ffmpeg.exe`/`ffprobe.exe` para `engines\ai-engine\vendor\ffmpeg\`, fora do git; aceita `-Source <pasta>`):

```powershell
powershell -ExecutionPolicy Bypass -File infrastructure\scripts\setup-ffmpeg-dev.ps1
```

Esse FFmpeg é GPL e serve só para desenvolvimento (ver `LICENSE_AUDIT.md`). O motor também aceita `MLAB_FFMPEG_DIR`.

O `requirements.lock` fixa todas as dependências, inclusive as transitivas; por isso `--no-deps` (o Demucs 4.0.1 declara `lameenc` e outra versão do torchaudio, que não usamos). Os pesos dos modelos **não** são instalados aqui: baixe pela tela Separação do app (ou rode `tests/integration/phase03_acceptance.py`, que baixa os três).

O `requirements.lock` inclui PyTorch com CUDA 13.0. Para instalar só o PyTorch:

```powershell
engines\ai-engine\.venv\Scripts\python.exe -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu130
```

## Rodar

Depois de instalar o Rust, abra um terminal **novo**: o rustup altera o PATH do usuário, e terminais que já estavam abertos não encontram o `cargo`.

```powershell
npm run dev
```

O Tauri abre a janela, inicia o motor Python do venv por caminho absoluto e conecta pela porta informada no handshake.

## Gerar o instalador (Fase 07)

Os passos abaixo, nesta ordem. Os downloads ficam em cache (`build/_downloads`, `vendor/_download-ffmpeg-lgpl`, `vendor/signalsmith`) e são conferidos por tamanho e SHA-256.

0. DLL do stretch para a exportação (ADR-022; precisa do Visual Studio 2022 com C++; baixa as fontes MIT fixadas e gera `engines\ai-engine\vendor\stretch\`). Também é preciso no desenvolvimento, para exportar com velocidade/tom:

```powershell
engines\ai-engine\.venv\Scripts\python.exe infrastructure\scripts\build_stretch.py
```

1. FFmpeg LGPL de distribuição (copia para `engines\ai-engine\vendor\ffmpeg-lgpl\`):

```powershell
powershell -ExecutionPolicy Bypass -File infrastructure\scripts\setup-ffmpeg-lgpl.ps1
```

2. Runtime do motor em `build\engine\` (Python embutido, runtime do Visual C++ copiado da pasta de redistribuíveis do VS 2022 Build Tools, `site-packages` do venv com torch CPU, FFmpeg LGPL, `THIRD_PARTY_NOTICES.txt`; termina com um teste de fumaça):

```powershell
engines\ai-engine\.venv\Scripts\python.exe infrastructure\scripts\build_engine_runtime.py
```

3. Instalador NSIS (o Tauri leva `build\engine\` como recurso `engine\`):

```powershell
cd apps\desktop; npm run tauri:build
```

O instalador sai em `apps\desktop\src-tauri\target\release\bundle\nsis\`. Para testar o motor empacotado sem instalar, rode o app de desenvolvimento com `$env:MLAB_ENGINE_DIR="D:\dev\musicallab-studio\build\engine"`.

## Dados e logs

`%LOCALAPPDATA%\com.musicallab.studio\` contém `db\musicallab.sqlite3`, `logs\engine.log`, `logs\app.log`, `projects\` (cópias das músicas, picos e cópias de reprodução) e `EBWebView\` (cache do WebView2).

## Sem o Build Tools, o Rust não compila

Nem `cargo check` funciona sem o linker MSVC, porque os build scripts das dependências precisam ser linkados. O toolchain GNU autocontido do rustup também não resolve: o `dlltool` dele exige um assembler (`as`) que não vem junto (testado em 2026-12-04). Instale o Build Tools antes de trabalhar em `src-tauri`.
