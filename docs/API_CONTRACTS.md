# Contratos da API local

Base: `http://127.0.0.1:<porta>/api/v1`. A porta é dinâmica (handshake). Os tipos TypeScript equivalentes ficam em `packages/shared-types/src/api.ts` e devem ser mantidos em sincronia com os modelos Pydantic.

## Handshake de inicialização (stdout do motor)

Uma única linha JSON, impressa quando o servidor já aceita conexões:

```json
{"event": "ready", "port": 53122, "pid": 12345, "version": "0.1.0", "api": "v1"}
```

Em falha fatal antes do ready: `{"event": "fatal", "message": "..."}` e código de saída diferente de zero.

## Variáveis de ambiente do motor

| Variável | Obrigatória | Uso |
|---|---|---|
| `MLAB_SESSION_TOKEN` | sim | Token Bearer (mín. 32 caracteres) |
| `MLAB_DATA_DIR` | sim | Diretório de dados do app |
| `MLAB_PARENT_PID` | não | Encerra o motor se o processo pai morrer |
| `MLAB_WATCH_STDIN` | não (`1`) | Encerra o motor no EOF do stdin |
| `MLAB_LOG_LEVEL` | não | `INFO` padrão |

## Autenticação

Toda rota exige `Authorization: Bearer <token>`. Sem token ou com token errado: `401 {"error": {"code": "unauthorized", "message": "..."}}`. O servidor aceita apenas o host `127.0.0.1`/`localhost` (cabeçalho `Host` validado).

## Formato de erro

```json
{"error": {"code": "not_found", "message": "Project not found"}}
```

Códigos: `unauthorized` (401), `not_found` (404), `validation_error` (422), `conflict` (409), `internal_error` (500).

## Rotas — Fase 01

| Método | Caminho | Corpo | Resposta |
|---|---|---|---|
| GET | `/health` | — | `{status, version, api, uptime_s, database}` |
| GET | `/system/hardware` | — | `HardwareReport` |
| GET | `/system/storage` | — | `{data_dir, disk_total_bytes, disk_free_bytes, app_data_bytes, webview_cache_bytes, models_bytes}` (F02: `app_data_bytes` exclui `EBWebView\`, o perfil do WebView2; F03: `models_bytes`) |
| GET | `/projects?q=` | — | `Project[]`, ordenado por `updated_at` desc |
| POST | `/projects` | `{name}` | `201 Project` |
| GET | `/projects/{id}` | — | `Project` (atualiza `last_opened_at`) |
| PATCH | `/projects/{id}` | `{name}` | `Project` |
| DELETE | `/projects/{id}` | — | `204` (a confirmação é responsabilidade da UI) |
| GET | `/jobs?status=&project_id=` | — | `Job[]` |
| GET | `/jobs/{id}` | — | `Job` |
| POST | `/jobs/{id}/cancel` | — | `Job` (`409` se já terminado) |
| GET | `/settings` | — | `Record<string, JSON>` |
| PUT | `/settings/{key}` | `{value}` | `{key, value}` |

## Rotas — Fase 02

| Método | Caminho | Corpo | Resposta |
|---|---|---|---|
| GET | `/system/audio-formats` | — | `[{extension, label}]` — formatos cujo demuxer e decoder existem no FFmpeg instalado |
| POST | `/imports` | `{source_path}` | `202 {project, job}` — cria o projeto com o nome do arquivo e inicia o job `import_audio` |
| POST | `/projects/{id}/import` | `{source_path}` | `202 Job` — `404` projeto inexistente; `409` se já tem música ou importação em andamento |
| GET | `/projects/{id}/tracks` | — | `Track[]` |
| GET | `/projects/{id}/markers` | — | `Marker[]`, ordenado por `time_s` |
| POST | `/projects/{id}/markers` | `{time_s, label?}` | `201 Marker` (rótulo vazio vira "Marcador N") |
| PATCH | `/markers/{id}` | `{time_s?, label?}` | `Marker` (`422` para rótulo em branco) |
| DELETE | `/markers/{id}` | — | `204` |

`source_path` é validado antes de criar qualquer coisa (`422` com mensagem em português): absoluto, local (sem `\\servidor`, `\\?\`, `//`), arquivo comum, extensão `.mp3/.wav/.flac/.m4a/.aac/.ogg`, tamanho entre 1 byte e 2 GiB. O job valida de novo ao rodar. Progresso real do job: cópia 2–45 %, verificação do hash 45–50 %, cópia FLAC 50–55 % (só quando necessária), picos 55–97 %. Mensagens de falha (`error_message`) são em português e acionáveis ("Arquivo de áudio inválido ou corrompido (…)").

## Rotas — Fase 03

| Método | Caminho | Corpo | Resposta |
|---|---|---|---|
| GET | `/models` | — | `AiModel[]` — modelos do manifesto, com `installed` e o job de download ativo |
| POST | `/models/{id}/download` | — | `202 Job` (`download_model`) — `404` modelo fora do manifesto; `409` já instalado ou download em andamento |
| DELETE | `/models/{id}` | — | `204` — apaga os arquivos do modelo; `409` se há download ou separação usando o modelo. Stems já feitos continuam |
| GET | `/projects/{id}/separations` | — | `Separation[]`, mais recente primeiro |
| POST | `/projects/{id}/separations` | `{model_id}` | `202 {job, separation: null}` inicia `separate_stems`; `200 {job: null, separation}` quando uma separação idêntica já existe no projeto (cache). `409`: sem música, modelo não instalado ou separação em andamento no projeto; `404`: projeto ou modelo inexistente; `422`: `model_id` fora de `^[a-z0-9_]{1,64}$` |
| DELETE | `/separations/{id}` | — | `204` — apaga stems, picos e linhas |

`/system/storage` ganhou `models_bytes` (pesos em `<data_dir>/models`).

Progresso real de `download_model`: bytes baixados / total (até 97 %), depois "Verificando modelo". De `separate_stems`: decodificação 2–10 %, carga do modelo 10–15 %, um passo por segmento do modelo 15–88 % ("Separando: segmento i de N"), gravação dos FLAC 88–94 %, picos 94–98 %.

## Rotas — Fase 04

| Método | Caminho | Corpo | Resposta |
|---|---|---|---|
| PATCH | `/tracks/{id}/mix` | `{gain_db?, pan?, muted?, soloed?}` | `200 Track` — campos omitidos ficam como estão. `422`: `gain_db` fora de [−60, 6], `pan` fora de [−1, 1], NaN/infinito ou campo desconhecido; `404` faixa inexistente |
| POST | `/separations/{id}/mix/reset` | — | `200 Separation` — todos os stems da separação a 0 dB, centro, sem mudo e sem solo, numa transação; `404` separação inexistente |

`gain_db = −60` significa silêncio (−∞). Os stems copiados do cache para outro projeto começam neutros: o mix não é copiado.

## Rotas — Fase 05

| Método | Caminho | Corpo | Resposta |
|---|---|---|---|
| GET | `/projects/{id}/beats` | — | `200 Beats` ou `200 null` (ainda não analisado) |
| POST | `/projects/{id}/beats` | `{model_id}` (`^[a-z0-9_]{1,64}$`) | `202 {job, beats: null}` análise iniciada; `200 {job: null, beats}` já analisado (cache do projeto ou cópia de outro projeto com o mesmo original, `device = "cache"`). `400` modelo que não é de batidas; `409` projeto sem original, modelo não instalado ou análise já em andamento |
| PUT | `/analyses/{id}/beats` | `BeatsEdit` | `200 Beats` com `edited = true` e BPM recalculado; `422` grade inválida (fora da música, fora de ordem, batidas a menos de 0,1 s, tempo forte que não é batida) |
| POST | `/analyses/{id}/beats/reset` | — | `200 Beats` de volta ao detectado, `edited = false` |

`POST /separations` passou a recusar com `400` um modelo que não é de separação. `DELETE /models/{id}` também recusa (`409`) enquanto há job de batidas ativo.

## Rotas — Acordes, tonalidade e estrutura (Fase 06, ADR-020)

| Método | Caminho | Corpo | Resposta |
|---|---|---|---|
| GET | `/projects/{id}/chords` | — | `200 ChordAnalysis` ou `200 null` (ainda não analisado); `404` projeto |
| POST | `/projects/{id}/chords` | `{model_id}` (`^[a-z0-9_]{1,64}$`) | `202 {job, chords: null}` análise iniciada (job `analyze_chords`, fila de GPU); `200 {job: null, chords}` já analisado (cache do projeto ou cópia de outro projeto com o mesmo original, `device = "cache"`). `400` modelo que não é de acordes; `404` modelo desconhecido; `409` projeto sem original, modelo não instalado ou análise já em andamento |

`DELETE /models/{id}` também recusa (`409`) enquanto há job de acordes ativo. A exportação da cifra não passa pelo motor: o WebView monta o texto e o comando Tauri `save_text_file(suggestedName, contents)` abre o diálogo nativo Salvar e grava (`.txt`, UTF-8 com BOM, até 2 MB); devolve o caminho escolhido ou `null` se o usuário cancelar.

### Fase 07 — pacote de aceleração GPU
`AiModel.kind` ganhou `"runtime"` (item `torch_cuda`) e três campos: `available` (bool; falso sem driver NVIDIA com CUDA ≥ 13.0 ou no motor de desenvolvimento), `unavailable_reason` (texto para a UI ou `null`) e `active` (`true`/`false` só para `runtime`: o motor em execução importou o torch do pacote; `null` nos demais). `POST /models/torch_cuda/download` devolve `409` com o motivo quando `available` é falso; o job extrai os wheels verificados para `<data_dir>/runtime/torch_cuda-<versão>/` e apaga os wheels. `DELETE /models/torch_cuda` apaga a pasta, ou a marca para apagar na próxima partida se estiver em uso. O motor empacotado recebe do Rust `MLAB_ENGINE_PACKAGED=1` e `MLAB_FFMPEG_DIR`.

### ChordAnalysis
```json
{"id": "uuid", "project_id": "uuid", "track_id": "uuid|null", "model_id": "lv_chordia",
 "device": "cuda|cpu|cache", "processing_s": 4.1,
 "chords": [{"start": 9.079, "end": 12.794, "label": "C:maj", "confidence": 0.94}],
 "key": {"key": "C:maj", "tonic": "C", "pc": 0, "mode": "major", "score": 0.93, "confidence": 0.72,
         "candidates": [{"key": "C:maj", "score": 0.93}]},
 "keys": [{"start": 0.0, "end": 134.467, "key": "C:maj", "tonic": "C", "pc": 0, "mode": "major", "confidence": 0.72}],
 "sections": [{"start": 9.079, "end": 40.612, "label": "B"}],
 "created_at": "iso"}
```
Rótulos de acorde no formato Harte (`N` = sem acorde; `G:maj/3` = G com o baixo na terça). `key` é `null` sem acordes. `keys` tem mais de uma região quando a música modula. Letras de seção iguais = mesmo material harmônico. `AiModel.kind` ganhou `"chords"`.

## Rotas — Decodificação sob demanda (ADR-019)

| Método | Caminho | Corpo | Resposta |
|---|---|---|---|
| POST | `/projects/{id}/playback` | `PlaybackIn` | `200 PcmFile[]` na ordem pedida: arquivo pronto (decodifica se faltar). `404` projeto ou faixa de outro projeto; `409` "Não foi possível preparar o áudio: …" (fonte ausente ou FFmpeg falhou); `422` taxa fora de 8000–192000, lista vazia ou com mais de 8 faixas, campo extra; `503` FFmpeg não encontrado |

Depois de cada preparo, o cache PCM dos outros projetos acima de 2 GB é apagado do menos usado ao mais usado. `DELETE /separations/{id}` também apaga o cache dos stems.

`PlaybackIn`: `{"sample_rate": 48000, "track_ids": ["uuid"]}`.

### PcmFile
```json
{"track_id": "uuid", "relative_path": "projects/<id>/cache/pcm/<track>@48000.v1.f32", "frames": 11974252, "sample_rate": 48000, "channels": 2}
```
O arquivo é `f32le` estéreo intercalado, sem cabeçalho (`frames` = tamanho ÷ 8). O WebView o lê pelo `asset:` com `Range`.

### Beats
```json
{"id": "uuid", "project_id": "uuid", "track_id": "uuid|null", "model_id": "beat_this_final0",
 "device": "cuda|cpu|cache", "processing_s": 2.0, "bpm": 137.95, "beats_per_bar": 4,
 "beats": [0.04, 0.9, 1.36], "downbeats": [0.04], "detected_bpm": 137.95, "detected_beat_count": 424,
 "edited": false, "created_at": "iso"}
```
`BeatsEdit`: `{"beats": [...], "downbeats": [...], "beats_per_bar": 4}` (`beats_per_bar` opcional; cada tempo forte precisa estar em `beats`). `AiModel` ganhou `kind`: `"separation"` ou `"beats"`.

### AiModel
```json
{"id": "htdemucs", "family": "demucs", "name": "HT Demucs", "description": "…", "version": "4.0.1",
 "license": "MIT (repositório Demucs)", "recommended": true, "sources": ["drums", "bass", "other", "vocals"],
 "size_bytes": 84141911, "installed": true, "installed_at": "iso|null", "download_job": "Job|null"}
```

### Separation
```json
{"id": "uuid", "project_id": "uuid", "source_track_id": "uuid", "model_id": "htdemucs", "model_version": "4.0.1",
 "device": "cuda|cpu|cache", "processing_s": 2.5, "output_gain": 1.0,
 "params": {"shifts": 1, "overlap": 0.25, "segment": null}, "created_at": "iso", "stems": ["Track (kind=stem)"]}
```
`stems` vem na ordem do modelo. Cada stem é uma `Track` com `kind = "stem"`, `stem_name`, FLAC 24 bits na taxa do original e `peaks_relative_path`.

`DELETE /projects/{id}` (F02): cancela os jobs ativos do projeto (aguarda até 15 s), apaga as linhas e depois a pasta `projects/<id>`. O arquivo original do usuário não é tocado.

### Track
```json
{"id": "uuid", "project_id": "uuid", "kind": "original|stem|mix", "stem_name": null,
 "relative_path": "projects/<id>/source/original.mp3", "original_filename": "Song.mp3",
 "playback_relative_path": "projects/<id>/playback/playback.flac|null",
 "peaks_relative_path": "projects/<id>/peaks/<track>.json",
 "format": "MP3", "codec": "mp3", "sample_rate": 44100, "channels": 2, "duration_s": 40.0,
 "size_bytes": 961767, "sha256": "hex",
 "gain_db": 0.0, "pan": 0.0, "muted": false, "soloed": false, "created_at": "iso"}
```
`gain_db`, `pan`, `muted` e `soloed` (F04) são o canal do mixer; só os stems os usam hoje.
Caminhos relativos ao `data_dir` (do `engine_status`), com `/`. A UI lê os arquivos pelo protocolo de assets (ADR-003).

### Arquivo de picos
```json
{"version": 1, "peaks_per_second": 200, "length": 8000, "data": [-0.41, 0.43, -0.40, 0.44]}
```
`data` intercala `[min, max]` por janela de 5 ms (mono, 24 kHz), valores em [−1, 1], 4 casas decimais.

### Marker
```json
{"id": "uuid", "project_id": "uuid", "time_s": 12.5, "label": "Refrão", "created_at": "iso"}
```

### Project
```json
{"id": "uuid", "name": "string", "created_at": "iso", "updated_at": "iso", "last_opened_at": "iso|null",
 "original_filename": "string|null", "duration_s": 0.0, "format": "MP3|null"}
```

### Job
```json
{"id": "uuid", "project_id": "uuid|null", "job_type": "string",
 "status": "pending|preparing|processing|completed|failed|cancelled",
 "progress": 0.42, "progress_label": "string|null", "result_path": "string|null",
 "error_message": "string|null", "created_at": "iso", "started_at": "iso|null", "finished_at": "iso|null"}
```
`progress` é nulo quando não existe medida real; a UI mostra então só `progress_label`.

### HardwareReport
```json
{
  "os": {"system": "Windows", "release": "11", "version": "10.0.22631", "machine": "AMD64"},
  "cpu": {"model": "string", "physical_cores": 6, "logical_cores": 12},
  "memory": {"total_bytes": 0, "available_bytes": 0},
  "gpus": [{"vendor": "nvidia", "name": "NVIDIA GeForce RTX 4060", "vram_total_mb": 8188,
            "vram_free_mb": 6789, "driver_version": "610.88", "compute_capability": "8.9"}],
  "torch": {"installed": true, "version": "string|null", "cuda_build": "string|null",
            "cuda_available": true, "cuda_functional": true, "mps_available": false, "error": "string|null"},
  "selected_device": "cuda|mps|cpu",
  "disk": {"path": "string", "total_bytes": 0, "free_bytes": 0}
}
```

## Rotas — Exportação (ADR-022)

| Método | Rota | Corpo / retorno |
|---|---|---|
| POST | `/projects/{id}/exports` | `ExportIn` → 202 `Job` (`export_audio`, fila `export`) |
| GET | `/projects/{id}/exports/{job_id}` | `ExportOut` (o `export.json` da exportação) |

`ExportIn`: `kind` (`mix`/`stems`), `format` (`wav`/`flac`/`mp3`/`m4a`), `bit_depth` (16/24, padrão 24; só sem perda), `sample_rate` (taxa do render, 8 000–192 000), `rate` (0,5–1,5), `semitones` (−12…12), `start_s` (≥ 0), `end_s` (opcional, > `start_s`), `layers` (1–7: `track_id`, `name` `^[a-z0-9_]{1,32}$`, `label` ≤ 40, `gain` 0–64, `pan` −1…1; a primeira é o original), `stem_ids` (stems a exportar em `kind = stems`, até 6).

Erros: 404 projeto ou exportação inexistente (ou `job_id` inválido); 400 camadas que não são deste projeto, ids repetidos, stems sem `stem_ids`, trecho inválido; 409 mixagem com todas as camadas mudas ou outra exportação em andamento; 422 fora dos limites; 503 sem a DLL do stretch (fora de 1,00×/0 st) ou sem o encoder do formato no FFmpeg.

`ExportOut`: `job_id`, `kind`, `format`, `format_label`, `bit_depth`, `sample_rate` (dos arquivos), `render_rate`, `rate`, `semitones`, `start_s`, `end_s`, `duration_s`, `stems_level_db`, `processing_s`, `files[]` (`name`, `label`, `relative_path`, `size_bytes`, `peak_dbfs`, `clipped_samples`, `track_id`).

## Comando Tauri (UI → Rust)

| Comando | Argumentos | Retorno |
|---|---|---|
| `engine_status` | — | `{state: "starting"|"ready"|"failed"|"stopped", version, pid, data_dir, error}` (campos nulos quando desconhecidos; `pid` é o do interpretador real, do handshake) |
| `engine_request` | `{method, path, body?}` | `{status, body}` — `path` deve começar com `/api/v1/` |
| `engine_restart` | — | novo `engine_status` |
| `save_export_files` | `{files: string[]}` (1–8 caminhos relativos ao diretório de dados) | caminho escolhido ou `null` se cancelado. Um arquivo: diálogo "Salvar como" com a extensão forçada; vários: escolha de pasta (nome livre com " (n)"). Só aceita `projects/<id>/exports/<job>/<arquivo>` com extensão de áudio, canonicalizado dentro do diretório de dados |

O Rust rejeita método fora de GET/POST/PUT/PATCH/DELETE, caminho fora de `/api/v1/`, caminho com `..`, `\`, `//`, `://` ou caracteres de controle.
