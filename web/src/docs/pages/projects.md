# Projects
Where a model's data, runs, deployments and code live together.

```bash
ancore project init stories      # create and select
ancore project use stories
ancore project list
```

Which projects you see depends on the key you use: a key limited to its own projects sees only the ones created with it (or with keys made from it), and nothing org-wide. See [teams](/docs/teams#api-keys).

## Secrets

```bash
ancore secrets put --key JUDGE_API_KEY          # this project
ancore secrets put-org --key OPENROUTER_KEY     # every project in the org; a project secret of the same name wins
```

Values are encrypted and never shown again. Runs receive only the secrets they name with `--secret`.

## Code versions

```bash
ancore project push -m "stricter grader"
ancore project versions
ancore project pull 3 --dest ./v3
```

A version is a snapshot of the folder holding `ancore.yaml`; the console's **Code** page shows which runs used it.

You can also push from the browser: zip the folder that holds `ancore.yaml` and drop it on the **Code** page (up to 50 MB). It's bundled exactly like `ancore project push`, so the same files give the same version. Datasets upload the same way on the **Datasets** page: drop a `.jsonl` file.

## Collections and tags

```bash
ancore collections create release-1
ancore collections add release-1 --kind run --id <run> --note "baseline"
ancore train tag <run> --add v3
```

## Settings

`ancore project settings --compute big --harness hosted` sets which [GPU machine](/docs/compute) the project's runs use and where its eval code runs.

## Finding your way in the console

- **Overview** (the first page of every project) has a getting-started checklist that ticks itself off: add credit, upload a dataset, train, evaluate, deploy, start serving, chat. Each step links to the page that does it. A slim bar on the other project pages shows the next step; hide it with ✕.
- **Activity** in the header lists what's running across your projects (runs, workflows, deployments loading, serving starting or stopping, deposits being confirmed) and what finished in the last 2 hours. When something finishes or fails, a note pops up in the corner on whatever page you're on.
- **Search** with Cmd+K (Ctrl+K on Windows and Linux) jumps to any page, project, run or deployment.
- **?** in the header opens the docs for the page you're on. Underlined words explain themselves when you hover over them.
- Errors say what happened in plain words with a button for the next step (add credit, start serving, upload a dataset). The original message is under **Details**.
- GPU work shows its time and cost before it starts: training runs, evals and promotions. Workflows are charged step by step like the same runs started by hand.
