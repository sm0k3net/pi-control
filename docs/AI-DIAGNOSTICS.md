# AI-assisted device diagnosis

Open **System → Device diagnostics**. Threshold rules report high load, low available memory, low free disk space or high temperature without an AI provider. Refresh collects a new snapshot. **Get explanation** asks a configured provider for observations, possible causes and read-only checks. The result shows which provider answered and why an earlier provider failed.

## Provider order

Choose a first cloud provider. Pi Control then tries the remaining configured services in the order OpenRouter, DeepSeek API, OpenCode Go, OpenCode Zen. Blank model IDs disable a service. External inference requires selecting Cloud providers → Ollama for the current page. Provider requests include only CPU core count and load average, memory, temperature, root disk usage, uptime and rule IDs.

| Provider | Configuration |
| --- | --- |
| OpenRouter | Enter the model ID from the model catalog and a key. Diagnostics can reuse an existing OpenRouter chat key. Clearing it in diagnostics suppresses reuse without deleting the chat key. |
| DeepSeek API | Enter a DeepSeek API model ID and key. This is a separate connection from DeepSeek Harness. |
| OpenCode Zen | Enter the Zen key and a model listed with the Chat Completions endpoint. Zen is a hosted model API. |
| Ollama | Choose `qwen3:0.6b` or `qwen3:1.7b`. The model must already be installed on the running Ollama service. A loopback service or the existing Pi Control Docker service is supported. |

If cloud access is declined or fails, Pi Control attempts the selected local model. It only takes one diagnostic job at a time. The local service needs at least 1536 MiB available for the smaller model or 3072 MiB for the larger model. Load must be below the core count and the device temperature below 75 °C if known. The request uses a 1024-token context, two inference threads and asks Ollama to unload the model after use. If a model is unavailable, numerical observations and the rule findings remain available.

Keys are retained in a mode-0600 controller configuration file. Standard HTTPS certificate checks apply to cloud calls. The diagnostic request carries no shell, MCP or other model tools. No model response is executed.

[OpenRouter API](https://openrouter.ai/docs/api/reference/overview) · [DeepSeek API](https://api-docs.deepseek.com/) · [OpenCode Zen](https://opencode.ai/docs/zen/) · [Ollama API](https://docs.ollama.com/api)

**OpenCode Go** has its own API key and model field. Select it as the first provider, enter a Go model such as `glm-5.3-flash`, save and choose **Cloud providers → Ollama** to request an explanation. [Go model catalog](https://opencode.ai/docs/console/go)
