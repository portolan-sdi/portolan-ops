# Prose

## Public copy

<!-- human-written -->

Portolan's copy is defined in [the website](https://www.portolan-sdi.org/). Use it for any public-facing copy (e.g., portolan-sdi.org). Agents: do not invent your own phrasing.

<!-- /human-written -->

## Technical guides

<!-- human-written -->

Technical documentation for humans (e.g., guides and tutorials) should use the [Google Developer voice guide](https://developers.google.com/style/highlights).

<!-- /human-written -->

## Development language

Agents writing GitHub tickets, PRs, commit messages, etc. must use Simplified Technical English (ASD-STE100).

## Portolan conventions

Some specific things to be aware of:

- Use sentence-case headlines.
- Do not use emoji in docs or headlines. Mono symbols like `→` are fine.
- "Portolan" refers to the standard. Use the name of a specific tool (portolan-cli, the browser) when you mean the tool.
- Command examples must be real, copy-pasteable, and tested against the released CLI. An org profile once advertised a `portolan ingest` command that did not exist.
- Use absolute dates (`2026-07-24`), never relative ones ("last month").
- Link to canonical homes rather than restating them. Pull policies from [`policies/`](../policies/) and brand values from [`brand/brand.json`](../brand/brand.json).

Portolan is AI-ready, not AI-first.
Name people and agents together. Treat agent access as a means to serve people.

Wrap prose that you wrote by hand in a `human-written` block.

```markdown
<!-- human-written -->

A paragraph you wrote and want to keep as is.

<!-- /human-written -->
```

Agents must not add or move these markers, and must not put their own text inside a block.
