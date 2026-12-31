"""Operator-selected local runtime. Never forward identifiers, text or URLs."""

import json
import subprocess
import sys


def infer(runtime, model, prompt):
    if runtime == "apple":
        return subprocess.check_output([model], input=prompt, text=True, timeout=90)
    if runtime == "mlx":
        from pathlib import Path
        from mlx_lm import generate, load

        weights, tokenizer = load(str(Path(model).resolve(strict=True)))
        tokens = tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}],
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=False,
        )
        return generate(weights, tokenizer, prompt=tokens, max_tokens=12, verbose=False)
    import httpx

    port = {"ollama": 19436, "lmstudio": 19435}[runtime]
    if "cloud" in model.lower():
        raise ValueError("Use local weights")
    if runtime == "lmstudio":
        response = httpx.post(
            f"http://127.0.0.1:{port}/v1/completions",
            json=dict(
                model=model,
                prompt="[INST] " + prompt + " [/INST]",
                temperature=0,
                max_tokens=40,
                stop=["\n"],
            ),
            timeout=90,
            trust_env=False,
        )
        response.raise_for_status()
        return response.json()["choices"][0]["text"]
    response = httpx.post(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        json=dict(
            model=model,
            messages=[dict(role="user", content=prompt)],
            temperature=0,
            max_tokens=12,
        ),
        timeout=90,
        trust_env=False,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]["content"]


def check(events, runtime, model):
    kinds = [e["kind"] for e in events]
    if kinds not in (["alert"], ["alert", "recovered"]):
        raise ValueError("Incomplete or inconsistent evidence")
    prompt = (
        "Is a recovery recorded for this incident? Reply with only YES if "
        "the event list contains recovered, otherwise reply only UNKNOWN. "
        "Event list: " + ", ".join(kinds)
    )
    if runtime == "mlx":
        prompt = (
            "Classify the final event. Output exactly one word.\n"
            "alert -> UNKNOWN\nalert, recovered -> YES\n" + ", ".join(kinds) + " ->"
        )
    if runtime == "lmstudio":
        prompt = (
            "Network status history, oldest to newest: "
            + ", ".join(kinds)
            + ". Repeat only the last status word from this history."
        )
    answer = infer(runtime, model, prompt).strip().upper().rstrip(".")
    if runtime == "lmstudio":
        import re

        match = re.fullmatch(
            r'(?:THE LAST STATUS WORD IN THE HISTORY IS )?"?(ALERT|RECOVERED)"?', answer
        )
        if not match:
            raise ValueError("Unexpected status format")
        answer = "YES" if match[1] == "RECOVERED" else "UNKNOWN"
    if answer != ("YES" if "recovered" in kinds else "UNKNOWN"):
        raise ValueError("Answer unsupported by evidence")
    print(runtime, answer, events[-1]["at"], events[-1]["source"])


if __name__ == "__main__":
    check(json.load(sys.stdin), *sys.argv[1:])
