"""Pydantic contracts of the local API (mirrored in packages/shared-types/src/api.ts)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from musicallab_engine.db.models import MIX_MAX_DB, MIX_MIN_DB

SETTING_KEY_PATTERN = r"^[a-z0-9_.-]{1,64}$"


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


class HealthOut(BaseModel):
    status: Literal["ok"]
    version: str
    api: str
    uptime_s: float
    database: Literal["ok", "error"]


class StorageOut(BaseModel):
    data_dir: str
    disk_total_bytes: int
    disk_free_bytes: int
    app_data_bytes: int
    webview_cache_bytes: int
    models_bytes: int


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        if any(ord(ch) < 32 for ch in value):
            raise ValueError("name must not contain control characters")
        return value


class ProjectUpdate(ProjectCreate):
    pass


class ProjectOut(BaseModel):
    id: str
    name: str
    created_at: datetime
    updated_at: datetime
    last_opened_at: datetime | None
    # From the project's original track (null until a song is imported).
    original_filename: str | None = None
    duration_s: float | None = None
    format: str | None = None


class TrackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    kind: str
    stem_name: str | None
    relative_path: str
    original_filename: str | None
    playback_relative_path: str | None
    peaks_relative_path: str | None
    format: str | None
    codec: str | None
    sample_rate: int | None
    channels: int | None
    duration_s: float | None
    size_bytes: int | None
    sha256: str | None
    gain_db: float
    pan: float
    muted: bool
    soloed: bool
    created_at: datetime


class ImportIn(BaseModel):
    source_path: str = Field(min_length=1, max_length=4096)


class AudioFormatOut(BaseModel):
    extension: str
    label: str


class MarkerCreate(BaseModel):
    time_s: float = Field(ge=0, le=24 * 3600)
    label: str = Field(default="", max_length=80)

    @field_validator("label")
    @classmethod
    def _clean_label(cls, value: str) -> str:
        value = value.strip()
        if any(ord(ch) < 32 for ch in value):
            raise ValueError("label must not contain control characters")
        return value


class PlaybackIn(BaseModel):
    """Layers to prepare for playback at the AudioContext's sample rate (ADR-019)."""

    model_config = ConfigDict(extra="forbid")

    sample_rate: int = Field(ge=8_000, le=192_000)
    track_ids: list[str] = Field(min_length=1, max_length=8)


class PcmFileOut(BaseModel):
    """Raw float32 little-endian PCM, channels interleaved; read by the app with HTTP Range."""

    track_id: str
    relative_path: str
    frames: int
    sample_rate: int
    channels: int


class MixIn(BaseModel):
    """Partial update of one mixer channel. gain_db = MIX_MIN_DB means silence (−∞)."""

    model_config = ConfigDict(extra="forbid")

    gain_db: float | None = Field(default=None, ge=MIX_MIN_DB, le=MIX_MAX_DB, allow_inf_nan=False)
    pan: float | None = Field(default=None, ge=-1, le=1, allow_inf_nan=False)
    muted: bool | None = None
    soloed: bool | None = None


class MarkerUpdate(BaseModel):
    time_s: float | None = Field(default=None, ge=0, le=24 * 3600)
    label: str | None = Field(default=None, max_length=80)

    @field_validator("label")
    @classmethod
    def _clean_label(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if any(ord(ch) < 32 for ch in value):
            raise ValueError("label must not contain control characters")
        return value


class MarkerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    time_s: float
    label: str
    created_at: datetime


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str | None
    job_type: str
    status: str
    progress: float | None
    progress_label: str | None
    result_path: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ImportOut(BaseModel):
    project: ProjectOut
    job: JobOut


class SettingIn(BaseModel):
    value: Any


class SettingOut(BaseModel):
    key: str
    value: Any


class ModelOut(BaseModel):
    id: str
    family: str
    name: str
    description: str
    version: str
    license: str
    recommended: bool
    # "separation", "beats" (F05), "chords" (F06) or "runtime" (F07, the GPU pack): which screen
    # uses the model.
    kind: str
    sources: list[str]
    size_bytes: int
    installed: bool
    installed_at: datetime | None
    # Active download job, if any (pending/processing).
    download_job: JobOut | None
    # False when this machine cannot use it (GPU pack: no NVIDIA driver with CUDA 13, or an engine
    # that already has its own CUDA torch); the reason is shown instead of the download button.
    available: bool = True
    unavailable_reason: str | None = None
    # GPU pack only: the running engine imported torch from it (False = installed, restart needed).
    active: bool | None = None


class SeparateIn(BaseModel):
    model_id: str = Field(pattern=r"^[a-z0-9_]{1,64}$")


class SeparationOut(BaseModel):
    id: str
    project_id: str
    source_track_id: str
    model_id: str
    model_version: str
    device: str
    processing_s: float
    output_gain: float
    params: dict[str, Any]
    created_at: datetime
    stems: list[TrackOut]


class SeparateOut(BaseModel):
    """Either a job was started, or an identical separation already exists in the project."""

    job: JobOut | None
    separation: SeparationOut | None


# -- beats (Phase 05, ADR-018) ---------------------------------------------------------
class BeatsOut(BaseModel):
    id: str
    project_id: str
    track_id: str | None
    model_id: str
    device: str
    processing_s: float
    bpm: float | None
    beats_per_bar: int
    beats: list[float]
    downbeats: list[float]
    detected_bpm: float | None
    detected_beat_count: int
    edited: bool
    created_at: datetime


class AnalyzeBeatsIn(BaseModel):
    model_id: str = Field(pattern=r"^[a-z0-9_]{1,64}$")


class AnalyzeBeatsOut(BaseModel):
    """Either a job was started, or the song was already analysed (here or in another project)."""

    job: JobOut | None
    beats: BeatsOut | None


class BeatsEdit(BaseModel):
    """The whole edited grid (the UI applies half/double/shift/tap and sends the result)."""

    model_config = ConfigDict(extra="forbid")

    beats: list[float] = Field(max_length=20_000)
    downbeats: list[float] = Field(max_length=20_000)
    beats_per_bar: int | None = Field(default=None, ge=1, le=12)


# -- chords, key and structure (Phase 06, ADR-020) -------------------------------------
class ChordSegmentOut(BaseModel):
    start: float
    end: float
    # Harte label as written by the model: "C:maj", "A:min7", "G:maj/3", "N" (no chord).
    label: str
    confidence: float


class KeyCandidateOut(BaseModel):
    key: str
    score: float


class KeyOut(BaseModel):
    key: str  # "C:maj", "A:min"
    tonic: str
    pc: int
    mode: str  # "major" | "minor"
    score: float
    confidence: float
    candidates: list[KeyCandidateOut]


class KeyRegionOut(BaseModel):
    start: float
    end: float
    key: str
    tonic: str
    pc: int
    mode: str
    confidence: float


class SectionOut(BaseModel):
    start: float
    end: float
    label: str  # "A", "B"...: equal letters sound alike; no "verse"/"chorus" names


class ChordsOut(BaseModel):
    id: str
    project_id: str
    track_id: str | None
    model_id: str
    device: str
    processing_s: float
    chords: list[ChordSegmentOut]
    key: KeyOut | None
    keys: list[KeyRegionOut]
    sections: list[SectionOut]
    created_at: datetime


class AnalyzeChordsIn(BaseModel):
    model_id: str = Field(pattern=r"^[a-z0-9_]{1,64}$")


class AnalyzeChordsOut(BaseModel):
    """Either a job was started, or the song was already analysed (here or in another project)."""

    job: JobOut | None
    chords: ChordsOut | None


# -- export (ADR-022) ------------------------------------------------------------------------
class ExportLayerIn(BaseModel):
    """One AudioEngine layer as it plays now: gain and pan exactly as the app sets them."""

    model_config = ConfigDict(extra="forbid")

    track_id: str = Field(min_length=1, max_length=36)
    name: str = Field(pattern=r"^[a-z0-9_]{1,32}$")
    label: str = Field(default="", max_length=40)
    gain: float = Field(ge=0, le=64, allow_inf_nan=False)
    pan: float = Field(ge=-1, le=1, allow_inf_nan=False)


class ExportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["mix", "stems"]
    format: Literal["wav", "flac", "mp3", "m4a"]
    bit_depth: Literal[16, 24] = 24
    sample_rate: int = Field(ge=8_000, le=192_000)
    rate: float = Field(ge=0.5, le=1.5, allow_inf_nan=False)
    semitones: int = Field(ge=-12, le=12)
    start_s: float = Field(default=0, ge=0, allow_inf_nan=False)
    end_s: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    layers: list[ExportLayerIn] = Field(min_length=1, max_length=7)
    stem_ids: list[str] = Field(default_factory=list, max_length=6)


class ExportFileOut(BaseModel):
    name: str
    label: str
    relative_path: str
    size_bytes: int
    peak_dbfs: float | None
    clipped_samples: int
    track_id: str | None


class ExportOut(BaseModel):
    job_id: str
    project_id: str
    kind: str
    format: str
    format_label: str
    bit_depth: int | None
    sample_rate: int
    render_rate: int
    rate: float
    semitones: int
    start_s: float
    end_s: float
    duration_s: float
    stems_level_db: float
    processing_s: float
    files: list[ExportFileOut]
