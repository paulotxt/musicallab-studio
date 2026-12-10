# Auditoria de licenças

Objetivo: permitir distribuição comercial de código fechado. Cada dependência recebe um status:

- **OK** — permissiva (MIT, BSD, ISC, Apache-2.0) ou LGPL usada por ligação dinâmica/processo separado.
- **DEV** — permitida só em desenvolvimento; não entra no instalador.
- **BLOQUEADA** — incompatível com distribuição fechada sem licença comercial.
- **VERIFICAR** — licença precisa de confirmação na fonte antes de integrar.

Esta auditoria é técnica, não jurídica. Antes de distribuir o instalador ela deve ser revisada por quem responde legalmente pelo produto.

**Fechamento da F07 (2026-12-09):** o instalador leva só componentes OK ou OK com ressalva, mais a Intel OpenMP (VERIFICAR). Pesos de IA e o pacote GPU não vão no instalador: o usuário baixa de cada servidor oficial, com hash fixado. Pendências para distribuição pública: Intel OpenMP; licença dos pesos marcados VERIFICAR (HT Demucs, Mel-Band RoFormer, lv-chordia); assinatura de código.

**Revisão de 2026-12-10 (fontes primárias, técnica, não jurídica):** lv-chordia passou a OK com ressalva (os pesos usados estão no repositório MIT original). Continuam VERIFICAR: Intel OpenMP (DLL da Intel confirmada, nenhuma lista de redistribuíveis com ela foi achada), AAC (a patente cobre também a **decodificação**, que o app faz ao importar M4A/AAC), pesos HT Demucs (sem licença declarada) e Mel-Band RoFormer (só a etiqueta MIT do Hugging Face). Detalhes e fontes em cada linha.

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
| PyTorch 2.14.1+cpu / torchaudio 2.11.0+cpu (no instalador) | BSD-3-Clause (com componentes Apache-2.0, MIT, BSL-1.0; textos em `torch-*.dist-info/licenses`) | OK |
| Intel OpenMP (`torch/lib/libiomp5md.dll`, dentro do wheel CPU oficial do PyTorch) | Proprietária: "Intel End User License Agreement for Developer Tools" (PyPI `intel-openmp`) | **VERIFICAR** — redistribuído sem alteração, como o próprio PyTorch faz; confirmar no texto da EULA que a DLL está entre os redistribuíveis. Consultado em 2026-12-10: a DLL do instalador é da Intel (VersionInfo "Intel Corporation", "Intel(R) OpenMP* Runtime Library", FileVersion 20260213); o `third_party/llvm-openmp/LICENSE.txt` do torch vale só para o `libomp.dylib` do macOS. O campo de licença do `intel-openmp` no PyPI é essa EULA desde a 2021.1.1 (antes: "Proprietary - Intel"). A EULA (ago/2024, §1.I e §2.1.D) só deixa redistribuir arquivos listados num "redist.txt" ou semelhante, em forma executável, dentro do produto e com termos que proíbem engenharia reversa. Nenhuma lista de redistribuíveis com a DLL foi achada; a documentação do compilador lista o `libiomp5md.lib`. Fontes: pypi.org/pypi/intel-openmp/&lt;versão&gt;/json; intel.com/content/www/us/en/developer/articles/license/end-user-license-agreement.html |
| PyTorch CUDA 2.14.1+cu130 (pacote GPU) | BSD-3 + bibliotecas NVIDIA sob a EULA do CUDA | OK — **não redistribuído**: o usuário baixa os wheels oficiais de download.pytorch.org pelo app (ADR-021); a EULA não se aplica ao app |
| NumPy, SciPy | BSD-3-Clause | OK |
| librosa | ISC | OK |
| Runtime do Visual C++ 14.44 (`msvcp140*.dll`, `vcruntime140*.dll`, `concrt140.dll`, `vccorlib140.dll`, `vcomp140.dll` em `engine/python/`) | Microsoft, "Distributable Code" da licença do Visual Studio 2022 | OK, com ressalva — cópia *app-local* decidida pelo usuário em 2026-12-09; vale enquanto a licença do VS Build Tools cobrir a organização |
| CPython 3.12.10 embeddable (python.org) | PSF-2.0 (inclui OpenSSL Apache-2.0, libffi MIT, SQLite domínio público, bzip2, xz, zlib) | OK — texto em `engine/python/LICENSE.txt` |
| Demais pacotes do motor (74 distribuições no total) | MIT, BSD, Apache-2.0, ISC, PSF, MPL-2.0 (certifi, tqdm: sem alteração), Unlicense, MIT-0 | OK — lista e textos completos em `engine/THIRD_PARTY_NOTICES.txt`, gerado pelo build |
| PyInstaller | GPL-2.0 com exceção de bootloader | Não usado (substituído pelo Python embutido, ADR-021) |

## Áudio

| Componente | Licença | Status | Observação |
|---|---|---|---|
| FFmpeg 8.0.1 do `static_ffmpeg` (gyan.dev essentials) | **GPL-3.0** (`--enable-gpl --enable-version3`, x264, x265, librubberband) | **DEV** | Não pode ir no instalador de um produto fechado. Copiado para `engines/ai-engine/vendor/ffmpeg/` (fora do git) por `infrastructure/scripts/setup-ffmpeg-dev.ps1` |
| FFmpeg n8.1.4 LGPL shared (FFmpeg-Builds `autobuild-2026-12-09-12-43`, SHA-256 fixado) | **LGPL-3.0+** (`--enable-version3`, sem `--enable-gpl`/`--enable-nonfree`) | OK | No instalador (`engine/ffmpeg/`): DLLs dinâmicas, processo separado, LICENSE e BUILD (URL, hash, fonte) junto. `infrastructure/scripts/setup-ffmpeg-lgpl.ps1` |
| LAME (encoder MP3) | LGPL-2.0 | OK | Dentro do build LGPL do FFmpeg |
| Signalsmith Stretch 1.3.2 (commit `222093b4`) + signalsmith-linear 0.1.2, compilados em `mlab_stretch.dll` | MIT | OK | Exportação com velocidade/tom (ADR-022). No instalador em `engine/stretch/` com os dois LICENSE; texto também no `THIRD_PARTY_NOTICES.txt`. Fontes baixadas por `build_stretch.py` com SHA-256 fixado |
| Encoder AAC nativo do FFmpeg (exportação M4A) | LGPL-3.0+ (parte do build LGPL) | **VERIFICAR** | O código é LGPL, mas o formato AAC tem patentes (pool Via LA). Distribuir um encoder AAC num produto comercial pode exigir licença de patente; confirmar antes de vender o app. MP3: patentes expiradas (2017). Consultado em 2026-12-10 (FAQ da Via LA, via-la.com/licensing-2/aac/aac-faq/): a licença é exigida de quem faz produtos finais "encoder and/or decoder", e componentes não são cobertos. Ou seja, **a decodificação também entra**: o app importa M4A/AAC pelo decodificador nativo do FFmpeg (`audio/formats.py`). Encoder do Windows (`aac_mf`, Media Foundation): existe no FFmpeg empacotado e codifica 44,1/48 kHz a 256 kbit/s, mas nenhuma fonte oficial (Microsoft ou Via LA) diz que usá-lo dispensa a licença do fabricante do app. Opções: licença Via LA, tirar AAC da importação e da exportação, revisão jurídica, ou aceitar o risco |
| Rubber Band Library | GPL-2.0+ ou licença comercial | **BLOQUEADA** | Só com compra da licença comercial. Não usada: a exportação usa o Signalsmith (decisão 2 abaixo) |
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
| Pesos HTDemucs (`htdemucs`, `htdemucs_ft`, `htdemucs_6s`) | MIT (declarada no repositório; não há licença separada para os pesos) | VERIFICAR | Baixados pelo usuário do servidor oficial (não redistribuídos pelo app). Confirmar a licença dos pesos e dos dados de treino antes da F07. Consultado em 2026-12-10 (README de facebookresearch/demucs): a MIT é declarada para o código; nada fala dos pesos. O `htdemucs` foi treinado com MusDB "+ 800 songs" não identificadas |
| BS-RoFormer (código lucidrains) | MIT | OK | |
| Mel-Band RoFormer (código ZFTurbo, copiado em `separation/mel_band_roformer.py`) | MIT (LICENSE do repositório ZFTurbo/Music-Source-Separation-Training; aviso mantido no cabeçalho) | OK | Só inferência; banco mel reimplementado sem librosa (ADR-017) |
| rotary-embedding-torch 0.9.2 | MIT | OK | Dependência da arquitetura RoFormer; só no venv |
| Pesos Mel-Band RoFormer de Kimberley Jensen (`MelBandRoformer.ckpt`, "Voz refinada") | "License: mit" no model card do Hugging Face (KimberleyJSN/melbandroformer); o repositório de código da autora não declara licença | **VERIFICAR** (aprovado pelo usuário em 2026-12-07 para uso local) | Baixados pelo usuário do Hugging Face, não redistribuídos. Antes da F07: confirmar com a autora e conferir os dados de treino. Consultado em 2026-12-10: a API do Hugging Face dá `license: mit`, mas o model card está vazio; o repositório KimberleyJensen/Mel-Band-Roformer-Vocal-Model não tem LICENSE (API de licença: 404); o conjunto de treino é da própria autora, com contribuições da comunidade, sem origem declarada |
| Pesos BS-RoFormer (viperx) e MDX23C da comunidade | nenhuma licença declarada nos pesos (TRvlvr/model_repo, releases do ZFTurbo) | **BLOQUEADA** até haver licença | Integrar só modelos com licença explícita |
| MDX-Net (UVR) | pesos com licenças variadas | VERIFICAR | |
| audio-separator (wrapper) | MIT | OK | A licença dos pesos que ele baixa continua valendo |
| madmom (código) | BSD | OK | |
| madmom (modelos de beat/acordes) | CC BY-NC-SA 4.0 | **BLOQUEADA** | Uso não comercial |
| Essentia | AGPL-3.0 | **BLOQUEADA** | |
| Chordino / NNLS Chroma | GPL | **BLOQUEADA** | |
| beat_this 1.1.0 (CPJKU, código) | MIT | OK | Só `beat_this.model` e o pré-processamento; `beat_this.inference` não é importado (o FFmpeg reamostra, sem soxr) |
| Pesos Beat This! `final0` | MIT (declarada no repositório CPJKU/beat_this para código e pesos) | OK, com ressalva | Baixados pelo usuário do servidor da JKU, SHA-256 fixado, não redistribuídos. Parte das músicas de treino tem copyright: rever antes da F07. Consultado em 2026-12-10 (seção License do README de CPJKU/beat_this): "The code and the published model weights are released under the MIT license", com o aviso de que alguns arquivos de treino têm copyright ou CC limitada e cabe ao usuário avaliar |
| lv-chordia (código, openmirlab/lv-chordia; Music X Lab) | MIT | OK | Só o núcleo de inferência copiado em `analysis/lv_chordia/` com o LICENSE; o pacote e o framework `mir` não são usados (ADR-020) |
| Pesos lv-chordia (5 `.sdict`, ISMIR 2019) | MIT: os 5 arquivos `joint_chord_net_ismir_naive_v1.0_reweight(0.0,10.0)_s0…s4.best.sdict` estão commitados em `cache_data/` do repositório original music-x-lab/ISMIR2019-Large-Vocabulary-Chord-Recognition (LICENSE MIT, "Copyright (c) 2023 Music X Lab"; o README diz que o repositório contém os modelos treinados). O openmirlab/lv-chordia, de onde o app baixa, traz o mesmo LICENSE e diz que os pesos não foram alterados | OK, com ressalva (conferido em 2026-12-10; aprovado pelo usuário em 2026-12-09 para uso local) | Baixados pelo usuário do GitHub com commit e SHA-256 fixados, não redistribuídos. Treino (artigo ISMIR 2019, §4.1): 1217 músicas das coleções Isophonics, Billboard e MARL, áudio comercial com copyright |
| librosa 0.11.0 | ISC | OK | CQT híbrida e utilitários de segmentação; `librosa.load` e os dados de exemplo (pooch) não são usados |
| scipy 1.18.1 / scikit-learn 1.9.1 / numba 0.68.1 / llvmlite 0.50.0 | BSD-3 / BSD-3 / BSD-2 / BSD-2 (llvmlite inclui LLVM, Apache-2.0 com exceção LLVM) | OK | Dependências do librosa |
| soundfile 0.14.0 (libsndfile) / soxr 1.2.0 (libsoxr) | BSD-3 (wrapper) + LGPL-2.1 (bibliotecas nativas) | OK, com ressalva | Importadas pelo librosa e não usadas no processamento (áudio pelo FFmpeg). No instalador sem alteração, como módulos substituíveis (`libsndfile_x64.dll`, `soxr_ext.pyd`), com licença e link da fonte em `THIRD_PARTY_NOTICES.txt` |
| audioread 3.1.0 / pooch 1.9.0 / lazy-loader / msgpack / joblib / threadpoolctl / decorator / narwhals | MIT / BSD-3 / BSD-3 / Apache-2.0 / BSD-3 / BSD-3 / BSD-2 / MIT | OK | Dependências do librosa e do scikit-learn |
| requests / urllib3 / charset-normalizer / platformdirs / cffi / pycparser | Apache-2.0 / MIT / MIT / MIT / MIT / BSD-3 | OK | Dependências do pooch e do soundfile; nada faz download (o downloader do motor usa urllib) |

## Decisões pendentes (registradas, não tomadas)

1. **FFmpeg de distribuição:** decidido na F07 (build LGPL shared do FFmpeg-Builds, ADR-021).
2. **Time-stretch de exportação:** decidido em 2026-12-10 (Signalsmith Stretch, MIT, o mesmo da reprodução, compilado como DLL nativa; ADR-022). Rubber Band não é usado.
3. **Acordes:** decidido na F06 (lv-chordia, ADR-020). Falta confirmar a licença dos pesos antes da F07.
4. **Pesos de separação:** publicar só modelos com licença verificada; manter manifesto com URL, hash SHA-256 e licença de cada peso.
