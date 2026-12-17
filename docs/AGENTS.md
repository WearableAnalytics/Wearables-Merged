# Documentation Guidelines (`docs/`)

- **Keep it short and human-readable:** Write concisely in plain language. Prefer bullet points, tables, illustrations, and short examples over long prose. Avoid AI-style filler or repeating the same facts across sections. Write slashes without spaces
- **Keep `docs/` organized:** Place new runbooks, service guides, migrations, or feature notes into the appropriate subfolder (e.g. `docs/runbooks/`, `docs/services/`, `docs/migration/`, `docs/benchmarking/`) instead of adding loose files to the `docs/` root
- **Update rather than duplicate:** Update existing docs when behavior changes instead of creating parallel files or appending redundant sections
- **Stay within your task scope:** Only update documentation for components or features you actually changed, and do not rewrite unrelated docs or someone else's active WIP sections without coordinating first
- **Document verified facts only:** Only describe commands, endpoints, config keys, and behavior verified in the actual code or cluster
- **Ask for human review:** After creating or updating docs, briefly remind the user to review the changes before committing
