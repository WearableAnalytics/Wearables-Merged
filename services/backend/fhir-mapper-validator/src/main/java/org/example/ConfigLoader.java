package org.example;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.dataformat.yaml.YAMLFactory;
import org.example.admin.MappingVersionSyncer;
import org.example.fhir.model.MappingYaml;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.nio.file.Files;
import java.nio.file.Path;

public class ConfigLoader {

    private static final Logger log = LoggerFactory.getLogger(ConfigLoader.class);

    public static <T> T loadConfig(String path, Class<T> clazz) {
        ObjectMapper mapper = new ObjectMapper(new YAMLFactory());
        mapper.findAndRegisterModules();
        log.info("Current directory is {}", System.getProperty("user.dir"));
        try {
            log.info("Loading YAML config from path: {}", path);
            byte[] rawBytes = Files.readAllBytes(Path.of(path));
            T loaded = mapper.readValue(rawBytes, clazz);
            if (loaded instanceof MappingYaml mappingYaml) {
                mappingYaml.setVersion(MappingVersionSyncer.computeContentHash(rawBytes));
            }
            return loaded;
        } catch (Exception e) {
            log.error("Failed to load YAML config from {}", path, e);
            throw new RuntimeException("Failed to load YAML config: " + e.getMessage(), e);
        }
    }
}
