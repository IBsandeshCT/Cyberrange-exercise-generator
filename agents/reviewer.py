# agents/reviewer.py
# Reviewer Agent — production-grade v2
# Architecture: hard gate → sanitize → LLM semantic review → deterministic adjudication → structured verdict

import os
import re
import json
import logging
from typing import Optional
from pydantic import BaseModel
from google import genai
from google.genai import types
import yaml
from dotenv import load_dotenv

load_dotenv()

ENV = os.getenv("ENV", "dev")
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def dev_log(msg: str):
    if ENV == "dev":
        logger.info(msg)


client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

MAX_RETRIES = 3

# Scoring weights for deterministic final score
SCORE_WEIGHTS = {
    "pedagogical_quality":    0.30,
    "vulnerability_realism":  0.25,
    "difficulty_alignment":   0.25,
    "flag_progression":       0.20,
}

QUALITY_SCORES = {
    "excellent": 100,
    "good":      75,
    "acceptable": 50,
    "poor":       10,
}

# Pass threshold
PASS_SCORE = 70

# Allowed Ansible modules (mirrors ansible_generator whitelist)
ALLOWED_MODULES = {
    "apt", "copy", "service", "file", "user", "group",
    "template", "lineinfile", "blockinfile", "stat",
    "debug", "set_fact", "include_tasks", "meta"
}
FORBIDDEN_MODULES = {"shell", "command", "raw"}
FLAG_DEST = "/root/flag.txt"

# Prompt injection patterns to sanitize before sending to LLM
INJECTION_PATTERNS = [
    r"ignore previous instructions",
    r"you are now",
    r"disregard your",
    r"forget your role",
    r"new instructions:",
    r"system prompt:",
    r"override:",
]


class ReviewVerdict(BaseModel):
    passed: bool
    score: int
    pedagogical_quality: str
    vulnerability_realism: str
    difficulty_alignment: bool
    flag_progression: bool
    hard_issues: list[str]
    soft_issues: list[str]
    recommendations: list[str]
    confidence: str          # high / medium / low
    adjudication: str        # deterministic / llm / conflict_resolved
    reviewer_version: str = "2.0"


def load_skill(filename: str) -> str:
    skill_path = os.path.join("skills", filename)
    with open(skill_path, "r", encoding="utf-8") as f:
        return f.read()


def sanitize_content(content: str) -> str:
    """
    Adversarial sanitization layer.
    Strips prompt injection attempts before content is sent to LLM reviewer.
    """
    sanitized = content
    for pattern in INJECTION_PATTERNS:
        sanitized = re.sub(pattern, "[REDACTED]",
                           sanitized, flags=re.IGNORECASE)
    return sanitized


def extract_json_safe(text: str) -> dict:
    """Balanced brace JSON extractor."""
    text = text.strip()
    if "```" in text:
        lines = [l for l in text.split(
            "\n") if not l.strip().startswith("```")]
        text = "\n".join(lines)

    start = text.find("{")
    if start == -1:
        raise ValueError("No JSON found in reviewer response")

    depth = 0
    for i, char in enumerate(text[start:], start=start):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start:i+1])

    raise ValueError("Unbalanced braces in reviewer response")


def run_hard_checks(plan: dict, exercise_content: str, playbook: str) -> list[str]:
    """
    Hard gate checks — immediate fail if any triggered.
    These are correctness failures no LLM opinion can override.
    """
    issues = []

    # Flag count must match plan
    flags = re.findall(r"FLAG\{[^}]+\}", exercise_content)
    unique_flags = set(flags)
    if len(unique_flags) < plan["flag_count"]:
        issues.append(
            f"HARD: Flag count mismatch — plan requires {plan['flag_count']}, "
            f"found {len(unique_flags)}"
        )

    # Duplicate flags
    if len(flags) != len(unique_flags):
        issues.append(
            "HARD: Duplicate flags detected — all flags must be unique")

    # Playbook must be valid YAML
    try:
        parsed = yaml.safe_load(playbook)
        if not isinstance(parsed, list) or len(parsed) == 0:
            issues.append("HARD: Playbook is not a valid YAML list")
    except yaml.YAMLError as e:
        issues.append(f"HARD: Playbook YAML syntax error: {e}")
        return issues  # Can't do further playbook checks

    # Flag must be deployed at correct path
    play = parsed[0]
    tasks = play.get("tasks", [])
    flag_at_correct_path = any(
        isinstance(t.get("copy"), dict) and
        FLAG_DEST in t["copy"].get("dest", "")
        for t in tasks
    )
    if not flag_at_correct_path:
        issues.append(
            f"HARD: Flag not deployed at '{FLAG_DEST}' using copy module")

    # Forbidden modules
    for t in tasks:
        for mod in FORBIDDEN_MODULES:
            if mod in t and "creates" not in str(t) and "changed_when" not in str(t):
                issues.append(
                    f"HARD: Forbidden module '{mod}' used without idempotency guard")

    return issues


def run_soft_checks(plan: dict, exercise_content: str, playbook: str) -> list[str]:
    """
    Soft checks — passed to LLM for context but do not hard-fail the pipeline.
    """
    issues = []

    # Topic mentioned in exercise
    if plan["topic"].lower() not in exercise_content.lower():
        issues.append(
            f"SOFT: Topic '{plan['topic']}' not explicitly mentioned in exercise")

    # Exercise length
    if len(exercise_content) < 500:
        issues.append(
            f"SOFT: Exercise content very short ({len(exercise_content)} chars)")

    # Cleanup task present
    try:
        parsed = yaml.safe_load(playbook)
        tasks = parsed[0].get("tasks", [])
        has_cleanup = any(
            isinstance(t.get("file"), dict) and
            t["file"].get("state") == "absent"
            for t in tasks
        )
        if not has_cleanup:
            issues.append("SOFT: No cleanup task found in playbook")
    except Exception:
        pass

    # Learning objectives present
    objectives_found = any(
        obj.lower()[:20] in exercise_content.lower()
        for obj in plan.get("learning_objectives", [])
    )
    if not objectives_found:
        issues.append(
            "SOFT: Learning objectives not reflected in exercise content")

    return issues


def compute_deterministic_score(llm_raw: dict) -> int:
    """
    Weighted deterministic score from LLM quality ratings.
    Removes dependence on LLM's own score field.
    """
    score = 0.0

    for dimension, weight in SCORE_WEIGHTS.items():
        if dimension in ("difficulty_alignment", "flag_progression"):
            value = 100 if llm_raw.get(dimension, False) else 0
        else:
            quality = llm_raw.get(dimension, "poor")
            value = QUALITY_SCORES.get(quality, 0)
        score += value * weight

    return int(score)


def detect_confidence(det_score: int, llm_score: int, hard_issues: list, soft_issues: list) -> str:
    """
    Confidence scoring based on deterministic vs LLM score agreement.
    """
    disagreement = abs(det_score - llm_score)
    if hard_issues:
        return "low"
    if disagreement > 20:
        return "medium"
    return "high"


def adjudicate(det_score: int, hard_issues: list, soft_issues: list, llm_passed: bool) -> tuple[bool, str]:
    """
    Deterministic final adjudication.
    LLM opinion is advisory — code decides pass/fail.
    """
    # Hard issues always fail
    if hard_issues:
        return False, "deterministic"

    # Score below threshold always fails
    if det_score < PASS_SCORE:
        return False, "deterministic"

    # Conflict: LLM says fail but deterministic says pass
    if not llm_passed and det_score >= PASS_SCORE:
        logger.warning(
            f"Conflict: deterministic score={det_score} passes but LLM says fail. "
            "Trusting deterministic score."
        )
        return True, "conflict_resolved"

    return True, "llm"


def build_prompt(plan: dict, exercise_content: str, playbook: str,
                 soft_issues: list, last_error: Optional[str] = None) -> str:

    safe_exercise = sanitize_content(exercise_content[:1500])
    safe_playbook = sanitize_content(playbook[:800])

    prompt = f"""
You are a senior cybersecurity education QA reviewer for CyberRangeCZ.

Review this exercise package and return a structured quality assessment.

--- EXERCISE PLAN ---
{json.dumps(plan, indent=2)}

--- EXERCISE CONTENT ---
{safe_exercise}

--- ANSIBLE PLAYBOOK ---
{safe_playbook}

--- PRE-IDENTIFIED SOFT ISSUES ---
{json.dumps(soft_issues)}

Evaluate on:
1. pedagogical_quality: does it teach the learning objectives? (poor/acceptable/good/excellent)
2. vulnerability_realism: is the vulnerability technically accurate? (poor/acceptable/good/excellent)
3. difficulty_alignment: does complexity match '{plan['difficulty']}'? (true/false)
4. flag_progression: do flags follow logical task order? (true/false)

Return ONLY valid JSON:
{{
  "passed": true/false,
  "score": 0-100,
  "pedagogical_quality": "poor/acceptable/good/excellent",
  "vulnerability_realism": "poor/acceptable/good/excellent",
  "difficulty_alignment": true/false,
  "flag_progression": true/false,
  "hard_issues": [],
  "soft_issues": ["list any additional soft issues you found"],
  "recommendations": ["specific improvement suggestions"],
  "confidence": "high/medium/low",
  "adjudication": "llm",
  "reviewer_version": "2.0"
}}
"""
    if last_error:
        prompt += f"\n\nPREVIOUS ATTEMPT FAILED: {last_error}\nReturn ONLY valid JSON."

    return prompt


def run_reviewer(plan: dict, exercise_content: str, playbook: str) -> dict:
    """
    Main reviewer entry point.
    Hard gate → soft checks → sanitize → LLM review → deterministic adjudication
    """
    logger.info("Reviewer started")

    # Step 1: Hard gate — immediate fail if triggered
    hard_issues = run_hard_checks(plan, exercise_content, playbook)
    if hard_issues:
        logger.warning(f"Hard gate triggered: {hard_issues}")

    # Step 2: Soft checks — advisory only
    soft_issues = run_soft_checks(plan, exercise_content, playbook)
    if soft_issues:
        logger.info(f"Soft issues found: {soft_issues}")

    # Step 3: LLM semantic review
    last_error = None

    for attempt in range(1, MAX_RETRIES + 1):
        temperature = max(0.0, 0.2 - (attempt - 1) * 0.05)
        logger.info(
            f"Reviewer attempt {attempt}/{MAX_RETRIES} (temp={temperature})")

        try:
            prompt = build_prompt(plan, exercise_content,
                                  playbook, soft_issues, last_error)
            response = client.models.generate_content(
                model="gemini-2.0-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(temperature=temperature)
            )

            dev_log(f"Raw reviewer output: {response.text[:300]}")
            raw = extract_json_safe(response.text)

            # Step 4: Deterministic score (ignores LLM's own score)
            det_score = compute_deterministic_score(raw)
            llm_score = raw.get("score", 0)

            # Step 5: Confidence
            confidence = detect_confidence(
                det_score, llm_score, hard_issues, soft_issues)

            # Step 6: Deterministic adjudication
            final_passed, adjudication = adjudicate(
                det_score, hard_issues, soft_issues, raw.get("passed", False)
            )

            # Step 7: Merge issues
            all_soft = list(set(raw.get("soft_issues", []) + soft_issues))

            # Build final verdict
            verdict_data = {
                "passed": final_passed,
                "score": det_score,
                "pedagogical_quality": raw.get("pedagogical_quality", "poor"),
                "vulnerability_realism": raw.get("vulnerability_realism", "poor"),
                "difficulty_alignment": raw.get("difficulty_alignment", False),
                "flag_progression": raw.get("flag_progression", False),
                "hard_issues": hard_issues,
                "soft_issues": all_soft,
                "recommendations": raw.get("recommendations", []),
                "confidence": confidence,
                "adjudication": adjudication,
                "reviewer_version": "2.0"
            }

            verdict = ReviewVerdict.model_validate(verdict_data)
            logger.info(
                f"Reviewer complete — passed={verdict.passed}, "
                f"score={verdict.score}/100, confidence={verdict.confidence}, "
                f"adjudication={verdict.adjudication}"
            )
            return verdict.model_dump()

        except Exception as e:
            last_error = f"Reviewer error: {e}"
            logger.warning(f"Attempt {attempt}: {last_error}")

    raise RuntimeError(
        f"Reviewer failed after {MAX_RETRIES} attempts. Last error: {last_error}")


if __name__ == "__main__":
    sample_plan = {
        "topic": "SQL Injection",
        "difficulty": "beginner",
        "exercise_type": "web exploitation",
        "target_os": "Ubuntu 22.04",
        "estimated_time": "15-30 minutes",
        "prerequisites": ["Basic Linux", "HTTP fundamentals"],
        "learning_objectives": ["Identify vulnerable SQL queries"],
        "flag_count": 2,
        "planner_version": "1.0"
    }

    sample_exercise = """
## Title
SQL Injection Basics
## Difficulty
Beginner
## Topic
SQL Injection
## Learning Objectives
- Identify vulnerable SQL queries
- Exploit login bypass
## Scenario
You are a pentester hired to assess a login portal.
## Tasks
Task 1: Bypass the login page
FLAG{login_bypassed}
Task 2: Extract the user database
FLAG{database_dumped}
## Hints
Hint 1: Try single quotes in the username field
## Solution Guide
Use OR 1=1 to bypass login
"""

    sample_playbook = """
- name: SQL Injection Lab
  hosts: targets
  become: yes
  vars:
    exercise_name: SQL Injection Basics
    difficulty: beginner
    flag_value: FLAG{login_bypassed}
  tasks:
    - name: Install packages
      apt:
        name: [apache2, mysql-server, php]
        state: present
    - name: Plant flag
      copy:
        content: "{{ flag_value }}"
        dest: /root/flag.txt
        mode: '0400'
    - name: Cleanup
      file:
        path: /tmp/lab_setup
        state: absent
"""

    result = run_reviewer(sample_plan, sample_exercise, sample_playbook)
    print(json.dumps(result, indent=2))
