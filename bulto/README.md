# bulto

Delegate bulk reading and wide searches over a repository to a local model, read-only, so the expensive model keeps its budget for decisions.

## If you decide

Questions like "where is X defined", "which files use Y" or "read these twenty files and tell me which matter" burn a lot of tokens for little judgement. `bulto` answers them with a local model and returns a few lines with `file:line` evidence.

Cost: you need a local OpenAI-compatible server (llama.cpp, vLLM, Ollama...) and the [pi](https://pi.dev) agent; no money per question. What I would do: use it for every "find" question and verify the one answer you act on, because small models can be wrong.

## If you build

```bash
export BULTO_MODEL=local/my-model        # <provider>/<model> as pi knows it
export BULTO_REPO=~/src/project          # default: current directory
bulto "where is the retry logic defined?" src/net
```

It runs `pi` with only the `read,grep,find,ls` tools and a system prompt that demands short answers and no invented paths or lines.

| Variable | Meaning |
|---|---|
| `BULTO_MODEL` | required, pi model id |
| `BULTO_FALLBACK_MODEL` | optional; used if the first fails, times out or answers nothing |
| `BULTO_HEALTH_URL` | optional URL checked before the first attempt, e.g. `http://localhost:8080/v1/models`; anything but 200 skips to the fallback |
| `BULTO_TIMEOUT` | seconds per attempt, default 170 |
| `BULTO_PI` | pi binary, default `pi` |

**Where the endpoint is configured.** Not in this script: pi reads it from `~/.pi/agent/models.json`. Add a provider there with `"api": "openai-completions"` and the `baseUrl` of any OpenAI-compatible server; then `BULTO_MODEL` is `<that provider>/<model id>`.

### Test

```bash
bash test_bulto.sh
```

Uses a fake `pi`, so it needs no model: it checks the read-only tool list, the working directory, fallback on failure and on empty output, the health check and the missing-model error.
