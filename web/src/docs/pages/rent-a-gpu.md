# Your GPUs
Rent GPUs just for your workspace from the **Your GPUs** page in the console, as many as you need. Nobody else's work runs on them, so you never wait behind other people's jobs.

## How it works
1. **Pick a GPU.** The page lists GPUs available right now, cheapest first, with their memory, price per hour, location and reliability. Filter by memory, price or GPU model. The price shown is all you pay.
2. **Rent it.** You need credit for one hour of its price to start. The GPU takes about 5 to 15 minutes to come up. You aren't charged while it starts, and if it doesn't come up within 25 minutes it's given back for free.
3. **Use it.** Your first GPU becomes your **default**: runs and deployments that don't name a GPU use it. Make any of your GPUs the default, or the shared GPU, with **Make default**. To use another GPU for one job, pick it in the **GPU** menu when you start a training run or an eval, or when you deploy; on the Inference page each deployment has a GPU menu too, and changing it loads the model there. The first job installs the trainer, which takes a few minutes. Serving on your own GPU has no separate hourly charge, and runs on it cost nothing extra: you pay for the GPU's time only.
4. **Give it back.** Press **Give back** when you're done. Charging stops right away, a job still running on it is stopped, and what used it goes to your default GPU (if it was the default, your next GPU or the shared one becomes the default). Your checkpoints, datasets and deployments are kept: they live on the platform, not on the GPU.

Each GPU is billed per minute from the credit of the person who rented it, and given back by itself if their credit runs out. A workspace can have up to 8 GPUs.

## Which GPU do I need?
| Model size | GPU memory |
| --- | --- |
| up to about 1.5B parameters | 12 GB |
| 3B to 4B | 24 GB |
| 7B to 8B | 40 GB or more |

GPUs marked **bf16** (RTX 30 series and newer, A-series, L4, H100) train faster and can run serving with vLLM.
