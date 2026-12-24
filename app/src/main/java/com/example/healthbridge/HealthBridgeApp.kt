package com.example.healthbridge

import android.app.Application
import android.content.Context
import com.example.healthbridge.data.health.HealthConnectRepository
import com.example.healthbridge.data.network.PiApiClient
import com.example.healthbridge.data.preferences.SyncPreferencesRepository
import com.example.healthbridge.data.sync.SyncManager

class AppContainer(context: Context) {
    val preferences = SyncPreferencesRepository(context)
    val healthConnect = HealthConnectRepository(context)
    val piApiClient = PiApiClient()
    val syncManager = SyncManager(
        context = context,
        preferences = preferences,
        healthConnect = healthConnect,
        apiClient = piApiClient
    )
}

class HealthBridgeApp : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
    }
}
