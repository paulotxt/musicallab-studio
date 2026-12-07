# Design system

Identidade própria do MusicalLab Studio. Referências conceituais (Moises, Ableton, Logic, FL Studio, Resolve) orientam só a densidade e a hierarquia; nenhum ícone, layout ou elemento proprietário é copiado.

## Direção

Interface escura, minimalista, de alta densidade de informação, com hierarquia clara, controles compactos, poucos elementos decorativos, animações discretas (≤150 ms) e feedback visual imediato.

## Tokens

Definidos como variáveis CSS em `apps/desktop/src/styles/tokens.css` e expostos ao Tailwind via `@theme`. Componentes usam tokens, nunca hex soltos.

### Cores
| Token | Valor | Uso |
|---|---|---|
| `--color-bg` | #101114 | Fundo principal |
| `--color-surface` | #191B20 | Painéis, sidebar |
| `--color-surface-2` | #22252C | Campos, linhas em hover, cartões internos |
| `--color-border` | #2C3038 | Divisores |
| `--color-text` | #F4F4F5 | Texto principal |
| `--color-text-muted` | #969AA5 | Texto secundário |
| `--color-accent` | #7C6CF2 | Destaque, foco, seleção |
| `--color-accent-hover` | #8F81F5 | Hover do destaque |
| `--color-success` | #28B77A | Sucesso, motor pronto |
| `--color-warning` | #E9A23B | Alerta |
| `--color-danger` | #E5484D | Erro, ações destrutivas |

Cores de stem (Fase 03+): vocals #E86FA0, drums #E9A23B, bass #4FA3E8, other #8C93A3, guitar #28B77A, piano #B892F0.

### Espaçamento
Escala de 4 px: `1`=4, `2`=8, `3`=12, `4`=16, `6`=24, `8`=32.

### Tipografia
Fonte do sistema (`Segoe UI Variable`/`Segoe UI` no Windows, `-apple-system` no macOS) para não depender de rede. Números tabulares (`font-variant-numeric: tabular-nums`) em tempos, BPM e medidores.
| Token | Tamanho |
|---|---|
| `text-xs` | 11 px — rótulos de controle |
| `text-sm` | 13 px — corpo padrão |
| `text-base` | 14 px |
| `text-lg` | 16 px — títulos de painel |
| `text-xl` | 20 px — títulos de tela |

### Bordas e raios
Raio `--radius-sm` 4 px (controles), `--radius-md` 6 px (cartões), `--radius-lg` 10 px (diálogos).

### Estados
Hover clareia a superfície um nível. Foco visível com anel de 2 px em `--color-accent`. Desabilitado com 40% de opacidade e o motivo em `title`. Carregando com spinner de 14 px e rótulo textual.

## Componentes comuns (Fase 01)

`Button` (primary, secondary, ghost, danger), `Panel`, `StatusDot`, `ConfirmDialog`, `EmptyState`, `TextInput`.

## Telas

| Tela | Fase | Estado na Fase 01 |
|---|---|---|
| Dashboard | 01 | Implementada: projetos (criar, renomear, excluir com confirmação, buscar), status do motor, armazenamento |
| Music Studio | 02–06 | Aparece na navegação com o rótulo "Fase 02" e uma explicação; sem controles falsos |
| Separação | 03 | Idem, "Fase 03" |
| Análise | 05–06 | Idem, "Fase 05" |
| Configurações | 01 (parcial) | Diagnóstico de hardware real e logs; demais seções marcadas com a fase em que chegam |

## Atalhos (Fase 02+)
Espaço: play/pause. Home: início. ←/→: ±5 s. L: loop. M: mute do canal focado. S: solo do canal focado.
