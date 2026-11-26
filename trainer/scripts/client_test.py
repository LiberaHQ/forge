"""Call the forge server with the OpenAI SDK (works through the SSH tunnel).

    pip install openai
    python scripts/client_test.py            # base_url defaults to http://localhost:8000/v1
"""

import os
import sys

from openai import OpenAI

base_url = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000/v1"
client = OpenAI(base_url=base_url, api_key=os.environ.get("FORGE_SERVE_API_KEY", "not-needed"))

print("models:", [m.id for m in client.models.list().data])
q = "Write a two-sentence product description for a reusable water bottle."
for model in [m.id for m in client.models.list().data]:
    r = client.chat.completions.create(model=model, messages=[{"role": "user", "content": q}], max_tokens=200)
    print(f"\n[{model}]\n{r.choices[0].message.content}")

print("\n[streaming my-first-model]")
for ev in client.chat.completions.create(
    model="my-first-model", messages=[{"role": "user", "content": "Say hi in five words."}], stream=True
):
    print(ev.choices[0].delta.content or "", end="", flush=True)
print()
