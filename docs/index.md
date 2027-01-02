---
hide:
  - toc
---

# Wearables Documentation

Welcome to the documentation portal for the **Wearables** platform (Charité Berlin).

!!! info "Work in Progress"
    This documentation portal is still growing; not all services and guides are documented yet. Available service docs can be found under [Services](services/index.md).

## Platform Architecture & Data Flow

<div class="arch-widget" data-wearables-arch>
  <div class="arch-toolbar">
    <span class="arch-toolbar-label">Highlight flow:</span>
    <button type="button" class="arch-filter-btn is-active" data-flow="all">All</button>
    <button type="button" class="arch-filter-btn" data-flow="mobile">Mobile Ingest</button>
    <button type="button" class="arch-filter-btn" data-flow="cloud">Cloud Connector</button>
    <button type="button" class="arch-filter-btn" data-flow="ml">ML Pipeline</button>
    <button type="button" class="arch-filter-btn" data-flow="web">Web &amp; Research</button>
    <button type="button" class="arch-expand-btn" data-arch-fullscreen aria-label="Toggle fullscreen diagram">⤢ Fullscreen</button>
  </div>

  <div class="arch-canvas-wrap" data-arch-svg="assets/architecture.svg"></div>

  <div class="arch-inspector" aria-live="polite"></div>
</div>

## Quick Navigation

- **[Services](services/index.md)**
    - [Cloud Connector](services/cloud-connector/index.md): OAuth 2.0 PKCE linking, provider webhooks, REST sync and provider limits
    - [FHIR Mapper + Validator](services/fhir-mapper-validator/index.md): `config/mapping.yaml`, internal admin API and [Active Mappings](services/fhir-mapper-validator/mappings.md)
- **[Plugins](plugins/index.md)**: [chrono-wear](plugins/chrono-wear.md) and [chrono-icu](plugins/chrono-icu.md), analyses installed next to the platform
- **[Benchmarking](benchmarking/index.md)**
    - [Datasets](benchmarking/datasets/index.md): External wearable datasets (such as [OpenMHC-XS](benchmarking/datasets/openmhc-xs.md)) for replay and load testing

## Local Docs Preview

Run Zensical locally from the repository root (opens on `http://localhost:8000`):

```bash
uvx zensical serve -f mkdocs.yml
```

*(If you edited `services/backend/fhir-mapper-validator/config/mapping.yaml`, refresh the generated mappings table first via `python scripts/generate_fhir_mapping_docs.py`)*
