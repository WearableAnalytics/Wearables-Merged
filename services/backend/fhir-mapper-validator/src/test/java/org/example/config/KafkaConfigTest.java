package org.example.config;

import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.common.serialization.Serdes;
import org.apache.kafka.streams.StreamsConfig;
import org.example.fhir.Mapper;
import org.junit.Test;

import java.nio.charset.StandardCharsets;
import java.util.Properties;

import static org.junit.Assert.*;

public class KafkaConfigTest {
    @Test
    public void producerAcceptsDlqRecordsLargerThanTheKafkaDefault() {
        Properties props = new Properties();
        props.put(StreamsConfig.APPLICATION_ID_CONFIG, "producer-limit-test");
        props.put(StreamsConfig.BOOTSTRAP_SERVERS_CONFIG, "localhost:9092");
        props.put(StreamsConfig.DEFAULT_KEY_SERDE_CLASS_CONFIG, Serdes.StringSerde.class);
        KafkaConfig.applyProducerLimits(props);

        int limit = (int) new StreamsConfig(props).getProducerConfigs("client")
                .get(ProducerConfig.MAX_REQUEST_SIZE_CONFIG);
        // Below the 1 MiB default as a raw message, above it once its quotes are escaped.
        String raw = "\"x".repeat(450_000);
        int dlqBytes = Mapper.dlq("malformed", raw).getBytes(StandardCharsets.UTF_8).length;
        assertTrue(raw.length() < 1_048_576);
        assertTrue(dlqBytes > 1_048_576);
        assertTrue(dlqBytes < limit);
    }
}
