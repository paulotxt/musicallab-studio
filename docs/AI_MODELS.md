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
| BS-RoFormer / Mel-RoFormer | vocals/instrumental (e outros) | Avaliar | Melhor SDR em vocais; só com pesos de licença clara |
| MDX-Net | vocals/instrumental | Avaliar | Mesma ressalva de licença |

O progresso da separação vem de informação real: número de segmentos processados pelo modelo sobre o total. Não há percentual estimado sem base.

## Análise musical

| Tarefa | Abordagem inicial | Fase |
|---|---|---|
| BPM e batidas | librosa (onset envelope + programação dinâmica); avaliar beat_this após checar a licença | 05 |
| Compassos | heurística sobre batidas fortes; marcada como estimativa | 05 |
| Acordes | chroma CQT + templates (maior, menor, 7, maj7, m7, dim, sus) + suavização HMM/Viterbi, com confiança por segmento | 06 |
| Tonalidade | perfis Krumhansl-Schmuckler sobre chroma agregado, com confiança | 06 |

Resultados de análise sempre carregam confiança quando o método a fornece. A UI exibe estimativas como estimativas.

## Distribuição dos modelos (Fase 07)

Os pesos não entram no instalador. Um manifesto versionado (`infrastructure/model-manifests/`) registra nome, versão, URL, tamanho, SHA-256 e licença de cada peso. O app baixa sob demanda, verifica o hash e registra em `installed_models`. Depois do download, tudo funciona offline.
