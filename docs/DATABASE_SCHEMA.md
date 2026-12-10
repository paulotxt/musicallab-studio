# Esquema do banco de dados

SQLite em `<MLAB_DATA_DIR>/db/musicallab.sqlite3`, aberto só pelo motor Python (ADR-001).

## Configuração da conexão

- `PRAGMA journal_mode=WAL`: leituras concorrentes e durabilidade em queda.
- `PRAGMA foreign_keys=ON` em toda conexão: integridade referencial.
- `PRAGMA synchronous=NORMAL`: seguro com WAL.
- Toda escrita acontece dentro de uma transação (`Session.begin()`); erro faz rollback.
- Migrações Alembic são aplicadas automaticamente na inicialização, antes de abrir a API.

## Convenções

- Chaves primárias: UUID v4 em texto (`id`), exceto `settings` (chave natural).
- Datas: UTC, ISO-8601, com timezone.
- Caminhos: **relativos** a `MLAB_DATA_DIR`, com `/` como separador. Nunca absolutos e nunca com `..`.
- Áudio nunca é armazenado no banco: só caminhos e metadados.
- JSON livre fica em colunas `*_json` (texto), validado por modelos Pydantic na API.

## Tabelas

### projects
| Coluna | Tipo | Regras |
|---|---|---|
| id | TEXT PK | UUID |
| name | TEXT | não nulo, 1–200 caracteres |
| created_at, updated_at | DATETIME | não nulo |
| last_opened_at | DATETIME | nulo até a primeira abertura |

Índices: `ix_projects_updated_at`, `ix_projects_name`.

### tracks
Arquivos de áudio de um projeto: original importado, stems e mixagens.
| Coluna | Tipo | Regras |
|---|---|---|
| id | TEXT PK | |
| project_id | TEXT FK → projects.id | ON DELETE CASCADE |
| kind | TEXT | `original`, `stem`, `mix` |
| stem_name | TEXT | nulo exceto em stems (`vocals`, `drums`…) |
| relative_path | TEXT | não nulo; relativo ao diretório de dados, com `/` |
| original_filename | TEXT | nome do arquivo importado (F02) |
| playback_relative_path | TEXT | cópia FLAC de reprodução, só para codecs que o WebView não decodifica (F02) |
| peaks_relative_path | TEXT | arquivo de picos da waveform (F02) |
| format, codec | TEXT | `format` = rótulo do formato (MP3, WAV…), `codec` = do ffprobe |
| sample_rate, channels | INTEGER | |
| duration_s | REAL | |
| size_bytes | INTEGER | |
| sha256 | TEXT | SHA-256 do original, conferido na cópia; nos stems, do FLAC gravado |
| separation_id | TEXT FK → separations.id | ON DELETE CASCADE; só em stems (F03) |
| gain_db | FLOAT | NOT NULL, padrão 0; CHECK entre −60 e 6 (`ck_tracks_gain_db`); −60 = silêncio (F04) |
| pan | FLOAT | NOT NULL, padrão 0; CHECK entre −1 e 1 (`ck_tracks_pan`) (F04) |
| muted | BOOLEAN | NOT NULL, padrão falso (F04) |
| soloed | BOOLEAN | NOT NULL, padrão falso (F04) |
| created_at | DATETIME | nos stems, crescente na ordem do modelo (a listagem usa essa ordem) |

Índices: `ix_tracks_project_id`, `ix_tracks_separation_id`. Um projeto tem no máximo uma faixa `original` (garantido pelo job de importação e pela rota, que responde `409`).

### markers (F02)
| Coluna | Tipo | Regras |
|---|---|---|
| id | TEXT PK | |
| project_id | TEXT FK → projects.id | ON DELETE CASCADE |
| time_s | REAL | `CHECK (time_s >= 0)` |
| label | VARCHAR(80) | não nulo, sem caracteres de controle |
| created_at | DATETIME | |

Índices: `ix_markers_project_time (project_id, time_s)`.

### separations (F03)
Uma separação concluída. Jobs em andamento ficam só em `processing_jobs`.
| Coluna | Tipo | Regras |
|---|---|---|
| id | TEXT PK | |
| project_id | TEXT FK → projects.id | ON DELETE CASCADE |
| source_track_id | TEXT FK → tracks.id | ON DELETE CASCADE (a faixa original) |
| model_id, model_version | TEXT | do manifesto |
| model_sha256 | TEXT | hash combinado dos arquivos de pesos |
| params_json | TEXT | `{"shifts", "overlap", "segment"}` |
| cache_key | TEXT | ver ADR-014 |
| relative_dir | TEXT | `projects/<id>/stems/<separação>` |
| device | TEXT | `cuda`, `cpu` ou `cache` |
| processing_s | REAL | tempo do job |
| output_gain | REAL | ganho anti-clipping aplicado aos FLAC (1,0 = nenhum) |
| created_at | DATETIME | |

Índices: `ix_separations_project_id`, `ix_separations_cache_key`. `tracks.separation_id` e `separations.source_track_id` formam um ciclo de chaves estrangeiras; no modelo SQLAlchemy a FK de `tracks` usa `use_alter` (nome `fk_tracks_separation_id`).

### Arquivos de um projeto
```
<data_dir>/projects/<project_id>/
  source/original<ext>        cópia byte a byte do arquivo importado
  playback/playback.flac      só quando o codec não toca no WebView (ex.: ALAC)
  peaks/<track_id>.json       picos da waveform (original e stems)
  stems/<separation_id>/<stem>.flac   stems de uma separação (F03)
  .staging/<job_id>/          área de trabalho de uma importação ou separação em andamento (apagada ao terminar)

<data_dir>/models/<família>/<arquivo>   pesos baixados (F03); `.part` durante o download
```

### processing_jobs
| Coluna | Tipo | Regras |
|---|---|---|
| id | TEXT PK | |
| project_id | TEXT FK → projects.id | ON DELETE CASCADE, nulo para jobs globais (ex.: download de modelo) |
| job_type | TEXT | `import_audio` (F02), `download_model`, `separate_stems` (F03); `analysis_bpm`, `export`… nas fases seguintes |
| status | TEXT | CHECK em `pending`, `preparing`, `processing`, `completed`, `failed`, `cancelled` |
| progress | REAL | 0–1, nulo quando não há medida real |
| progress_label | TEXT | etapa atual descrita em texto |
| params_json | TEXT | parâmetros do job |
| result_path | TEXT | caminho relativo do resultado |
| error_message | TEXT | |
| cancel_requested | BOOLEAN | cancelamento cooperativo |
| created_at, started_at, finished_at | DATETIME | |

Índices: `ix_jobs_status`, `ix_jobs_project_id`.
Recuperação: na inicialização, jobs em `preparing`/`processing` passam a `failed` com `error_message = "interrupted"`.

### analyses
| Coluna | Tipo |
|---|---|
| id | TEXT PK |
| project_id | TEXT FK → projects.id, CASCADE |
| track_id | TEXT FK → tracks.id, CASCADE, nulo |
| analysis_type | TEXT (`bpm`, `beats`, `key`, `chords`, `structure`) |
| data_json | TEXT |
| confidence | REAL nulo |
| engine_version | TEXT |
| created_at | DATETIME |

Índices: `ix_analyses_project_type (project_id, analysis_type)`.

Na F06 (ADR-020), a análise `chords` grava num só `data_json` os acordes, a tonalidade, as regiões de tom e as seções (formato em API_CONTRACTS, `ChordAnalysis`); `confidence` = confiança do tom; `engine_version` = `lv_chordia-<versão>`. Não há linhas `key` nem `structure` separadas.

### chords
Criada na F01 e **não usada**: a F06 guarda os acordes no `data_json` da análise, que é lido inteiro pela UI. Fica para uma busca por acorde entre músicas, se um dia for pedida.
| Coluna | Tipo |
|---|---|
| id | TEXT PK |
| analysis_id | TEXT FK → analyses.id, CASCADE |
| start_s, end_s | REAL |
| label | TEXT (`Am`, `G7`…) |
| root | TEXT |
| quality | TEXT |
| confidence | REAL nulo |

Índices: `ix_chords_analysis_start (analysis_id, start_s)`.

### settings
| Coluna | Tipo |
|---|---|
| key | TEXT PK |
| value_json | TEXT |
| updated_at | DATETIME |

### installed_models
Uma linha por modelo do manifesto instalado (F03). O modelo só conta como instalado se a linha existir **e** todos os arquivos estiverem presentes com o tamanho fixado.
| Coluna | Tipo |
|---|---|
| id | TEXT PK |
| name, version | TEXT, UNIQUE(name, version) — `name` = id do manifesto (`htdemucs`…) |
| relative_path | TEXT (`models/demucs`) |
| sha256 | TEXT (hash combinado dos arquivos) |
| size_bytes | INTEGER |
| license | TEXT |
| installed_at, verified_at | DATETIME |

### export_history
| Coluna | Tipo |
|---|---|
| id | TEXT PK |
| project_id | TEXT FK → projects.id, CASCADE |
| export_type | TEXT (`stem`, `stems`, `mix`, `region`) |
| format | TEXT (`wav`, `flac`, `mp3`, `m4a`) |
| params_json | TEXT |
| relative_path | TEXT |
| created_at | DATETIME |

Índices: `ix_export_history_project_id`. Uma linha por arquivo exportado (`export_type` `mix` ou `stem`; `params_json` com velocidade, tom, trecho, pico e o job).

## Migrações

`engines/ai-engine/musicallab_engine/db/migrations/versions/`. Revisões: `0001_initial`; `0002_import_and_markers` (F02: três colunas em `tracks`, tabela `markers`; aplicada sem perda sobre o banco da F01 em 2026-12-04); `0003_separations` (F03: tabela `separations`, `tracks.separation_id`; aplicada sem perda sobre o banco da F02 em 2026-12-07); `0004_track_mix` (F04: quatro colunas do mixer em `tracks`, só com `ALTER TABLE ADD COLUMN`; testada numa cópia do banco real e aplicada sem perda em 2026-12-07: 20 projetos, 95 faixas, 16 separações). `0005_export_m4a` (exportação, ADR-022: recria `export_history` para o CHECK aceitar `m4a`, copiando as linhas; testada com linhas existentes). Toda mudança de modelo exige nova revisão e atualização deste documento.

**Chaves estrangeiras durante migrações (ADR-016):** `upgrade_to_head` desliga `foreign_keys` antes da transação, confere `PRAGMA foreign_key_check` antes do commit e religa as chaves depois. Sem isso, uma migração batch que recria `tracks` dispararia o `ON DELETE CASCADE` e apagaria separações e stems. Toda migração nova é testada numa cópia do banco real antes de rodar no app.
