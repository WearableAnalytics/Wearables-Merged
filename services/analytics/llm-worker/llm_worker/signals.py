"""Names of the gold serving data (see vitals/catalog.yaml for labels, units and meaning).

`Signal`: a daily metric (`vitals.daily_values.metric`), what rules watch. `SeriesSignal`: a signal with 5-minute
buckets (`vitals.series_5min.signal`). Kept as literals so the rule schema lists them; a test keeps them equal to the
catalog.
"""

from typing import Literal

Signal = Literal[
    "rhr",
    "hrv_sdnn",
    "hrv_rmssd",
    "resp_rate",
    "spo2",
    "skin_temp_delta",
    "steps",
    "active_hours",
    "sedentary_wake_hours",
    "night_steps",
    "acrophase_hour",
    "iv_steps",
    "awake_hr",
    "sleep_minutes",
    "inbed_minutes",
    "sleep_efficiency",
    "bedtime",
    "wake_time",
    "sleep_midpoint",
]
SeriesSignal = Literal["hr", "hrv_rmssd", "spo2", "resp_rate", "steps"]
