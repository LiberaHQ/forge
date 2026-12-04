# ancore.yaml
Registers your code by name. It sits at the root of the folder that gets bundled.

```yaml
name: stories
agents:
  story: stories:StoryAgent                      # module:Class
  story-rp: {class: stories:StoryAgent, config: {repetition_penalty: 1.3}}
environments:
  story: stories:StoryEnvironment
graders:
  repetition: {class: ancore_sdk.judges:RepetitionGrader, config: {n: 4, min_words: 20}}
users: {}                                         # simulated users for multi-turn tasks
orchestrators:
  two-tries: agentic:TwoTries
judges:
  review: {class: ancore_sdk.judges:LLMAnnotator, config: {...}}
hinters:
  reference: {class: ancore_sdk.hinters:FieldHinter, config: {field: answer}}
harnesses:
  story: {agent: story, env: story, grader: repetition}
pipelines:
  make-stories: pipelines:make_stories
checks:
  traffic-ok: checks:traffic_ok
```

`config` is passed to the class as keyword arguments (available as `self.config`). Files over 20 MB are left out of bundles: they're for code, and [task files](/docs/task-files) are for data.
