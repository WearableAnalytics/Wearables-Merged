package org.example.admin;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import org.example.dependencies.Node;
import org.example.fhir.Mapper;
import org.example.fhir.model.MappingRuleConfig;
import org.example.fhir.model.MappingYaml;
import org.example.fhir.model.MeasurementPathConfig;
import org.example.fhir.model.RuleConfig;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Executors;

/** Cluster internal HTTP server for active mapping metadata, DLQ stats and testing */
public final class AdminHttpServer {
    private static final Logger log = LoggerFactory.getLogger(AdminHttpServer.class);
    private static final Gson GSON = new GsonBuilder().setPrettyPrinting().create();

    private final HttpServer server;

    public AdminHttpServer(
            int port,
            String mappingPath,
            String artifactVersion,
            MappingYaml mapping,
            int validationFrequency,
            Mapper mapper,
            Map<String, Set<Node>> categoryGraphs,
            MapperMetrics metrics
    ) throws IOException {
        this.server = HttpServer.create(new InetSocketAddress(port), 0);
        this.server.setExecutor(Executors.newFixedThreadPool(2));

        this.server.createContext("/health", exchange -> {
            if (!"GET".equalsIgnoreCase(exchange.getRequestMethod())) {
                sendJson(exchange, 405, "{\"error\":\"Method not allowed\"}");
                return;
            }
            sendJson(exchange, 200, "{\"status\":\"ok\",\"service\":\"fhir-mapper-validator\"}");
        });

        this.server.createContext("/internal/mapping", exchange -> {
            if (!"GET".equalsIgnoreCase(exchange.getRequestMethod())) {
                sendJson(exchange, 405, "{\"error\":\"Method not allowed\"}");
                return;
            }
            JsonObject response = buildMappingSummary(mappingPath, artifactVersion, mapping, validationFrequency);
            sendJson(exchange, 200, GSON.toJson(response));
        });

        this.server.createContext("/internal/stats", exchange -> {
            if (!"GET".equalsIgnoreCase(exchange.getRequestMethod())) {
                sendJson(exchange, 405, "{\"error\":\"Method not allowed\"}");
                return;
            }
            JsonObject response = new JsonObject();
            response.addProperty("mappedCount", metrics.getMappedCount());
            response.addProperty("dlqCount", metrics.getDlqCount());
            response.addProperty("validationFailedCount", metrics.getValidationFailedCount());
            response.addProperty("warningCount", metrics.getWarningCount());
            JsonArray errs = new JsonArray();
            for (MapperMetrics.DlqRecord rec : metrics.getRecentErrors()) {
                JsonObject item = new JsonObject();
                item.addProperty("timestamp", rec.timestamp());
                item.addProperty("stage", rec.stage());
                item.addProperty("error", rec.error());
                item.addProperty("preview", rec.preview());
                errs.add(item);
            }
            response.add("recentErrors", errs);
            JsonArray warns = new JsonArray();
            for (MapperMetrics.WarningRecord rec : metrics.getRecentWarnings()) {
                JsonObject item = new JsonObject();
                item.addProperty("timestamp", rec.timestamp());
                item.addProperty("logger", rec.logger());
                item.addProperty("message", rec.message());
                warns.add(item);
            }
            response.add("recentWarnings", warns);
            sendJson(exchange, 200, GSON.toJson(response));
        });

        this.server.createContext("/internal/stats/clear", exchange -> {
            if (!"POST".equalsIgnoreCase(exchange.getRequestMethod())) {
                sendJson(exchange, 405, "{\"error\":\"Method not allowed\"}");
                return;
            }
            String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            String kind = "all";
            if (!body.isBlank()) {
                try {
                    JsonObject parsed = JsonParser.parseString(body).getAsJsonObject();
                    if (parsed.has("kind") && !parsed.get("kind").isJsonNull()) {
                        kind = parsed.get("kind").getAsString();
                    }
                } catch (Exception ignored) {
                    // Default to clearing all when body is not JSON
                }
            }
            boolean clearErrors = "all".equals(kind) || "error".equals(kind);
            boolean clearWarnings = "all".equals(kind) || "warning".equals(kind);
            metrics.clearDiagnostics(clearErrors, clearWarnings);
            sendJson(exchange, 200, "{\"ok\":true}");
        });

        this.server.createContext("/internal/dry-run", exchange -> {
            if (!"POST".equalsIgnoreCase(exchange.getRequestMethod())) {
                sendJson(exchange, 405, "{\"error\":\"Method not allowed\"}");
                return;
            }
            byte[] raw = exchange.getRequestBody().readAllBytes();
            if (raw.length > 512_000) {
                sendJson(exchange, 413, "{\"error\":\"Payload too large\"}");
                return;
            }
            String body = new String(raw, StandardCharsets.UTF_8);
            Mapper dryRunMapper = new Mapper(mapping, 1);
            String result = dryRunMapper.mapAndValidate(body, categoryGraphs, true);
            boolean isDlq = result == null || result.isBlank() || result.startsWith("{");
            JsonObject out = new JsonObject();
            out.addProperty("ok", !isDlq);
            out.addProperty("isDlq", isDlq);
            out.addProperty("result", result == null ? "" : result);
            sendJson(exchange, 200, GSON.toJson(out));
        });
    }

    public void start() {
        server.start();
        log.info("FHIR mapper admin HTTP server listening on port {}", server.getAddress().getPort());
    }

    public void stop() {
        server.stop(1);
    }

    public static JsonObject buildMappingSummary(
            String mappingPath,
            String artifactVersion,
            MappingYaml mapping,
            int validationFrequency
    ) {
        JsonObject root = new JsonObject();
        root.addProperty("mappingPath", mappingPath);
        root.addProperty("artifactVersion", artifactVersion == null ? "" : artifactVersion);
        String serviceVersion = System.getenv("SERVICE_VERSION");
        if (serviceVersion != null && !serviceVersion.isBlank()) {
            root.addProperty("imageVersion", serviceVersion.trim());
        }
        root.addProperty("numericContract", mapping.getNumericContract() == null ? "" : mapping.getNumericContract());
        root.addProperty("validationFrequency", validationFrequency);

        String rawYaml = "";
        try {
            if (mappingPath != null && Files.isRegularFile(Path.of(mappingPath))) {
                rawYaml = Files.readString(Path.of(mappingPath), StandardCharsets.UTF_8);
            }
        } catch (IOException e) {
            log.warn("Could not read raw mapping YAML from {}: {}", mappingPath, e.getMessage());
        }
        root.addProperty("rawYaml", rawYaml);
        String contentHash = (mapping.getVersion() != null && mapping.getVersion().startsWith("sha256:"))
                ? mapping.getVersion()
                : MappingVersionSyncer.computeContentHash(rawYaml);
        root.addProperty("mappingContentHash", contentHash);

        JsonArray categories = new JsonArray();
        if (mapping.getMeasurement() != null && mapping.getMeasurement().getPaths() != null) {
            for (MeasurementPathConfig pathCfg : mapping.getMeasurement().getPaths()) {
                JsonObject catObj = new JsonObject();
                String path = pathCfg.getPath() == null ? "" : pathCfg.getPath();
                String category = path.startsWith("measurements.") ? path.substring("measurements.".length()) : path;
                catObj.addProperty("category", category);
                catObj.addProperty("path", path);

                Map<String, String> keyToCode = toMap(pathCfg.getMappings(), "codeCodingCodeZero");
                Map<String, String> codeToSystem = toMap(pathCfg.getMappings(), "codeCodingSystemZero");
                Map<String, String> codeToDisplay = toMap(pathCfg.getMappings(), "codeCodingDisplayZero");
                Map<String, String> codeToText = toMap(pathCfg.getMappings(), "codeText");
                Map<String, String> codeToUnit = toMap(pathCfg.getMappings(), "valueUnit");
                Map<String, String> unitToSystem = toMap(pathCfg.getMappings(), "valueSystem");

                JsonArray metricsArr = new JsonArray();
                for (Map.Entry<String, String> entry : keyToCode.entrySet()) {
                    String key = entry.getKey();
                    String code = entry.getValue();
                    String unit = codeToUnit.getOrDefault(code, "");
                    JsonObject m = new JsonObject();
                    m.addProperty("key", key);
                    m.addProperty("rawType", key.toUpperCase().replace('-', '_'));
                    m.addProperty("code", code);
                    m.addProperty("system", codeToSystem.getOrDefault(code, ""));
                    m.addProperty("display", codeToDisplay.getOrDefault(code, ""));
                    m.addProperty("text", codeToText.getOrDefault(code, ""));
                    m.addProperty("canonicalUnit", unit);
                    m.addProperty("valueSystem", unitToSystem.getOrDefault(unit, ""));
                    metricsArr.add(m);
                }
                catObj.add("metrics", metricsArr);
                categories.add(catObj);
            }
        }
        root.add("categories", categories);
        return root;
    }

    private static Map<String, String> toMap(List<MappingRuleConfig> mappings, String fieldName) {
        Map<String, String> out = new LinkedHashMap<>();
        if (mappings == null) return out;
        for (MappingRuleConfig cfg : mappings) {
            if (cfg == null || !fieldName.equals(cfg.getFieldName()) || cfg.getMap() == null) continue;
            for (RuleConfig rule : cfg.getMap()) {
                if (rule != null && rule.getKey() != null) {
                    out.put(rule.getKey(), rule.getValue() == null ? "" : rule.getValue());
                }
            }
        }
        return out;
    }

    private static void sendJson(HttpExchange exchange, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream os = exchange.getResponseBody()) {
            os.write(bytes);
        }
    }
}
