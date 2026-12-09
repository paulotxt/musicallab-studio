# Auditoria de licenças

Objetivo: permitir distribuição comercial de código fechado. Cada dependência recebe um status:

- **OK** — permissiva (MIT, BSD, ISC, Apache-2.0) ou LGPL usada por ligação dinâmica/processo separado.
- **DEV** — permitida só em desenvolvimento; não entra no instalador.
- **BLOQUEADA** — incompatível com distribuição fechada sem licença comercial.
- **VERIFICAR** — licença precisa de confirmação na fonte antes de integrar.

Esta auditoria é técnica, não jurídica. Antes da Fase 07 ela deve ser revisada por quem responde legalmente pelo produto.

## Desktop e UI

| Componente | Licença | Status |
|---|---|---|
| Tauri 2 | MIT / Apache-2.0 | OK |
| React, Vite, Zustand, Tone.js | MIT | OK |
| Tailwind CSS | MIT | OK |
| lucide-react | ISC | OK |
| WaveSurfer.js 8.1.1 (núcleo + plugins Regions e Timeline) | BSD-3-Clause | OK |
| tauri-plugin-dialog 2.9 / @tauri-apps/plugin-dialog | MIT / Apache-2.0 | OK |
| rfd 0.18 (diálogo nativo, dependência do plugin) | MIT | OK |
| tauri-plugin-fs 2.8 (dependência transitiva do plugin de diálogo; **não** registrado nem com permissões) | MIT / Apache-2.0 | OK |
| signalsmith-stretch 1.3.2 (npm; C++ + WASM empacotados) | MIT | OK — versão fixada; o worklet é servido com uma correção de 2 linhas aplicada na build (ADR-018), permitida pela MIT |
| @types/node 26.6.11 (só tipos, dev) | MIT | OK — não entra no app |

## Motor Python

| Componente | Licença | Status |
|---|---|---|
| FastAPI, Pydantic, Uvicorn, SQLAlchemy, Alembic | MIT / BSD | OK |
| psutil | BSD-3-Clause | OK |
| PyTorch | BSD-3-Clause | OK (as bibliotecas CUDA redistribuídas seguem a EULA da NVIDIA — VERIFICAR termos de redistribuição na F07) |
| NumPy, SciPy | BSD-3-Clause | OK |
| librosa | ISC | OK |
| PyInstaller | GPL-2.0 com exceção de bootloader | OK para empacotar código fechado |

## Áudio

| Componente | Licença | Status | Observação |
|---|---|---|---|
| FFmpeg 8.0.1 do `static_ffmpeg` (gyan.dev essentials) | **GPL-3.0** (`--enable-gpl --enable-version3`, x264, x265, librubberband) | **DEV** | Não pode ir no instalador de um produto fechado. Copiado para `engines/ai-engine/vendor/ffmpeg/` (fora do git) por `infrastructure/scripts/setup-ffmpeg-dev.ps1` |
| FFmpeg build LGPL (sem `--enable-gpl`/`--enable-nonfree`) | LGPL-2.1+ | OK | Necessário para distribuição; executado como processo separado |
| LAME (encoder MP3) | LGPL-2.0 | OK | Dentro do build LGPL do FFmpeg |
| Rubber Band Library | GPL-2.0+ ou licença comercial | **BLOQUEADA** | Só com compra da licença comercial |
| SoundTouch | LGPL-2.1 | OK | Alternativa de qualidade inferior |

## Modelos de IA

| Modelo / biblioteca | Licença | Status | Observação |
|---|---|---|---|
| Demucs / HTDemucs (código) 4.0.1 | MIT | OK | Fixado em 4.0.1 (PyPI), instalado com `--no-deps`; o carregador de pesos do pacote é contornado (ADR-013) |
| einops 0.8.2, julius 0.2.8, openunmix 1.3.0, dora-search 0.1.13, submitit 1.5.4, treetable 0.2.6 | MIT | OK | Dependências que o Demucs importa |
| omegaconf 2.4.0, cloudpickle 3.1.3 | BSD-3-Clause | OK | |
| retrying 1.4.2 | Apache-2.0 | OK | |
| tqdm 4.70.1 | MPL-2.0 e MIT | OK | MPL só exige publicar alterações nos próprios arquivos do tqdm (não alteramos) |
| lameenc (dependência declarada do Demucs) | LGPL | não instalado | Não é usado: os FLAC são gravados pelo FFmpeg |
| Pesos HTDemucs (`htdemucs`, `htdemucs_ft`, `htdemucs_6s`) | MIT (declarada no repositório; não há licença separada para os pesos) | VERIFICAR | Baixados pelo usuário do servidor oficial (não redistribuídos pelo app). Confirmar a licença dos pesos e dos dados de treino antes da F07 |
| BS-RoFormer (código lucidrains) | MIT | OK | |
| Mel-Band RoFormer (código ZFTurbo, copiado em `separation/mel_band_roformer.py`) | MIT (LICENSE do repositório ZFTurbo/Music-Source-Separation-Training; aviso mantido no cabeçalho) | OK | Só inferência; banco mel reimplementado sem librosa (ADR-017) |
| rotary-embedding-torch 0.9.2 | MIT | OK | Dependência da arquitetura RoFormer; só no venv |
| Pesos Mel-Band RoFormer de Kimberley Jensen (`MelBandRoformer.ckpt`, "Voz refinada") | "License: mit" no model card do Hugging Face (KimberleyJSN/melbandroformer); o repositório de código da autora não declara licença | **VERIFICAR** (aprovado pelo usuário em 2026-12-07 para uso local) | Baixados pelo usuário do Hugging Face, não redistribuídos. Antes da F07: confirmar com a autora e conferir os dados de treino |
| Pesos BS-RoFormer (viperx) e MDX23C da comunidade | nenhuma licença declarada nos pesos (TRvlvr/model_repo, releases do ZFTurbo) | **BLOQUEADA** até haver licença | Integrar só modelos com licença explícita |
| MDX-Net (UVR) | pesos com licenças variadas | VERIFICAR | |
| audio-separator (wrapper) | MIT | OK | A licença dos pesos que ele baixa continua valendo |
| madmom (código) | BSD | OK | |
| madmom (modelos de beat/acordes) | CC BY-NC-SA 4.0 | **BLOQUEADA** | Uso não comercial |
| Essentia | AGPL-3.0 | **BLOQUEADA** | |
| Chordino / NNLS Chroma | GPL | **BLOQUEADA** | |
| beat_this 1.1.0 (CPJKU, código) | MIT | OK | Só `beat_this.model` e o pré-processamento; `beat_this.inference` não é importado (o FFmpeg reamostra, sem soxr) |
| Pesos Beat This! `final0` | MIT (declarada no repositório CPJKU/beat_this para código e pesos) | OK, com ressalva | Baixados pelo usuário do servidor da JKU, SHA-256 fixado, não redistribuídos. Parte das músicas de treino tem copyright: rever antes da F07 |

## Decisões pendentes (registradas, não tomadas)

1. **FFmpeg de distribuição:** produzir ou obter um build LGPL para Windows x64 (F07).
2. **Time-stretch de exportação:** Signalsmith Stretch (MIT, já usado em tempo real na F05) versus licença comercial do Rubber Band.
3. **Acordes:** implementação própria (chroma + HMM/Viterbi sobre librosa) versus modelo treinado com licença comercial.
4. **Pesos de separação:** publicar só modelos com licença verificada; manter manifesto com URL, hash SHA-256 e licença de cada peso.
