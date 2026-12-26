package com.example.healthbridge

import com.example.healthbridge.data.health.HealthConnectRepository
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Duration
import java.time.Instant

class HealthConnectRecoveryTest {

    private data class FakeRecord(
        val id: String,
        val start: Instant,
        val end: Instant,
        val malformed: Boolean = false
    ) {
        fun overlaps(sliceStart: Instant, sliceEnd: Instant): Boolean =
            if (start == end) {
                !start.isBefore(sliceStart) && start.isBefore(sliceEnd)
            } else {
                start.isBefore(sliceEnd) && end.isAfter(sliceStart)
            }
    }

    @Test
    fun safeTimeRangeHandlesEqualAndInvertedInstants() {
        val midnight = Instant.parse("2026-12-26T05:00:00Z")

        val equalFilter = HealthConnectRepository.safeTimeRange(midnight, midnight)
        assertEquals(midnight, equalFilter.startTime)
        assertEquals(midnight.plusMillis(1), equalFilter.endTime)

        val invertedFilter = HealthConnectRepository.safeTimeRange(midnight, midnight.minusSeconds(5))
        assertEquals(midnight, invertedFilter.startTime)
        assertEquals(midnight.plusMillis(1), invertedFilter.endTime)
    }

    @Test
    fun recoversAllValidRecordsAroundZeroDurationMalformedRecord() = runBlocking {
        val end = Instant.parse("2026-12-26T05:07:00Z")
        val start = end.minus(Duration.ofDays(7))
        val badInstant = end.minus(Duration.ofHours(3))

        val store = listOf(
            FakeRecord("rec-1", start.plus(Duration.ofHours(2)), start.plus(Duration.ofHours(3))),
            // Straddles the midpoint of the 7-day window to verify deduplication across splits
            FakeRecord("rec-mid", start.plus(Duration.ofDays(3)), start.plus(Duration.ofDays(4))),
            FakeRecord("rec-bad", badInstant, badInstant, malformed = true),
            FakeRecord("rec-after", badInstant.plusSeconds(30), badInstant.plus(Duration.ofMinutes(15)))
        )

        var skipped = 0
        val recovered = HealthConnectRepository.readTimeRangeWithRecovery(
            start = start,
            end = end,
            idSelector = { it.id },
            onSkip = { _, _, _ -> skipped++ }
        ) { sliceStart, sliceEnd ->
            val matching = store.filter { it.overlaps(sliceStart, sliceEnd) }
            if (matching.any { it.malformed }) {
                throw IllegalArgumentException("startTime must be before endTime.")
            }
            matching
        }

        assertEquals(1, skipped)
        assertEquals(setOf("rec-1", "rec-mid", "rec-after"), recovered.map { it.id }.toSet())
        assertEquals(3, recovered.size)
    }

    @Test
    fun breadthFirstRecoveryPreservesOtherDaysWhenMultiHourRecordIsMalformed() = runBlocking {
        val end = Instant.parse("2026-12-26T05:07:00Z")
        val start = end.minus(Duration.ofDays(7))

        val store = listOf(
            FakeRecord("day-1", start.plus(Duration.ofHours(1)), start.plus(Duration.ofHours(8))),
            FakeRecord("day-2", start.plus(Duration.ofDays(1)), start.plus(Duration.ofDays(1)).plus(Duration.ofHours(7))),
            FakeRecord("day-5-bad-sleep", start.plus(Duration.ofDays(4)), start.plus(Duration.ofDays(4)).plus(Duration.ofHours(7)), malformed = true),
            FakeRecord("day-7", end.minus(Duration.ofHours(8)), end.minus(Duration.ofHours(1)))
        )

        var skipped = 0
        val recovered = HealthConnectRepository.readTimeRangeWithRecovery(
            start = start,
            end = end,
            idSelector = { it.id },
            onSkip = { _, _, _ -> skipped++ }
        ) { sliceStart, sliceEnd ->
            val matching = store.filter { it.overlaps(sliceStart, sliceEnd) }
            if (matching.any { it.malformed }) {
                throw IllegalArgumentException("startTime must be before endTime.")
            }
            matching
        }

        assertTrue(skipped > 0)
        assertEquals(setOf("day-1", "day-2", "day-7"), recovered.map { it.id }.toSet())
    }

    @Test(expected = SecurityException::class)
    fun rethrowsSecurityExceptionImmediately(): Unit = runBlocking {
        val end = Instant.parse("2026-12-26T05:07:00Z")
        val start = end.minus(Duration.ofDays(1))

        HealthConnectRepository.readTimeRangeWithRecovery<FakeRecord>(
            start = start,
            end = end,
            idSelector = { it.id }
        ) { _, _ ->
            throw SecurityException("Permission revoked")
        }
    }
}
