package org.example.admin;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;

import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;

class MappingVersionSyncerTest {

    @Test
    void contentHashIsDeterministicAndFitsDbColumnLimit() {
        String h1 = MappingVersionSyncer.computeContentHash("measurement:\n  paths: []\n");
        String h2 = MappingVersionSyncer.computeContentHash("measurement:\n  paths: []\n");
        String h3 = MappingVersionSyncer.computeContentHash("measurement:\n  paths: [a]\n");

        assertEquals(h1, h2);
        assertNotEquals(h1, h3);
        assertTrue(h1.startsWith("sha256:"));
        assertEquals(71, h1.length());
    }

    @Test
    void syncOnceRegistersVersionAndTreatsConflictAsIdempotent() throws Exception {
        AtomicInteger calls = new AtomicInteger(0);
        AtomicReference<String> receivedToken = new AtomicReference<>();
        AtomicReference<String> receivedVersion = new AtomicReference<>();

        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/fhir-mappings/", exchange -> {
            int call = calls.incrementAndGet();
            receivedToken.set(exchange.getRequestHeaders().getFirst("X-Legacy-Operator-Token"));
            String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            JsonObject json = JsonParser.parseString(body).getAsJsonObject();
            receivedVersion.set(json.get("version").getAsString());

            int status = (call == 1) ? 201 : 409;
            byte[] resp = (call == 1 ? "{\"id\":\"01900000-0000-7000-8000-000000000001\"}" : "{\"detail\":\"already exists\"}")
                    .getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(status, resp.length);
            try (OutputStream os = exchange.getResponseBody()) {
                os.write(resp);
            }
        });
        server.start();
        try {
            String url = "http://127.0.0.1:" + server.getAddress().getPort();
            JsonObject summary = new JsonObject();
            summary.addProperty("rawYaml", "numericContract: wearables-numeric/1\n");
            summary.addProperty("mappingContentHash", MappingVersionSyncer.computeContentHash("numericContract: wearables-numeric/1\n"));

            MappingVersionSyncer.SyncOutcome first = MappingVersionSyncer.syncOnce(url, "secret-token", summary);
            MappingVersionSyncer.SyncOutcome second = MappingVersionSyncer.syncOnce(url, "secret-token", summary);

            assertEquals(MappingVersionSyncer.SyncOutcome.CREATED, first);
            assertEquals(MappingVersionSyncer.SyncOutcome.ALREADY_EXISTS, second);
            assertEquals("secret-token", receivedToken.get());
            assertTrue(receivedVersion.get().startsWith("sha256:"));
        } finally {
            server.stop(0);
        }
    }
}
