package com.example.healthbridge.data.model

import kotlinx.serialization.Serializable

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

@Serializable
data class HealthPayload(
    val schemaVersion: Int = 1,
    val deviceModel: String,
    val exportedAt: String,
    val windowStart: String,
    val windowEnd: String,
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

@Serializable
data class HealthSummary(
    val steps: Long? = null,
    val distanceMeters: Double? = null,
    val activeCaloriesKcal: Double? = null,
    val totalCaloriesKcal: Double? = null,
    val latestHeartRateBpm: Long? = null,
    val averageHeartRateBpm: Double? = null,
    val latestRestingHeartRateBpm: Long? = null,
    val latestSpo2Percent: Double? = null,
    val lastSleepMinutes: Long? = null,
    val latestWeightKg: Double? = null,
    val latestBodyFatPercent: Double? = null,
    val workoutCount: Int = 0,
    val yearToDateSteps: Long? = null,
    val monthToDateSteps: Long? = null,
    val dailyAverageSteps: Double? = null,
    val yearlyStepGoal: Long = 4_000_000L
)

@Serializable
data class StepsEntry(
    val startTime: String,
    val endTime: String,
    val count: Long,
    val source: String
)

@Serializable
data class DistanceEntry(
    val startTime: String,
    val endTime: String,
    val meters: Double,
    val source: String
)

@Serializable
data class HeartRateEntry(
    val time: String,
    val bpm: Long,
    val source: String
)

@Serializable
data class OxygenSaturationEntry(
    val time: String,
    val percent: Double,
    val source: String
)

@Serializable
data class SleepSessionEntry(
    val startTime: String,
    val endTime: String,
    val durationMinutes: Long,
    val title: String? = null,
    val stages: List<SleepStageEntry> = emptyList(),
    val source: String
)

@Serializable
data class SleepStageEntry(
    val startTime: String,
    val endTime: String,
    val stage: String
)

@Serializable
data class ExerciseSessionEntry(
    val startTime: String,
    val endTime: String,
    val durationMinutes: Long,
    val type: String,
    val title: String? = null,
    val source: String
)

@Serializable
data class CaloriesEntry(
    val startTime: String,
    val endTime: String,
    val kcal: Double,
    val source: String
)

@Serializable
data class WeightEntry(
    val time: String,
    val kg: Double,
    val source: String
)

@Serializable
data class BodyFatEntry(
    val time: String,
    val percent: Double,
    val source: String
)

@Serializable
data class SyncResultSnapshot(
    val timestampEpochMs: Long,
    val success: Boolean,
    val httpStatusCode: Int? = null,
    val recordCount: Int = 0,
    val message: String
)
