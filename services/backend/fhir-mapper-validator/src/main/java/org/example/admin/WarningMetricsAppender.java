package org.example.admin;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.LoggerContext;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.AppenderBase;
import org.slf4j.LoggerFactory;

/** Logback appender to capture WARN log events into {@link MapperMetrics} */
public final class WarningMetricsAppender extends AppenderBase<ILoggingEvent> {
    private final MapperMetrics metrics;

    public WarningMetricsAppender(MapperMetrics metrics) {
        this.metrics = metrics;
    }

    @Override
    protected void append(ILoggingEvent eventObject) {
        if (eventObject == null || !Level.WARN.equals(eventObject.getLevel())) {
            return;
        }
        String loggerName = eventObject.getLoggerName();
        String message = eventObject.getFormattedMessage();
        if ("ca.uhn.fhir.parser.LenientErrorHandler".equals(loggerName)
                && message != null
                && message.contains("Unknown element 'author' found while parsing")) {
            return;
        }
        if ("org.example.dependencies.DependencyGraph".equals(loggerName)
                && message != null
                && message.contains("did not find any common dependencies in the base fields")) {
            return;
        }
        metrics.recordWarning(loggerName, message);
    }

    public static void attach(MapperMetrics metrics) {
        if (metrics == null) {
            return;
        }
        if (!(LoggerFactory.getILoggerFactory() instanceof LoggerContext context)) {
            return;
        }
        Logger root = context.getLogger(org.slf4j.Logger.ROOT_LOGGER_NAME);
        if (root.getAppender("MAPPER_WARNING_METRICS") != null) {
            return;
        }
        WarningMetricsAppender appender = new WarningMetricsAppender(metrics);
        appender.setName("MAPPER_WARNING_METRICS");
        appender.setContext(context);
        appender.start();
        root.addAppender(appender);
    }
}
