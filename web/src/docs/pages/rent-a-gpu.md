# Your own GPU
Rent a GPU just for your workspace from the **Your own GPU** page in the console. While it's yours, your workspace's training, evals and serving run on it, and nobody else's do, so you never wait behind other people's jobs.

## How it works
1. **Pick a GPU.** The page lists GPUs available right now, cheapest first, with their memory, price per hour, location and reliability. Filter by memory, price or GPU model. The price shown is all you pay.
2. **Rent it.** You need credit for one hour of its price to start. The GPU takes about 5 to 15 minutes to come up. You aren't charged while it starts, and if it doesn't come up within 25 minutes it's given back for free.
3. **Use it.** Once it says ready, new runs from your workspace go to it, and serving for your workspace moves to it. The first job installs the trainer, which takes a few minutes. Serving on your own GPU has no separate hourly charge, and runs on it cost nothing extra: you pay for the GPU's time only.
4. **Give it back.** Press **Stop and give back** when you're done. Charging stops right away, a job still running on it is stopped, and your runs and serving go back to the shared GPU. Your checkpoints, datasets and deployments are kept: they live on the platform, not on the GPU.

It's billed per minute from the credit of the person who rented it, and it's given back by itself if their credit runs out. One GPU per workspace at a time.

## Which GPU do I need?
| Model size | GPU memory |
| --- | --- |
| up to about 1.5B parameters | 12 GB |
| 3B to 4B | 24 GB |
| 7B to 8B | 40 GB or more |

GPUs marked **bf16** (RTX 30 series and newer, A-series, L4, H100) train faster and can run serving with vLLM.

## For platform admins
Renting uses the platform's [Vast.ai](https://vast.ai) account. Set these in the API and worker `.env`:

| Setting | What it does |
| --- | --- |
| `FORGE_VAST_API_KEY` | The Vast API key. Empty turns renting off. |
| `FORGE_VAST_MAX_HOURLY_USD` | The most a GPU may cost per hour at Vast (default 2.0). |
| `FORGE_VAST_MIN_VRAM_GB` | The least GPU memory offered (default 8). |
| `FORGE_VAST_REGIONS` | Only offer GPUs in these countries, e.g. `US,CA,DE`. Empty is anywhere. |
| `FORGE_VAST_IMAGE`, `FORGE_VAST_DISK_GB` | The image and disk each GPU starts with (default `vastai/pytorch`, 40 GB). |
| `FORGE_SSH_PUBLIC_KEY` | The key the worker connects with. Empty reads `~/.ssh/id_*.pub`. |
| `FORGE_RENTAL_PREPAY_HOURS` | Hours of credit needed to rent (default 1). |
| `FORGE_RENTAL_START_TIMEOUT_MIN` | Minutes before a GPU that doesn't come up is given back (default 25). |

People pay Vast's price times `FORGE_CREDIT_MARKUP`. The default worker checks rentals every 20 seconds, bills them every pass and gives back any that end; check your Vast account now and then for anything left running.
