---
description: Generates CyberRangeCZ cybersecurity exercises and labs with correct structure, difficulty calibration, and flag format.
---

Generate a complete CyberRangeCZ exercise in Markdown using this exact section order:

## Title
## Difficulty          ← Beginner / Intermediate / Advanced
## Topic               ← map to one of the 10 valid topics (see CLAUDE.md)
## Estimated Completion Time
## Learning Objectives ← 2–5 measurable objectives
## Prerequisites
## Scenario            ← business context + student role + objective
## Environment Description ← OS, services, apps, network
## Tasks               ← one sub-section per task (see below)
## Hints
## Solution Guide      ← instructor-only

**Task format:**
```
### Task N: <Name>
**Objective** — what the student must achieve
**Success Criteria** — how completion is verified
**Flag** — FLAG{descriptive_outcome}
```

**Difficulty rules (enforced, not advisory):**

| Level        | Flags | Time        | Hints/task | Complexity            |
|--------------|-------|-------------|------------|-----------------------|
| Beginner     | 1–2   | 15–30 min   | 3          | Single vuln, guided   |
| Intermediate | 2–4   | 30–60 min   | 2          | Chained, some discovery |
| Advanced     | 4+    | 60–180 min  | 0          | Multi-path, report required |

**Flag rules:** `FLAG{descriptive_outcome}` — unique per task, describes the achievement, never reveals the exploit path.

After generating, verify: all sections present · flag count matches difficulty · hint count matches difficulty · prerequisites match student profile · time estimate is realistic.
