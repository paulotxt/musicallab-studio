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
| sha256 | TEXT | SHA-256 do original, conferido na cópia |
| created_at | DATETIME | |

Índices: `ix_tracks_project_id`. Um projeto tem no máximo uma faixa `original` (garantido pelo job de importação e pela rota, que responde `409`).

### markers (F02)
| Coluna | Tipo | Regras |
|---|---|---|
| id | TEXT PK | |
| project_id | TEXT FK → projects.id | ON DELETE CASCADE |
| time_s | REAL | `CHECK (time_s >= 0)` |
| label | VARCHAR(80) | não nulo, sem caracteres de controle |
| created_at | DATETIME | |

Índices: `ix_markers_project_time (project_id, time_s)`.

### Arquivos de um projeto
```
<data_dir>/projects/<project_id>/
  source/original<ext>        cópia byte a byte do arquivo importado
  playback/playback.flac      só quando o codec não toca no WebView (ex.: ALAC)
  peaks/<track_id>.json       picos da waveform
  .staging/<job_id>/          área de trabalho de uma importação em andamento (apagada ao terminar)
```

### processing_jobs
| Coluna | Tipo | Regras |
|---|---|---|
| id | TEXT PK | |
| project_id | TEXT FK → projects.id | ON DELETE CASCADE, nulo para jobs globais (ex.: download de modelo) |
| job_type | TEXT | `separation`, `analysis_bpm`, `export`… |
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

### chords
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
| Coluna | Tipo |
|---|---|
| id | TEXT PK |
| name, version | TEXT, UNIQUE(name, version) |
| relative_path | TEXT |
| sha256 | TEXT |
| size_bytes | INTEGER |
| license | TEXT |
| installed_at, verified_at | DATETIME |

### export_history
| Coluna | Tipo |
|---|---|
| id | TEXT PK |
| project_id | TEXT FK → projects.id, CASCADE |
| export_type | TEXT (`stem`, `stems`, `mix`, `region`) |
| format | TEXT (`wav`, `flac`, `mp3`) |
| params_json | TEXT |
| relative_path | TEXT |
| created_at | DATETIME |

Índices: `ix_export_history_project_id`.

## Migrações

`engines/ai-engine/musicallab_engine/db/migrations/versions/`. Revisões: `0001_initial`; `0002_import_and_markers` (F02: três colunas em `tracks`, tabela `markers`; aplicada sem perda sobre o banco da F01 em 2026-12-04). Toda mudança de modelo exige nova revisão e atualização deste documento.
