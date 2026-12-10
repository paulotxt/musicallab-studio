# MusicalLab Studio — tudo o que já foi feito

Resumo de 2026-12-04 a 2026-12-10. Detalhe técnico de cada etapa: `docs/DEVELOPMENT_ROADMAP.md`. Decisões: `docs/ARCHITECTURE.md` (ADR-001 a ADR-022).

## O que o app faz hoje

O MusicalLab Studio é um app de estudo musical para Windows, no estilo do Moises, que roda **todo no computador**. Nenhuma música sai da máquina.

| Função | Como funciona |
|---|---|
| Importar música | MP3, WAV, FLAC, M4A, AAC e OGG, pelo botão ou arrastando o arquivo. O original nunca é alterado (cópia conferida por SHA-256). |
| Player | Forma de onda, régua, zoom, seleção, loop, marcadores, volume e atalhos de teclado. |
| Separação em stems | Voz, bateria, baixo e outros com o HT Demucs (4 ou 6 stems). Há também a "Voz refinada", com o Mel-Band RoFormer. Roda na GPU NVIDIA ou na CPU. |
| Mixer | Volume, pan, mudo e solo por stem, master, medidores L/R e aviso de clipping. A mixagem fica salva no projeto. |
| Faixas de stems | Uma forma de onda por stem, alinhada à principal. |
| Velocidade e tom | 0,50× a 1,50× e −12 a +12 semitons, independentes e em tempo real (Signalsmith Stretch). |
| Batidas e metrônomo | BPM e batidas detectados por IA (Beat This!), com correções manuais; metrônomo e count-in no relógio de áudio. |
| Acordes, tom e estrutura | Acordes por IA (lv-chordia), tonalidade com modulações e partes A/B/C. Transposição com grafia brasileira e cifra em .txt por compasso. |
| Músicas longas | Toca a partir de um cache no disco. A memória fica em dezenas de MB, mesmo com 30 min e 7 camadas. |
| Exportação | Mixagem ou stems, com a velocidade e o tom que se ouvem, em WAV, FLAC, MP3 ou AAC/M4A; mostra pico e clipping. |
| Instalação | Instalador de 247 MiB que funciona num Windows limpo. O pacote de aceleração GPU é baixado pelo próprio app. |

## Linha do tempo

| Data | Etapa | Resultado no app real | Commit |
|---|---|---|---|
| 2026-12-04 | **F01 Fundação**: monorepo; motor Python (FastAPI, SQLite, jobs, hardware); Tauri com supervisor, proxy autenticado e Job Object; UI inicial | Motor conecta em < 1 s, projeto persiste, encerramento limpo | `91e5337` |
| 2026-12-04 | **F02 Importação e player** | 21/21 | `91e5337` |
| 2026-12-07 | **F03 Separação** (Demucs, download verificado de modelos, cache) | 23/23 com "Laços" e com "Instant Crush" | `77214ea` |
| 2026-12-07 | **F04 Mixer** e faixas de stems | 43/43 | `93d9092` |
| 2026-12-07 | **Extra: Voz refinada** (Mel-Band RoFormer) | 19/19; vazamento na voz −82,8 dB (Demucs: −55,6 dB) | `93d9092` |
| 2026-12-07 | **F05 Ferramentas musicais** (velocidade, tom, batidas, metrônomo, count-in) | 22/22 | `ac1ac96` |
| 2026-12-09 | **Decodificação sob demanda** (cache PCM, player em worklet) | 18/18; memória de 457 MB para 39 MB; reprodução idêntica ao arquivo amostra por amostra | `c67b964` |
| 2026-12-09 | **F06 Inteligência musical** (acordes, tom, estrutura, cifra) | 29/29; acordes de "Laços" conferidos pelo usuário | `2a78087` |
| 2026-12-10 | **F07 Distribuição** (Python embutido, FFmpeg LGPL, instalador NSIS, pacote GPU) | 16/16 na CPU e na GPU; 14/14 no Windows Sandbox | `2a78087` |
| 2026-12-10 | README e Release v0.1.0 no GitHub | Página e download conferidos | `9cbc35c` |
| 2026-12-10 | **Exportação de áudio** | 15/15 no app de dev (motor dev e motor empacotado); 30 min com +23 MB de memória; instalador novo: F07 14/14 e exportação 5/5 | `1bce8d4` |
| 2026-12-10 | **Release v0.2.0** no GitHub (com a exportação) | Instalador 0.2.0 instalado por cima: F07 14/14 e exportação 5/5; download e SHA-256 conferidos | `281016a` |

## Arquitetura em uma página

- **Interface:** React + TypeScript + Vite + Tailwind + Zustand, dentro do Tauri 2 (WebView2).
- **Áudio no app:** Web Audio, com dois AudioWorklets:
  - o player PCM próprio;
  - o Signalsmith Stretch (WASM), para velocidade e tom.
- **Rust:** cuida de três coisas:
  - sobe e supervisiona o motor (token de sessão, só loopback, Job Object);
  - faz o proxy das chamadas da UI;
  - oferece diálogos nativos restritos (salvar cifra, salvar exportação).
- **Motor:** Python, com FastAPI e SQLite (Alembic, migrações 0001 a 0005), PyTorch e FFmpeg. Os trabalhos longos rodam em filas: padrão, GPU e exportação.
- **IA local:**

  | Tarefa | Modelo |
  |---|---|
  | Separação | HT Demucs e Mel-Band RoFormer |
  | Batidas | Beat This! |
  | Acordes | lv-chordia |

  Os pesos são baixados dos sites oficiais, com SHA-256 conferido.
- **Exportação:** uma DLL nativa compilada do mesmo código do Signalsmith usado na reprodução, para que o arquivo soe igual ao que se ouve.
- **Distribuição:** o instalador leva:
  - o CPython embeddable;
  - o torch CPU;
  - o FFmpeg LGPL;
  - o runtime do Visual C++ junto do app;
  - a DLL do stretch.

  O pacote CUDA (1,99 GB) é baixado pelo app quando há GPU NVIDIA.

## Segurança e privacidade aplicadas
- O motor só aceita conexões locais (127.0.0.1) e pede um token de sessão em toda chamada.
- O Tauri tem permissões mínimas:
  - o protocolo de arquivos só lê os projetos;
  - não há plugin de sistema de arquivos para a interface;
  - comandos de salvar só aceitam caminhos validados.
- Os arquivos importados são validados e os originais preservados.
- Não há telemetria, upload de música nem dependência de API externa para processar áudio.

## Testes
| Onde | Quantidade |
|---|---|
| Motor | 213 testes pytest (2 pulados) |
| Interface | 133 testes vitest e `tsc` limpo |
| Rust | 13 testes `cargo test` |
| App real | Um roteiro de aceitação por etapa em `tests/integration/`, operando o app por CDP com cliques e teclas reais |

## Decisões tomadas pelo usuário
- Signalsmith Stretch (MIT) para velocidade e tom, na reprodução e na exportação.
- Beat This! para batidas e lv-chordia para acordes, este aprovado para uso local.
- Mel-Band RoFormer para a voz refinada.
- Cache PCM em float 32, com limite de 2 GB para projetos fechados.
- Instalador com torch CPU e pacote GPU baixado depois; FFmpeg LGPL; teste no Windows Sandbox; sem assinatura de código por enquanto.
- Exportação de mixagem e stems, "igual ao que se ouve", em WAV, FLAC, MP3 e AAC/M4A.

## O que falta
1. ~~Audição pelo usuário~~: feita em 2026-12-10 (separação, mixer, velocidade e tom, músicas longas e exportação).
2. Licença do código: definida como proprietária (`LICENSE`). Faltam os termos de uso no instalador e decidir se o repositório continua público.
3. Licenças marcadas VERIFICAR, antes de vender: Intel OpenMP, patentes do AAC (inclusive a decodificação na importação), pesos do HT Demucs e do Mel-Band RoFormer. O lv-chordia foi confirmado como MIT.
4. Opcionais: assinatura de código, atualização automática, mensagem clara para banco mais novo que o motor, parâmetros da separação, histórico de exportações.
