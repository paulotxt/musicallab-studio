# Modelos de IA

## Hardware de referência

RTX 4060, 8 GB de VRAM, compute capability 8.9, driver 610.88 (CUDA UMD 13.3). PyTorch com CUDA está instalado no venv do projeto; o resultado da validação (versão, `cuda.is_available()`, operação real na GPU) fica registrado em `TECH_STACK.md` e no relatório da Fase 01.

## Seleção de dispositivo

Prioridade: CUDA disponível e funcional, depois MPS (Apple Silicon), depois CPU. "Disponível" significa que `torch.cuda.is_available()` é verdadeiro **e** uma operação de teste no dispositivo terminou sem erro.

## Perfis de recursos

| Perfil | Separação | Limites |
|---|---|---|
| Performance | GPU, segmentos maiores, `shifts` maior | Até ~90% da VRAM livre |
| Balanceado (padrão) | GPU, segmento padrão do modelo | Até ~70% da VRAM livre; 1 job de GPU por vez |
| Economia de memória | GPU com segmentos curtos ou CPU | Limite de threads de CPU = núcleos físicos − 1 |

Os perfis definem limites explícitos: nenhum job consome recursos ilimitados.

## Separação de stems (Fase 03)

| Modelo | Stems | Situação | Observação |
|---|---|---|---|
| `htdemucs` | vocals, drums, bass, other | Primeira escolha | Bom equilíbrio entre qualidade e velocidade; cabe em 8 GB |
| `htdemucs_ft` | vocals, drums, bass, other | Opção "alta qualidade" | Cerca de 4× mais lento (4 modelos ajustados) |
| `htdemucs_6s` | + guitar, piano | Opção estendida | Piano ainda é fraco; marcar como experimental na UI |
| `vocals_refined` (Mel-Band RoFormer KJ + `htdemucs`) | vocals, drums, bass, other | Opção "Voz refinada" (implementada) | Voz do RoFormer, resto do HT Demucs no instrumental (ADR-017) |
| BS-RoFormer (viperx) | vocals/instrumental | Bloqueado | Pesos sem licença declarada |
| MDX-Net | vocals/instrumental | Avaliar | Mesma ressalva de licença |

O progresso da separação vem de informação real: número de segmentos processados pelo modelo sobre o total. Não há percentual estimado sem base.

### Implementado na Fase 03 (2026-12-07)

| Modelo | Arquivos | Tamanho | Tempo medido (RTX 4060) |
|---|---|---|---|
| `htdemucs` | `955717e8-8726e21a.th` | 80,2 MB | 30 s de música: 2,5 s (job inteiro: decodificar, separar, gravar FLAC e picos) |
| `htdemucs_ft` | 4 × 80,2 MB (um modelo por stem, pesos em matriz identidade) | 321 MB | 3 min de música: ~22 s de job (4 passadas) |
| `htdemucs_6s` | `5c90dfd2-34c22ccb.th` | 52,4 MB | 30 s de música: ~2,8 s de job |

Pico de VRAM medido no teste descartável com `htdemucs`: 551 MB (segmento de 7,8 s, overlap 0,25, shifts 1). Parâmetros fixos nesta fase: `shifts=1`, `overlap=0.25`, segmento padrão do modelo. Os perfis de recursos da tabela acima ainda **não** estão implementados (escolha manual de dispositivo, segmento e `shifts` fica para depois); hoje o dispositivo é CUDA quando disponível, com queda automática para CPU em falta de VRAM.

### Voz refinada (2026-12-07, ADR-017)

| Modelo | Arquivos | Tamanho | Tempo medido (RTX 4060) |
|---|---|---|---|
| `vocals_refined` | `roformer/MelBandRoformer.ckpt` (Mel-Band RoFormer de Kimberley Jensen, 228 M parâmetros) + `demucs/955717e8-8726e21a.th` (o mesmo arquivo do `htdemucs`, reaproveitado) | 913 MB novos (997 MB com o Demucs) | "Laços" (4:09): 42,6 s de job, contra 12,7 s do `htdemucs` |

Funcionamento:
- **Voz:** o RoFormer roda em trechos de 8 s com passo de 4 s (65 trechos em "Laços"), em float16 na GPU.
- **Instrumentos:** o HT Demucs separa `mix − voz` em bateria e baixo. "Outros" recebe o resto, então a soma dos 4 stems é o original.

Medido em "Laços", no app:
- resíduo da soma 0,0013, contra 0,052 do `htdemucs` sozinho;
- voz alinhada com a do `htdemucs` (atraso 0);
- nos 492 quadros de 100 ms em que o próprio `htdemucs` não ouve voz, o stem de voz fica a −82,8 dB do mix (refinada) contra −55,6 dB (`htdemucs`): **27 dB menos vazamento de instrumentos**;
- nível típico da voz praticamente igual (−24,8 contra −25,4 dB por quadro, mediana).

Download pelo Hugging Face (CDN `*.hf.co`), com tamanho e SHA-256 fixados. Pesos "MIT" segundo o model card; ver LICENSE_AUDIT.

## Análise musical

| Tarefa | Abordagem inicial | Fase |
|---|---|---|
| BPM e batidas | **Beat This! `final0`** (implementado, abaixo) | 05 |
| Compassos | tempos fortes do próprio Beat This!; tempos por compasso = contagem mais comum entre tempos fortes seguidos; corrigível na UI | 05 |
| Acordes | **lv-chordia** (implementado, abaixo): conjunto de 5 redes + Viterbi, ~170 acordes, confiança por segmento | 06 |
| Tonalidade | perfis Krumhansl-Kessler sobre os acordes detectados, regiões de tom (modulações) por Viterbi, com confiança | 06 |
| Estrutura | novidade de Foote (croma + timbre) para as fronteiras, histogramas de acordes para as letras (A, B, C…) | 06 |

### Batidas — Beat This! (Fase 05, ADR-018)
- Modelo `beat_this_final0` no manifesto: `final0.ckpt` (81 MB) do servidor da JKU, SHA-256 fixado, licença MIT (código e pesos). Escolha do usuário. `kind = "beats"`: aparece na tela Separação com o aviso "Usado no painel Tempo do Studio" e não entra no seletor de separação.
- Pacote `beat-this==1.1.0` (extra `ml`). Só o modelo e o espectrograma são usados. O áudio chega pelo FFmpeg já em 22,05 kHz mono, então o `soxr` não é instalado.
- Job `beats` na fila de GPU. A música inteira é processada em trechos de 30 s (o tamanho do treino) com bordas sobrepostas; todo quadro é coberto, e há progresso e cancelamento por trecho. Pós-processamento mínimo (picos), sem DBN. Falta de VRAM refaz na CPU.
- Cache: chave = SHA-256 do original + modelo + hash dos pesos + parâmetros. A mesma música em outro projeto é copiada (`device = "cache"`).
- Resultado em `analyses` (`analysis_type = "beats"`): batidas, tempos fortes, tempos por compasso, BPM (média dos intervalos a até 15 % da mediana), a grade detectada (para "Restaurar") e a flag `edited`.
- Medido: "Laços" (4:09) leva 2,0 s na RTX 4060 e dá 137,95 BPM. 98,6 % das batidas caem num ataque da bateria separada (≤ 70 ms), com desvio mediano de 0 ms. Na música sintética de 120 BPM: 120,0 BPM, erro médio de 9,9 ms e máximo de 20 ms (a resolução do modelo é 50 quadros/s).
- Limitações:
  - O modelo pode escolher o dobro ou a metade do andamento que um músico contaria. "Laços" talvez seja contada a 69 BPM. Os botões ½× e 2× corrigem.
  - O compasso sai da contagem entre tempos fortes. A música sintética 4/4 (bumbo nos tempos 1 e 3) veio como 2 tempos por compasso.

### Acordes — lv-chordia (Fase 06, ADR-020)
- Modelo `lv_chordia` no manifesto (`kind = "chords"`, família `chords`): 5 arquivos `lv_chordia_s0..4.sdict` (29 MB no total) baixados de `raw.githubusercontent.com/openmirlab/lv-chordia/<commit 91f77c5>/weights/…`, tamanho e SHA-256 fixados (os mesmos do `checkpoints.toml` do repositório). Escolha do usuário. Aparece na tela Separação com o aviso "Usado no painel Harmonia do Studio"; o painel baixa sozinho no primeiro uso.
- Núcleo de inferência copiado em `analysis/lv_chordia/` (MIT, Music X Lab): `chordnet.py` (rede), `complex_chord.py` (álgebra de acordes), `xhmm.py` (Viterbi), `submission_chord_list.txt`. O pacote `lv-chordia` não é instalado. Depende de `librosa` 0.11 (CQT híbrida) e de `scipy`/`scikit-learn` (estrutura).
- Rótulos no formato Harte (`C:maj`, `A:min7`, `G:maj/3`, `N`); a UI converte para cifra.
- Validação do código copiado: resultado idêntico ao de referência do repositório (`yellow.wav`, 11 segmentos) em CPU e GPU.
- Medido: acordes sintéticos tipo piano (C, G/B, Am, F, G7, C) com raiz e maior/menor certos e trocas a < 150 ms (pytest com pesos reais); "Laços" em 4 s com confiança mediana 0,85; 29 min em 17 s.
- Limitações: estimativa automática (sem conferência humana o acorde pode errar a qualidade ou a inversão); o vocabulário não tem 6ª nem add9; pesos sem licença própria (LICENSE_AUDIT).

Resultados de análise sempre carregam confiança quando o método a fornece. A UI exibe estimativas como estimativas.

## Distribuição dos modelos (Fase 07)

Os pesos não entram no instalador. Implementado na F03 (ADR-013): o manifesto versionado fica dentro do pacote do motor (`musicallab_engine/ai_models/manifest.json`, e não em `infrastructure/model-manifests/` como previsto, para ser empacotado junto com o código que o lê) e registra nome, versão, URL, tamanho, SHA-256 e licença de cada peso. O app baixa sob demanda pela tela Separação, verifica o hash e registra em `installed_models`. Depois do download, tudo funciona offline.
### Pacote de aceleração GPU (Fase 07)

O instalador leva o PyTorch só para CPU. Com GPU NVIDIA, a tela Separação oferece o item **Aceleração GPU (NVIDIA CUDA)** (`torch_cuda`, tipo `runtime`, `recommended: false`), baixado pelo mesmo downloader verificado (ADR-021):

| Item | Arquivos | Tamanho | Origem |
|---|---|---|---|
| `torch_cuda` 2.14.1-cu130 | `torch-2.14.1+cu130-cp312-cp312-win_amd64.whl` + `torchaudio-2.11.0+cu130-cp312-cp312-win_amd64.whl` | 1,99 GB baixados; ~2,9 GB instalados em `<data_dir>/runtime/` | `download.pytorch.org` (host novo na lista do manifesto), tamanho e SHA-256 fixados |

- Exige driver NVIDIA com CUDA ≥ 13.0. Sem GPU NVIDIA ou com driver antigo, o cartão mostra o motivo e não deixa baixar (`409`).
- Depois de instalar, vale ao reiniciar o motor (botão "Reiniciar motor" no cartão). Remover em uso apaga na próxima partida.
- Medido nesta máquina: download e instalação em ~60 s; depois do reinício, batidas 1,5 s, acordes 27 s e separação `htdemucs` 3,6 s numa música sintética de 25 s, tudo em `cuda`.
