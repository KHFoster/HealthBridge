package com.example.healthbridge

import android.app.Application
import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import com.example.healthbridge.data.health.HealthConnectRepository
import com.example.healthbridge.data.network.PiApiClient
import com.example.healthbridge.data.preferences.SyncPreferencesRepository
import com.example.healthbridge.data.sync.SyncManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

/**
 * Lightweight manual dependency container holding application-scoped singletons.
 *
 * Shared across UI ViewModels and background [com.example.healthbridge.data.sync.HealthSyncWorker]
 * instances without requiring a full DI framework.
 */
class AppContainer(context: Context) {
    /** Persists server endpoint, auth token, sync schedule, step goal, and last sync status. */
    val preferences = SyncPreferencesRepository(context)

    /** Reads Samsung Health / Health Connect metrics and aggregated totals from the OS. */
    val healthConnect = HealthConnectRepository(context)

    /** Sends JSON health payloads and reachability checks to the Raspberry Pi server. */
    val piApiClient = PiApiClient()

    /** Orchestrates end-to-end sync runs and configures periodic WorkManager scheduling. */
    val syncManager = SyncManager(
        context = context,
        preferences = preferences,
        healthConnect = healthConnect,
        apiClient = piApiClient
    )
}

/**
 * Custom [Application] entry point that initializes the shared [AppContainer], ensures the
 * WorkManager schedule is active, and listens for Wi-Fi reconnects to trigger catch-up syncs.
 */
class HealthBridgeApp : Application() {
    lateinit var container: AppContainer
        private set

    private val appScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)

        // Ensure periodic WorkManager & Doze watchdog alarm exist on process startup without
        // calling UPDATE (which could interrupt an already-waking background worker).
        appScope.launch {
            runCatching {
                val settings = container.preferences.settings.first()
                if (settings.autoSyncEnabled) {
                    container.syncManager.ensureSchedule(settings)
                }
            }
        }

        registerWifiReconnectCallback()
    }

    /**
     * Watches for Wi-Fi networks becoming available (e.g., returning home from cellular or another
     * Wi-Fi network) and triggers a debounced catch-up sync if the previous attempt failed or is overdue.
     */
    private fun registerWifiReconnectCallback() {
        val cm = getSystemService(CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
        val wifiRequest = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .build()

        runCatching {
            cm.registerNetworkCallback(
                wifiRequest,
                object : ConnectivityManager.NetworkCallback() {
                    override fun onAvailable(network: Network) {
                        appScope.launch {
                            runCatching { container.syncManager.onWifiAvailable() }
                        }
                    }
                }
            )
        }
    }
}
