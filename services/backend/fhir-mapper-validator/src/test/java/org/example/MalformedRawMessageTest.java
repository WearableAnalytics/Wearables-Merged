package org.example;

import com.google.gson.Gson;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.google.gson.Strictness;
import com.google.gson.stream.JsonReader;
import org.apache.kafka.common.serialization.Serdes;
import org.apache.kafka.streams.StreamsConfig;
import org.apache.kafka.streams.TestInputTopic;
import org.apache.kafka.streams.TestOutputTopic;
import org.apache.kafka.streams.TopologyTestDriver;
import org.example.dependencies.DependencyGraph;
import org.example.fhir.Mapper;
import org.example.fhir.Validator;
import org.example.fhir.model.MappingYaml;
import org.junit.After;
import org.junit.Before;
import org.junit.Test;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.io.StringReader;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Base64;
import java.util.HexFormat;
import java.util.List;
import java.util.Properties;

import static org.junit.Assert.*;

public class MalformedRawMessageTest {
    private static final byte[] KEY = "ssssssssssssssssssssssssssssssss".getBytes(StandardCharsets.UTF_8);
    private static final String VALID_RAW = """
            {"deviceInfo":{"platform":"iOS","deviceId":"phone-installation-9"},
             "participantId":"11111111-1111-4111-8111-111111111111","sourceName":"synthetic-test",
             "sourcePlatform":"test-provider",
             "measurements":{"instantaneous":[{"type":"HEART_RATE","value":72.5,
             "unit":"BEATS_PER_MINUTE","timestamp":"2026-10-30T10:15:00"}],"cumulative":[],"duration":[]}}
            """;

    private TopologyTestDriver driver;
    private TestInputTopic<String, String> raw;
    private TestOutputTopic<String, String> results;
    private TestOutputTopic<String, String> output;
    private TestOutputTopic<String, String> dlq;

    @Before
    public void setup() {
        Validator.initiliazeFhirValidator(0);
        MappingYaml mapping = ConfigLoader.loadConfig("config/mapping-2026-01-28.yaml", MappingYaml.class);
        Mapper mapper = new Mapper(mapping, 100);
        DependencyGraph graph = new DependencyGraph(mapping);
        graph.createGraphBase();
        graph.enrichGraphWithFhir();
        var graphs = graph.build();
        ReliableProcessor reliable = new ReliableProcessor(mapper, graphs, KEY, "a".repeat(64));

        Properties props = new Properties();
        props.setProperty(StreamsConfig.APPLICATION_ID_CONFIG, "malformed-raw-test");
        props.setProperty(StreamsConfig.DEFAULT_KEY_SERDE_CLASS_CONFIG, Serdes.String().getClass().getName());
        props.setProperty(StreamsConfig.DEFAULT_VALUE_SERDE_CLASS_CONFIG, Serdes.String().getClass().getName());
        driver = new TopologyTestDriver(
                Main.buildTopology(mapper, reliable, graphs, "raw", "results", "lp", "dlq", 1), props);

        var ser = Serdes.String().serializer();
        var de = Serdes.String().deserializer();
        raw = driver.createInputTopic("raw", ser, ser);
        results = driver.createOutputTopic("results", de, de);
        output = driver.createOutputTopic("lp", de, de);
        dlq = driver.createOutputTopic("dlq", de, de);
    }

    @After
    public void tearDown() {
        driver.close();
    }

    @Test
    public void malformedRawMessagesGoToDlqAndLaterMessagesAreProcessed() throws Exception {
        raw.pipeInput("k", "{}");
        raw.pipeInput("k", "not json");
        raw.pipeInput("k", VALID_RAW);
        raw.pipeInput("k", envelope(JsonParser.parseString(VALID_RAW).getAsJsonObject()));

        List<String> rejected = dlq.readValuesToList();
        assertEquals(2, rejected.size());
        JsonObject first = JsonParser.parseString(rejected.get(0)).getAsJsonObject();
        assertFalse(first.get("valid").getAsBoolean());
        assertTrue(first.get("error").getAsString(), first.get("error").getAsString().contains("measurements"));
        assertEquals("{}", first.get("payload").getAsString());

        List<String> lines = output.readValuesToList();
        assertEquals(1, lines.size());
        assertTrue(lines.get(0), lines.get(0).contains("value=72.5"));

        assertEquals(1, results.readValuesToList().size());
    }

    @Test
    public void dlqRecordsAreStrictJsonAndKeepTheRawPayload() throws Exception {
        String[] malformed = {
                "{}", "not json", "a\tb", "trailing\\", "\u0001x",
                "{\n  \"a\": 1\r\n}",
                "{\"a\":\"C:\\\\temp\\\\new\"}",
                "{\"a\":\"say \\\"hi\\\"\"}",
                "{\"a\":\"<\u00e9\uD83D\uDE00>\"}",
        };
        for (String value : malformed) {
            raw.pipeInput("k", value);
            JsonObject entry = strictJson(dlq.readValue());
            assertFalse(entry.get("valid").getAsBoolean());
            assertEquals(value, entry.get("payload").getAsString());
        }

        raw.pipeInput("k", (String) null);
        assertTrue(strictJson(dlq.readValue()).get("payload").isJsonNull());
        assertTrue(dlq.isEmpty());
    }

    @Test
    public void oversizedDlqRecordsAreShortened() throws Exception {
        // Each control character is escaped to six bytes.
        String control = "\u0001".repeat(900_000);
        String emoji = "x" + "\uD83D\uDE00".repeat(1_300_000);
        for (String value : new String[]{control, emoji}) {
            raw.pipeInput("k", value);
            String record = dlq.readValue();
            assertTrue(record.getBytes(StandardCharsets.UTF_8).length < 1_000_000);
            JsonObject entry = strictJson(record);
            assertFalse(entry.get("valid").getAsBoolean());
            assertTrue(entry.get("payloadTruncated").getAsBoolean());
            byte[] bytes = value.getBytes(StandardCharsets.UTF_8);
            assertEquals(bytes.length, entry.get("payloadBytes").getAsInt());
            assertEquals(HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes)),
                    entry.get("payloadSha256").getAsString());
            String kept = entry.get("payload").getAsString();
            assertTrue(value.startsWith(kept));
            assertFalse(Character.isHighSurrogate(kept.charAt(kept.length() - 1)));
        }

        String longError = "e".repeat(5_000_000);
        assertTrue(Mapper.dlq(longError, "{}").length() < 100_000);

        raw.pipeInput("k", "{}");
        assertFalse(strictJson(dlq.readValue()).has("payloadTruncated"));
    }

    /** JsonParser accepts raw control characters in strings, a strict reader does not. */
    private static JsonObject strictJson(String value) throws Exception {
        JsonReader reader = new JsonReader(new StringReader(value));
        reader.setStrictness(Strictness.STRICT);
        return new Gson().getAdapter(JsonObject.class).read(reader);
    }

    private static String envelope(JsonObject data) throws Exception {
        JsonObject body = new JsonObject();
        body.addProperty("recordId", "22222222-2222-4222-8222-222222222222");
        body.addProperty("generation", 1);
        body.addProperty("inputSha256", "b".repeat(64));
        body.add("data", data);
        String payload = Base64.getEncoder().encodeToString(body.toString().getBytes(StandardCharsets.UTF_8));
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(KEY, "HmacSHA256"));
        JsonObject envelope = new JsonObject();
        envelope.addProperty("kind", ReliableProcessor.INPUT_KIND);
        envelope.addProperty("payload", payload);
        envelope.addProperty("signature", HexFormat.of().formatHex(
                mac.doFinal((ReliableProcessor.INPUT_KIND + "." + payload).getBytes(StandardCharsets.UTF_8))));
        return envelope.toString();
    }
}
