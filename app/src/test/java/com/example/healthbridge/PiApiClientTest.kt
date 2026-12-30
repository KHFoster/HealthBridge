package com.example.healthbridge

import com.example.healthbridge.data.model.HealthPayload
import com.example.healthbridge.data.model.HealthSummary
import com.example.healthbridge.data.model.StepsEntry
import com.example.healthbridge.data.network.CalendarSourcesResult
import com.example.healthbridge.data.network.PiApiClient
import com.example.healthbridge.data.network.TrafficMapConfigResult
import com.example.healthbridge.data.network.UploadResult
import com.example.healthbridge.data.network.WeatherLocationResult
import com.example.healthbridge.data.network.WorkoutConfigResult
import com.example.healthbridge.data.network.WorkoutPreviewResult
import kotlinx.coroutines.runBlocking
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * JVM unit tests verifying URL validation, JSON serialization, Bearer token handling,
 * retry classification, and GET reachability probing in [PiApiClient].
 */
class PiApiClientTest {

    /** Ensures local `.local`, LAN IP, and HTTPS endpoint URLs pass validation. */
    @Test
    fun validateServerUrl_acceptsHttpAndHttps() {
        val client = PiApiClient()
        assertNull(client.validateServerUrl("http://raspberrypi.local:8000/api/health"))
        assertNull(client.validateServerUrl("https://health.example.com/ingest"))
        assertNull(client.validateServerUrl("http://192.168.1.50:5000/health"))
    }

    /** Ensures blank strings, non-HTTP schemes, and malformed URLs return a validation message. */
    @Test
    fun validateServerUrl_rejectsBlankAndInvalid() {
        val client = PiApiClient()
        assertNotNull(client.validateServerUrl("   "))
        assertNotNull(client.validateServerUrl("ftp://raspberrypi.local/data"))
        assertNotNull(client.validateServerUrl("not a url"))
    }

    /** Verifies POST payloads serialize default fields (including YTD/MTD/goal) and attach Bearer auth. */
    @Test
    fun uploadHealthPayload_sendsJsonAndBearerToken() = runBlocking {
        var capturedRequest: Request? = null
        var capturedBody = ""

        // Intercept the OkHttp call in-memory so tests run fast without opening real sockets.
        val fakeClient = OkHttpClient.Builder()
            .addInterceptor { chain ->
                val req = chain.request()
                capturedRequest = req
                val buffer = Buffer()
                req.body?.writeTo(buffer)
                capturedBody = buffer.readUtf8()
                Response.Builder()
                    .request(req)
                    .protocol(Protocol.HTTP_1_1)
                    .code(200)
                    .message("OK")
                    .body("{\"ok\":true}".toResponseBody("application/json".toMediaType()))
                    .build()
            }
            .build()

        val apiClient = PiApiClient(httpClient = fakeClient)
        val payload = HealthPayload(
            deviceModel = "Samsung SM-S928U",
            exportedAt = "2026-12-24T19:00:00Z",
            windowStart = "2026-12-23T19:00:00Z",
            windowEnd = "2026-12-24T19:00:00Z",
            summary = HealthSummary(
                steps = 5000,
                yearToDateSteps = 3_418_620,
                monthToDateSteps = 248_910,
                dailyAverageSteps = 9_523.0,
                yearlyStepGoal = 4_000_000
            ),
            steps = listOf(
                StepsEntry(
                    startTime = "2026-12-24T10:00:00Z",
                    endTime = "2026-12-24T11:00:00Z",
                    count = 5000,
                    source = "com.sec.android.app.shealth"
                )
            )
        )

        val result = apiClient.uploadHealthPayload(
            serverUrl = "http://raspberrypi.local:8000/api/health",
            apiToken = "my-secret-token",
            payload = payload
        )

        assertTrue(result is UploadResult.Success)
        assertEquals("POST", capturedRequest?.method)
        assertEquals("Bearer my-secret-token", capturedRequest?.header("Authorization"))
        assertTrue(capturedBody.contains("\"schemaVersion\":1"))
        assertTrue(capturedBody.contains("\"steps\":5000"))
        assertTrue(capturedBody.contains("\"yearToDateSteps\":3418620"))
        assertTrue(capturedBody.contains("\"monthToDateSteps\":248910"))
        assertTrue(capturedBody.contains("\"yearlyStepGoal\":4000000"))
        assertTrue(capturedBody.contains("com.sec.android.app.shealth"))
    }

    /** Ensures no `Authorization` header is sent when the user leaves the API token blank. */
    @Test
    fun uploadHealthPayload_omitsAuthorizationWhenTokenBlank() = runBlocking {
        var authHeader: String? = "SENTINEL"

        val fakeClient = OkHttpClient.Builder()
            .addInterceptor { chain ->
                val req = chain.request()
                authHeader = req.header("Authorization")
                Response.Builder()
                    .request(req)
                    .protocol(Protocol.HTTP_1_1)
                    .code(201)
                    .message("Created")
                    .body("".toResponseBody("application/json".toMediaType()))
                    .build()
            }
            .build()

        val apiClient = PiApiClient(httpClient = fakeClient)
        val result = apiClient.uploadHealthPayload(
            serverUrl = "http://192.168.1.10:8000/api/health",
            apiToken = "   ",
            payload = HealthPayload(
                deviceModel = "Test",
                exportedAt = "2026-12-24T19:00:00Z",
                windowStart = "2026-12-23T19:00:00Z",
                windowEnd = "2026-12-24T19:00:00Z"
            )
        )

        assertTrue(result is UploadResult.Success)
        assertNull(authHeader)
    }

    /** Confirms HTTP 5xx responses are flagged retryable so WorkManager backs off and retries. */
    @Test
    fun uploadHealthPayload_marksServerErrorsRetryable() = runBlocking {
        val fakeClient = OkHttpClient.Builder()
            .addInterceptor { chain ->
                Response.Builder()
                    .request(chain.request())
                    .protocol(Protocol.HTTP_1_1)
                    .code(503)
                    .message("Service Unavailable")
                    .body("busy".toResponseBody("text/plain".toMediaType()))
                    .build()
            }
            .build()

        val apiClient = PiApiClient(httpClient = fakeClient)
        val result = apiClient.uploadHealthPayload(
            serverUrl = "http://192.168.1.10:8000/api/health",
            apiToken = "",
            payload = HealthPayload(
                deviceModel = "Test",
                exportedAt = "2026-12-24T19:00:00Z",
                windowStart = "2026-12-23T19:00:00Z",
                windowEnd = "2026-12-24T19:00:00Z"
            )
        )

        assertTrue(result is UploadResult.Failure)
        val failure = result as UploadResult.Failure
        assertEquals(503, failure.statusCode)
        assertTrue(failure.isRetryable)
    }

    /** Verifies GET connection probes accept HTTP 405 from POST-only receiver endpoints. */
    @Test
    fun testConnection_treats405AsReachable() = runBlocking {
        val fakeClient = OkHttpClient.Builder()
            .addInterceptor { chain ->
                Response.Builder()
                    .request(chain.request())
                    .protocol(Protocol.HTTP_1_1)
                    .code(405)
                    .message("Method Not Allowed")
                    .body("".toResponseBody("text/plain".toMediaType()))
                    .build()
            }
            .build()

        val apiClient = PiApiClient(httpClient = fakeClient)
        val result = apiClient.testConnection("http://192.168.1.10:8000/api/health", "")
        assertTrue(result is UploadResult.Success)
        assertEquals(405, (result as UploadResult.Success).statusCode)
    }

    /** Verifies calendar URL derivation, webcal validation, and add/delete HTTP calls. */
    @Test
    fun calendarSources_validatesAndCallsPiEndpoints() = runBlocking {
        val requests = mutableListOf<Pair<String, String>>()
        val fakeClient = OkHttpClient.Builder()
            .addInterceptor { chain ->
                val req = chain.request()
                requests.add(req.method to req.url.toString())
                val responseJson = if (req.method == "DELETE") {
                    """{"ok":true,"calendars":[]}"""
                } else {
                    """{"ok":true,"calendars":[{"id":"abc123def456","label":"Work Outlook","provider":"Outlook / Microsoft 365","urlPreview":"https://outlook.office365.com/…/calendar.ics","removable":true}]}"""
                }
                Response.Builder()
                    .request(req)
                    .protocol(Protocol.HTTP_1_1)
                    .code(200)
                    .message("OK")
                    .body(responseJson.toResponseBody("application/json".toMediaType()))
                    .build()
            }
            .build()

        val apiClient = PiApiClient(httpClient = fakeClient)
        assertNull(apiClient.validateCalendarUrl("webcal://outlook.office365.com/owa/calendar/test/calendar.ics"))
        assertNotNull(apiClient.validateCalendarUrl("not-a-url"))

        val added = apiClient.addCalendarSource(
            serverUrl = "http://192.168.1.127:8000/api/health",
            apiToken = "tok",
            label = "Work Outlook",
            calendarUrl = "webcal://outlook.office365.com/owa/calendar/test/calendar.ics"
        )
        assertTrue(added is CalendarSourcesResult.Success)
        assertEquals(1, (added as CalendarSourcesResult.Success).calendars.size)
        assertEquals("Work Outlook", added.calendars[0].label)

        val deleted = apiClient.deleteCalendarSource(
            serverUrl = "http://192.168.1.127:8000/api/health",
            apiToken = "tok",
            sourceId = "abc123def456"
        )
        assertTrue(deleted is CalendarSourcesResult.Success)
        assertEquals(0, (deleted as CalendarSourcesResult.Success).calendars.size)

        assertEquals("POST" to "http://192.168.1.127:8000/api/calendar/sources", requests[0])
        assertEquals("DELETE" to "http://192.168.1.127:8000/api/calendar/sources/abc123def456", requests[1])
    }

    /** Verifies weather location save and clear HTTP calls against `/api/weather/location`. */
    @Test
    fun weatherLocation_savesAndClearsOnPi() = runBlocking {
        val requests = mutableListOf<Pair<String, String>>()
        val fakeClient = OkHttpClient.Builder()
            .addInterceptor { chain ->
                val req = chain.request()
                requests.add(req.method to req.url.toString())
                val responseJson = if (req.method == "DELETE") {
                    """{"ok":true,"configured":false,"location":null}"""
                } else {
                    """{"ok":true,"configured":true,"location":{"name":"Columbus, OH","latitude":39.9612,"longitude":-82.9988}}"""
                }
                Response.Builder()
                    .request(req)
                    .protocol(Protocol.HTTP_1_1)
                    .code(200)
                    .message("OK")
                    .body(responseJson.toResponseBody("application/json".toMediaType()))
                    .build()
            }
            .build()

        val apiClient = PiApiClient(httpClient = fakeClient)
        val saved = apiClient.saveWeatherLocation(
            serverUrl = "http://192.168.1.127:8000/api/health",
            apiToken = "tok",
            query = "Columbus, OH"
        )
        assertTrue(saved is WeatherLocationResult.Success)
        assertEquals("Columbus, OH", (saved as WeatherLocationResult.Success).location?.name)

        val cleared = apiClient.clearWeatherLocation(
            serverUrl = "http://192.168.1.127:8000/api/health",
            apiToken = "tok"
        )
        assertTrue(cleared is WeatherLocationResult.Success)
        assertNull((cleared as WeatherLocationResult.Success).location)

        assertEquals("POST" to "http://192.168.1.127:8000/api/weather/location", requests[0])
        assertEquals("DELETE" to "http://192.168.1.127:8000/api/weather/location", requests[1])
    }

    /** Verifies workout spreadsheet URL validation, config save/clear, and live refresh preview calls. */
    @Test
    fun workoutConfig_savesRefreshesAndClearsOnPi() = runBlocking {
        val requests = mutableListOf<Pair<String, String>>()
        val fakeClient = OkHttpClient.Builder()
            .addInterceptor { chain ->
                val req = chain.request()
                requests.add(req.method to req.url.toString())
                val responseJson = when {
                    req.url.encodedPath == "/api/workout" ->
                        """{"configured":true,"sheetName":"Compound Progression and Cardio","totalParsedDays":1820,"today":{"date":"2026-12-29","weekdayShort":"Tue","focus":"Lower / Legs","hasWorkout":true,"liftCount":6,"completedLiftCount":3},"nextWorkout":{"date":"2026-12-31","weekdayShort":"Thu","focus":"Pull & Arms","hasWorkout":true,"liftCount":7,"relativeLabel":"In 2 days"}}"""
                    req.method == "DELETE" ->
                        """{"ok":true,"configured":false,"sheetName":"Workout Plan","urlSet":false,"urlHost":"","refreshSeconds":600}"""
                    else ->
                        """{"ok":true,"configured":true,"sheetName":"Compound Progression and Cardio","urlSet":true,"urlHost":"docs.google.com","refreshSeconds":900}"""
                }
                Response.Builder()
                    .request(req)
                    .protocol(Protocol.HTTP_1_1)
                    .code(200)
                    .message("OK")
                    .body(responseJson.toResponseBody("application/json".toMediaType()))
                    .build()
            }
            .build()

        val apiClient = PiApiClient(httpClient = fakeClient)
        assertNull(apiClient.validateWorkoutSheetUrl("https://docs.google.com/spreadsheets/d/1AbCd/edit#gid=0"))
        assertNotNull(apiClient.validateWorkoutSheetUrl("not-a-url"))

        val saved = apiClient.saveWorkoutConfig(
            serverUrl = "http://192.168.1.127:8000/api/health",
            apiToken = "tok",
            sheetUrl = "https://docs.google.com/spreadsheets/d/1AbCd/edit#gid=0",
            sheetName = "Compound Progression and Cardio",
            refreshSeconds = 900
        )
        assertTrue(saved is WorkoutConfigResult.Success)
        val cfg = (saved as WorkoutConfigResult.Success).config
        assertTrue(cfg.configured)
        assertEquals("docs.google.com", cfg.urlHost)
        assertEquals(900, cfg.refreshSeconds)

        val preview = apiClient.fetchWorkoutPreview(
            serverUrl = "http://192.168.1.127:8000/api/health",
            apiToken = "tok",
            forceRefresh = true
        )
        assertTrue(preview is WorkoutPreviewResult.Success)
        val p = (preview as WorkoutPreviewResult.Success).preview
        assertEquals(1820, p.totalParsedDays)
        assertEquals("Lower / Legs", p.today?.focus)
        assertEquals("In 2 days", p.nextWorkout?.relativeLabel)

        val cleared = apiClient.clearWorkoutConfig(
            serverUrl = "http://192.168.1.127:8000/api/health",
            apiToken = "tok"
        )
        assertTrue(cleared is WorkoutConfigResult.Success)
        assertFalse((cleared as WorkoutConfigResult.Success).config.configured)

        assertEquals("POST" to "http://192.168.1.127:8000/api/workout/config", requests[0])
        assertEquals("GET" to "http://192.168.1.127:8000/api/workout?refresh=1", requests[1])
        assertEquals("DELETE" to "http://192.168.1.127:8000/api/workout/config", requests[2])
    }

    /** Verifies reading and updating Traffic Map zoom via `/api/traffic/config`. */
    @Test
    fun trafficMapConfig_readsAndUpdatesZoomOnPi() = runBlocking {
        val requests = mutableListOf<Triple<String, String, String>>()
        val fakeClient = OkHttpClient.Builder()
            .addInterceptor { chain ->
                val req = chain.request()
                val bodyBuf = Buffer()
                req.body?.writeTo(bodyBuf)
                requests += Triple(req.method, req.url.toString(), bodyBuf.readUtf8())
                val responseJson = if (req.method == "GET") {
                    """{"configured":true,"provider":"tomtom","zoom":11,"keySet":true,"keyHint":"...IH7p"}"""
                } else {
                    """{"ok":true,"configured":true,"provider":"tomtom","zoom":12,"keySet":true,"keyHint":"...IH7p"}"""
                }
                Response.Builder()
                    .request(req)
                    .protocol(Protocol.HTTP_1_1)
                    .code(200)
                    .message("OK")
                    .body(responseJson.toResponseBody("application/json".toMediaType()))
                    .build()
            }
            .build()

        val apiClient = PiApiClient(httpClient = fakeClient)

        val fetched = apiClient.fetchTrafficMapConfig(
            serverUrl = "http://192.168.1.127:8000/api/health",
            apiToken = "tok"
        )
        assertTrue(fetched is TrafficMapConfigResult.Success)
        assertEquals(11, (fetched as TrafficMapConfigResult.Success).config.zoom)
        assertTrue(fetched.config.configured)

        val updated = apiClient.saveTrafficMapZoom(
            serverUrl = "http://192.168.1.127:8000/api/health",
            apiToken = "tok",
            zoom = 12
        )
        assertTrue(updated is TrafficMapConfigResult.Success)
        assertEquals(12, (updated as TrafficMapConfigResult.Success).config.zoom)

        assertEquals("GET", requests[0].first)
        assertEquals("http://192.168.1.127:8000/api/traffic/config", requests[0].second)
        assertEquals("POST", requests[1].first)
        assertEquals("http://192.168.1.127:8000/api/traffic/config", requests[1].second)
        assertEquals("""{"zoom":12}""", requests[1].third)
    }
}
