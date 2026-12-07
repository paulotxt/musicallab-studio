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
| BPM e batidas | librosa (onset envelope + programação dinâmica); avaliar beat_this após checar a licença | 05 |
| Compassos | heurística sobre batidas fortes; marcada como estimativa | 05 |
| Acordes | chroma CQT + templates (maior, menor, 7, maj7, m7, dim, sus) + suavização HMM/Viterbi, com confiança por segmento | 06 |
| Tonalidade | perfis Krumhansl-Schmuckler sobre chroma agregado, com confiança | 06 |

Resultados de análise sempre carregam confiança quando o método a fornece. A UI exibe estimativas como estimativas.

## Distribuição dos modelos (Fase 07)

Os pesos não entram no instalador. Implementado na F03 (ADR-013): o manifesto versionado fica dentro do pacote do motor (`musicallab_engine/ai_models/manifest.json`, e não em `infrastructure/model-manifests/` como previsto, para ser empacotado junto com o código que o lê) e registra nome, versão, URL, tamanho, SHA-256 e licença de cada peso. O app baixa sob demanda pela tela Separação, verifica o hash e registra em `installed_models`. Depois do download, tudo funciona offline.
