---
name: update-architecture
description: Update the Zensical architecture diagram (`docs/assets/architecture.svg`, `docs/javascripts/architecture.js`) when services, storage backends, or data flows change.
---

# Update Architecture Diagram

Follow `docs/AGENTS.md`. Only run this when services, storage backends, or data flows actually differ from the current diagram.

1. **Check what changed:**
   - `gitops/setup/argocd/apps/values.yaml` (enabled apps, `telemetryBackend`)
   - `gitops/apps/` and `services/` (added/removed services, topics, databases)
   - `docs/services/` (doc links for `NODES[id].link`)
2. **Update the diagram:**
   - Keep the 8-column SVG layout in `docs/assets/architecture.svg` (`rect.node-box`, `text.node-title`, `text.node-sub`, arrows stopping 7px before the target).
   - Visually verify the layout: keep top-row nodes aligned, avoid overlapping arrow segments (keep at least 8-10px spacing between parallel lines), and ensure arrows never cross node boxes or labels.
   - Keep `NODES` and `FLOWS` in `docs/javascripts/architecture.js` in sync with every `data-node` and `data-edge`.
3. **Skip `README.md`:**
   - On push to `main`, `.github/workflows/docs.yml` renders `architecture-light.png` and `architecture-dark.png` from `docs/assets/architecture.svg` directly to GitHub Pages (which `README.md` embeds).
