# pi-extensions

Two extensions for the [pi](https://pi.dev) coding agent that hand two chores to a tiny local model: summarising the session when it compacts, and shrinking huge `bash` outputs before they enter the context.

## If you decide

The big model stops spending minutes on housekeeping. A small model (a few GB, kept loaded) does the two jobs in seconds. If it is missing or fails, pi carries on with its normal behaviour, so the downside is small.

Cost: a small model resident in memory (the original setup used about 6 GB). What I would do: try it if you already run a local server next to your main model; skip it if you only use cloud models.

## If you build

| File | What it does |
|---|---|
| `fast-compaction.ts` | when pi compacts the session (auto or `/compact`), the summary is written by the small model |
| `fast-triage.ts` | compresses `bash` results over 6,000 characters before they enter the context; keeps the first 10 and last 20 lines verbatim |
| `install.py` | registers the aux provider in pi's `models.json`, allow-lists it in `settings.json` and symlinks the two `.ts` files. Dry run by default |

```bash
python3 install.py                                   # dry run
python3 install.py --apply --base-url http://localhost:8080/v1 --model fast
```

`install.py` is idempotent and backs up each JSON it touches (`*.bak-fastpi-<date>`). The extensions only act when the session runs on a local provider (default name `llama-swap`; set `PI_FAST_LOCAL_PROVIDER` to match yours) and look up the aux model as provider `llamacpp-tiny`, model id `fast`.

### What I changed from the upstream prompt

The upstream prompt put the instructions before the data and asked the model to "preserve verbatim" and "keep the original ordering". On a private corpus of four real tool outputs with nine facts that must survive, it kept 1 of 9 with two different small models: the model transcribed the beginning of the input and ran out of output before reaching the end, where the errors usually are. With the data first, the rules last, a line cap and an explicit ban on copying, it kept 8 of 9. `fast-triage.ts` also discards its own result if it is longer than 60% of the original or starts with the exact start of the input, because that is a transcription. These numbers come from a small private benchmark, not from this repo: treat them as a reason to test your own model, not as a guarantee. The compaction prompt got the same reorder but it was not measured separately.

### Tests

```bash
python3 -m pytest        # tests install.py against a throwaway HOME
```

The `.ts` files are not exercised here: they need pi to load them.

### Credits and license

Derived from `ling-tiny-compaction.ts` and `ling-tiny-triage.ts` in [aic0d3r/local-ai-harness](https://github.com/aic0d3r/local-ai-harness) (formerly `qwen38-strix-halo-harness`), MIT License, Copyright (c) 2026 aic0d3r. The license text is in [`NOTICE`](NOTICE). Not included: the upstream `ling-tiny-repomap`, `ling-tiny-commit` and other extensions, and an unmodified copy of the originals.
