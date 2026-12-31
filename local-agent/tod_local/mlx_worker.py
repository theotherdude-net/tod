"""Offline numbered choices for device assessments. One local model per run."""

import json
import sys
import time
from pathlib import Path

import mlx.core as mx
from mlx_lm import load, stream_generate

start = time.monotonic()
model, tokenizer = load(str(Path(sys.argv[1]).resolve(strict=True)))
load_s = round(time.monotonic() - start, 3)
for line in sys.stdin:
    prompt = tokenizer.apply_chat_template(
        [{"role": "user", "content": json.loads(line)}],
        tokenize=True,
        add_generation_prompt=True,
        enable_thinking=False,
    )
    start = time.monotonic()
    answer = "".join(
        t.text
        for t in stream_generate(
            model,
            tokenizer,
            prompt=prompt,
            max_tokens=4 if "--choice" in sys.argv else 20,
        )
    )
    print(
        json.dumps(
            dict(
                answer=answer.rstrip().removesuffix("<|im_end|>"),
                seconds=round(time.monotonic() - start, 3),
                context_tokens=len(prompt),
                load_s=load_s,
                peak_mib=round(mx.get_peak_memory() / 1048576),
            )
        ),
        flush=True,
    )
