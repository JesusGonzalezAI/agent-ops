#!/usr/bin/env python3
"""Plug the extensions in this directory into the pi of this machine (idempotent).

It does three things and nothing else:

1. `~/.pi/agent/models.json`: adds the STATIC provider `llamacpp-tiny`, pointing at any
   OpenAI-compatible server, with a single model id (default `fast`).
2. `~/.pi/agent/settings.json`: `enabledModels` is an allow-list; without
   `llamacpp-tiny/*` the aux model would not be selectable.
3. Symlinks the `.ts` files of this directory into `~/.pi/agent/extensions/` (pi loads
   every .ts there). A link, not a copy: the source stays in this repo.

Before writing it makes a dated backup of each JSON (`<file>.bak-fastpi-<date>`).
Usage: `python3 install.py [--base-url URL] [--model ID] [--apply]` (dry run by default).
"""

import argparse
import json
import os
import shutil
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PI = os.path.expanduser("~/.pi/agent")
MODELS = os.path.join(PI, "models.json")
SETTINGS = os.path.join(PI, "settings.json")
EXT = os.path.join(PI, "extensions")

PROVIDER = "llamacpp-tiny"
EXTENSIONS = ["fast-compaction.ts", "fast-triage.ts"]



def block(base_url, model):
    return {
        "name": "local aux model (pi compaction and triage)",
        "baseUrl": base_url,
        "api": "openai-completions",
        "apiKey": "local",
        "compat": {
            "supportsDeveloperRole": False,
            "supportsReasoningEffort": False,
            "supportsStore": False,
            "maxTokensField": "max_tokens",
        },
        "models": [{
            "id": model,
            "name": "%s - aux model" % model,
            "input": ["text"],
            "contextWindow": 32768,
            "maxTokens": 8192,
        }],
    }


def backup(path, dry):
    dest = f"{path}.bak-fastpi-{time.strftime('%Y%m%d-%H%M%S')}"
    if not dry:
        shutil.copy2(path, dest)
    return dest


def write(path, datos, dry):
    if dry:
        return
    with open(path, "w") as f:
        json.dump(datos, f, indent=2)
        f.write("\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="write (default: dry run)")
    ap.add_argument("--base-url", default="http://localhost:8080/v1",
                    help="OpenAI-compatible endpoint of the small model server")
    ap.add_argument("--model", default="fast", help="model id served at that endpoint")
    a = ap.parse_args()
    dry = not a.apply
    if dry:
        print("DRY RUN (nothing is written). Use --apply to apply.\n")
    bloque = block(a.base_url, a.model)
    if a.model != "fast":
        print("note: the .ts files look up the model id 'fast'; edit AUX_MODEL in both if you change it.\n")

    # 1. provider
    models = json.load(open(MODELS))
    provs = models.setdefault("providers", {})
    if provs.get(PROVIDER) == bloque:
        print(f"models.json: provider {PROVIDER} already up to date")
    else:
        print(f"models.json: {'adds' if PROVIDER not in provs else 'updates'} {PROVIDER}"
              f" -> {bloque['baseUrl']} (model {a.model}); backup at {backup(MODELS, dry)}")
        provs[PROVIDER] = bloque
        write(MODELS, models, dry)

    # 2. allow-list
    st = json.load(open(SETTINGS))
    pattern = f"{PROVIDER}/*"
    if pattern in (st.get("enabledModels") or []):
        print(f"settings.json: {pattern} already in enabledModels")
    else:
        print(f"settings.json: adds {pattern} to enabledModels; backup at {backup(SETTINGS, dry)}")
        st.setdefault("enabledModels", []).append(pattern)
        write(SETTINGS, st, dry)

    # 3. links
    if not dry:
        os.makedirs(EXT, exist_ok=True)
    for name in EXTENSIONS:
        origin, dest = os.path.join(HERE, name), os.path.join(EXT, name)
        if os.path.islink(dest) and os.readlink(dest) == origin:
            print(f"extensions/{name}: link already in place")
            continue
        print(f"extensions/{name}: links -> {origin}")
        if not dry:
            if os.path.lexists(dest):
                os.remove(dest)
            os.symlink(origin, dest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
