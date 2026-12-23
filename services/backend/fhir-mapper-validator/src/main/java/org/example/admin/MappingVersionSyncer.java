package org.example.admin;

import com.google.gson.Gson;
import com.google.gson.JsonObject;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.time.Instant;
import java.util.HexFormat;

/**
 * Synchronizes the Git-managed mapping.yaml versioning, Git remains the Single Source of Truth, db-lord stores a deduplicated version history keyed by SHA-256 content hash
 */
public final class MappingVersionSyncer {
    private static final Logger log = LoggerFactory.getLogger(MappingVersionSyncer.class);
    private static final Gson GSON = new Gson();
    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    public enum SyncOutcome {
        CREATED,
        ALREADY_EXISTS,
        SKIPPED,
        FAILED
    }

    private MappingVersionSyncer() {}

    /** Computes a deterministic content version string  from raw mapping.yaml bytes */
    public static String computeContentHash(byte[] bytes) {
        byte[] safeBytes = bytes == null ? new byte[0] : bytes;
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return "sha256:" + HexFormat.of().formatHex(md.digest(safeBytes));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 algorithm unavailable", e);
        }
    }

    /** Computes a deterministic content version string from raw mapping.yaml UTF-8 text */
    public static String computeContentHash(String rawYaml) {
        return computeContentHash((rawYaml == null ? "" : rawYaml).getBytes(StandardCharsets.UTF_8));
    }

    /** Runs version registration asynchronously on a daemon thread so startup is never blocked */
    public static void syncAsync(String dbLordUrl, String operatorToken, JsonObject mappingSummary) {
        if (dbLordUrl == null || dbLordUrl.isBlank()) {
            log.info("DATABASE_API_URL not configured; skipping startup FHIR mapping DB version sync");
            return;
        }
        Thread t = new Thread(() -> syncOnce(dbLordUrl, operatorToken, mappingSummary), "fhir-mapping-db-sync");
        t.setDaemon(true);
        t.start();
    }

    /** Idempotently registers the active mapping summary in db-lord (201 Created or 409 Conflict -> no-op) */
    public static SyncOutcome syncOnce(String dbLordUrl, String operatorToken, JsonObject mappingSummary) {
        if (dbLordUrl == null || dbLordUrl.isBlank() || mappingSummary == null) {
            return SyncOutcome.SKIPPED;
        }
        String version = mappingSummary.has("mappingContentHash") && !mappingSummary.get("mappingContentHash").isJsonNull()
                ? mappingSummary.get("mappingContentHash").getAsString()
                : "";
        if (version.isBlank()) {
            String rawYaml = mappingSummary.has("rawYaml") && !mappingSummary.get("rawYaml").isJsonNull()
                    ? mappingSummary.get("rawYaml").getAsString()
                    : "";
            version = computeContentHash(rawYaml);
        }

        JsonObject fullMapping = mappingSummary.deepCopy();
        fullMapping.addProperty("mappingContentHash", version);
        fullMapping.addProperty("syncedAt", Instant.now().toString());
        fullMapping.addProperty("sourceOfTruth", "git");

        JsonObject payload = new JsonObject();
        payload.addProperty("version", version);
        payload.add("full_mapping", fullMapping);

        String endpoint = dbLordUrl.replaceAll("/+$", "") + "/fhir-mappings/";
        try {
            HttpClient client = HttpClient.newBuilder().connectTimeout(TIMEOUT).build();
            HttpRequest.Builder req = HttpRequest.newBuilder()
                    .uri(URI.create(endpoint))
                    .timeout(TIMEOUT)
                    .header("Content-Type", "application/json")
                    .header("Accept", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(GSON.toJson(payload), StandardCharsets.UTF_8));
            if (operatorToken != null && !operatorToken.isBlank()) {
                req.header("X-Legacy-Operator-Token", operatorToken.trim());
            }

            HttpResponse<String> response = client.send(req.build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            int status = response.statusCode();
            if (status == 201 || status == 200) {
                log.info("Registered new FHIR mapping version {} in db_lord", version);
                return SyncOutcome.CREATED;
            }
            if (status == 409) {
                log.info("FHIR mapping version {} already exists in db_lord (unchanged)", version);
                return SyncOutcome.ALREADY_EXISTS;
            }
            log.warn("FHIR mapping version sync to {} returned HTTP {}: {}", endpoint, status, response.body());
            return SyncOutcome.FAILED;
        } catch (Exception ex) {
            log.warn("Failed to sync FHIR mapping version {} to {}: {}", version, endpoint, ex.getMessage());
            return SyncOutcome.FAILED;
        }
    }
}
