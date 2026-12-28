package com.example.healthbridge.data.model

import kotlinx.serialization.Serializable

/**
 * High-level metric groups the user can individually enable or disable in Settings.
 *
 * Each category maps to one or more Health Connect read permissions in
 * [com.example.healthbridge.data.health.HealthConnectRepository.CATEGORY_PERMISSIONS].
 */
enum class MetricCategory(
    val label: String,
    val description: String
) {
    STEPS_AND_DISTANCE(
        label = "Steps & Distance",
        description = "Daily step counts and distance covered"
    ),
    HEART_RATE(
        label = "Heart Rate & SpO2",
        description = "Heart rate samples, resting HR, and oxygen saturation"
    ),
    SLEEP(
        label = "Sleep",
        description = "Sleep sessions and stage breakdowns"
    ),
    EXERCISES(
        label = "Workouts",
        description = "Exercise sessions, types, and durations"
    ),
    CALORIES(
        label = "Calories",
        description = "Active and total calories burned"
    ),
    BODY_COMPOSITION(
        label = "Weight & Body Fat",
        description = "Weight and body fat percentage readings"
    )
}

/**
 * Top-level JSON document posted to the Raspberry Pi endpoint (`POST /api/health`).
 *
 * Contains both pre-aggregated [summary] KPIs for instant dashboard rendering and raw
 * time-series record lists for charts (Heart Rate Trend, Steps by Hour, Sleep Stages).
 */
@Serializable
data class HealthPayload(
    /** Wire format version checked by the server to support future schema migrations. */
    val schemaVersion: Int = 1,
    /** Human-readable phone model (e.g., `"samsung SM-S918U"`). */
    val deviceModel: String,
    /** ISO-8601 UTC timestamp when this export was generated. */
    val exportedAt: String,
    /** ISO-8601 UTC start of the raw record lookback window. */
    val windowStart: String,
    /** ISO-8601 UTC end of the raw record lookback window (typically `exportedAt`). */
    val windowEnd: String,
    /** Deduplicated today, month-to-date, and year-to-date KPI totals. */
    val summary: HealthSummary = HealthSummary(),
    val steps: List<StepsEntry> = emptyList(),
    val distance: List<DistanceEntry> = emptyList(),
    val heartRate: List<HeartRateEntry> = emptyList(),
    val restingHeartRate: List<HeartRateEntry> = emptyList(),
    val oxygenSaturation: List<OxygenSaturationEntry> = emptyList(),
    val sleep: List<SleepSessionEntry> = emptyList(),
    val exercises: List<ExerciseSessionEntry> = emptyList(),
    val activeCalories: List<CaloriesEntry> = emptyList(),
    val totalCalories: List<CaloriesEntry> = emptyList(),
    val weight: List<WeightEntry> = emptyList(),
    val bodyFat: List<BodyFatEntry> = emptyList()
) {
    /** Total number of raw records across all metric lists in this payload. */
    val totalRecordCount: Int
        get() = steps.size +
            distance.size +
            heartRate.size +
            restingHeartRate.size +
            oxygenSaturation.size +
            sleep.size +
            exercises.size +
            activeCalories.size +
            totalCalories.size +
            weight.size +
            bodyFat.size
}

/**
 * Aggregated headline metrics displayed in the Android preview and Raspberry Pi KPI cards.
 *
 * Nullable fields indicate that a metric category was disabled, unpermitted, or has no data yet.
 */
@Serializable
data class HealthSummary(
    /** Deduplicated step total from local midnight to `exportedAt`. */
    val steps: Long? = null,
    /** Deduplicated distance in meters from local midnight to `exportedAt`. */
    val distanceMeters: Double? = null,
    /** Deduplicated active calories burned (kcal) today, excluding BMR. */
    val activeCaloriesKcal: Double? = null,
    /** Deduplicated total calories burned (kcal) today, including resting BMR. */
    val totalCaloriesKcal: Double? = null,
    val latestHeartRateBpm: Long? = null,
    val averageHeartRateBpm: Double? = null,
    val latestRestingHeartRateBpm: Long? = null,
    val latestSpo2Percent: Double? = null,
    /** Duration of the most recent sleep session in minutes. */
    val lastSleepMinutes: Long? = null,
    val latestWeightKg: Double? = null,
    val latestBodyFatPercent: Double? = null,
    val workoutCount: Int = 0,
    /** Aggregated step count from January 1 (local time) through `exportedAt`. */
    val yearToDateSteps: Long? = null,
    /** Aggregated step count from the 1st of the current month through `exportedAt`. */
    val monthToDateSteps: Long? = null,
    /** Average daily steps for the current calendar year (`yearToDateSteps / dayOfYear`). */
    val dailyAverageSteps: Double? = null,
    /** User-configured yearly step goal rendered as the progress bar target on the Pi. */
    val yearlyStepGoal: Long = 4_000_000L
)

/** Raw step interval reported by a specific data source package (e.g., Samsung Health). */
@Serializable
data class StepsEntry(
    val startTime: String,
    val endTime: String,
    val count: Long,
    val source: String
)

/** Raw distance interval in meters. */
@Serializable
data class DistanceEntry(
    val startTime: String,
    val endTime: String,
    val meters: Double,
    val source: String
)

/** Single instantaneous heart rate or resting heart rate measurement in beats per minute. */
@Serializable
data class HeartRateEntry(
    val time: String,
    val bpm: Long,
    val source: String
)

/** Single blood oxygen saturation (SpO2) reading as a percentage (0–100). */
@Serializable
data class OxygenSaturationEntry(
    val time: String,
    val percent: Double,
    val source: String
)

/** Full sleep session along with its individual stage breakdown (Light, Deep, REM, Awake). */
@Serializable
data class SleepSessionEntry(
    val startTime: String,
    val endTime: String,
    val durationMinutes: Long,
    val title: String? = null,
    val stages: List<SleepStageEntry> = emptyList(),
    val source: String
)

/** Individual sleep stage interval nested inside a [SleepSessionEntry]. */
@Serializable
data class SleepStageEntry(
    val startTime: String,
    val endTime: String,
    val stage: String
)

/** Recorded workout session with normalized type label (e.g., `"RUNNING"`, `"WALKING"`). */
@Serializable
data class ExerciseSessionEntry(
    val startTime: String,
    val endTime: String,
    val durationMinutes: Long,
    val type: String,
    val title: String? = null,
    val source: String
)

/** Active or total energy expenditure over a time interval in kilocalories. */
@Serializable
data class CaloriesEntry(
    val startTime: String,
    val endTime: String,
    val kcal: Double,
    val source: String
)

/** Point-in-time body weight reading in kilograms. */
@Serializable
data class WeightEntry(
    val time: String,
    val kg: Double,
    val source: String
)

/** Point-in-time body fat percentage reading. */
@Serializable
data class BodyFatEntry(
    val time: String,
    val percent: Double,
    val source: String
)

/** Persisted summary of a manual or background sync attempt shown in Status and Sync Log. */
@Serializable
data class SyncResultSnapshot(
    val timestampEpochMs: Long,
    val success: Boolean,
    val httpStatusCode: Int? = null,
    val recordCount: Int = 0,
    val message: String,
    /** How this sync was initiated (e.g., `"Manual"`, `"Background"`, `"Background (retry 1)"`). */
    val trigger: String = "Manual"
)
