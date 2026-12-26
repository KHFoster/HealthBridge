package com.example.healthbridge

import android.app.Application
import android.content.Context
import com.example.healthbridge.data.health.HealthConnectRepository
import com.example.healthbridge.data.network.PiApiClient
import com.example.healthbridge.data.preferences.SyncPreferencesRepository
import com.example.healthbridge.data.sync.SyncManager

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
 * Custom [Application] entry point that initializes the shared [AppContainer] once at process start.
 */
class HealthBridgeApp : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
    }
}
