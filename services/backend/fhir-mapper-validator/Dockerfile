FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /app

# Cache Maven dependencies separately from changes
COPY pom.xml .
RUN mvn -B -ntp dependency:go-offline

# Copy source code
COPY src ./src
COPY config ./config

# Build the JAR
RUN mvn -B -ntp package

FROM eclipse-temurin:17-jdk

WORKDIR /app

# Copy the shaded JAR that includes all dependencies (ensures SLF4J binding is present)
COPY --from=build  /app/target/mapper-validator-1.0-SNAPSHOT-shaded.jar /app/app.jar

# Ensure the log directory exists for Logback FileAppender
RUN mkdir -p /app/logs

# Bundle the single canonical mapping YAML with the matching binary; can be overridden via extraVolumes if needed
COPY config/mapping.yaml /config/mapping.yaml

# Allow configurable log level and image version metadata at build time
ARG LOG_LEVEL=INFO
ARG SERVICE_VERSION=dev
ENV LOG_LEVEL=${LOG_LEVEL}
ENV SERVICE_VERSION=${SERVICE_VERSION}
ENV JAVA_TOOL_OPTIONS="-Xmx3500m"

# Environment variables are set through k8s

ENTRYPOINT ["java", "-jar", "/app/app.jar"]
