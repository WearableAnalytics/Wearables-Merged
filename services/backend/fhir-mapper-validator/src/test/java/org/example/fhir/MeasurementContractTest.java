package org.example.fhir;

import com.google.gson.*;
import org.example.ConfigLoader;
import org.example.dependencies.DependencyGraph;
import org.example.fhir.model.MappingYaml;
import org.example.lineprotocol.LineProtocolParser;
import org.junit.jupiter.api.Test;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class MeasurementContractTest {
    private final MappingYaml config = ConfigLoader.loadConfig("config/mapping.yaml", MappingYaml.class);
    private final Mapper mapper = new Mapper(config, 100);

    private JsonObject input(String category, String type, double value, String unit) {
        JsonObject root = JsonParser.parseString("""
            {"deviceInfo":{"deviceId":"participant-1","platform":"ios"},"measurements":
             {"instantaneous":[],"cumulative":[],"duration":[]}}
            """).getAsJsonObject();
        JsonObject reading = new JsonObject();
        reading.addProperty("type", type);
        reading.addProperty("value", value);
        reading.addProperty("unit", unit);
        reading.addProperty("timestamp", "2026-11-12T10:00:00.123456+01:00");
        reading.addProperty("periodStart", "2026-11-12T10:00:00.123456+01:00");
        reading.addProperty("periodEnd", "2026-11-12T11:00:00.123456+01:00");
        reading.addProperty("startTime", "2026-11-12T10:00:00.123456+01:00");
        reading.addProperty("endTime", "2026-11-12T11:00:00.123456+01:00");
        root.getAsJsonObject("measurements").getAsJsonArray(category).add(reading);
        return root;
    }

    @Test void everyDeclaredMetricMapsWithItsCanonicalUnit() {
        Validator.initiliazeFhirValidator(0);
        for (var path : config.getMeasurement().getPaths()) {
            String category = path.getPath().substring("measurements.".length());
            var codes = path.getMappings().stream().filter(m -> m.getFieldName().equals("codeCodingCodeZero"))
                    .findFirst().orElseThrow();
            for (var entry : codes.getMap()) {
                String unit = NumericMeasurementNormalizer.mapped(path, "valueUnit", entry.getValue());
                var result = mapper.mapFhir(input(category, entry.getKey().toUpperCase().replace('-', '_'), 1, unit).toString());
                assertEquals(unit, result.getValue1().getAsJsonObject("valueQuantity").get("unit").getAsString());
                Validator.validateAlways(result.getValue1());
                if (!category.equals("instantaneous")) {
                    assertEquals("http://hl7.org/fhir/StructureDefinition/Observation",
                            result.getValue1().getAsJsonObject("meta").getAsJsonArray("profile").get(0).getAsString());
                    assertEquals("activity", result.getValue1().getAsJsonArray("category").get(0).getAsJsonObject()
                            .getAsJsonArray("coding").get(0).getAsJsonObject().get("code").getAsString());
                }
            }
        }
    }

    @Test void distinguishesLightDeepAndHrvMethods() {
        for (String metric : List.of("SLEEP_LIGHT", "SLEEP_ASLEEP_CORE")) {
            var fhir = mapper.mapFhir(input("duration", metric, 1.5, "MINUTE").toString()).getValue1();
            assertEquals("93830-8", fhir.getAsJsonObject("code").getAsJsonArray("coding")
                    .get(0).getAsJsonObject().get("code").getAsString());
        }
        var rmssd = mapper.mapFhir(input("instantaneous", "HEART_RATE_VARIABILITY_RMSSD", 40, "MILLISECOND").toString()).getValue1();
        assertEquals("hrv-rmssd", rmssd.getAsJsonObject("code").getAsJsonArray("coding")
                .get(0).getAsJsonObject().get("code").getAsString());
        var sdnn = mapper.mapFhir(input("instantaneous", "HEART_RATE_VARIABILITY_SDNN", 40, "MILLISECOND").toString()).getValue1();
        assertEquals("80404-7", sdnn.getAsJsonObject("code").getAsJsonArray("coding")
                .get(0).getAsJsonObject().get("code").getAsString());
    }

    @Test void convertsCompatibleUnitsAndRejectsIncompatibleInput() {
        var distance = mapper.mapFhir(input("cumulative", "DISTANCE_WALKING_RUNNING", 1.5, "KILOMETER").toString()).getValue1();
        assertEquals(1500, distance.getAsJsonObject("valueQuantity").get("value").getAsDouble());
        assertEquals("m", distance.getAsJsonObject("valueQuantity").get("code").getAsString());
        assertThrows(IllegalArgumentException.class,
                () -> mapper.mapFhir(input("instantaneous", "HEART_RATE", 72, "KILOGRAM").toString()));
        assertThrows(IllegalArgumentException.class,
                () -> mapper.mapFhir(input("cumulative", "STEPS", -1, "COUNT").toString()));
    }

    @Test void acceptsGarminRespirationAndHrvUnitsWithoutChangingValues() {
        Validator.initiliazeFhirValidator(0);
        for (String[] example : List.of(
                new String[]{"RESPIRATORY_RATE", "RESPIRATIONS_PER_MINUTE", "/min", "76528-9"},
                new String[]{"HEART_RATE_VARIABILITY_RMSSD", "MILLISECONDS", "ms", "hrv-rmssd"})) {
            double value = example[0].equals("RESPIRATORY_RATE") ? 15.5 : 42.25;
            JsonObject source = input("instantaneous", example[0], value, example[1]);
            source.getAsJsonObject("deviceInfo").addProperty("platform", "garmin");
            var mapped = mapper.mapFhir(source.toString());
            var fhir = mapped.getValue1();
            assertEquals(value, fhir.getAsJsonObject("valueQuantity").get("value").getAsDouble());
            assertEquals(example[2], fhir.getAsJsonObject("valueQuantity").get("code").getAsString());
            assertEquals(example[3], fhir.getAsJsonObject("code").getAsJsonArray("coding")
                    .get(0).getAsJsonObject().get("code").getAsString());
            Validator.validateAlways(fhir);
            DependencyGraph graph = new DependencyGraph(config);
            graph.createGraphBase();
            graph.enrichGraphWithFhir();
            String line = new LineProtocolParser(config).parse(mapped.getValue0(), fhir,
                    graph.build().get(mapped.getValue0()));
            assertTrue(line.contains("input_unit=\"" + example[1] + "\""), line);
        }
        assertThrows(IllegalArgumentException.class, () -> mapper.mapFhir(
                input("instantaneous", "RESPIRATORY_RATE", 15, "MILLISECONDS").toString()));
        assertThrows(IllegalArgumentException.class, () -> mapper.mapFhir(
                input("instantaneous", "HEART_RATE_VARIABILITY_RMSSD", 42, "RESPIRATIONS_PER_MINUTE").toString()));
    }

    @Test void preservesAndroidRateAndAppleEnergy() {
        JsonObject android = input("cumulative", "BASAL_ENERGY_BURNED", 1800, "KILOCALORIE");
        android.getAsJsonObject("deviceInfo").addProperty("platform", "android");
        var rate = mapper.mapFhir(android.toString());
        assertEquals("measurements.instantaneous", rate.getValue0());
        assertEquals("kcal/d", rate.getValue1().getAsJsonObject("valueQuantity").get("unit").getAsString());
        var energy = mapper.mapFhir(input("cumulative", "BASAL_ENERGY_BURNED", 75, "KILOCALORIE").toString());
        assertEquals("measurements.cumulative", energy.getValue0());
        assertEquals("kcal", energy.getValue1().getAsJsonObject("valueQuantity").get("unit").getAsString());
    }

    @Test void preservesPolarDailyBasalEnergyCollectedByAndroid() {
        JsonObject input = input("cumulative", "BASAL_ENERGY_BURNED", 1400, "kcal");
        input.getAsJsonObject("deviceInfo").addProperty("platform", "android");
        input.addProperty("sourcePlatform", "bluetooth-le");
        input.addProperty("sourceId", "polar-band-history");
        var result = mapper.mapFhir(input.toString());
        assertEquals("measurements.cumulative", result.getValue0());
        assertEquals("kcal", result.getValue1().getAsJsonObject("valueQuantity").get("unit").getAsString());
    }

    @Test void preservesFractionalDurationAndIntervalsThroughStorage() throws Exception {
        var mapped = mapper.mapFhir(input("duration", "SLEEP_LIGHT", 90.25, "SECOND").toString());
        assertEquals(90.25 / 60, mapped.getValue1().getAsJsonObject("valueQuantity").get("value").getAsDouble(), 1e-12);
        assertEquals("2026-11-12T10:00:00.123456Z", mapped.getValue1().getAsJsonObject("effectivePeriod").get("end").getAsString());
        DependencyGraph graph = new DependencyGraph(config);
        graph.createGraphBase();
        graph.enrichGraphWithFhir();
        String line = new LineProtocolParser(config).parse(mapped.getValue0(), mapped.getValue1(), graph.build().get(mapped.getValue0()));
        assertTrue(line.contains("period_end=\"2026-11-12T10:00:00.123456Z\""), line);
        assertTrue(line.contains("input_unit=\"SECOND\""), line);
        assertTrue(config.getVersion() != null && config.getVersion().startsWith("sha256:"), String.valueOf(config.getVersion()));
        assertTrue(line.contains("version=" + config.getVersion()), line);
        Files.createDirectories(Path.of("target/contract"));
        Files.writeString(Path.of("target/contract/sleep-light.lp"), line);
    }

    @Test void distinguishesWorkoutActiveAndElapsedTime() {
        var active = mapper.mapFhir(input("duration", "WORKOUT_ACTIVE_TIME", 20, "MINUTE").toString()).getValue1();
        var elapsed = mapper.mapFhir(input("duration", "WORKOUT_ELAPSED_TIME", 60, "MINUTE").toString()).getValue1();
        assertEquals(20, active.getAsJsonObject("valueQuantity").get("value").getAsDouble());
        assertNotEquals(active.getAsJsonObject("code"), elapsed.getAsJsonObject("code"));
        assertThrows(IllegalArgumentException.class,
            () -> mapper.mapFhir(input("duration", "WORKOUT_ACTIVE_TIME", 61, "MINUTE").toString()));
    }

    @Test void retainsNumericLookingNativeIdsAndSeparatesPhysicalSources() throws Exception {
        JsonObject root = input("instantaneous", "HEART_RATE", 72, "BEATS_PER_MINUTE");
        root.addProperty("sourcePlatform", "apple-health");
        root.addProperty("sourceId", "com.example.health");
        root.addProperty("sourceName", "Watch App");
        JsonObject reading = root.getAsJsonObject("measurements").getAsJsonArray("instantaneous").get(0).getAsJsonObject();
        reading.addProperty("sourceRecordId", "00123");
        reading.addProperty("sourceDeviceId", "watch-1");
        var first = mapper.mapFhir(root.toString());
        reading.addProperty("sourceDeviceId", "watch-2");
        var second = mapper.mapFhir(root.toString());
        DependencyGraph graph = new DependencyGraph(config);
        graph.createGraphBase(); graph.enrichGraphWithFhir();
        var basis = graph.build().get(first.getValue0());
        LineProtocolParser parser = new LineProtocolParser(config);
        String line = parser.parse(first.getValue0(), first.getValue1(), basis);
        String other = parser.parse(second.getValue0(), second.getValue1(), basis);
        assertTrue(line.contains("source_record_id=\"00123\""), line);
        var sourceTag = java.util.regex.Pattern.compile("(?:^|,)source-key=([a-f0-9]{64})");
        var one = sourceTag.matcher(line);
        var two = sourceTag.matcher(other);
        assertTrue(one.find(), line);
        assertTrue(two.find(), other);
        assertNotEquals(one.group(1), two.group(1));
        Files.createDirectories(Path.of("target/contract"));
        Files.writeString(Path.of("target/contract/source.lp"), line);
    }

    @Test void acceptsCloudConnectorHeartRateAndTemperatureUnits() {
        var hr = mapper.mapFhir(input("instantaneous", "HEART_RATE", 68, "count/min").toString()).getValue1();
        assertEquals(68.0, hr.getAsJsonObject("valueQuantity").get("value").getAsDouble());
        assertEquals("/min", hr.getAsJsonObject("valueQuantity").get("unit").getAsString());

        var temp = mapper.mapFhir(input("instantaneous", "SKIN_TEMPERATURE", 36.8, "°C").toString()).getValue1();
        assertEquals(36.8, temp.getAsJsonObject("valueQuantity").get("value").getAsDouble());
        assertEquals("Cel", temp.getAsJsonObject("valueQuantity").get("unit").getAsString());
    }

    @Test void usesCanonicalCodeSystemUris() {
        var allowed = java.util.Set.of(
                "http://loinc.org/",
                "https://wearableanalytics.github.io/fhir/CodeSystem/measurement");
        for (var path : config.getMeasurement().getPaths()) {
            var systems = path.getMappings().stream()
                    .filter(m -> m.getFieldName().equals("codeCodingSystemZero"))
                    .findFirst().orElseThrow();
            for (var entry : systems.getMap()) {
                assertTrue(allowed.contains(entry.getValue()),
                        path.getPath() + " key=" + entry.getKey() + " has non-canonical system: " + entry.getValue());
            }
        }
    }

    @Test void buildsAdminMappingSummaryFromSingleSourceOfTruth() {
        var summary = org.example.admin.AdminHttpServer.buildMappingSummary("config/mapping.yaml", "abc123", config, 100);
        assertEquals("wearables-numeric/2", summary.get("numericContract").getAsString());
        assertEquals(3, summary.getAsJsonArray("categories").size());
        assertTrue(summary.get("rawYaml").getAsString().contains("numericContract:"));
    }

    private String line(JsonObject input, String category) {
        DependencyGraph graph = new DependencyGraph(config);
        graph.createGraphBase();
        graph.enrichGraphWithFhir();
        return mapper.mapAndValidate(input.toString(), graph.build(), true);
    }

    @Test void localOffsetIsAFieldInEveryCategoryAndOptional() {
        Validator.initiliazeFhirValidator(0);
        for (var example : List.of(List.of("instantaneous", "HEART_RATE", "BEATS_PER_MINUTE"),
                List.of("cumulative", "STEPS", "COUNT"), List.of("duration", "SLEEP_LIGHT", "MINUTE"))) {
            JsonObject input = input(example.get(0), example.get(1), 1, example.get(2));
            String without = line(input, example.get(0));
            assertFalse(without.contains("local_utc_offset"), without);

            JsonObject reading = input.getAsJsonObject("measurements").getAsJsonArray(example.get(0)).get(0).getAsJsonObject();
            reading.addProperty("localUtcOffset", "+01:00");
            String with = line(input, example.get(0));
            assertTrue(with.contains("local_utc_offset=\"+01:00\""), with);
            // A field, not a tag: tags are part of the point identity.
            assertEquals(without.substring(0, without.indexOf(' ')), with.substring(0, with.indexOf(' ')));
            assertEquals(without.substring(without.lastIndexOf(' ')), with.substring(with.lastIndexOf(' ')));

            reading.addProperty("localUtcOffset", "Berlin");
            assertFalse(line(input, example.get(0)).contains("local_utc_offset"));
        }
    }
}
