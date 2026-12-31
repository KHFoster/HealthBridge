package com.example.healthbridge

import androidx.work.WorkInfo
import com.example.healthbridge.data.model.SyncResultSnapshot
import com.example.healthbridge.data.preferences.SyncSettings
import com.example.healthbridge.data.preferences.appendSyncHistory
import com.example.healthbridge.data.sync.describeWorkStopReason
import com.example.healthbridge.data.sync.shouldRecordWorkStopReason
import com.example.healthbridge.data.sync.shouldRunAlarmCatchUp
import com.example.healthbridge.data.sync.shouldTriggerWifiReconnectSync
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * JVM unit tests verifying sync log ordering, max-entry capping, JSON backward compatibility,
 * and Wi-Fi reconnect / Doze alarm catch-up trigger rules.
 */
class SyncHistoryTest {

    @Test
    fun appendSyncHistory_prependsNewestAndCapsLength() {
        var history = emptyList<SyncResultSnapshot>()
        for (i in 1..30) {
            history = appendSyncHistory(
                existing = history,
                entry = SyncResultSnapshot(
                    timestampEpochMs = i * 1000L,
                    success = i % 2 == 0,
                    recordCount = i,
                    message = "Sync #$i",
                    trigger = if (i % 2 == 0) "Background" else "Manual"
                ),
                maxEntries = 25
            )
        }

        assertEquals(25, history.size)
        assertEquals(30_000L, history.first().timestampEpochMs)
        assertEquals("Background", history.first().trigger)
        assertEquals(6_000L, history.last().timestampEpochMs)
    }

    @Test
    fun syncResultSnapshot_decodesLegacyJsonWithoutTriggerField() {
        val json = Json { ignoreUnknownKeys = true }
        val legacyJson = """[{"timestampEpochMs":1700000000000,"success":false,"recordCount":0,"message":"Timeout"}]"""
        val decoded = json.decodeFromString(ListSerializer(SyncResultSnapshot.serializer()), legacyJson)

        assertEquals(1, decoded.size)
        assertFalse(decoded[0].success)
        assertEquals("Manual", decoded[0].trigger)
        assertTrue(decoded[0].message.contains("Timeout"))
    }

    @Test
    fun wifiReconnectSync_triggersAfterFailedSyncAndRespectsCooldown() {
        val now = 1_000_000_000L
        val failedLastSync = SyncResultSnapshot(
            timestampEpochMs = now - 120_000L,
            success = false,
            message = "Connection failed"
        )
        val recentSuccess = SyncResultSnapshot(
            timestampEpochMs = now - 10 * 60_000L,
            success = true,
            message = "Uploaded"
        )
        val staleSuccess = SyncResultSnapshot(
            timestampEpochMs = now - 65 * 60_000L,
            success = true,
            message = "Uploaded"
        )

        // Disabled auto-sync never triggers
        assertFalse(
            shouldTriggerWifiReconnectSync(
                SyncSettings(autoSyncEnabled = false, lastSync = failedLastSync),
                nowMs = now,
                lastReconnectEnqueueMs = 0L
            )
        )

        // Failed sync triggers immediately on Wi-Fi reconnect
        assertTrue(
            shouldTriggerWifiReconnectSync(
                SyncSettings(autoSyncEnabled = true, lastSync = failedLastSync),
                nowMs = now,
                lastReconnectEnqueueMs = 0L
            )
        )

        // Debounced within 60-second cooldown
        assertFalse(
            shouldTriggerWifiReconnectSync(
                SyncSettings(autoSyncEnabled = true, lastSync = failedLastSync),
                nowMs = now,
                lastReconnectEnqueueMs = now - 30_000L
            )
        )

        // Fresh successful sync does not spam on Wi-Fi handoff
        assertFalse(
            shouldTriggerWifiReconnectSync(
                SyncSettings(autoSyncEnabled = true, syncIntervalMinutes = 60, lastSync = recentSuccess),
                nowMs = now,
                lastReconnectEnqueueMs = 0L
            )
        )

        // Overdue successful sync catches up on Wi-Fi reconnect
        assertTrue(
            shouldTriggerWifiReconnectSync(
                SyncSettings(autoSyncEnabled = true, syncIntervalMinutes = 60, lastSync = staleSuccess),
                nowMs = now,
                lastReconnectEnqueueMs = 0L
            )
        )
    }

    @Test
    fun alarmCatchUp_runsOnlyWhenFailedOrOverdue() {
        val now = 2_000_000_000L
        val freshSuccess = SyncResultSnapshot(timestampEpochMs = now - 20 * 60_000L, success = true, message = "OK")
        val overdueSuccess = SyncResultSnapshot(timestampEpochMs = now - 50 * 60_000L, success = true, message = "OK")
        val failedSync = SyncResultSnapshot(timestampEpochMs = now - 5 * 60_000L, success = false, message = "Err")

        assertFalse(shouldRunAlarmCatchUp(SyncSettings(autoSyncEnabled = false, lastSync = failedSync), now))
        assertFalse(shouldRunAlarmCatchUp(SyncSettings(autoSyncEnabled = true, syncIntervalMinutes = 60, lastSync = freshSuccess), now))
        assertTrue(shouldRunAlarmCatchUp(SyncSettings(autoSyncEnabled = true, syncIntervalMinutes = 60, lastSync = overdueSuccess), now))
        assertTrue(shouldRunAlarmCatchUp(SyncSettings(autoSyncEnabled = true, syncIntervalMinutes = 60, lastSync = failedSync), now))
    }

    @Test
    fun describeWorkStopReason_mapsKnownAndUnknownCodes() {
        assertEquals("Doze / device idle", describeWorkStopReason(WorkInfo.STOP_REASON_DEVICE_STATE))
        assertEquals("Network constraint dropped", describeWorkStopReason(WorkInfo.STOP_REASON_CONSTRAINT_CONNECTIVITY))
        assertEquals("App standby bucket", describeWorkStopReason(WorkInfo.STOP_REASON_APP_STANDBY))
        assertEquals("Stop code 999", describeWorkStopReason(999))
    }

    @Test
    fun shouldRecordWorkStopReason_ignoresAppSelfCancellation() {
        assertFalse(shouldRecordWorkStopReason(WorkInfo.STOP_REASON_CANCELLED_BY_APP))
        assertFalse(shouldRecordWorkStopReason(WorkInfo.STOP_REASON_NOT_STOPPED))
        assertTrue(shouldRecordWorkStopReason(WorkInfo.STOP_REASON_DEVICE_STATE))
        assertTrue(shouldRecordWorkStopReason(WorkInfo.STOP_REASON_QUOTA))
        assertTrue(shouldRecordWorkStopReason(WorkInfo.STOP_REASON_PREEMPT))
    }
}
