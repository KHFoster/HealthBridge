package com.example.healthbridge.data.network

import com.example.healthbridge.data.model.AddCalendarSourceRequest
import com.example.healthbridge.data.model.CalendarSource
import com.example.healthbridge.data.model.CalendarSourcesResponse
import com.example.healthbridge.data.model.HealthPayload
import com.example.healthbridge.data.model.SetTrafficMapZoomRequest
import com.example.healthbridge.data.model.SetWeatherLocationRequest
import com.example.healthbridge.data.model.SetWorkoutConfigRequest
import com.example.healthbridge.data.model.TrafficMapConfig
import com.example.healthbridge.data.model.TrafficMapConfigResponse
import com.example.healthbridge.data.model.WeatherLocation
import com.example.healthbridge.data.model.WeatherLocationResponse
import com.example.healthbridge.data.model.WorkoutConfig
import com.example.healthbridge.data.model.WorkoutConfigResponse
import com.example.healthbridge.data.model.WorkoutPreviewResponse
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit

/**
 * Outcome of an HTTP request against the Raspberry Pi HealthBridge server.
 */
sealed class UploadResult {
    /** Request succeeded with an expected 2xx (or 405 during GET reachability probe) response. */
    data class Success(val statusCode: Int, val message: String) : UploadResult()

    /** Request failed due to invalid URL, authentication rejection, server error, or I/O failure. */
    data class Failure(
        val statusCode: Int? = null,
        val message: String,
        /** True for transient network or 5xx/429 server failures that WorkManager should retry. */
        val isRetryable: Boolean = false
    ) : UploadResult()
}

/**
 * Outcome of a calendar source management request against the Raspberry Pi server.
 */
sealed class CalendarSourcesResult {
    /** Request succeeded and returned the latest list of configured calendars on the Pi. */
    data class Success(val calendars: List<CalendarSource>) : CalendarSourcesResult()

    /** Request failed due to invalid input, auth error, server error, or unreachable Pi. */
    data class Failure(
        val message: String,
        val statusCode: Int? = null
    ) : CalendarSourcesResult()
}

/**
 * Outcome of a weather location read/save/delete request against the Raspberry Pi server.
 */
sealed class WeatherLocationResult {
    /** Request succeeded; [location] is `null` when weather is not configured. */
    data class Success(val location: WeatherLocation?) : WeatherLocationResult()

    /** Request failed due to invalid location, auth rejection, or unreachable Pi. */
    data class Failure(
        val message: String,
        val statusCode: Int? = null
    ) : WeatherLocationResult()
}

/**
 * Outcome of a workout spreadsheet config read/save/delete request against the Raspberry Pi server.
 */
sealed class WorkoutConfigResult {
    /** Request succeeded and returned the redacted workout configuration from the Pi. */
    data class Success(val config: WorkoutConfig) : WorkoutConfigResult()

    /** Request failed due to invalid URL, auth rejection, or unreachable Pi. */
    data class Failure(
        val message: String,
        val statusCode: Int? = null
    ) : WorkoutConfigResult()
}

/**
 * Outcome of reading or force-refreshing the parsed workout preview from `GET /api/workout`.
 */
sealed class WorkoutPreviewResult {
    /** Request succeeded and returned today's + next workout preview metadata. */
    data class Success(val preview: WorkoutPreviewResponse) : WorkoutPreviewResult()

    /** Request failed due to network error or incompatible Pi server version. */
    data class Failure(
        val message: String,
        val statusCode: Int? = null
    ) : WorkoutPreviewResult()
}

/**
 * Outcome of a traffic map config read/update request against `/api/traffic/config` on the Pi.
 */
sealed class TrafficMapConfigResult {
    /** Request succeeded and returned the redacted traffic map configuration (zoom & provider). */
    data class Success(val config: TrafficMapConfig) : TrafficMapConfigResult()

    /** Request failed due to auth rejection, incompatible Pi server version, or network error. */
    data class Failure(
        val message: String,
        val statusCode: Int? = null
    ) : TrafficMapConfigResult()
}

/**
 * OkHttp-based client responsible for validating endpoint URLs, testing Pi reachability,
 * uploading serialized [HealthPayload] JSON documents, and managing calendar feeds on the Pi.
 */
class PiApiClient(
    private val httpClient: OkHttpClient = defaultHttpClient(),
    private val json: Json = defaultJson()
) {

    /**
     * Validates that [rawUrl] is a non-empty HTTP or HTTPS URL.
     *
     * @return A user-facing error message if invalid, or `null` when valid.
     */
    fun validateServerUrl(rawUrl: String): String? {
        val trimmed = rawUrl.trim()
        if (trimmed.isEmpty()) return "Server URL cannot be empty."
        val parsed = trimmed.toHttpUrlOrNull()
            ?: return "Enter a valid HTTP or HTTPS URL (e.g., http://raspberrypi.local:8000/api/health)."
        if (parsed.scheme != "http" && parsed.scheme != "https") {
            return "Server URL must start with http:// or https://."
        }
        return null
    }

    /**
     * Serializes [payload] to JSON and sends it via `POST` to [serverUrl].
     *
     * Attaches an `Authorization: Bearer <token>` header whenever [apiToken] is non-blank.
     */
    suspend fun uploadHealthPayload(
        serverUrl: String,
        apiToken: String,
        payload: HealthPayload
    ): UploadResult = withContext(Dispatchers.IO) {
        val validationError = validateServerUrl(serverUrl)
        if (validationError != null) {
            return@withContext UploadResult.Failure(message = validationError)
        }

        val bodyJson = json.encodeToString(HealthPayload.serializer(), payload)
        val requestBuilder = Request.Builder()
            .url(serverUrl.trim())
            .post(bodyJson.toRequestBody(JSON_MEDIA_TYPE))
            .header("Content-Type", "application/json")
            .header("User-Agent", "HealthBridge-Android/1.0")

        val trimmedToken = apiToken.trim()
        if (trimmedToken.isNotEmpty()) {
            requestBuilder.header("Authorization", "Bearer $trimmedToken")
        }

        try {
            httpClient.newCall(requestBuilder.build()).execute().use { response ->
                val code = response.code
                if (response.isSuccessful) {
                    UploadResult.Success(
                        statusCode = code,
                        message = "Uploaded ${payload.totalRecordCount} records (HTTP $code)"
                    )
                } else {
                    // Truncate response body so oversized HTML/error pages don't flood the UI banner.
                    val snippet = response.body.string().take(180).trim()
                    val detail = if (snippet.isNotEmpty()) ": $snippet" else ""
                    UploadResult.Failure(
                        statusCode = code,
                        message = "Server returned HTTP $code$detail",
                        isRetryable = code >= 500 || code == 429
                    )
                }
            }
        } catch (e: IOException) {
            UploadResult.Failure(
                message = "Connection failed: ${e.message ?: e.javaClass.simpleName}",
                isRetryable = true
            )
        }
    }

    /**
     * Probes [serverUrl] with a lightweight `GET` request to verify LAN connectivity and auth.
     *
     * Treats HTTP 405 (Method Not Allowed) as reachable since custom POST-only receivers may
     * reject GET requests while still confirming the endpoint is alive.
     */
    suspend fun testConnection(serverUrl: String, apiToken: String): UploadResult =
        withContext(Dispatchers.IO) {
            val validationError = validateServerUrl(serverUrl)
            if (validationError != null) {
                return@withContext UploadResult.Failure(message = validationError)
            }

            val requestBuilder = Request.Builder()
                .url(serverUrl.trim())
                .get()
                .header("User-Agent", "HealthBridge-Android/1.0")

            val trimmedToken = apiToken.trim()
            if (trimmedToken.isNotEmpty()) {
                requestBuilder.header("Authorization", "Bearer $trimmedToken")
            }

            try {
                httpClient.newCall(requestBuilder.build()).execute().use { response ->
                    val code = response.code
                    when {
                        response.isSuccessful -> UploadResult.Success(
                            statusCode = code,
                            message = "Server reachable (HTTP $code)"
                        )
                        code == 405 -> UploadResult.Success(
                            statusCode = code,
                            message = "Endpoint reachable (POST-only, HTTP 405)"
                        )
                        code == 401 || code == 403 -> UploadResult.Failure(
                            statusCode = code,
                            message = "Auth rejected (HTTP $code). Check your Bearer token."
                        )
                        else -> UploadResult.Failure(
                            statusCode = code,
                            message = "Server responded with HTTP $code"
                        )
                    }
                }
            } catch (e: IOException) {
                UploadResult.Failure(
                    message = "Cannot reach server: ${e.message ?: e.javaClass.simpleName}",
                    isRetryable = true
                )
            }
        }

    /**
     * Validates an iCal feed URL (Google Calendar, Outlook/Microsoft 365, Apple iCloud, etc.).
     * Accepts `https://`, `http://`, and `webcal://`.
     */
    fun validateCalendarUrl(rawUrl: String): String? {
        val trimmed = rawUrl.trim()
        if (trimmed.isEmpty()) return "Calendar URL cannot be empty."
        val normalized = if (trimmed.startsWith("webcal://", ignoreCase = true)) {
            "https://" + trimmed.substring(9)
        } else {
            trimmed
        }
        val parsed = normalized.toHttpUrlOrNull()
            ?: return "Enter a valid https:// or webcal:// iCal (.ics) URL."
        if (parsed.scheme != "http" && parsed.scheme != "https") {
            return "Calendar URL must start with https://, http://, or webcal://."
        }
        return null
    }

    /**
     * Derives the Raspberry Pi's `/api/calendar/sources` (or `/api/calendar/sources/{id}`) URL
     * from the configured health ingestion [serverUrl].
     */
    fun resolveCalendarSourcesUrl(serverUrl: String, sourceId: String? = null): String? {
        val base = serverUrl.trim().toHttpUrlOrNull() ?: return null
        val path = if (sourceId.isNullOrBlank()) {
            "/api/calendar/sources"
        } else {
            "/api/calendar/sources/${sourceId.trim()}"
        }
        return base.newBuilder()
            .encodedPath(path)
            .query(null)
            .fragment(null)
            .build()
            .toString()
    }

    /** Fetches the list of calendar feeds currently configured on the Raspberry Pi. */
    suspend fun fetchCalendarSources(
        serverUrl: String,
        apiToken: String
    ): CalendarSourcesResult = withContext(Dispatchers.IO) {
        val targetUrl = resolveCalendarSourcesUrl(serverUrl)
            ?: return@withContext CalendarSourcesResult.Failure(
                "Configure a valid Raspberry Pi Server URL in Settings first."
            )

        val request = buildAuthedRequest(targetUrl, apiToken).get().build()
        executeCalendarSourcesCall(request)
    }

    /** Adds (or updates) a calendar `.ics` feed on the Raspberry Pi and returns the updated list. */
    suspend fun addCalendarSource(
        serverUrl: String,
        apiToken: String,
        label: String,
        calendarUrl: String
    ): CalendarSourcesResult = withContext(Dispatchers.IO) {
        val targetUrl = resolveCalendarSourcesUrl(serverUrl)
            ?: return@withContext CalendarSourcesResult.Failure(
                "Configure a valid Raspberry Pi Server URL in Settings first."
            )
        val calError = validateCalendarUrl(calendarUrl)
        if (calError != null) {
            return@withContext CalendarSourcesResult.Failure(calError)
        }

        val bodyJson = json.encodeToString(
            AddCalendarSourceRequest.serializer(),
            AddCalendarSourceRequest(label = label.trim(), url = calendarUrl.trim())
        )
        val request = buildAuthedRequest(targetUrl, apiToken)
            .post(bodyJson.toRequestBody(JSON_MEDIA_TYPE))
            .header("Content-Type", "application/json")
            .build()
        executeCalendarSourcesCall(request)
    }

    /** Deletes a saved calendar feed by [sourceId] on the Raspberry Pi and returns the remaining list. */
    suspend fun deleteCalendarSource(
        serverUrl: String,
        apiToken: String,
        sourceId: String
    ): CalendarSourcesResult = withContext(Dispatchers.IO) {
        val targetUrl = resolveCalendarSourcesUrl(serverUrl, sourceId)
            ?: return@withContext CalendarSourcesResult.Failure(
                "Configure a valid Raspberry Pi Server URL in Settings first."
            )

        val request = buildAuthedRequest(targetUrl, apiToken).delete().build()
        executeCalendarSourcesCall(request)
    }

    /** Triggers an immediate `.ics` cache refresh on the Raspberry Pi (`GET /api/calendar?refresh=1`). */
    suspend fun refreshPiCalendar(serverUrl: String, apiToken: String): Boolean =
        withContext(Dispatchers.IO) {
            val base = serverUrl.trim().toHttpUrlOrNull() ?: return@withContext false
            val targetUrl = base.newBuilder()
                .encodedPath("/api/calendar")
                .query("refresh=1")
                .fragment(null)
                .build()
                .toString()
            val request = buildAuthedRequest(targetUrl, apiToken).get().build()
            runCatching {
                httpClient.newCall(request).execute().use { it.isSuccessful }
            }.getOrDefault(false)
        }

    /** Builds an OkHttp [Request.Builder] with HealthBridge User-Agent and optional Bearer auth. */
    private fun buildAuthedRequest(url: String, apiToken: String): Request.Builder {
        val builder = Request.Builder()
            .url(url)
            .header("User-Agent", "HealthBridge-Android/1.0")
        val trimmedToken = apiToken.trim()
        if (trimmedToken.isNotEmpty()) {
            builder.header("Authorization", "Bearer $trimmedToken")
        }
        return builder
    }

    /** Executes a calendar-sources CRUD call and maps HTTP/network errors to [CalendarSourcesResult]. */
    private fun executeCalendarSourcesCall(request: Request): CalendarSourcesResult {
        return try {
            httpClient.newCall(request).execute().use { response ->
                val code = response.code
                val rawBody = response.body.string()
                if (response.isSuccessful) {
                    val parsed = json.decodeFromString(CalendarSourcesResponse.serializer(), rawBody)
                    CalendarSourcesResult.Success(parsed.calendars)
                } else {
                    val serverError = runCatching {
                        json.decodeFromString(CalendarSourcesResponse.serializer(), rawBody).error
                    }.getOrNull()
                    val msg = when {
                        !serverError.isNullOrBlank() -> serverError
                        code == 401 || code == 403 -> "Auth rejected (HTTP $code). Check your Bearer token."
                        code == 404 -> "Pi server needs the latest calendar update (HTTP 404)."
                        else -> "Server returned HTTP $code"
                    }
                    CalendarSourcesResult.Failure(message = msg, statusCode = code)
                }
            }
        } catch (e: SerializationException) {
            CalendarSourcesResult.Failure("Unexpected server response: ${e.message ?: "invalid JSON"}")
        } catch (e: IOException) {
            CalendarSourcesResult.Failure("Cannot reach Raspberry Pi: ${e.message ?: e.javaClass.simpleName}")
        }
    }

    /** Derives the Raspberry Pi's `/api/weather/location` URL from [serverUrl]. */
    fun resolveWeatherLocationUrl(serverUrl: String): String? {
        val base = serverUrl.trim().toHttpUrlOrNull() ?: return null
        return base.newBuilder()
            .encodedPath("/api/weather/location")
            .query(null)
            .fragment(null)
            .build()
            .toString()
    }

    /** Fetches the currently saved weather forecast location from the Raspberry Pi. */
    suspend fun fetchWeatherLocation(
        serverUrl: String,
        apiToken: String
    ): WeatherLocationResult = withContext(Dispatchers.IO) {
        val targetUrl = resolveWeatherLocationUrl(serverUrl)
            ?: return@withContext WeatherLocationResult.Failure(
                "Configure a valid Raspberry Pi Server URL in Settings first."
            )
        val request = buildAuthedRequest(targetUrl, apiToken).get().build()
        executeWeatherLocationCall(request)
    }

    /** Geocodes and saves a city/state, ZIP, or lat/lon weather location on the Raspberry Pi. */
    suspend fun saveWeatherLocation(
        serverUrl: String,
        apiToken: String,
        query: String
    ): WeatherLocationResult = withContext(Dispatchers.IO) {
        val cleaned = query.trim()
        if (cleaned.isEmpty()) {
            return@withContext WeatherLocationResult.Failure("Enter a city, state, or ZIP code.")
        }
        val targetUrl = resolveWeatherLocationUrl(serverUrl)
            ?: return@withContext WeatherLocationResult.Failure(
                "Configure a valid Raspberry Pi Server URL in Settings first."
            )
        val bodyJson = json.encodeToString(
            SetWeatherLocationRequest.serializer(),
            SetWeatherLocationRequest(query = cleaned)
        )
        val request = buildAuthedRequest(targetUrl, apiToken)
            .post(bodyJson.toRequestBody(JSON_MEDIA_TYPE))
            .header("Content-Type", "application/json")
            .build()
        executeWeatherLocationCall(request)
    }

    /** Clears the saved weather forecast location on the Raspberry Pi. */
    suspend fun clearWeatherLocation(
        serverUrl: String,
        apiToken: String
    ): WeatherLocationResult = withContext(Dispatchers.IO) {
        val targetUrl = resolveWeatherLocationUrl(serverUrl)
            ?: return@withContext WeatherLocationResult.Failure(
                "Configure a valid Raspberry Pi Server URL in Settings first."
            )
        val request = buildAuthedRequest(targetUrl, apiToken).delete().build()
        executeWeatherLocationCall(request)
    }

    /** Triggers an immediate Open-Meteo cache refresh on the Raspberry Pi (`GET /api/weather?refresh=1`). */
    suspend fun refreshPiWeather(serverUrl: String, apiToken: String): Boolean =
        withContext(Dispatchers.IO) {
            val base = serverUrl.trim().toHttpUrlOrNull() ?: return@withContext false
            val targetUrl = base.newBuilder()
                .encodedPath("/api/weather")
                .query("refresh=1")
                .fragment(null)
                .build()
                .toString()
            val request = buildAuthedRequest(targetUrl, apiToken).get().build()
            runCatching {
                httpClient.newCall(request).execute().use { it.isSuccessful }
            }.getOrDefault(false)
        }

    /** Executes a weather-location CRUD call and maps HTTP/network errors to [WeatherLocationResult]. */
    private fun executeWeatherLocationCall(request: Request): WeatherLocationResult {
        return try {
            httpClient.newCall(request).execute().use { response ->
                val code = response.code
                val rawBody = response.body.string()
                if (response.isSuccessful) {
                    val parsed = json.decodeFromString(WeatherLocationResponse.serializer(), rawBody)
                    WeatherLocationResult.Success(parsed.location)
                } else {
                    val serverError = runCatching {
                        json.decodeFromString(WeatherLocationResponse.serializer(), rawBody).error
                    }.getOrNull()
                    val msg = when {
                        !serverError.isNullOrBlank() -> serverError
                        code == 401 || code == 403 -> "Auth rejected (HTTP $code). Check your Bearer token."
                        code == 404 -> "Pi server needs the latest weather update (HTTP 404)."
                        else -> "Server returned HTTP $code"
                    }
                    WeatherLocationResult.Failure(message = msg, statusCode = code)
                }
            }
        } catch (e: SerializationException) {
            WeatherLocationResult.Failure("Unexpected server response: ${e.message ?: "invalid JSON"}")
        } catch (e: IOException) {
            WeatherLocationResult.Failure("Cannot reach Raspberry Pi: ${e.message ?: e.javaClass.simpleName}")
        }
    }

    /** Validates a Google Sheets (or direct CSV) URL entered by the user. */
    fun validateWorkoutSheetUrl(rawUrl: String): String? {
        val trimmed = rawUrl.trim()
        if (trimmed.isEmpty()) return "Paste a Google Sheets link or published CSV URL."
        val parsed = trimmed.toHttpUrlOrNull()
            ?: return "URL must start with http:// or https:// and include a valid host."
        if (parsed.scheme != "http" && parsed.scheme != "https") {
            return "Only http:// and https:// URLs are supported."
        }
        return null
    }

    /** Derives the Raspberry Pi's `/api/workout/config` URL from [serverUrl]. */
    fun resolveWorkoutConfigUrl(serverUrl: String): String? {
        val base = serverUrl.trim().toHttpUrlOrNull() ?: return null
        return base.newBuilder()
            .encodedPath("/api/workout/config")
            .query(null)
            .fragment(null)
            .build()
            .toString()
    }

    /** Fetches the currently saved workout spreadsheet config (redacted) from the Raspberry Pi. */
    suspend fun fetchWorkoutConfig(
        serverUrl: String,
        apiToken: String
    ): WorkoutConfigResult = withContext(Dispatchers.IO) {
        val targetUrl = resolveWorkoutConfigUrl(serverUrl)
            ?: return@withContext WorkoutConfigResult.Failure(
                "Configure a valid Raspberry Pi Server URL in Settings first."
            )
        val request = buildAuthedRequest(targetUrl, apiToken).get().build()
        executeWorkoutConfigCall(request)
    }

    /** Saves a Google Sheets URL, title, and refresh interval on the Raspberry Pi. */
    suspend fun saveWorkoutConfig(
        serverUrl: String,
        apiToken: String,
        sheetUrl: String,
        sheetName: String,
        refreshSeconds: Int = 600
    ): WorkoutConfigResult = withContext(Dispatchers.IO) {
        validateWorkoutSheetUrl(sheetUrl)?.let {
            return@withContext WorkoutConfigResult.Failure(it)
        }
        val targetUrl = resolveWorkoutConfigUrl(serverUrl)
            ?: return@withContext WorkoutConfigResult.Failure(
                "Configure a valid Raspberry Pi Server URL in Settings first."
            )
        val bodyJson = json.encodeToString(
            SetWorkoutConfigRequest.serializer(),
            SetWorkoutConfigRequest(
                url = sheetUrl.trim(),
                sheetName = sheetName.trim().ifEmpty { "Compound Progression and Cardio" },
                refreshSeconds = refreshSeconds.coerceIn(60, 86_400)
            )
        )
        val request = buildAuthedRequest(targetUrl, apiToken)
            .post(bodyJson.toRequestBody(JSON_MEDIA_TYPE))
            .header("Content-Type", "application/json")
            .build()
        executeWorkoutConfigCall(request)
    }

    /** Clears the saved workout spreadsheet config on the Raspberry Pi. */
    suspend fun clearWorkoutConfig(
        serverUrl: String,
        apiToken: String
    ): WorkoutConfigResult = withContext(Dispatchers.IO) {
        val targetUrl = resolveWorkoutConfigUrl(serverUrl)
            ?: return@withContext WorkoutConfigResult.Failure(
                "Configure a valid Raspberry Pi Server URL in Settings first."
            )
        val request = buildAuthedRequest(targetUrl, apiToken).delete().build()
        executeWorkoutConfigCall(request)
    }

    /** Fetches or force-refreshes the parsed workout preview (`GET /api/workout`) on the Pi. */
    suspend fun fetchWorkoutPreview(
        serverUrl: String,
        apiToken: String,
        forceRefresh: Boolean = false
    ): WorkoutPreviewResult = withContext(Dispatchers.IO) {
        val base = serverUrl.trim().toHttpUrlOrNull()
            ?: return@withContext WorkoutPreviewResult.Failure(
                "Configure a valid Raspberry Pi Server URL in Settings first."
            )
        val targetUrl = base.newBuilder()
            .encodedPath("/api/workout")
            .query(if (forceRefresh) "refresh=1" else null)
            .fragment(null)
            .build()
            .toString()
        val request = buildAuthedRequest(targetUrl, apiToken).get().build()
        try {
            httpClient.newCall(request).execute().use { response ->
                val code = response.code
                val rawBody = response.body.string()
                if (response.isSuccessful) {
                    val parsed = json.decodeFromString(WorkoutPreviewResponse.serializer(), rawBody)
                    WorkoutPreviewResult.Success(parsed)
                } else {
                    val msg = if (code == 404) {
                        "Pi server needs the v0.9.2 workout update (HTTP 404)."
                    } else {
                        "Server returned HTTP $code"
                    }
                    WorkoutPreviewResult.Failure(message = msg, statusCode = code)
                }
            }
        } catch (e: SerializationException) {
            WorkoutPreviewResult.Failure("Unexpected server response: ${e.message ?: "invalid JSON"}")
        } catch (e: IOException) {
            WorkoutPreviewResult.Failure("Cannot reach Raspberry Pi: ${e.message ?: e.javaClass.simpleName}")
        }
    }

    /** Executes a workout-config CRUD call and maps HTTP/network errors to [WorkoutConfigResult]. */
    private fun executeWorkoutConfigCall(request: Request): WorkoutConfigResult {
        return try {
            httpClient.newCall(request).execute().use { response ->
                val code = response.code
                val rawBody = response.body.string()
                if (response.isSuccessful) {
                    val parsed = json.decodeFromString(WorkoutConfigResponse.serializer(), rawBody)
                    WorkoutConfigResult.Success(parsed.toConfig())
                } else {
                    val serverError = runCatching {
                        json.decodeFromString(WorkoutConfigResponse.serializer(), rawBody).error
                    }.getOrNull()
                    val msg = when {
                        !serverError.isNullOrBlank() -> serverError
                        code == 401 || code == 403 -> "Auth rejected (HTTP $code). Check your Bearer token."
                        code == 404 -> "Pi server needs the v0.9.2 workout update (HTTP 404)."
                        else -> "Server returned HTTP $code"
                    }
                    WorkoutConfigResult.Failure(message = msg, statusCode = code)
                }
            }
        } catch (e: SerializationException) {
            WorkoutConfigResult.Failure("Unexpected server response: ${e.message ?: "invalid JSON"}")
        } catch (e: IOException) {
            WorkoutConfigResult.Failure("Cannot reach Raspberry Pi: ${e.message ?: e.javaClass.simpleName}")
        }
    }

    /** Derives the Raspberry Pi's `/api/traffic/config` URL from [serverUrl]. */
    fun resolveTrafficConfigUrl(serverUrl: String): String? {
        val parsed = serverUrl.trim().toHttpUrlOrNull() ?: return null
        return parsed.newBuilder()
            .encodedPath("/api/traffic/config")
            .query(null)
            .fragment(null)
            .build()
            .toString()
    }

    /** Fetches the saved traffic map zoom & provider metadata from `GET /api/traffic/config`. */
    suspend fun fetchTrafficMapConfig(
        serverUrl: String,
        apiToken: String
    ): TrafficMapConfigResult = withContext(Dispatchers.IO) {
        val targetUrl = resolveTrafficConfigUrl(serverUrl)
            ?: return@withContext TrafficMapConfigResult.Failure(
                "Invalid Server URL. Enter an http:// or https:// URL first."
            )
        val request = buildAuthedRequest(targetUrl, apiToken).get().build()
        executeTrafficMapConfigCall(request)
    }

    /** Saves a new traffic map zoom level (`9..14`) to `POST /api/traffic/config`, preserving any saved API key. */
    suspend fun saveTrafficMapZoom(
        serverUrl: String,
        apiToken: String,
        zoom: Int
    ): TrafficMapConfigResult = withContext(Dispatchers.IO) {
        val targetUrl = resolveTrafficConfigUrl(serverUrl)
            ?: return@withContext TrafficMapConfigResult.Failure(
                "Invalid Server URL. Enter an http:// or https:// URL first."
            )
        val bodyJson = json.encodeToString(
            SetTrafficMapZoomRequest.serializer(),
            SetTrafficMapZoomRequest(zoom = zoom.coerceIn(9, 14))
        )
        val request = buildAuthedRequest(targetUrl, apiToken)
            .post(bodyJson.toRequestBody(JSON_MEDIA_TYPE))
            .build()
        executeTrafficMapConfigCall(request)
    }

    /** Executes a traffic-map config call and maps HTTP/network errors to [TrafficMapConfigResult]. */
    private fun executeTrafficMapConfigCall(request: Request): TrafficMapConfigResult {
        return try {
            httpClient.newCall(request).execute().use { response ->
                val code = response.code
                val rawBody = response.body.string()
                if (response.isSuccessful) {
                    val parsed = json.decodeFromString(TrafficMapConfigResponse.serializer(), rawBody)
                    TrafficMapConfigResult.Success(parsed.toConfig())
                } else {
                    val serverError = runCatching {
                        json.decodeFromString(TrafficMapConfigResponse.serializer(), rawBody).error
                    }.getOrNull()
                    val msg = when {
                        !serverError.isNullOrBlank() -> serverError
                        code == 401 || code == 403 -> "Auth rejected (HTTP $code). Check your Bearer token."
                        code == 404 -> "Pi server needs the v0.9.3 traffic map update (HTTP 404)."
                        else -> "Server returned HTTP $code"
                    }
                    TrafficMapConfigResult.Failure(message = msg, statusCode = code)
                }
            }
        } catch (e: SerializationException) {
            TrafficMapConfigResult.Failure("Unexpected server response: ${e.message ?: "invalid JSON"}")
        } catch (e: IOException) {
            TrafficMapConfigResult.Failure("Cannot reach Raspberry Pi: ${e.message ?: e.javaClass.simpleName}")
        }
    }

    companion object {
        private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()

        /** Creates the default [OkHttpClient] with LAN-appropriate connect/read/write timeouts. */
        fun defaultHttpClient(): OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(20, TimeUnit.SECONDS)
            .writeTimeout(20, TimeUnit.SECONDS)
            .build()

        /**
         * Configures kotlinx.serialization to emit default-valued fields (e.g., `schemaVersion`,
         * empty arrays, `yearlyStepGoal`) so the Pi server always receives a consistent schema.
         */
        fun defaultJson(): Json = Json {
            encodeDefaults = true
            ignoreUnknownKeys = true
        }
    }
}
