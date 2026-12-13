package org.example.fhir;

import org.junit.jupiter.api.Test;

import java.util.Collections;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class FlatMapJsonTest {

    private final Mapper mapper = new Mapper(null, 0);

    @Test
    void eachRecordKeepsTheMetadataAndOneMeasurement() {
        String input = "{\"participantId\":\"p\",\"measurements\":{"
                + "\"instantaneous\":[{\"value\":1.0},{\"value\":2}],"
                + "\"duration\":[],"
                + "\"cumulative\":[{\"value\":null}]},"
                + "\"sourceName\":\"s\"}";

        assertEquals(List.of(
                "{\"participantId\":\"p\",\"measurements\":{\"instantaneous\":[{\"value\":1.0}],"
                        + "\"duration\":[],\"cumulative\":[]},\"sourceName\":\"s\"}",
                "{\"participantId\":\"p\",\"measurements\":{\"instantaneous\":[{\"value\":2}],"
                        + "\"duration\":[],\"cumulative\":[]},\"sourceName\":\"s\"}",
                "{\"participantId\":\"p\",\"measurements\":{\"instantaneous\":[],"
                        + "\"duration\":[],\"cumulative\":[{\"value\":null}]},\"sourceName\":\"s\"}"
        ), mapper.flatMapJson(input));
    }

    @Test
    void emptyArraysProduceNoRecords() {
        assertEquals(Collections.emptyList(), mapper.flatMapJson("{\"measurements\":{\"duration\":[]}}"));
    }

    @Test
    void malformedInputIsRejected() {
        for (String input : List.of("", "null", "[]")) {
            var error = assertThrows(IllegalArgumentException.class, () -> mapper.flatMapJson(input));
            assertEquals("Root JSON is not an object", error.getMessage());
        }
        for (String input : List.of("{}", "{\"measurements\":[]}")) {
            assertThrows(IllegalArgumentException.class, () -> mapper.flatMapJson(input));
        }
        assertThrows(IllegalArgumentException.class,
                () -> mapper.flatMapJson("{\"measurements\":{\"duration\":[1],\"cumulative\":1}}"));
    }
}
