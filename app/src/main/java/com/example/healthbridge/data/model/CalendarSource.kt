package com.example.healthbridge.data.model

import kotlinx.serialization.Serializable

/**
 * Metadata for a single calendar `.ics` feed configured on the Raspberry Pi server.
 *
 * Secret URLs remain stored only on the Raspberry Pi; the server returns a redacted
 * [urlPreview] and a deterministic short hash [id] for safe listing and deletion.
 */
@Serializable
data class CalendarSource(
    val id: String,
    val label: String,
    val provider: String = "iCal Feed",
    val urlPreview: String = "",
    val removable: Boolean = true
)

/** JSON payload returned by `GET/POST/DELETE /api/calendar/sources` on the Raspberry Pi. */
@Serializable
data class CalendarSourcesResponse(
    val ok: Boolean = true,
    val calendars: List<CalendarSource> = emptyList(),
    val error: String? = null
)

/** JSON request body sent to `POST /api/calendar/sources` to register a new `.ics` feed. */
@Serializable
data class AddCalendarSourceRequest(
    val label: String,
    val url: String
)
