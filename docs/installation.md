# Installation

## AEH (this repo)

1. Create and activate a virtual environment:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```
2. Install AEH:
   ```bash
   pip install -e .
   ```
3. Set API keys as environment variables (only for the providers you use):
   ```bash
   export OPENAI_API_KEY=...
   export ANTHROPIC_API_KEY=...
   export GEMINI_API_KEY=...
   # OpenAI-compatible extras:
   export DEEPSEEK_API_KEY=...
   export GROQ_API_KEY=...
   export TOGETHER_API_KEY=...
   export OPENROUTER_API_KEY=...
   # Local Lumina Edge (only if your Lumina instance requires auth):
   export LUMINA_API_TOKEN=...
   ```

## Local models

Run an OpenAI-compatible local model server, such as llama.cpp's `llama-server`,
then point AEH at its API endpoint. The `lumina_edge` provider connects directly
to that API; a separate Lumina Edge project is not required.

1. **Start your local model server** using its instructions. Configure it to
   listen on `127.0.0.1:8090` (or use the actual address and port in step 3).
2. **Confirm it serves** the OpenAI-compatible API:
   ```bash
   curl http://127.0.0.1:8090/v1/models
   ```
3. **Configure AEH** to use it (no API key required for plain local use):
   ```yaml
   provider: lumina_edge   # legacy alias: llama_cpp
   model: <model-id-from-/v1/models>
   base_url: http://127.0.0.1:8090/v1
   ```

Keys are read from environment variables or passed in memory only. AEH never writes keys to traces, logs, or URLs.
