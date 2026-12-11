package org.example.admin;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ConcurrentLinkedDeque;
import java.util.concurrent.atomic.AtomicLong;

/** In-memory counters and bounded recent DLQ error buffer for diagnostics */
public final class MapperMetrics {
    private static final int MAX_RECENT_ERRORS = 50;

    public record DlqRecord(String timestamp, String stage, String error, String preview) {}

    private final AtomicLong mappedCount = new AtomicLong();
    private final AtomicLong dlqCount = new AtomicLong();
    private final AtomicLong validationFailedCount = new AtomicLong();
    private final ConcurrentLinkedDeque<DlqRecord> recentErrors = new ConcurrentLinkedDeque<>();

    public void recordMapped() {
        mappedCount.incrementAndGet();
    }

    public void recordDlq(String stage, String error, String payload) {
        dlqCount.incrementAndGet();
        if ("validation".equals(stage)) {
            validationFailedCount.incrementAndGet();
        }
        String safeError = error == null ? "unknown error" : error;
        String preview = payload == null ? "" : (payload.length() > 300 ? payload.substring(0, 300) + "..." : payload);
        recentErrors.addFirst(new DlqRecord(Instant.now().toString(), stage, safeError, preview));
        while (recentErrors.size() > MAX_RECENT_ERRORS) {
            recentErrors.pollLast();
        }
    }

    public long getMappedCount() {
        return mappedCount.get();
    }

    public long getDlqCount() {
        return dlqCount.get();
    }

    public long getValidationFailedCount() {
        return validationFailedCount.get();
    }

    public List<DlqRecord> getRecentErrors() {
        return new ArrayList<>(recentErrors);
    }
}
