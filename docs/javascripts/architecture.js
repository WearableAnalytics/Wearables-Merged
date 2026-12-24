/* Interactive Architecture */
(function () {
  const NODES = {
    mobile: {
      title: "Mobile App",
      subtitle: "Flutter · iOS HealthKit & Android Health Connect",
      path: "services/mobile/mobile_app",
      inputs: "Apple HealthKit, Android Health Connect, Study QR Code",
      outputs: "Import Service (health uploads), Cloud Connector (OAuth/Sync)",
      description:
        "Collects wearable data on iOS and Android and lets participants link external cloud providers.",
    },
    providers: {
      title: "Cloud Providers",
      subtitle: "External wearable cloud APIs",
      path: "services/backend/cloud-connector/app/providers",
      inputs: "Wearables & provider accounts",
      outputs: "Cloud Connector (webhooks & REST API)",
      description:
        "External providers connected via OAuth 2.0: Garmin, Polar, Google Health (Fitbit, Pixel Watch & Health Connect), Oura, Whoop and Withings.",
      link: { label: "View Providers & Limits →", href: "services/cloud-connector/providers/" },
    },
    importservice: {
      title: "Import Service",
      subtitle: "FastAPI · Mobile upload gateway",
      path: "services/backend/importservice",
      inputs: "Mobile App (JWT)",
      outputs: "Kafka wearables-raw, PostgreSQL encrypted archive",
      description:
        "Validates JWTs, saves encrypted uploads and delivery receipts in PostgreSQL, forwards data to Kafka.",
    },
    cloudconnector: {
      title: "Cloud Connector",
      subtitle: "FastAPI · OAuth 2.0 PKCE, Webhooks & Sync",
      path: "services/backend/cloud-connector",
      inputs: "Cloud Providers (webhooks/REST), Mobile App (OAuth/Sync)",
      outputs: "Kafka wearables-raw",
      description:
        "Handles provider OAuth linking, token refreshes, PUSH webhooks and REST sync into Kafka.",
      link: { label: "Open Cloud Connector Docs →", href: "services/cloud-connector/" },
    },
    "kafka-raw": {
      title: "Kafka: wearables-raw",
      subtitle: "Raw ingestion topic",
      path: "gitops/apps/platform/kafka",
      inputs: "Import Service, Cloud Connector",
      outputs: "FHIR Mapper + Validator",
      description:
        "Kafka topic carrying raw incoming health data from mobile and cloud ingestion.",
    },
    mapper: {
      title: "FHIR Mapper + Validator",
      subtitle: "Java · Kafka Streams",
      path: "services/backend/fhir-mapper-validator",
      inputs: "Kafka wearables-raw",
      outputs: "Kafka wearables-lp, wearables-ingestion-results, dlq",
      description:
        "Validates and converts incoming records into FHIR and InfluxDB line protocol using the mapping YAML.",
    },
    "kafka-lp": {
      title: "Kafka: wearables-lp",
      subtitle: "Line-protocol topic",
      path: "gitops/apps/platform/kafka",
      inputs: "FHIR Mapper + Validator",
      outputs: "ClickHouse, Telegraf, ML Pipeline (Spark Structured Streaming)",
      description:
        "Kafka topic with normalized line-protocol data consumed by ClickHouse, Telegraf and the ML pipeline.",
    },
    telegraf: {
      title: "Telegraf",
      subtitle: "Kafka consumer & InfluxDB writer",
      path: "gitops/apps/monitoring/telegraf",
      inputs: "Kafka wearables-lp",
      outputs: "InfluxDB (measurements bucket)",
      description:
        "Reads line-protocol batches from Kafka, enriches device tags via Starlark and writes to InfluxDB.",
    },
    ml: {
      title: "ML Pipeline",
      subtitle: "Spark Streaming · SeaweedFS/LakeFS · Feast · MLflow · KServe",
      path: "gitops/apps/ml-pipeline",
      inputs: "Kafka wearables-lp",
      outputs: "SeaweedFS/LakeFS (Delta Lake), ClickHouse/InfluxDB (ml_predictions)",
      description:
        "Reads wearables-lp via Spark Streaming into Delta tables, serves features via Feast, runs MLflow models and writes predictions.",
    },
    clickhouse: {
      title: "ClickHouse",
      badge: "active",
      subtitle: "Columnar telemetry store",
      path: "gitops/apps/platform/clickhouse-telemetry",
      inputs: "Kafka wearables-lp, ML Pipeline",
      outputs: "db_lord, Grafana",
      description:
        "High-throughput telemetry store ingesting wearables-lp directly via Kafka engine and serving db_lord and Grafana.",
    },
    influxdb: {
      title: "InfluxDB",
      badge: "will be replaced",
      subtitle: "Time-series database",
      path: "gitops/apps/monitoring/influxdb",
      inputs: "Telegraf, ML Pipeline",
      outputs: "Grafana, db_lord",
      description:
        "Legacy time-series store for wearable measurements and ML predictions. Being replaced by ClickHouse.",
    },
    postgres: {
      title: "PostgreSQL",
      subtitle: "Relational database & upload archive",
      path: "gitops/apps/platform/prod-postgres",
      inputs: "db_lord, Import Service, ML Pipeline",
      outputs: "db_lord",
      description:
        "Stores staff accounts, cases, encrypted upload archives/receipts and MLflow/Feast metadata.",
    },
    dblord: {
      title: "db_lord",
      subtitle: "FastAPI · Storage API (REST & GraphQL)",
      path: "services/backend/db_lord",
      inputs: "ClickHouse, InfluxDB, PostgreSQL",
      outputs: "Wearables BFF, Extraction Service",
      description:
        "Database API serving case metadata and time-series queries for Wearables BFF and Extraction Service.",
    },
    grafana: {
      title: "Grafana",
      subtitle: "Dashboards",
      path: "gitops/apps/monitoring/grafana",
      inputs: "ClickHouse, InfluxDB/InfluxQL, Prometheus",
      outputs: "Grafana Proxy",
      description:
        "Displays general health, 6-minute walk test, AI Insights and cluster dashboards.",
    },
    extraction: {
      title: "Extraction Service",
      subtitle: "FastAPI · Export API",
      path: "services/backend/extraction-service",
      inputs: "db_lord",
      outputs: "Researchers (JSON/CSV via /api/extraction)",
      description:
        "Exports study datasets as JSON and CSV for researchers behind Wearables BFF (/api/extraction).",
    },
    bff: {
      title: "Wearables BFF",
      subtitle: "Node.js/TypeScript · Main Web API & Auth",
      path: "services/backend/wearables-bff",
      inputs: "db_lord, Extraction Service (/api/extraction)",
      outputs: "Web Frontend (/api), Grafana Proxy (/api/me)",
      description:
        "Manages staff login, study cases, QR JWTs, session checks for Grafana Proxy and /api/extraction routing.",
    },
    grafanaproxy: {
      title: "Grafana Proxy",
      subtitle: "Node.js/TypeScript · Embed proxy",
      path: "services/backend/grafana-proxy",
      inputs: "Grafana, Wearables BFF (/api/me)",
      outputs: "Web Frontend (/proxy/embed)",
      description:
        "Checks active staff authority via Wearables BFF and issues JWT assertions for embedded Grafana views.",
    },
    researchers: {
      title: "Researchers",
      subtitle: "Study data consumers",
      path: "docs/deploy-runtime-config.md",
      inputs: "Extraction Service (/api/extraction)",
      outputs: "Clinical analysis (JSON/CSV)",
      description:
        "Query study measurements programmatically and can use personal export API tokens.",
    },
    web: {
      title: "Web Frontend",
      subtitle: "React + Vite · Staff portal",
      path: "services/web",
      inputs: "Wearables BFF (/api), Grafana Proxy (/proxy)",
      outputs: "Case management, QR onboarding & dashboards",
      description:
        "Web UI to manage cases, generate participant QR codes and view Grafana dashboards.",
    },
  };

  const FLOWS = {
    all: null,
    mobile: {
      nodes: ["mobile", "importservice", "kafka-raw", "mapper", "kafka-lp", "telegraf", "clickhouse", "influxdb", "postgres"],
      edges: [
        "mobile->importservice",
        "importservice->kafka-raw",
        "importservice->postgres",
        "kafka-raw->mapper",
        "mapper->kafka-lp",
        "kafka-lp->telegraf",
        "kafka-lp->clickhouse",
        "telegraf->influxdb",
      ],
    },
    cloud: {
      nodes: ["mobile", "providers", "cloudconnector", "kafka-raw", "mapper", "kafka-lp", "telegraf", "clickhouse", "influxdb"],
      edges: [
        "mobile->cloudconnector",
        "providers->cloudconnector",
        "cloudconnector->kafka-raw",
        "kafka-raw->mapper",
        "mapper->kafka-lp",
        "kafka-lp->telegraf",
        "kafka-lp->clickhouse",
        "telegraf->influxdb",
      ],
    },
    ml: {
      nodes: ["kafka-lp", "ml", "clickhouse", "influxdb", "grafana", "grafanaproxy", "web"],
      edges: [
        "kafka-lp->ml",
        "ml->clickhouse",
        "ml->influxdb",
        "clickhouse->grafana",
        "influxdb->grafana",
        "grafana->grafanaproxy",
        "grafanaproxy->web",
      ],
    },
    web: {
      nodes: ["clickhouse", "influxdb", "postgres", "dblord", "bff", "extraction", "grafana", "grafanaproxy", "web", "researchers"],
      edges: [
        "clickhouse->dblord",
        "influxdb->dblord",
        "postgres->dblord",
        "clickhouse->grafana",
        "influxdb->grafana",
        "dblord->bff",
        "dblord->extraction",
        "extraction->bff",
        "extraction->researchers",
        "grafana->grafanaproxy",
        "bff->grafanaproxy",
        "bff->web",
        "grafanaproxy->web",
      ],
    },
  };

  /* Plugin pages: the platform nodes above plus what the plugin and the plugin system add.
     A widget picks its set with data-arch-set. */
  const pluginNode = (title, subtitle, description, path, inputs, outputs) => ({
    title,
    subtitle,
    description,
    path,
    inputs,
    outputs,
  });

  const SHARED = {
    derived: pluginNode("Kafka: wearables-derived-v1", "Namespace kafka · results of all plugins",
      "Every plugin writes its results, warnings and status messages here.",
      "gitops/apps/platform/kafka", "Plugins", "ClickHouse"),
    "ch-derived": pluginNode("derived_metrics and grafana_derived", "ClickHouse table and view",
      "The table stores all plugin results. Dashboards read the view, which applies the patient access rules and shows only the newest computation of a window.",
      "gitops/apps/platform/clickhouse-telemetry/sql", "Kafka wearables-derived-v1", "Grafana"),
    sidecar: pluginNode("Dashboard sidecar", "Next to the patient-dashboard Grafana",
      "Collects the dashboard ConfigMaps from the plugin namespaces.",
      "gitops/apps/monitoring/grafana", "ConfigMaps of the plugins", "Grafana"),
  };

  const WEAR = {
    ...SHARED,
    "bff-plugins": pluginNode("Plugin routes", "Wearables BFF · /api/plugins",
      "Lists the plugins and forwards settings and export to EXPORT after checking login and role.",
      "services/backend/wearables-bff/src/api/routes/plugins.ts", "Web Frontend", "EXPORT"),
    "web-button": pluginNode("Round button “Circadian”", "Patient page",
      "Lists the analyses of this plugin and opens the chosen dashboard for the patient.",
      "services/web/src/features/plugins", "Plugin list from the BFF", "Embedded dashboards"),
    "web-settings": pluginNode("Settings and export", "Page of the web frontend",
      "Change the analysis settings and export results, for the roles that may do so.",
      "services/web/src/features/plugins", "/api/plugins", "CSV and FHIR downloads"),
    telemetry: pluginNode("Kafka: wearables-telemetry-v1", "Namespace kafka · existing topic",
      "Typed measurements that the telemetry adapter builds from wearables-lp, one message each. In WATCH, ZEITprep splits the batches.",
      "services/backend/importservice/app/telemetry_adapter.py", "wearables-lp", "ClickHouse, plugins"),
    config: pluginNode("Kafka: chrono-wear-config", "Compacted topic",
      "Settings, changed while the engine runs.", "chrono-wear: deploy", "EXPORT", "ZEIT"),
    dlq: pluginNode("Kafka: chrono-wear-dlq", "Plugin topic", "Messages the engine could not use.",
      "chrono-wear: app", "ZEIT", "Manual inspection"),
    internal: pluginNode("Kafka: plugin-chrono-wear-*", "Created by Kafka Streams",
      "State and repartition topics. The engine rebuilds its state from them.",
      "chrono-wear: app", "ZEIT", "ZEIT"),
    engine: pluginNode("ZEIT", "Deployment chrono-wear-zeit · Kafka Streams",
      "The analysis service of WATCH under its original name. Computes cosinor, wavelet and IS/IV on heart rate, steps and distance, and watches data quality and missing data.",
      "chrono-wear: app, deploy/chart", "wearables-telemetry-v1, chrono-wear-config", "wearables-derived-v1"),
    api: pluginNode("EXPORT", "Deployment chrono-wear-export · Service chrono-wear-api",
      "The export service of WATCH under its original name, now also for the settings. Reached only through the BFF.", "chrono-wear: app/src/main/java/org/example/api",
      "BFF, ClickHouse view plugin_chrono_wear", "chrono-wear-config, CSV and FHIR files"),
    "ch-view": pluginNode("View plugin_chrono_wear", "Own read-only ClickHouse login",
      "Shows only this plugin's rows, for one patient or for all.", "gitops/apps/platform/clickhouse-telemetry/sql/plugin.sql",
      "derived_metrics", "EXPORT"),
    "cm-analyses": pluginNode("ConfigMap: analyses", "Default settings", "analyses.yaml with the default settings.",
      "chrono-wear: deploy/chart/files/analyses.yaml", "Helm chart", "ZEIT and EXPORT"),
    "cm-dash": pluginNode("ConfigMap: dashboards", "Grafana JSON", "The dashboards of the plugin.",
      "chrono-wear: deploy/chart/dashboards", "Helm chart", "Dashboard sidecar"),
    prometheus: pluginNode("Prometheus", "Existing monitoring", "Scrapes the metrics of the plugin.",
      "gitops/apps/monitoring/prometheus", "chrono-wear metrics", "Grafana"),
  };

  const ICU = {
    ...SHARED,
    "bff-plugins": pluginNode("Plugin list and pages", "Wearables BFF · /api/plugins",
      "Tells the web frontend which plugins and dashboards exist. Forwards the light ceiling pages after checking login, role and patient.",
      "services/backend/wearables-bff/src/api/routes/plugins.ts", "Web Frontend, chrono-icu-api", "Plugin list, sandboxed pages"),
    "light-api": pluginNode("chrono-icu-api", "Deployment · page server",
      "Serves the 3D light ceiling (beta) and the bed view, and the light plan of the open patient.",
      "chrono-icu: api", "Newest results in ClickHouse", "Wearables BFF"),
    "web-button": pluginNode("Round button “Circadian ICU”", "Patient page",
      "Lists the analyses of this plugin and opens the chosen dashboard for the patient.",
      "services/web/src/features/plugins", "Plugin list from the BFF", "Embedded dashboards"),
    "web-settings": pluginNode("Settings page", "Name and version only",
      "chrono-icu has no settings and no export. The page shows its name and version to users who manage another plugin.",
      "services/web/src/features/plugins", "Plugin list from the BFF", "—"),
    vitals: pluginNode("Kafka: chrono-icu-vitals-v1", "Plugin topic · kept 1 year",
      "Invented vital signs.", "chrono-icu: deploy", "Generator, optional CSV replay", "Pipeline"),
    pipeline: pluginNode("chrono-icu", "Deployment · Flink pipeline",
      "Validates the samples, builds one-minute values and computes cosinor, wavelet, IS/IV and the rhythm status.",
      "chrono-icu: pipeline, analytics", "chrono-icu-vitals-v1", "wearables-derived-v1"),
    state: pluginNode("chrono-icu-state", "Volume", "Checkpoints, so that the pipeline continues after a restart.",
      "chrono-icu: deploy/chart", "Pipeline", "Pipeline"),
    "cm-dash": pluginNode("ConfigMap: dashboards", "Grafana JSON", "The dashboards of the plugin.",
      "chrono-icu: deploy/chart/dashboards", "Helm chart", "Dashboard sidecar"),
    generator: pluginNode("Job: generator", "Invented patients", "Fills the topic once: 9 days, 6 patients.",
      "chrono-icu: generator", "Scenario file", "chrono-icu-vitals-v1"),
    replay: pluginNode("Job: CSV replay", "Optional, off by default", "Replays vital signs from a CSV file.",
      "chrono-icu: deploy/chart", "CSV file", "chrono-icu-vitals-v1"),
  };

  const PLUGIN_SETS = { "chrono-wear": WEAR, "chrono-icu": ICU };

  async function initArchitectureDiagram(root) {
    if (root.dataset.archInit === "1") return;
    root.dataset.archInit = "1";

    let svg = root.querySelector("svg.arch-svg");
    if (!svg) {
      const wrap = root.querySelector("[data-arch-svg]");
      const svgUrl = wrap ? wrap.getAttribute("data-arch-svg") : null;
      if (!wrap || !svgUrl) return;
      try {
        const res = await fetch(new URL(svgUrl, window.location.href).href);
        if (!res.ok) return;
        wrap.innerHTML = await res.text();
        svg = wrap.querySelector("svg.arch-svg") || wrap.querySelector("svg");
      } catch (_) {
        return;
      }
    }
    if (!svg) return;

    const inspector = root.querySelector(".arch-inspector");
    const filterButtons = Array.from(root.querySelectorAll(".arch-filter-btn"));
    const nodeEls = Array.from(svg.querySelectorAll("[data-node]"));
    const edgeEls = Array.from(svg.querySelectorAll("[data-edge]"));

    const pluginSet = PLUGIN_SETS[root.dataset.archSet];
    const nodes = pluginSet ? { ...NODES, ...pluginSet } : NODES;
    // Links are written relative to the site root, which lies above assets/.
    const wrapEl = root.querySelector("[data-arch-svg]");
    const siteRoot = wrapEl
      ? new URL("../", new URL(wrapEl.getAttribute("data-arch-svg"), window.location.href))
      : window.location.href;

    let activeFlow = "all";
    let selectedNode = null;

    function renderInspector(nodeId) {
      if (!nodeId || !nodes[nodeId]) {
        inspector.classList.add("is-empty");
        inspector.innerHTML =
          '<span class="arch-inspector-hint">Click any component to inspect details, data flow and links.</span>';
        return;
      }

      inspector.classList.remove("is-empty");
      const info = nodes[nodeId];
      const badgeHtml = info.badge
        ? `<span class="arch-inspector-badge">${info.badge}</span>`
        : "";
      const linkHtml = info.link
        ? `<a class="arch-inspector-link" href="${new URL(info.link.href, siteRoot).href}">${info.link.label}</a>`
        : "";

      inspector.innerHTML = `
        <div class="arch-inspector-top">
          <div>
            <div class="arch-inspector-title">${info.title} ${badgeHtml}</div>
            <div class="arch-inspector-sub">${info.subtitle}</div>
          </div>
          <div class="arch-inspector-actions">
            ${linkHtml}
            <button type="button" class="arch-inspector-close" aria-label="Clear selection">Reset</button>
          </div>
        </div>
        <p class="arch-inspector-desc">${info.description}</p>
        <div class="arch-inspector-meta">
          <div><strong>In:</strong> ${info.inputs}</div>
          <div><strong>Out:</strong> ${info.outputs}</div>
          <div><strong>Code:</strong> <code>${info.path}</code></div>
        </div>
      `;

      const closeBtn = inspector.querySelector(".arch-inspector-close");
      if (closeBtn) {
        closeBtn.addEventListener("click", () => {
          selectedNode = null;
          applyHighlight();
        });
      }
    }

    function applyHighlight() {
      filterButtons.forEach((btn) => {
        btn.classList.toggle("is-active", !selectedNode && btn.dataset.flow === activeFlow);
      });

      if (selectedNode) {
        const connectedEdges = new Set();
        const connectedNodes = new Set([selectedNode]);

        edgeEls.forEach((edge) => {
          const from = edge.dataset.from;
          const to = edge.dataset.to;
          if (from === selectedNode || to === selectedNode) {
            connectedEdges.add(edge.dataset.edge);
            connectedNodes.add(from);
            connectedNodes.add(to);
          }
        });

        nodeEls.forEach((el) => {
          const id = el.dataset.node;
          el.classList.toggle("is-selected", id === selectedNode);
          el.classList.toggle("is-dimmed", !connectedNodes.has(id));
        });

        edgeEls.forEach((el) => {
          const isConn = connectedEdges.has(el.dataset.edge);
          el.classList.toggle("is-highlighted", isConn);
          el.classList.toggle("is-dimmed", !isConn);
        });

        renderInspector(selectedNode);
        return;
      }

      const flow = FLOWS[activeFlow];
      if (!flow) {
        nodeEls.forEach((el) => el.classList.remove("is-selected", "is-dimmed"));
        edgeEls.forEach((el) => el.classList.remove("is-highlighted", "is-dimmed"));
      } else {
        const nodeSet = new Set(flow.nodes);
        const edgeSet = new Set(flow.edges);
        nodeEls.forEach((el) => {
          el.classList.remove("is-selected");
          el.classList.toggle("is-dimmed", !nodeSet.has(el.dataset.node));
        });
        edgeEls.forEach((el) => {
          const active = edgeSet.has(el.dataset.edge);
          el.classList.toggle("is-highlighted", active);
          el.classList.toggle("is-dimmed", !active);
        });
      }
      renderInspector(null);
    }

    filterButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        selectedNode = null;
        activeFlow = btn.dataset.flow || "all";
        applyHighlight();
      });
    });

    nodeEls.forEach((el) => {
      el.setAttribute("tabindex", "0");
      el.setAttribute("role", "button");
      const toggle = (ev) => {
        ev.stopPropagation();
        const id = el.dataset.node;
        selectedNode = selectedNode === id ? null : id;
        applyHighlight();
      };
      el.addEventListener("click", toggle);
      el.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          toggle(ev);
        }
      });
    });

    svg.addEventListener("click", () => {
      if (selectedNode) {
        selectedNode = null;
        applyHighlight();
      }
    });

    const fsBtn = root.querySelector("[data-arch-fullscreen]");
    if (fsBtn) {
      const setFullscreen = (open) => {
        root.classList.toggle("is-fullscreen", open);
        document.body.style.overflow = open ? "hidden" : "";
        fsBtn.textContent = open ? "✕ Close" : "⤢ Fullscreen";
      };
      fsBtn.addEventListener("click", () => {
        setFullscreen(!root.classList.contains("is-fullscreen"));
      });
      document.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape" && root.classList.contains("is-fullscreen")) {
          setFullscreen(false);
        }
      });
    }

    applyHighlight();
  }

  function initCollapsibleSidebars() {
    const contentInner = document.querySelector(".md-content__inner");
    if (!contentInner) return;

    let reopenBar = contentInner.querySelector(".sidebar-reopen-bar");
    if (!reopenBar) {
      reopenBar = document.createElement("div");
      reopenBar.className = "sidebar-reopen-bar";
      contentInner.insertBefore(reopenBar, contentInner.firstChild);
    }

    /* Left navigation sidebar toggle */
    const primaryNav = document.querySelector(".md-sidebar--primary nav.md-nav--primary");
    const primaryList = primaryNav ? primaryNav.querySelector(":scope > ul.md-nav__list") : null;
    if (primaryNav && primaryList) {
      const NAV_KEY = "wearables-nav-collapsed";

      let navHeader = primaryNav.querySelector(".nav-collapse-header");
      if (!navHeader) {
        navHeader = document.createElement("div");
        navHeader.className = "nav-collapse-header";
        navHeader.innerHTML =
          '<span>Navigation</span><button type="button" class="sidebar-hide-btn nav-hide-btn" title="Hide navigation" aria-label="Hide navigation">&laquo;</button>';
        primaryNav.insertBefore(navHeader, primaryList);
      }

      let navReopen = reopenBar.querySelector(".nav-reopen-btn");
      if (!navReopen) {
        navReopen = document.createElement("button");
        navReopen.type = "button";
        navReopen.className = "sidebar-reopen-btn nav-reopen-btn";
        navReopen.innerHTML = "Navigation &raquo;";
        navReopen.title = "Show navigation";
        reopenBar.insertBefore(navReopen, reopenBar.firstChild);
      }

      const navHide = navHeader.querySelector(".nav-hide-btn");
      const syncNav = (collapsed) => {
        document.body.classList.toggle("nav-collapsed", collapsed);
        navReopen.setAttribute("aria-expanded", String(!collapsed));
      };

      const savedNav = window.localStorage && localStorage.getItem(NAV_KEY) === "1";
      syncNav(savedNav);

      const toggleNav = (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        const next = !document.body.classList.contains("nav-collapsed");
        syncNav(next);
        try {
          localStorage.setItem(NAV_KEY, next ? "1" : "0");
        } catch (_) {}
      };

      if (!navReopen.dataset.bound) {
        navReopen.dataset.bound = "1";
        navReopen.addEventListener("click", toggleNav);
      }
      if (navHide && !navHide.dataset.bound) {
        navHide.dataset.bound = "1";
        navHide.addEventListener("click", toggleNav);
      }
    }

    /* Right "On this page" sidebar toggle */
    const tocSidebar = document.querySelector(".md-sidebar--secondary");
    if (!tocSidebar || tocSidebar.hasAttribute("hidden")) return;

    const TOC_KEY = "wearables-toc-collapsed";
    const tocTitle = tocSidebar.querySelector("nav.md-nav--secondary > label.md-nav__title");

    let tocReopen = reopenBar.querySelector(".toc-reopen-btn");
    if (!tocReopen) {
      tocReopen = document.createElement("button");
      tocReopen.type = "button";
      tocReopen.className = "sidebar-reopen-btn toc-reopen-btn";
      tocReopen.innerHTML = "&laquo; On this page";
      tocReopen.title = "Show page outline";
      reopenBar.appendChild(tocReopen);
    }

    let tocHide = tocTitle ? tocTitle.querySelector(".toc-hide-btn") : null;
    if (tocTitle && !tocHide) {
      tocHide = document.createElement("button");
      tocHide.type = "button";
      tocHide.className = "sidebar-hide-btn toc-hide-btn";
      tocHide.innerHTML = "&raquo;";
      tocHide.title = "Hide page outline";
      tocHide.setAttribute("aria-label", "Hide page outline");
      tocTitle.appendChild(tocHide);
    }

    const syncToc = (collapsed) => {
      document.body.classList.toggle("toc-collapsed", collapsed);
      tocReopen.setAttribute("aria-expanded", String(!collapsed));
    };

    const savedToc = window.localStorage && localStorage.getItem(TOC_KEY) === "1";
    syncToc(savedToc);

    const toggleToc = (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const next = !document.body.classList.contains("toc-collapsed");
      syncToc(next);
      try {
        localStorage.setItem(TOC_KEY, next ? "1" : "0");
      } catch (_) {}
    };

    if (!tocReopen.dataset.bound) {
      tocReopen.dataset.bound = "1";
      tocReopen.addEventListener("click", toggleToc);
    }
    if (tocHide && !tocHide.dataset.bound) {
      tocHide.dataset.bound = "1";
      tocHide.addEventListener("click", toggleToc);
    }
  }

  function initAll() {
    document.querySelectorAll("[data-wearables-arch]").forEach(initArchitectureDiagram);
    initCollapsibleSidebars();
  }

  if (typeof document$ !== "undefined" && document$.subscribe) {
    document$.subscribe(initAll);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initAll);
  } else {
    initAll();
  }
})();
