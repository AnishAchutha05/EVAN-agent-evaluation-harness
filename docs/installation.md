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

## Local models (Lumina Edge)

Run Lumina Edge separately, then point AEH at its OpenAI-compatible endpoint.
See `Lumina-Edge/README.md` in this workspace for Lumina details.

1. **Start Lumina Edge** (from the Lumina-Edge project):
   ```bash
   # Example: run the Lumina Edge gateway on the default local port
   # (follow Lumina-Edge/README.md for the exact command for your machine)
   ./lumina-edge --port 8090
   ```
2. **Confirm it is serving** the OpenAI-compatible API:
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
