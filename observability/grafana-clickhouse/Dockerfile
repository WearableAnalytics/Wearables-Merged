FROM grafana/grafana:12.3.2
USER root
RUN mkdir -p /var/lib/grafana-plugins && chown 472:0 /var/lib/grafana-plugins
USER 472
RUN grafana cli --pluginsDir /var/lib/grafana-plugins plugins install grafana-clickhouse-datasource 4.24.0
ENV GF_PATHS_PLUGINS=/var/lib/grafana-plugins
