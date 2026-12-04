# Task files
Files your tasks refer to: CSVs, images, repository snapshots.

Upload a file once; Ancore names it by its content hash.

```bash
ancore blobs upload sales.csv
# sales.csv  →  blob:3f8a…
```

Put the ref in a task, and read it in your environment or grader:

```json
{"id": "q1", "prompt": "Units sold in January?", "file": "blob:3f8a…", "answer": 320}
```

```python
from ancore_sdk.blobs import blob_path


class Analyst(Environment):
    def reset(self, task):
        rows = blob_path(task["file"]).read_text()
        ...
```

Before an eval starts, the worker downloads every blob the tasks mention. Locally, `blob_path` also accepts a plain path.
