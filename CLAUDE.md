# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Environment Setup

Python venv is at `venv/`. Activate it before running anything:

```powershell
# Windows
.\venv\Scripts\Activate.ps1

# Bash
source venv/Scripts/activate
```

Copy `.env` and set `GEMINI_API_KEY` (required). `ENV=dev` enables verbose logging of LLM outputs; `ENV=prod` masks them.

There is no `requirements.txt` — key dependencies are `google-genai`, `pydantic`, `python-dotenv`, `pyyaml`, `gradio`, `fastapi`, `uvicorn`.

## Running Agents

Each agent has a standalone `__main__` block with a sample payload:

```bash
python agents/planner.py
python agents/exercise_writer.py
python agents/ansible_generator.py
python agents/reviewer.py
```

Agents must be run from the repo root (they resolve `skills/` relative to `os.getcwd()`).

## Architecture

A 4-agent sequential pipeline for generating CyberRangeCZ cybersecurity exercises:

```
User request → Planner → ExerciseWriter → AnsibleGenerator → Reviewer → Final package
```

### Agent Responsibilities

| Agent | Input | Output |
|---|---|---|
| `planner.py` | Free-text request | `ExercisePlan` dict (Pydantic) |
| `exercise_writer.py` | `ExercisePlan` dict | Markdown exercise document |
| `ansible_generator.py` | Plan dict + exercise markdown | Ansible YAML playbook |
| `reviewer.py` | Plan + exercise + playbook | `ReviewVerdict` dict (Pydantic) |

### Design Pattern (all agents follow this)

Every agent uses the same architecture: **LLM proposes → deterministic enforcement → type coercion → Pydantic validates → retry with error feedback injected into next prompt**. Temperature decreases on each retry (converges toward determinism). The planner additionally has a circuit breaker that suspends after 5 consecutive failures.

**Critical principle**: LLM output is never trusted for correctness. All business rules (flag counts, difficulty limits, allowed Ansible modules, flag placement paths) are enforced in code after LLM generation, not by asking the LLM to self-certify.

### Skills System

`skills/` contains markdown files loaded as context injected into LLM prompts. Each agent calls `load_skill(filename)` at runtime:

- `difficulty-calibration.md` → loaded by planner and reviewer
- `exercise-design.md` → loaded by exercise_writer
- `ansible-scaffold.md` → loaded by ansible_generator

Editing a skill file changes agent behavior without touching Python code.

### Key Taxonomy (planner.py)

`VALID_TOPICS` defines the 10 allowed exercise topics. Any unmapped topic defaults to `"Web Enumeration"`. Difficulty auto-upgrades if topic count in the exercise exceeds `DIFFICULTY_TOPIC_LIMITS` for the current level.

Flag count enforcement is deterministic (not LLM-reported):
- beginner: 1–2 flags
- intermediate: 2–4 flags
- advanced: 4+ flags

### Ansible Validation Pipeline (ansible_generator.py + reviewer.py)

Allowed modules whitelist: `apt, copy, service, file, user, group, template, lineinfile, blockinfile, stat, debug, set_fact, include_tasks, meta`. Shell/command/raw require idempotency guards (`creates`, `removes`, or `changed_when`).

Flags must be deployed via `copy` module to `/root/flag.txt` with mode `0400`. A cleanup task (`file` module, `state: absent`) is mandatory and injected deterministically if missing.

### Reviewer Adjudication

The reviewer computes a deterministic weighted score from LLM quality ratings (ignoring the LLM's own `score` field). Hard gate failures (flag count mismatch, forbidden modules, YAML errors, wrong flag path) always fail regardless of LLM opinion. If deterministic score ≥ 70 but LLM says fail, the deterministic result wins (`adjudication: "conflict_resolved"`).

The reviewer also sanitizes exercise content against prompt injection patterns before sending to the LLM.
