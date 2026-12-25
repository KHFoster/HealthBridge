package com.example.healthbridge.data.health

import android.content.Context
import android.os.Build
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.HealthConnectFeatures
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.ActiveCaloriesBurnedRecord
import androidx.health.connect.client.records.BodyFatRecord
import androidx.health.connect.client.records.DistanceRecord
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.HeartRateRecord
import androidx.health.connect.client.records.OxygenSaturationRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.RestingHeartRateRecord
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.records.TotalCaloriesBurnedRecord
import androidx.health.connect.client.records.WeightRecord
import androidx.health.connect.client.request.AggregateRequest
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import com.example.healthbridge.data.model.BodyFatEntry
import com.example.healthbridge.data.model.CaloriesEntry
import com.example.healthbridge.data.model.DistanceEntry
import com.example.healthbridge.data.model.ExerciseSessionEntry
import com.example.healthbridge.data.model.HealthPayload
import com.example.healthbridge.data.model.HealthSummary
import com.example.healthbridge.data.model.HeartRateEntry
import com.example.healthbridge.data.model.MetricCategory
import com.example.healthbridge.data.model.OxygenSaturationEntry
import com.example.healthbridge.data.model.SleepSessionEntry
import com.example.healthbridge.data.model.SleepStageEntry
import com.example.healthbridge.data.model.StepsEntry
import com.example.healthbridge.data.model.WeightEntry
import com.example.healthbridge.data.preferences.SyncSettings
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import kotlin.math.roundToLong
import kotlin.reflect.KClass

enum class HealthConnectAvailability {
    AVAILABLE,
    UPDATE_REQUIRED,
    UNAVAILABLE
}

data class PermissionStatus(
    val availability: HealthConnectAvailability,
    val grantedPermissions: Set<String>,
    val missingCategoryPermissions: Set<String>,
    val isBackgroundReadSupported: Boolean,
    val isBackgroundReadGranted: Boolean,
    val isHistoryReadSupported: Boolean = false,
    val isHistoryReadGranted: Boolean = false
) {
    val allRequiredGranted: Boolean
        get() = availability == HealthConnectAvailability.AVAILABLE && missingCategoryPermissions.isEmpty()
}

class HealthConnectRepository(private val context: Context) {

    private val client: HealthConnectClient?
        get() = if (getAvailability() == HealthConnectAvailability.AVAILABLE) {
            HealthConnectClient.getOrCreate(context)
        } else {
            null
        }

    fun getAvailability(): HealthConnectAvailability =
        when (HealthConnectClient.getSdkStatus(context, PROVIDER_PACKAGE_NAME)) {
            HealthConnectClient.SDK_AVAILABLE -> HealthConnectAvailability.AVAILABLE
            HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED ->
                HealthConnectAvailability.UPDATE_REQUIRED
            else -> HealthConnectAvailability.UNAVAILABLE
        }

    fun permissionsFor(categories: Set<MetricCategory>): Set<String> = buildSet {
        categories.forEach { category ->
            addAll(CATEGORY_PERMISSIONS[category].orEmpty())
        }
    }

    fun requestablePermissions(
        categories: Set<MetricCategory>,
        includeBackground: Boolean,
        includeHistory: Boolean = true
    ): Set<String> = buildSet {
        addAll(permissionsFor(categories))
        if (includeBackground && isBackgroundReadSupported()) {
            add(BACKGROUND_READ_PERMISSION)
        }
        if (includeHistory && MetricCategory.STEPS_AND_DISTANCE in categories && isHistoryReadSupported()) {
            add(HISTORY_READ_PERMISSION)
        }
    }

    fun isBackgroundReadSupported(): Boolean {
        val hc = client ?: return false
        return hc.features.getFeatureStatus(
            HealthConnectFeatures.FEATURE_READ_HEALTH_DATA_IN_BACKGROUND
        ) == HealthConnectFeatures.FEATURE_STATUS_AVAILABLE
    }

    fun isHistoryReadSupported(): Boolean {
        val hc = client ?: return false
        return hc.features.getFeatureStatus(
            HealthConnectFeatures.FEATURE_READ_HEALTH_DATA_HISTORY
        ) == HealthConnectFeatures.FEATURE_STATUS_AVAILABLE
    }

    suspend fun getPermissionStatus(enabledMetrics: Set<MetricCategory>): PermissionStatus {
        val availability = getAvailability()
        if (availability != HealthConnectAvailability.AVAILABLE) {
            return PermissionStatus(
                availability = availability,
                grantedPermissions = emptySet(),
                missingCategoryPermissions = permissionsFor(enabledMetrics),
                isBackgroundReadSupported = false,
                isBackgroundReadGranted = false,
                isHistoryReadSupported = false,
                isHistoryReadGranted = false
            )
        }

        val hc = client ?: return PermissionStatus(
            availability = HealthConnectAvailability.UNAVAILABLE,
            grantedPermissions = emptySet(),
            missingCategoryPermissions = permissionsFor(enabledMetrics),
            isBackgroundReadSupported = false,
            isBackgroundReadGranted = false,
            isHistoryReadSupported = false,
            isHistoryReadGranted = false
        )

        val granted = hc.permissionController.getGrantedPermissions()
        val required = permissionsFor(enabledMetrics)
        val bgSupported = isBackgroundReadSupported()
        val historySupported = isHistoryReadSupported()
        return PermissionStatus(
            availability = availability,
            grantedPermissions = granted,
            missingCategoryPermissions = required - granted,
            isBackgroundReadSupported = bgSupported,
            isBackgroundReadGranted = bgSupported && BACKGROUND_READ_PERMISSION in granted,
            isHistoryReadSupported = historySupported,
            isHistoryReadGranted = historySupported && HISTORY_READ_PERMISSION in granted
        )
    }

    suspend fun readPayload(
        enabledMetrics: Set<MetricCategory>,
        lookbackDays: Int,
        yearlyStepGoal: Long = SyncSettings.DEFAULT_YEARLY_STEP_GOAL,
        now: Instant = Instant.now(),
        zoneId: ZoneId = ZoneId.systemDefault()
    ): HealthPayload {
        val hc = client ?: error("Health Connect is not available on this device.")
        val granted = hc.permissionController.getGrantedPermissions()

        val todayDate = LocalDate.now(zoneId)
        val startOfToday = todayDate.atStartOfDay(zoneId).toInstant()
        val startOfMonth = todayDate.withDayOfMonth(1).atStartOfDay(zoneId).toInstant()
        val startOfYear = todayDate.withDayOfYear(1).atStartOfDay(zoneId).toInstant()
        val windowStart = now.minus(Duration.ofDays(lookbackDays.coerceIn(1, 30).toLong()))
        val range = TimeRangeFilter.between(windowStart, now)
        val todayRange = TimeRangeFilter.between(startOfToday, now)
        val monthRange = TimeRangeFilter.between(startOfMonth, now)
        val yearRange = TimeRangeFilter.between(startOfYear, now)

        val steps = if (MetricCategory.STEPS_AND_DISTANCE in enabledMetrics && READ_STEPS in granted) {
            readAllRecords(hc, StepsRecord::class, range).map { record ->
                StepsEntry(
                    startTime = record.startTime.toString(),
                    endTime = record.endTime.toString(),
                    count = record.count,
                    source = record.metadata.dataOrigin.packageName
                )
            }
        } else {
            emptyList()
        }

        val distance = if (MetricCategory.STEPS_AND_DISTANCE in enabledMetrics && READ_DISTANCE in granted) {
            readAllRecords(hc, DistanceRecord::class, range).map { record ->
                DistanceEntry(
                    startTime = record.startTime.toString(),
                    endTime = record.endTime.toString(),
                    meters = record.distance.inMeters.roundTo(2),
                    source = record.metadata.dataOrigin.packageName
                )
            }
        } else {
            emptyList()
        }

        val heartRate = if (MetricCategory.HEART_RATE in enabledMetrics && READ_HEART_RATE in granted) {
            readAllRecords(hc, HeartRateRecord::class, range).flatMap { record ->
                val source = record.metadata.dataOrigin.packageName
                record.samples.map { sample ->
                    HeartRateEntry(
                        time = sample.time.toString(),
                        bpm = sample.beatsPerMinute,
                        source = source
                    )
                }
            }.sortedBy { it.time }
        } else {
            emptyList()
        }

        val restingHeartRate = if (MetricCategory.HEART_RATE in enabledMetrics && READ_RESTING_HEART_RATE in granted) {
            readAllRecords(hc, RestingHeartRateRecord::class, range).map { record ->
                HeartRateEntry(
                    time = record.time.toString(),
                    bpm = record.beatsPerMinute,
                    source = record.metadata.dataOrigin.packageName
                )
            }.sortedBy { it.time }
        } else {
            emptyList()
        }

        val oxygenSaturation = if (MetricCategory.HEART_RATE in enabledMetrics && READ_OXYGEN_SATURATION in granted) {
            readAllRecords(hc, OxygenSaturationRecord::class, range).map { record ->
                OxygenSaturationEntry(
                    time = record.time.toString(),
                    percent = record.percentage.value.roundTo(2),
                    source = record.metadata.dataOrigin.packageName
                )
            }.sortedBy { it.time }
        } else {
            emptyList()
        }

        val sleep = if (MetricCategory.SLEEP in enabledMetrics && READ_SLEEP in granted) {
            readAllRecords(hc, SleepSessionRecord::class, range).map { record ->
                SleepSessionEntry(
                    startTime = record.startTime.toString(),
                    endTime = record.endTime.toString(),
                    durationMinutes = Duration.between(record.startTime, record.endTime).toMinutes(),
                    title = record.title,
                    stages = record.stages.map { stage ->
                        SleepStageEntry(
                            startTime = stage.startTime.toString(),
                            endTime = stage.endTime.toString(),
                            stage = mapSleepStage(stage.stage)
                        )
                    },
                    source = record.metadata.dataOrigin.packageName
                )
            }.sortedBy { it.startTime }
        } else {
            emptyList()
        }

        val exercises = if (MetricCategory.EXERCISES in enabledMetrics && READ_EXERCISE in granted) {
            readAllRecords(hc, ExerciseSessionRecord::class, range).map { record ->
                ExerciseSessionEntry(
                    startTime = record.startTime.toString(),
                    endTime = record.endTime.toString(),
                    durationMinutes = Duration.between(record.startTime, record.endTime).toMinutes(),
                    type = mapExerciseType(record.exerciseType),
                    title = record.title,
                    source = record.metadata.dataOrigin.packageName
                )
            }.sortedBy { it.startTime }
        } else {
            emptyList()
        }

        val activeCalories = if (MetricCategory.CALORIES in enabledMetrics && READ_ACTIVE_CALORIES in granted) {
            readAllRecords(hc, ActiveCaloriesBurnedRecord::class, range).map { record ->
                CaloriesEntry(
                    startTime = record.startTime.toString(),
                    endTime = record.endTime.toString(),
                    kcal = record.energy.inKilocalories.roundTo(2),
                    source = record.metadata.dataOrigin.packageName
                )
            }
        } else {
            emptyList()
        }

        val totalCalories = if (MetricCategory.CALORIES in enabledMetrics && READ_TOTAL_CALORIES in granted) {
            readAllRecords(hc, TotalCaloriesBurnedRecord::class, range).map { record ->
                CaloriesEntry(
                    startTime = record.startTime.toString(),
                    endTime = record.endTime.toString(),
                    kcal = record.energy.inKilocalories.roundTo(2),
                    source = record.metadata.dataOrigin.packageName
                )
            }
        } else {
            emptyList()
        }

        val weight = if (MetricCategory.BODY_COMPOSITION in enabledMetrics && READ_WEIGHT in granted) {
            readAllRecords(hc, WeightRecord::class, range).map { record ->
                WeightEntry(
                    time = record.time.toString(),
                    kg = record.weight.inKilograms.roundTo(2),
                    source = record.metadata.dataOrigin.packageName
                )
            }.sortedBy { it.time }
        } else {
            emptyList()
        }

        val bodyFat = if (MetricCategory.BODY_COMPOSITION in enabledMetrics && READ_BODY_FAT in granted) {
            readAllRecords(hc, BodyFatRecord::class, range).map { record ->
                BodyFatEntry(
                    time = record.time.toString(),
                    percent = record.percentage.value.roundTo(2),
                    source = record.metadata.dataOrigin.packageName
                )
            }.sortedBy { it.time }
        } else {
            emptyList()
        }

        // Compute deduplicated today totals via Health Connect aggregate APIs where permitted
        val todaySteps = if (MetricCategory.STEPS_AND_DISTANCE in enabledMetrics && READ_STEPS in granted) {
            runCatching {
                hc.aggregate(
                    AggregateRequest(
                        metrics = setOf(StepsRecord.COUNT_TOTAL),
                        timeRangeFilter = todayRange
                    )
                )[StepsRecord.COUNT_TOTAL]
            }.getOrNull() ?: steps.sumOf { it.count }
        } else null

        val todayDistance = if (MetricCategory.STEPS_AND_DISTANCE in enabledMetrics && READ_DISTANCE in granted) {
            runCatching {
                hc.aggregate(
                    AggregateRequest(
                        metrics = setOf(DistanceRecord.DISTANCE_TOTAL),
                        timeRangeFilter = todayRange
                    )
                )[DistanceRecord.DISTANCE_TOTAL]?.inMeters?.roundTo(2)
            }.getOrNull() ?: distance.sumOf { it.meters }.roundTo(2)
        } else null

        val todayActiveCalories = if (MetricCategory.CALORIES in enabledMetrics && READ_ACTIVE_CALORIES in granted) {
            runCatching {
                hc.aggregate(
                    AggregateRequest(
                        metrics = setOf(ActiveCaloriesBurnedRecord.ACTIVE_CALORIES_TOTAL),
                        timeRangeFilter = todayRange
                    )
                )[ActiveCaloriesBurnedRecord.ACTIVE_CALORIES_TOTAL]?.inKilocalories?.roundTo(1)
            }.getOrNull() ?: activeCalories.sumOf { it.kcal }.roundTo(1)
        } else null

        val todayTotalCalories = if (MetricCategory.CALORIES in enabledMetrics && READ_TOTAL_CALORIES in granted) {
            runCatching {
                hc.aggregate(
                    AggregateRequest(
                        metrics = setOf(TotalCaloriesBurnedRecord.ENERGY_TOTAL),
                        timeRangeFilter = todayRange
                    )
                )[TotalCaloriesBurnedRecord.ENERGY_TOTAL]?.inKilocalories?.roundTo(1)
            }.getOrNull() ?: totalCalories.sumOf { it.kcal }.roundTo(1)
        } else null

        val yearToDateSteps = if (MetricCategory.STEPS_AND_DISTANCE in enabledMetrics && READ_STEPS in granted) {
            runCatching {
                hc.aggregate(
                    AggregateRequest(
                        metrics = setOf(StepsRecord.COUNT_TOTAL),
                        timeRangeFilter = yearRange
                    )
                )[StepsRecord.COUNT_TOTAL]
            }.getOrNull() ?: todaySteps
        } else null

        val monthToDateSteps = if (MetricCategory.STEPS_AND_DISTANCE in enabledMetrics && READ_STEPS in granted) {
            runCatching {
                hc.aggregate(
                    AggregateRequest(
                        metrics = setOf(StepsRecord.COUNT_TOTAL),
                        timeRangeFilter = monthRange
                    )
                )[StepsRecord.COUNT_TOTAL]
            }.getOrNull() ?: todaySteps
        } else null

        val dayOfYear = todayDate.dayOfYear.coerceAtLeast(1)
        val dailyAverageSteps = yearToDateSteps?.let { (it.toDouble() / dayOfYear).roundTo(1) }

        val avgHeartRate = if (heartRate.isNotEmpty()) {
            heartRate.map { it.bpm }.average().roundTo(1)
        } else null

        val summary = HealthSummary(
            steps = todaySteps,
            distanceMeters = todayDistance,
            activeCaloriesKcal = todayActiveCalories,
            totalCaloriesKcal = todayTotalCalories,
            latestHeartRateBpm = heartRate.lastOrNull()?.bpm,
            averageHeartRateBpm = avgHeartRate,
            latestRestingHeartRateBpm = restingHeartRate.lastOrNull()?.bpm,
            latestSpo2Percent = oxygenSaturation.lastOrNull()?.percent,
            lastSleepMinutes = sleep.lastOrNull()?.durationMinutes,
            latestWeightKg = weight.lastOrNull()?.kg,
            latestBodyFatPercent = bodyFat.lastOrNull()?.percent,
            workoutCount = exercises.size,
            yearToDateSteps = yearToDateSteps,
            monthToDateSteps = monthToDateSteps,
            dailyAverageSteps = dailyAverageSteps,
            yearlyStepGoal = yearlyStepGoal
        )

        val deviceName = "${Build.MANUFACTURER} ${Build.MODEL}".trim()

        return HealthPayload(
            deviceModel = deviceName,
            exportedAt = now.toString(),
            windowStart = windowStart.toString(),
            windowEnd = now.toString(),
            summary = summary,
            steps = steps,
            distance = distance,
            heartRate = heartRate,
            restingHeartRate = restingHeartRate,
            oxygenSaturation = oxygenSaturation,
            sleep = sleep,
            exercises = exercises,
            activeCalories = activeCalories,
            totalCalories = totalCalories,
            weight = weight,
            bodyFat = bodyFat
        )
    }

    private suspend fun <T : Record> readAllRecords(
        hc: HealthConnectClient,
        recordType: KClass<T>,
        timeRangeFilter: TimeRangeFilter
    ): List<T> {
        val collected = mutableListOf<T>()
        var pageToken: String? = null
        do {
            val response = hc.readRecords(
                ReadRecordsRequest(
                    recordType = recordType,
                    timeRangeFilter = timeRangeFilter,
                    pageSize = 1000,
                    pageToken = pageToken
                )
            )
            collected.addAll(response.records)
            pageToken = response.pageToken
        } while (pageToken != null)
        return collected
    }

    companion object {
        const val PROVIDER_PACKAGE_NAME = "com.google.android.apps.healthdata"

        val READ_STEPS = HealthPermission.getReadPermission(StepsRecord::class)
        val READ_DISTANCE = HealthPermission.getReadPermission(DistanceRecord::class)
        val READ_HEART_RATE = HealthPermission.getReadPermission(HeartRateRecord::class)
        val READ_RESTING_HEART_RATE = HealthPermission.getReadPermission(RestingHeartRateRecord::class)
        val READ_OXYGEN_SATURATION = HealthPermission.getReadPermission(OxygenSaturationRecord::class)
        val READ_SLEEP = HealthPermission.getReadPermission(SleepSessionRecord::class)
        val READ_EXERCISE = HealthPermission.getReadPermission(ExerciseSessionRecord::class)
        val READ_ACTIVE_CALORIES = HealthPermission.getReadPermission(ActiveCaloriesBurnedRecord::class)
        val READ_TOTAL_CALORIES = HealthPermission.getReadPermission(TotalCaloriesBurnedRecord::class)
        val READ_WEIGHT = HealthPermission.getReadPermission(WeightRecord::class)
        val READ_BODY_FAT = HealthPermission.getReadPermission(BodyFatRecord::class)
        val BACKGROUND_READ_PERMISSION = HealthPermission.PERMISSION_READ_HEALTH_DATA_IN_BACKGROUND
        val HISTORY_READ_PERMISSION = HealthPermission.PERMISSION_READ_HEALTH_DATA_HISTORY

        val CATEGORY_PERMISSIONS: Map<MetricCategory, Set<String>> = mapOf(
            MetricCategory.STEPS_AND_DISTANCE to setOf(READ_STEPS, READ_DISTANCE),
            MetricCategory.HEART_RATE to setOf(READ_HEART_RATE, READ_RESTING_HEART_RATE, READ_OXYGEN_SATURATION),
            MetricCategory.SLEEP to setOf(READ_SLEEP),
            MetricCategory.EXERCISES to setOf(READ_EXERCISE),
            MetricCategory.CALORIES to setOf(READ_ACTIVE_CALORIES, READ_TOTAL_CALORIES),
            MetricCategory.BODY_COMPOSITION to setOf(READ_WEIGHT, READ_BODY_FAT)
        )

        private fun mapSleepStage(stage: Int): String = when (stage) {
            SleepSessionRecord.STAGE_TYPE_AWAKE -> "AWAKE"
            SleepSessionRecord.STAGE_TYPE_SLEEPING -> "SLEEPING"
            SleepSessionRecord.STAGE_TYPE_OUT_OF_BED -> "OUT_OF_BED"
            SleepSessionRecord.STAGE_TYPE_LIGHT -> "LIGHT"
            SleepSessionRecord.STAGE_TYPE_DEEP -> "DEEP"
            SleepSessionRecord.STAGE_TYPE_REM -> "REM"
            SleepSessionRecord.STAGE_TYPE_AWAKE_IN_BED -> "AWAKE_IN_BED"
            else -> "UNKNOWN"
        }

        private fun mapExerciseType(type: Int): String = when (type) {
            ExerciseSessionRecord.EXERCISE_TYPE_WALKING -> "WALKING"
            ExerciseSessionRecord.EXERCISE_TYPE_RUNNING -> "RUNNING"
            ExerciseSessionRecord.EXERCISE_TYPE_RUNNING_TREADMILL -> "RUNNING_TREADMILL"
            ExerciseSessionRecord.EXERCISE_TYPE_BIKING -> "BIKING"
            ExerciseSessionRecord.EXERCISE_TYPE_BIKING_STATIONARY -> "BIKING_STATIONARY"
            ExerciseSessionRecord.EXERCISE_TYPE_SWIMMING_POOL -> "SWIMMING_POOL"
            ExerciseSessionRecord.EXERCISE_TYPE_SWIMMING_OPEN_WATER -> "SWIMMING_OPEN_WATER"
            ExerciseSessionRecord.EXERCISE_TYPE_STRENGTH_TRAINING -> "STRENGTH_TRAINING"
            ExerciseSessionRecord.EXERCISE_TYPE_WEIGHTLIFTING -> "WEIGHTLIFTING"
            ExerciseSessionRecord.EXERCISE_TYPE_HIGH_INTENSITY_INTERVAL_TRAINING -> "HIIT"
            ExerciseSessionRecord.EXERCISE_TYPE_YOGA -> "YOGA"
            ExerciseSessionRecord.EXERCISE_TYPE_PILATES -> "PILATES"
            ExerciseSessionRecord.EXERCISE_TYPE_HIKING -> "HIKING"
            ExerciseSessionRecord.EXERCISE_TYPE_ELLIPTICAL -> "ELLIPTICAL"
            ExerciseSessionRecord.EXERCISE_TYPE_ROWING_MACHINE -> "ROWING_MACHINE"
            ExerciseSessionRecord.EXERCISE_TYPE_STAIR_CLIMBING -> "STAIR_CLIMBING"
            ExerciseSessionRecord.EXERCISE_TYPE_CALISTHENICS -> "CALISTHENICS"
            else -> "WORKOUT_$type"
        }

        private fun Double.roundTo(decimals: Int): Double {
            var factor = 1.0
            repeat(decimals) { factor *= 10.0 }
            return (this * factor).roundToLong() / factor
        }
    }
}
