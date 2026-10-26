# Slice prompts: copy, paste, one new chat each

Every session: **New** cloud session -> repo `job-copilot` -> environment "Job Copilot" ->
set the model and effort FIRST -> paste the line -> leave it until the PR opens -> archive the chat.
Start every session in a wave at the same time. Tell the local reviewer "wave X done" when all PRs are open.

## Wave B (start now; 1.8 is already running)
| Model + effort | Paste |
|---|---|
| Opus 5.5, High | `Run slice 1.4 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |
| Sonnet 5.5, Medium | `Run slice 1.5 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |
| Sonnet 5.5, Medium | `Run slice 1.10 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |
| Sonnet 5.5, Medium | `Run slice 1.11 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |

## Wave C (start now; does not wait for 1.4)
| Model + effort | Paste |
|---|---|
| Opus 5.5, High | `Run slice 1.9 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |
| Sonnet 5.5, Medium | `Run slice 1.12 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |

## Wave D (after wave C is merged)
| Model + effort | Paste |
|---|---|
| Sonnet 5.5, Medium | `Run slice 2.1 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |
| Sonnet 5.5, Medium | `Run slice 2.2 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |
| Sonnet 5.5, Medium | `Run slice 4.1 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |

## Wave F: scale and precision (start now, all three together)
| Model + effort | Paste |
|---|---|
| Opus 5.5, High | `Run slice 4.2 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |
| Sonnet 5.5, Medium | `Run slice 2.3 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |
| Sonnet 5.5, Medium | `Run slice 1.14 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |

## Wave G: known issues (start after the current collect run finishes)
| Model + effort | Paste |
|---|---|
| Sonnet 5.5, Medium | `Run slice 4.3 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |
| Sonnet 5.5, Medium | `Run slice 1.15 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |

## Slice 4.4: scale (start now, alone)
| Model + effort | Paste |
|---|---|
| Opus 5.5, High | `Run slice 4.4 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |

## Slice 4.5: memory budget (start now)
| Model + effort | Paste |
|---|---|
| Opus 5.5, High | `Run slice 4.5 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |

## Wave E (after your API keys are in GitHub secrets and your 30 labels are in config/eval_labels.csv)
| Model + effort | Paste |
|---|---|
| Opus 5.5, High | `Run slice 3.1 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` |
| Opus 5.5, High | `Run slice 3.2 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` (after 3.1 is merged) |
| Opus 5.5, High | `Run slice 3.3 from task.md, following CLAUDE.md exactly. One slice only, then open the pull request and stop.` (after 3.2 is merged) |

## If something goes wrong
- Merge conflict, failed tests, or a session looping on the same error: stop it and bring it to the local reviewer. Do not retry in the cloud.
- Never switch model inside a session. Never send a second slice to a finished chat.
