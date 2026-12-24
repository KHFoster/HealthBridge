package com.example.healthbridge.data.network

import com.example.healthbridge.data.model.HealthPayload
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit

sealed class UploadResult {
    data class Success(val statusCode: Int, val message: String) : UploadResult()
    data class Failure(
        val statusCode: Int? = null,
        val message: String,
        val isRetryable: Boolean = false
    ) : UploadResult()
}

class PiApiClient(
    private val httpClient: OkHttpClient = defaultHttpClient(),
    private val json: Json = defaultJson()
) {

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

    companion object {
        private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()

        fun defaultHttpClient(): OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(20, TimeUnit.SECONDS)
            .writeTimeout(20, TimeUnit.SECONDS)
            .build()

        fun defaultJson(): Json = Json {
            encodeDefaults = true
            ignoreUnknownKeys = true
        }
    }
}
