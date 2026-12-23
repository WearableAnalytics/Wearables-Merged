from datetime import date, datetime, timedelta
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, model_validator


class DeviceInfo(BaseModel):
    platform: str
    deviceId: str
    authorizationToken: Optional[str] = ""


class BatchInfo(BaseModel):
    collectionStart: datetime
    collectionEnd: datetime
    lastSendTime: Optional[datetime] = None


def format_utc_offset(offset: Optional[timedelta]) -> Optional[str]:
    """Formats an offset as +HH:MM, or returns None when it is missing or not usable"""
    if offset is None:
        return None
    minutes, rest = divmod(int(offset.total_seconds()), 60)
    if rest or abs(minutes) >= 15 * 60:
        return None
    return f"{'-' if minutes < 0 else '+'}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


class SourceRecord(BaseModel):
    sourceRecordId: Optional[str] = Field(default=None, min_length=1, max_length=512)
    sourceDeviceId: Optional[str] = Field(default=None, min_length=1, max_length=512)
    # Local UTC offset at the start of the reading. None means unknown, never UTC.
    localUtcOffset: Optional[str] = None

    @model_validator(mode="after")
    def keep_sent_offset(self):
        """Keeps the offset of the start time. Plain UTC does not tell the local time."""
        start = next(
            (v for n in ("timestamp", "periodStart", "startTime") if (v := getattr(self, n, None)) is not None), None
        )
        if self.localUtcOffset is None and start is not None and start.utcoffset():
            self.localUtcOffset = format_utc_offset(start.utcoffset())
        return self


class InstantaneousMeasurement(SourceRecord):
    type: str
    value: float
    unit: str
    timestamp: datetime
    metadata: Optional[Dict[str, Any]] = None


class CumulativeMeasurement(SourceRecord):
    type: str
    value: float
    unit: str
    periodStart: datetime
    periodEnd: datetime
    duration: int
    metadata: Optional[Dict[str, Any]] = None


class DurationMeasurement(SourceRecord):
    type: str
    value: float
    unit: str
    startTime: datetime
    endTime: datetime
    durationMinutes: float
    metadata: Optional[Dict[str, Any]] = None


class WaveformMeasurement(BaseModel):
    """Represents a high-frequency sensor recording of arbitrary duration"""
    type: str = "ELECTROCARDIOGRAM"
    unit: str = "MICROVOLTS"
    startTime: datetime
    endTime: datetime
    durationSeconds: float
    samplingFrequencyHz: float
    classification: Optional[str] = None
    meanHeartRate: Optional[float] = None
    leadName: Optional[str] = "LEAD_I"
    samples: List[float] = Field(default_factory=list)


class Measurements(BaseModel):
    instantaneous: List[InstantaneousMeasurement] = Field(default_factory=list)
    cumulative: List[CumulativeMeasurement] = Field(default_factory=list)
    duration: List[DurationMeasurement] = Field(default_factory=list)
    waveforms: List[WaveformMeasurement] = Field(default_factory=list)


class IngestPayload(BaseModel):
    deviceInfo: DeviceInfo
    batchInfo: BatchInfo
    measurements: Measurements
    sourceName: str
    sourcePlatform: Optional[str] = None
    sourceId: Optional[str] = None
    participantId: Optional[str] = None
    totalStepsToday: Optional[int] = None
    timestamp: datetime


class OAuthInitRequest(BaseModel):
    device_timezone: Optional[str] = None
    redirect_uri: Optional[str] = None
    return_url: Optional[str] = None
    allow_pre_auth: bool = False


class SyncRequest(BaseModel):
    target_date: Optional[date] = None
    polar_date: Optional[date] = None
    patient_id: str
    credentials: Dict[str, Any] = Field(default_factory=dict)
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None

    @property
    def requested_date(self) -> Optional[date]:
        return self.target_date or self.polar_date


class SyncResponse(BaseModel):
    provider: str
    patient_id: str
    status: str
    instantaneous_count: int
    cumulative_count: int
    duration_count: int
    waveform_count: int = 0
    published_to_kafka: bool
    timestamp: datetime


class HistoryBackfillRequest(BaseModel):
    patient_id: str
    target_date: Optional[date] = None
    polar_date: Optional[date] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    days: int = Field(default=30, ge=1, le=365)
    data_types: Optional[List[str]] = None
    allow_pre_auth: bool = False

    @property
    def requested_date(self) -> Optional[date]:
        return self.target_date or self.polar_date


class HistoryBackfillResponse(BaseModel):
    provider: str
    patient_id: str
    status: str
    start_time: datetime
    end_time: datetime
    pre_auth_applied: bool
    triggered: List[str] = Field(default_factory=list)
    already_requested: List[str] = Field(default_factory=list)
    skipped: Dict[str, str] = Field(default_factory=dict)
    failed: Dict[str, str] = Field(default_factory=dict)
    records_accepted: Optional[int] = None


class PreAuthConsentRequest(BaseModel):
    allow_pre_auth_history: bool


class SyncPreferencesRequest(BaseModel):
    local_health_sync_enabled: bool
