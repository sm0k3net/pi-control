# Pi Control 1.1.5 review

Reviewed the controller, lightweight node, backup flows, update transaction and tests on 29 November 2026. The base revision was 1.1.4. See the [full review in Russian](PROJECT-REVIEW.ru.md) for the findings and rollout criteria.

| Priority | Result or follow-up |
| --- | --- |
| P1 | Fixed head-of-line blocking on lightweight node TLS. A shared concurrency budget and timeouts protect the listener across local addresses. |
| P1 | Switched home browsing and downloads to descriptor-relative file access. Downloads accept regular files, use the existing transfer budget and support byte ranges. |
| P1 | Separate the web process from a typed, allowlisted system executor. Migrate monitoring, Docker and USB in stages and audit privileged actions. |
| P1 | Test an ARM64 clean install, interrupted update, rollback and a full restore to isolated application instances. Establish retention and disk quotas for update snapshots, backup sets and partial transfers. |
| P2 | Fixed stale panel navigation and backup catalog responses. Persist task history so update and backup results survive restarts. |

## Optimization and AI roadmap

1. Centralize metric collection, cache repeated reads and retain hourly aggregates for long charts. Measure write volume, tail latency and peak RSS before changing the defaults.
2. Publish node capabilities and last healthy contact, versions and last tested backup. Keep clean install, rollback and recovery checks in development and release validation.
3. Add on-demand AI explanations to a deterministic incident report. Start with service failures, temperature or memory pressure and disk growth. Add connectivity summaries using known interfaces, routes, DNS and enrolled peers. Use existing rule-based alerts as the baseline.
4. Benchmark small models such as `qwen3:0.6b` and `qwen3:1.7b` locally. Start with a short context and one inference at a time. Use a controller or separate inference host for smaller nodes. Check latency, additional memory, impact on services and the rate of unsupported advice. [Ollama API](https://docs.ollama.com/api) · [Raspberry Pi local LLM guide](https://projects.raspberrypi.org/en/projects/llm-rpi)
5. Provide redacted observations, separate evidence from hypotheses, and keep execution outside the model. Preview cleanup targets and request explicit confirmation for state changes. Treat logs and other collected text as untrusted input.
