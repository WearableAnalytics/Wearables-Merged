package org.example.admin;

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ConcurrentLinkedDeque;
import java.util.concurrent.atomic.AtomicLong;

/** In-memory counters and bounded recent DLQ error buffer for diagnostics */
public final class MapperMetrics {
    private static final int MAX_RECENT_ERRORS = 50;
    private static final int MAX_PREVIEW_CHARS = 500;

    public record DlqRecord(String timestamp, String stage, String error, String preview) {}
    public record WarningRecord(String timestamp, String logger, String message) {}

    private final AtomicLong mappedCount = new AtomicLong();
    private final AtomicLong dlqCount = new AtomicLong();
    private final AtomicLong validationFailedCount = new AtomicLong();
    private final AtomicLong warningCount = new AtomicLong();
    private final ConcurrentLinkedDeque<DlqRecord> recentErrors = new ConcurrentLinkedDeque<>();
    private final ConcurrentLinkedDeque<WarningRecord> recentWarnings = new ConcurrentLinkedDeque<>();

    public void recordMapped() {
        mappedCount.incrementAndGet();
    }

    public void recordDlq(String stage, String error, String payload) {
        dlqCount.incrementAndGet();
        if ("validation".equals(stage)) {
            validationFailedCount.incrementAndGet();
        }
        String safeError = error == null ? "unknown error" : error;
        String preview = payload == null ? "" : (payload.length() > MAX_PREVIEW_CHARS ? payload.substring(0, MAX_PREVIEW_CHARS) + "..." : payload);
        recentErrors.addFirst(new DlqRecord(Instant.now().toString(), stage, safeError, preview));
        while (recentErrors.size() > MAX_RECENT_ERRORS) {
            recentErrors.pollLast();
        }
    }

    public void recordWarning(String logger, String message) {
        warningCount.incrementAndGet();
        String safeLogger = logger == null ? "unknown" : logger;
        String safeMsg = message == null ? "" : (message.length() > MAX_PREVIEW_CHARS ? message.substring(0, MAX_PREVIEW_CHARS) + "..." : message);
        recentWarnings.addFirst(new WarningRecord(Instant.now().toString(), safeLogger, safeMsg));
        while (recentWarnings.size() > MAX_RECENT_ERRORS) {
            recentWarnings.pollLast();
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

    public long getWarningCount() {
        return warningCount.get();
    }

    public List<DlqRecord> getRecentErrors() {
        return new ArrayList<>(recentErrors);
    }

    public List<WarningRecord> getRecentWarnings() {
        return new ArrayList<>(recentWarnings);
    }

    public void clearDiagnostics(boolean clearErrors, boolean clearWarnings) {
        if (clearErrors) {
            recentErrors.clear();
        }
        if (clearWarnings) {
            recentWarnings.clear();
        }
    }
}
