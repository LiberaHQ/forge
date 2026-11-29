# Projects
Where a model's data, runs, deployments and code live together.

```bash
forge project init stories      # create and select
forge project use stories
forge project list
```

Which projects you see depends on the key you use: a key limited to its own projects sees only the ones created with it (or with keys made from it), and nothing org-wide. See [teams](/docs/teams#api-keys).

## Secrets

```bash
forge secrets put --key JUDGE_API_KEY          # this project
forge secrets put-org --key OPENROUTER_KEY     # every project in the org; a project secret of the same name wins
```

Values are encrypted and never shown again. Runs receive only the secrets they name with `--secret`.

## Code versions

```bash
forge project push -m "stricter grader"
forge project versions
forge project pull 3 --dest ./v3
```

A version is a snapshot of the folder holding `forge.yaml`; the console's **Code** page shows which runs used it.

You can also push from the browser: zip the folder that holds `forge.yaml` and drop it on the **Code** page (up to 50 MB). It's bundled exactly like `forge project push`, so the same files give the same version. Datasets upload the same way on the **Datasets** page: drop a `.jsonl` file.

## Collections and tags

```bash
forge collections create release-1
forge collections add release-1 --kind run --id <run> --note "baseline"
forge train tag <run> --add v3
```

## Settings

`forge project settings --compute big --harness hosted` sets which [GPU machine](/docs/compute) the project's runs use and where its eval code runs.
