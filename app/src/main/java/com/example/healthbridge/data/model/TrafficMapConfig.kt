package com.example.healthbridge.data.model

import kotlinx.serialization.Serializable

/** Redacted Traffic & Construction Map configuration saved on the Raspberry Pi server. */
@Serializable
data class TrafficMapConfig(
    val configured: Boolean = false,
    val provider: String = "esri-dark",
    val zoom: Int = 11,
    val keySet: Boolean = false,
    val keyHint: String = ""
)

/** JSON response returned by `GET/POST/DELETE /api/traffic/config` on the Raspberry Pi. */
@Serializable
data class TrafficMapConfigResponse(
    val ok: Boolean = true,
    val configured: Boolean = false,
    val provider: String = "esri-dark",
    val zoom: Int = 11,
    val keySet: Boolean = false,
    val keyHint: String = "",
    val error: String? = null
) {
    /** Converts the wire response into a clamped [TrafficMapConfig] UI model. */
    fun toConfig(): TrafficMapConfig = TrafficMapConfig(
        configured = configured,
        provider = provider,
        zoom = zoom.coerceIn(9, 14),
        keySet = keySet,
        keyHint = keyHint
    )
}

/** JSON request body sent to `POST /api/traffic/config` to update map zoom without clearing any saved key. */
@Serializable
data class SetTrafficMapZoomRequest(
    val zoom: Int
)
