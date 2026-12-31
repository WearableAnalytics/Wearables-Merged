package org.example;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;

import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.CountDownLatch;
import java.util.stream.Stream;

import com.google.gson.JsonParser;
import org.apache.kafka.common.serialization.Serdes;
import org.apache.kafka.common.utils.Utils;
import org.apache.kafka.streams.KafkaStreams;
import org.apache.kafka.streams.StreamsBuilder;
import org.apache.kafka.streams.Topology;
import org.apache.kafka.streams.kstream.Branched;
import org.apache.kafka.streams.kstream.KStream;
import org.apache.kafka.streams.kstream.Named;
import org.apache.kafka.streams.kstream.Repartitioned;
import org.example.admin.AdminHttpServer;
import org.example.admin.MapperMetrics;
import org.example.admin.MappingVersionSyncer;
import org.example.admin.WarningMetricsAppender;
import org.example.config.Environment;
import org.example.config.KafkaConfig;
import org.example.dependencies.DependencyGraph;
import org.example.dependencies.Node;
import org.example.fhir.Mapper;
import org.example.fhir.Validator;
import org.example.fhir.model.MapReturn;
import org.example.lineprotocol.LineProtocolParser;
import org.javatuples.Pair;
import org.rocksdb.Env;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;


public class Main {

    private static final Logger log = LoggerFactory.getLogger(Main.class);

    public static void main(String[] args) throws InterruptedException {

        log.debug("Using slf4j for logging");

        Validator.initiliazeFhirValidator(Environment.VALIDATION_FREQUENCY);
        MapperMetrics metrics = new MapperMetrics();
        WarningMetricsAppender.attach(metrics);
        Mapper mapper = new Mapper(Environment.TEMPLATE, Environment.VALIDATION_FREQUENCY, metrics);

        DependencyGraph dependencyGraph = new DependencyGraph(Environment.TEMPLATE);

        //This will build the dependency graph derived from the Mapping YAML
        dependencyGraph.createGraphBase();
        dependencyGraph.enrichGraphWithFhir();

        //the map maps from the category name (e.g., instantaneous, duration, etc.) to the minimal set of nodes needed to derive the rest of the fhir
        Map<String, Set<Node>> categoryGraphs = dependencyGraph.build();

        try {
            Environment.TEMPLATE.validate();
        } catch (IllegalArgumentException iae) {
            log.error("There was an error verifying the mapping schema: {}", iae.getMessage());
            return;
        }

        String signingKey = System.getenv("INGEST_SIGNING_KEY");
        if (signingKey == null || signingKey.isBlank()) {
            throw new IllegalStateException("INGEST_SIGNING_KEY is required for the receipt-backed topology");
        }
        final ReliableProcessor reliable;
        final String artifactVersion;
        try {
            artifactVersion = ReliableProcessor.artifactVersion(java.nio.file.Path.of(Environment.MAPPING_YAML_PATH));
            reliable = new ReliableProcessor(mapper, categoryGraphs, Base64.getDecoder().decode(signingKey), artifactVersion);
        } catch (Exception ex) {
            throw new IllegalStateException("Invalid reliable-ingestion configuration");
        }
        AdminHttpServer adminServer = null;
        if (Environment.ADMIN_PORT > 0) {
            try {
                adminServer = new AdminHttpServer(
                        Environment.ADMIN_PORT,
                        Environment.MAPPING_YAML_PATH,
                        artifactVersion,
                        Environment.TEMPLATE,
                        Environment.VALIDATION_FREQUENCY,
                        mapper,
                        categoryGraphs,
                        metrics
                );
                adminServer.start();
            } catch (Exception ex) {
                log.warn("Could not start admin HTTP server on port {}: {}", Environment.ADMIN_PORT, ex.getMessage());
            }
        }

        if (Environment.DATABASE_API_URL != null && !Environment.DATABASE_API_URL.isBlank()) {
            JsonObject summary = AdminHttpServer.buildMappingSummary(
                    Environment.MAPPING_YAML_PATH,
                    artifactVersion,
                    Environment.TEMPLATE,
                    Environment.VALIDATION_FREQUENCY
            );
            MappingVersionSyncer.syncAsync(
                    Environment.DATABASE_API_URL,
                    Environment.DATABASE_OPERATOR_TOKEN,
                    summary
            );
        }

        try {
            Topology topology = buildTopology(mapper, reliable, categoryGraphs, Environment.INPUT_TOPIC,
                    Environment.RESULTS_TOPIC, Environment.OUTPUT_TOPIC, Environment.DLQ_TOPIC, Environment.PARTITIONS);
            runStreamsInstance(topology, adminServer);
        } catch (RuntimeException | Error ex) {
            // The admin server would keep the process alive; exit so the container is restarted.
            log.error("Kafka Streams application '{}' could not start, exiting", Environment.APP_ID, ex);
            System.exit(1);
        }
    }

    static Topology buildTopology(Mapper mapper, ReliableProcessor reliable, Map<String, Set<Node>> categoryGraphs,
                                  String inputTopic, String resultsTopic, String outputTopic, String dlqTopic,
                                  int partitions) {
        StreamsBuilder builder = new StreamsBuilder();

        KStream<String, String> rawJson = builder.stream(inputTopic);
        rawJson.filter((key, value) -> ReliableProcessor.isEnvelope(value))
                .mapValues(reliable::process).filter((key, value) -> value != null)
                .to(resultsTopic);

        // Malformed legacy records go to the DLQ instead of failing the stream task.
        Map<String, KStream<String, Flattened>> legacy = rawJson
                .filter((key, value) -> !ReliableProcessor.isEnvelope(value))
                .mapValues(value -> flatten(mapper, value))
                .split(Named.as("raw-"))
                .branch((key, value) -> value.dlq() != null, Branched.as("dlq"))
                .defaultBranch(Branched.as("ok"));

        legacy.get("raw-dlq").mapValues(Flattened::dlq).to(dlqTopic);
        KStream<String, String> flattened = legacy.get("raw-ok").flatMapValues(Flattened::records);

        KStream<String, String> rekeyed = flattened.selectKey((oldKey, value) -> parallelKey(value));

        KStream<String, String> repartitioned = rekeyed.repartition(
                Repartitioned.with(Serdes.String(), Serdes.String())
                        // Match the raw topic partition count.
                        .withNumberOfPartitions(partitions)
                        .withName("flat-repartition")
        );

        //Map the incoming json to FHIR and validate it, when it returns an error we wrap it and push it to a DLQ
        KStream<String, String> output = repartitioned.mapValues(value -> mapper.mapAndValidate(value, categoryGraphs));

        Map<String, KStream<String, String>> branches = output.split(Named.as("res-"))
                .branch((k, v) -> v != null && !v.isBlank() && !v.startsWith("{"), Branched.as("valid"))
                .defaultBranch(Branched.as("dlq"));

        KStream<String, String> fhirDLQ = branches.get("res-dlq");
        KStream<String, String> lp = branches.get("res-valid");

        fhirDLQ.to(dlqTopic);
        lp.to(outputTopic);

        return builder.build();
    }

    /** Flattened records of one legacy upload, or a DLQ record when the upload is malformed. */
    private record Flattened(List<String> records, String dlq) {
    }

    private static Flattened flatten(Mapper mapper, String value) {
        try {
            return new Flattened(mapper.flatMapJson(value), null);
        } catch (RuntimeException ex) {
            log.warn("Raw message is malformed, pushing it to DLQ: {}", ex.toString());
            mapper.recordExternalDlq("raw-parse", ex.toString(), value);
            return new Flattened(List.of(), Mapper.dlq(ex.toString(), value));
        }
    }

    private static void runStreamsInstance(Topology topology, AdminHttpServer adminServer) throws InterruptedException {
        KafkaStreams streamsApp = new KafkaStreams(topology, KafkaConfig.getKafkaStreamsConfig());
        CountDownLatch failed = new CountDownLatch(1);
        streamsApp.setStateListener((newState, oldState) -> {
            if (newState == KafkaStreams.State.ERROR) failed.countDown();
        });
        streamsApp.start();
        log.info("Kafka Streams application '{}' started. Topology description:\n{}", Environment.APP_ID, topology.describe());

        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            log.info("Shutdown signal received. Closing Kafka Streams application '{}'...", Environment.APP_ID);
            if (adminServer != null) {
                adminServer.stop();
            }
            streamsApp.close();
            log.info("Kafka Streams application '{}' closed.", Environment.APP_ID);
        }));
        failed.await();
        // An ERROR client never recovers; exit so the container is restarted.
        log.error("Kafka Streams application '{}' entered ERROR state, exiting", Environment.APP_ID);
        System.exit(1);
    }

    private static String parallelKey(String value) {
        int hash = Utils.murmur2(value.getBytes(StandardCharsets.UTF_8));
        return Integer.toUnsignedString(hash);
    }

}

