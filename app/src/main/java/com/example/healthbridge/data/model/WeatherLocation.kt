package com.example.healthbridge.data.model

import kotlinx.serialization.Serializable

/** Resolved weather forecast location saved on the Raspberry Pi server. */
@Serializable
data class WeatherLocation(
    val name: String,
    val latitude: Double,
    val longitude: Double
)

/** JSON response returned by `GET/POST/DELETE /api/weather/location` on the Raspberry Pi. */
@Serializable
data class WeatherLocationResponse(
    val ok: Boolean = true,
    val configured: Boolean = false,
    val location: WeatherLocation? = null,
    val error: String? = null
)

/** JSON request body sent to `POST /api/weather/location` for server-side geocoding. */
@Serializable
data class SetWeatherLocationRequest(
    val query: String
)
