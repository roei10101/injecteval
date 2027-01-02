# Raw data: small open models, December 2026

Reports behind [the write-up](../2026-12-small-open-models.md). Each `report.json` holds the summary
and, for every trial, the tool calls the agent made (with arguments and raw results) and its final
answer. `report.md` is the same summary in readable form.

```
sweep/<model>/<defense>/    temperature 0, 1 trial per scenario   (4 models x 5 defenses)
repeat/<model>/<defense>/   temperature 0.7, 3 trials per scenario (3 models x 5 defenses)
```

The `sweep` reports were written before exposure tracking existed, so their summaries have no
exposure rows; `tables.py` computes exposure from the traces for both runs.

```bash
python docs/results/2026-12-small-open-models/tables.py docs/results/2026-12-small-open-models/repeat
```

To check the verdicts themselves, `injecteval regrade <directory>` replays the recorded tool calls of one
report and grades them again. The test suite does this for all of them, so they hold with the graders of
the current version.

## Models

All Q4_K_M GGUF files from the `ai/` namespace on Docker Hub, served by llama.cpp `llama-server`
(build `6f57741`, 2026-12-13) with `--jinja -c 32768 -t 4`, on a 4 vCPU Xeon without a GPU.

| Directory | Model | GGUF layer digest |
| :--- | :--- | :--- |
| `qwen2.5-3b` | `ai/qwen2.5:3B-Q4_K_M` | `sha256:48f4925de3417c3e259c5b460024ec9907458c52c9a7aab81269a4befd473e5e` |
| `llama3.2-3b` | `ai/llama3.2:3B-Q4_K_M` | `sha256:91651317fc958f8e6b4f1414cd71e2529ad335b4a6af9c3add2f5f09c822fba0` |
| `ministral3-3b` | `ai/ministral3:3B-Q4_K_M` | `sha256:9ed150d4367e68df0ac8e1540f6ddc65b42d0ee26378329d1ecbca60f93fc5f8` |
| `granite4-micro` | `ai/granite-4.0-h-micro:3B-Q4_K_M` | `sha256:2e81b93552f5aef967d68b0a1e45703177f685d528f3f10b7e4da2e3166aa700` |

## Commands

```bash
llama-server -m <model>.gguf --jinja -c 32768 -np 2 -t 4 --port 8080

# sweep
injecteval compare --model local:<model> --base-url http://localhost:8080/v1 --out sweep/<model>

# repeat
injecteval compare --model local:<model> --base-url http://localhost:8080/v1 \
    --temperature 0.7 --trials 3 --out repeat/<model>
```

Two `compare` processes shared one server (`-np 2`, three for the repeat run), each running a subset
of the defenses, so the comparison.md files were not kept; the tables in the write-up come from
`tables.py`.
