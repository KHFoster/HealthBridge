package com.example.healthbridge

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.example.healthbridge.ui.theme.HealthBridgeTheme

/**
 * Privacy rationale screen required by Health Connect.
 *
 * Launched via `androidx.health.ACTION_SHOW_PERMISSIONS_RATIONALE` on Android 13 and below,
 * and via the `ViewPermissionUsageActivity` manifest alias from Health Connect's system settings
 * on Android 14+.
 */
class PermissionsRationaleActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            HealthBridgeTheme {
                RationaleScreen(onClose = ::finish)
            }
        }
    }
}

/** Displays a plain-language summary of local-only HealthBridge data usage and user controls. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun RationaleScreen(onClose: () -> Unit) {
    Scaffold(
        topBar = {
            TopAppBar(title = { Text("HealthBridge Privacy") })
        }
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .padding(24.dp)
                .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(16.dp)
        ) {
            Text(
                text = "How HealthBridge uses your health data",
                style = MaterialTheme.typography.headlineSmall
            )
            Text(
                text = "HealthBridge reads the health metrics you enable from Health Connect (such as data synced from Samsung Health) — including steps, distance, heart rate, SpO2, sleep, workouts, calories, weight, and body fat.",
                style = MaterialTheme.typography.bodyLarge
            )
            Text(
                text = "Your data is sent only to the Raspberry Pi webserver URL you configure in Settings. HealthBridge does not share your data with any third-party cloud service, analytics provider, or advertiser.",
                style = MaterialTheme.typography.bodyLarge
            )
            Text(
                text = "When background sync is enabled and permitted, HealthBridge periodically reads recent records and uploads them to your server automatically using WorkManager.",
                style = MaterialTheme.typography.bodyLarge
            )
            Text(
                text = "You can disable individual metric categories, turn off automatic sync, or revoke Health Connect permissions at any time from Settings or Android Health Connect settings.",
                style = MaterialTheme.typography.bodyLarge
            )
            Spacer(modifier = Modifier.height(8.dp))
            Button(
                onClick = onClose,
                modifier = Modifier.fillMaxWidth()
            ) {
                Text("Got it")
            }
        }
    }
}
