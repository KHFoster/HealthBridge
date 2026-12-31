package com.example.healthbridge.data.model

import kotlinx.serialization.Serializable

/** Redacted Google Sheets workout configuration saved on the Raspberry Pi server. */
@Serializable
data class WorkoutConfig(
    val configured: Boolean = false,
    val sheetName: String = "Compound Progression and Cardio",
    val urlSet: Boolean = false,
    val urlHost: String = "",
    val refreshSeconds: Int = 600,
    val envManaged: Boolean = false
)

/** JSON response returned by `GET/POST/DELETE /api/workout/config` on the Raspberry Pi. */
@Serializable
data class WorkoutConfigResponse(
    val ok: Boolean = true,
    val configured: Boolean = false,
    val sheetName: String = "Compound Progression and Cardio",
    val urlSet: Boolean = false,
    val urlHost: String = "",
    val refreshSeconds: Int = 600,
    val envManaged: Boolean = false,
    val error: String? = null
) {
    /** Converts the wire response into a UI-ready [WorkoutConfig] snapshot. */
    fun toConfig(): WorkoutConfig = WorkoutConfig(
        configured = configured,
        sheetName = sheetName,
        urlSet = urlSet,
        urlHost = urlHost,
        refreshSeconds = refreshSeconds,
        envManaged = envManaged
    )
}

/** JSON request body sent to `POST /api/workout/config` on the Raspberry Pi. */
@Serializable
data class SetWorkoutConfigRequest(
    val url: String,
    val sheetName: String,
    val refreshSeconds: Int
)

/** Compact per-day summary returned inside `GET /api/workout` for live Android status feedback. */
@Serializable
data class WorkoutDayPreview(
    val date: String = "",
    val weekdayShort: String = "",
    val location: String = "",
    val focus: String = "",
    val hasWorkout: Boolean = false,
    val liftCount: Int = 0,
    val completedLiftCount: Int = 0,
    val cardioCount: Int = 0,
    val relativeLabel: String? = null
)

/** Lightweight view of `GET /api/workout` used by Android Settings to confirm sheet parsing. */
@Serializable
data class WorkoutPreviewResponse(
    val configured: Boolean = false,
    val demo: Boolean = false,
    val sheetName: String = "",
    val updatedAt: String? = null,
    val error: String? = null,
    val today: WorkoutDayPreview? = null,
    val nextWorkout: WorkoutDayPreview? = null,
    val totalParsedDays: Int = 0
)
