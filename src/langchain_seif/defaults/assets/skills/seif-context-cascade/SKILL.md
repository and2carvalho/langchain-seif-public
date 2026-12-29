---
name: seif-context-cascade
description: Find what you need when you are blocked or unsure, without guessing and without reaching above your scope. Climb a fixed ladder (own envelope, explorable artifacts below you, the shipped catalog, what upper levels share with you, an agent you may contact, the owner) and stop at the first answer. Use when a SEIF command refuses, a fact is missing, or you do not know the supported way to do something.
license: MIT
---

# Climbing the context cascade

SEIF context flows in two directions. **Down**, each level (product, host `~/.seif`, workspace, session, child session) shares what its policy allows with the levels under it. You get that as references you can expand, not as pasted text. **Up**, you may ask, but you only read what the upper level has granted to you. Never read or write above your anchor without a grant, even when the file is reachable on disk.

## The ladder
Go up one step at a time and stop when you have an answer you can cite.

1. **Your envelope.** `seif context entry --json` shows what governs you (`governing`: cycle, decisions, invariants, skills), what you may explore (`explorable.verbs` and `explorable.scope`) and what was left out and why (`excluded`, `unknowns`). Read the skills it lists before acting.
2. **Below you, by relevance.** `seif ctx select "<question>" --profile <your profile> --verb <verb>` ranks the governed items for your question. `seif gov search "<words>"` finds decisions, pendings and memos. Then use the explorable verbs (`graph`, `inspect`, `read-artifact`, `memory-query`) on the references you got.
3. **The shipped catalog.** `seif how "<intent>"` returns the supported verb for a task, with flags and an example. Try two phrasings: one in plain words and one with the nouns of the error message (for example "worktree pointer"). Confirm with `seif <verb> --help` before you run it.
4. **What upper levels share with you.** `seif profile show --json` lists your anchor, your scope and the grants you hold. If the answer belongs to the host or to another workspace, it is reachable only through a grant listed there. If there is none, record `no_grant` as the reason. Do not work around it.
5. **An agent you may contact.** `seif room who` lists who is in the room. Ask the role that owns the answer: the orchestrator for plan, scope and governance, the guru for ground truth from earlier phases, the owner for authority. Send one precise question: `seif room say --as <you> "@<id> <question, what you tried, the exact error>"`.
6. **The owner**, only for authority: ratification, deploy, spending, secrets, or a rule that blocks the work.

## Reading a refusal
A refusal is information. Read the whole message. It usually names the contract that refused you and the fix. Search for that fix with `seif how` before you do anything else. Known cases:
- *"worktree … has no .seif-pointer.json"*: the worktree was created without its pointer. New worktrees are created with `seif worktree create <path> --repo <repo> --branch <branch> --base origin/main --workspace <canonical root>`. For a worktree that already exists, run coordination verbs (`seif room`, `seif profile`, `seif context`) from the canonical workspace root, and tell the orchestrator.
- *A missing anchor in `seif profile show` or `seif context entry`*: same cause when run inside such a worktree. Run it from the canonical root.
- *A gate refusing a write to `.seif/`*: the write has an official `seif gov` verb, or it is not yours to make.

## What you bring back
- Cite where the answer came from: the envelope item, the governed id, the `seif how` verb, or the message id in the room.
- If no step answered, say so, list the steps you tried, and keep the gap visible: in the handback, or as an issue in the owning repository when it is a product gap.
