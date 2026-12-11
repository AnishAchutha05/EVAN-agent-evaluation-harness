# Lumina Edge Inference Provider Design

## Scope

Layer 2 provides model inference adapters for the local Lumina Edge OpenAI-compatible API and native OpenAI, Anthropic, and Gemini APIs. Providers depend on Python's standard library and Layer 1 redaction only; they do not depend on runner, metrics, detector, tool, reporting, or CLI code.

## Provider contract

Each provider implements `complete`, `health`, and `describe`. A completion records the configured model, output, token usage, finish reason, request latency, end-to-end retry latency, and attempts. A failed request returns an empty completion with a standardized error code and a redacted diagnostic rather than raising to the caller.

`latency_s` covers only the successful request attempt. `total_latency_s` covers the operation, including failed attempts and retry backoff. If token counts are absent, prompt and completion counts use `len(text) // 4`.

## Transports and payloads

HTTP calls use `urllib.request`; request and response JSON is handled in the provider layer. OpenAI-compatible adapters send chat messages, max tokens, temperature, and an optional seed. Anthropic moves system messages into its top-level `system` field and does not send a seed. Gemini maps assistant messages to `model`, sends system instructions separately, and sends credentials only in the `x-goog-api-key` header.

Lumina Edge defaults to `http://127.0.0.1:8090/v1`, uses optional Bearer authentication, and is also registered as `llama_cpp` for existing configurations. Health checks accept a successful `/health` or `/models` response. Runtime provenance is optional and is omitted when diagnostic routes are not supported.

## Credentials and diagnostics

Explicit and environment-provided API keys are registered with the shared redactor. Keys are not included in provider descriptions, URLs, completion diagnostics, logs, or model-discovery reasons. Provider diagnostics expose only selected runtime fields such as backend, quantization, KV cache type, context size, GPU layers, and speculative decoding.

## Discovery and registry

`list_models` preserves the `list[str]` interface. `list_models_checked` additionally returns a safe failure reason. Cloud discovery does not make unauthenticated requests or substitute hardcoded model lists. Canonical provider names are `anthropic`, `fake`, `gemini`, `lumina_edge`, and `openai`; `llama_cpp`, `llama-cpp`, `local`, and `google` are aliases.

## Validation

Unit tests exercise request shapes, authentication headers, response normalization, usage fallback, model discovery, retry/error classification, redaction, Lumina runtime enrichment, and the AST import boundary. Provider tests run without live services or credentials.
