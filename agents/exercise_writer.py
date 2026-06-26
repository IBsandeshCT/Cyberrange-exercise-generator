# agents/exercise_writer.py
# Exercise Writer Agent — production-grade v2
# Architecture: LLM generates → normalizer → structural validator → semantic validator → repair loop

import os
import re
import json
import hashlib
import logging
from typing import Optional
from google import genai
from google.genai import types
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

# Canonical section order — enforced deterministically
SECTION_ORDER = [
    "Title",
    "Difficulty",
    "Topic",
    "Estimated Completion Time",
    "Learning Objectives",
    "Prerequisites",
    "Scenario",
    "Environment Description",
    "Tasks",
    "Hints",
    "Solution Guide"
]


def load_skill(filename: str) -> str:
    skill_path = os.path.join("skills", filename)
    with open(skill_path, "r", encoding="utf-8") as f:
        return f.read()


def compute_fingerprint(plan: dict) -> str:
    """
    Content fingerprint for traceability.
    Same plan always produces the same fingerprint for audit trails.
    """
    stable = json.dumps(plan, sort_keys=True)
    return hashlib.sha256(stable.encode()).hexdigest()[:12]


def extract_sections(content: str) -> dict:
    """
    Parse markdown headings using regex instead of string matching.
    Handles '## Title', '## Title:', extra whitespace, etc.
    Returns dict of {section_name: content}
    """
    pattern = re.compile(r"^##\s+(.+?)$", re.MULTILINE)
    matches = list(pattern.finditer(content))
    sections = {}

    for i, match in enumerate(matches):
        heading = match.group(1).strip().rstrip(":")
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        sections[heading] = content[start:end].strip()

    return sections


def normalize_content(content: str) -> str:
    """
    Deterministic normalization layer.
    - Standardizes heading format
    - Removes duplicate sections (keeps first occurrence)
    - Strips trailing whitespace
    - Normalizes flag format to FLAG{...}
    """
    # Normalize headings: ## Title: → ## Title
    content = re.sub(r"^(#{1,3})\s+(.+?):?\s*$",
                     lambda m: f"{m.group(1)} {m.group(2).strip()}", content, flags=re.MULTILINE)

    # Normalize flags: flag{...} or Flag{...} → FLAG{...}
    content = re.sub(r"\bflag\{", "FLAG{", content, flags=re.IGNORECASE)

    # Remove excessive blank lines
    content = re.sub(r"\n{3,}", "\n\n", content)

    # Remove sections that appear more than once (keep first)
    seen = set()
    lines = content.split("\n")
    cleaned = []
    for line in lines:
        heading_match = re.match(r"^##\s+(.+)$", line)
        if heading_match:
            heading = heading_match.group(1).strip()
            if heading in seen:
                continue
            seen.add(heading)
        cleaned.append(line)

    return "\n".join(cleaned).strip()


def validate_structure(sections: dict) -> tuple[bool, list[str]]:
    """
    Regex-based structural validation against SECTION_ORDER.
    Tolerates minor heading variations by fuzzy matching.
    """
    missing = []
    for required in SECTION_ORDER:
        # Fuzzy match: check if any extracted heading contains the required name
        found = any(required.lower() in heading.lower()
                    for heading in sections.keys())
        if not found:
            missing.append(required)
    return len(missing) == 0, missing


def validate_semantics(content: str, plan: dict) -> tuple[bool, list[str]]:
    """
    Lightweight semantic validation.
    Checks content consistency against the plan without calling the LLM.
    """
    issues = []

    # Check topic is mentioned
    if plan["topic"].lower() not in content.lower():
        issues.append(f"Topic '{plan['topic']}' not mentioned in exercise")

    # Check flag count approximately matches
    flag_matches = re.findall(r"FLAG\{[^}]+\}", content)
    actual_flags = len(set(flag_matches))  # deduplicate
    expected_flags = plan["flag_count"]

    if actual_flags < expected_flags:
        issues.append(f"Expected {expected_flags} flags, found {actual_flags}")

    # Check difficulty is mentioned
    if plan["difficulty"].lower() not in content.lower():
        issues.append(
            f"Difficulty '{plan['difficulty']}' not stated in exercise")

    # Check at least one learning objective appears
    objectives_found = any(
        obj.lower()[:20] in content.lower()
        for obj in plan["learning_objectives"]
    )
    if not objectives_found:
        issues.append("No learning objectives found in exercise content")

    return len(issues) == 0, issues


def build_prompt(plan: dict, exercise_skill: str, last_error: Optional[str] = None) -> str:
    prompt = f"""
You are a cybersecurity exercise designer for the CyberRangeCZ platform.

Follow this exercise design guide:
{exercise_skill}

Generate a complete cybersecurity exercise with these parameters:
- Topic: {plan['topic']}
- Difficulty: {plan['difficulty']}
- Exercise Type: {plan['exercise_type']}
- Target OS: {plan['target_os']}
- Estimated Time: {plan['estimated_time']}
- Prerequisites: {', '.join(plan['prerequisites'])}
- Learning Objectives: {', '.join(plan['learning_objectives'])}
- Number of Flags: {plan['flag_count']} (generate EXACTLY this many unique flags)

You MUST include ALL of these sections in this exact order:
## Title
## Difficulty
## Topic
## Estimated Completion Time
## Learning Objectives
## Prerequisites
## Scenario
## Environment Description
## Tasks
## Hints
## Solution Guide

Use FLAG{{descriptive_name}} format for all flags.
Generate EXACTLY {plan['flag_count']} unique flags.
"""
    if last_error:
        prompt += f"""

PREVIOUS ATTEMPT FAILED.
Issues found: {last_error}
Fix these specific issues. Do not regenerate from scratch — correct only what is wrong.
Ensure ALL required sections are present and flag count is exactly {plan['flag_count']}.
"""
    return prompt


def run_exercise_writer(plan: dict) -> str:
    """
    Main exercise writer entry point.
    LLM generates → normalize → structural validate → semantic validate → repair loop
    """
    exercise_skill = load_skill("exercise-design.md")
    fingerprint = compute_fingerprint(plan)
    logger.info(f"Exercise writer started [fingerprint={fingerprint}]")

    last_error = None
    content = None

    for attempt in range(1, MAX_RETRIES + 1):
        temperature = max(0.1, 0.7 - (attempt - 1) * 0.2)
        logger.info(
            f"Exercise writer attempt {attempt}/{MAX_RETRIES} (temp={temperature})")

        try:
            prompt = build_prompt(plan, exercise_skill, last_error)
            response = client.models.generate_content(
                model="gemini-2.0-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(temperature=temperature)
            )

            content = response.text

            # Step 1: Normalize
            content = normalize_content(content)

            # Step 2: Extract sections
            sections = extract_sections(content)
            dev_log(f"Sections found: {list(sections.keys())}")

            # Step 3: Structural validation
            struct_valid, missing_sections = validate_structure(sections)
            if not struct_valid:
                last_error = f"Missing sections: {missing_sections}"
                logger.warning(
                    f"Attempt {attempt} structural fail: {last_error}")
                continue

            # Step 4: Semantic validation
            sem_valid, sem_issues = validate_semantics(content, plan)
            if not sem_valid:
                last_error = f"Semantic issues: {sem_issues}"
                logger.warning(
                    f"Attempt {attempt} semantic fail: {last_error}")
                continue

            logger.info(
                f"Exercise writer succeeded [fingerprint={fingerprint}]")
            return content

        except Exception as e:
            last_error = f"Generation error: {e}"
            logger.warning(f"Attempt {attempt}: {last_error}")

    raise RuntimeError(
        f"Exercise writer failed after {MAX_RETRIES} attempts. "
        f"Last error: {last_error} [fingerprint={fingerprint}]"
    )


if __name__ == "__main__":
    sample_plan = {
        "topic": "SQL Injection",
        "difficulty": "beginner",
        "exercise_type": "web exploitation",
        "target_os": "Ubuntu 22.04",
        "estimated_time": "15-30 minutes",
        "prerequisites": ["Basic Linux", "HTTP fundamentals"],
        "learning_objectives": [
            "Identify vulnerable SQL queries",
            "Exploit a login bypass vulnerability",
            "Extract data using SQL Injection"
        ],
        "flag_count": 2,
        "planner_version": "1.0"
    }

    result = run_exercise_writer(sample_plan)
    print(result)
