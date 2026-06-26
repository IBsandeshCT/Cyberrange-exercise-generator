# agents/planner.py
# Planner Agent — production-grade v3
# Architecture: LLM proposes → deterministic enforcer → type coercion → Pydantic validates → retry with feedback

import os
import json
import logging
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, ValidationError
from google import genai
from google.genai import types
from dotenv import load_dotenv

load_dotenv()

# --- Logging (masks sensitive data in production) ---
ENV = os.getenv("ENV", "dev")
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def dev_log(msg: str):
    """Only log sensitive data in dev environment."""
    if ENV == "dev":
        logger.info(msg)


client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

# --- Taxonomy ---
VALID_TOPICS = [
    "SQL Injection",
    "Cross-Site Scripting (XSS)",
    "Command Injection",
    "Directory Traversal",
    "Privilege Escalation",
    "Web Enumeration",
    "Network Reconnaissance",
    "File Upload Vulnerability",
    "Authentication Bypass",
    "Active Directory Enumeration"
]

DIFFICULTY_LEVELS = ["beginner", "intermediate", "advanced"]

# Max topics before difficulty must be upgraded
DIFFICULTY_TOPIC_LIMITS = {
    "beginner": 1,
    "intermediate": 2,
    "advanced": 99
}

DIFFICULTY_UPGRADE_PATH = {
    "beginner": "intermediate",
    "intermediate": "advanced",
    "advanced": "advanced"
}

DEFAULTS = {
    "difficulty": "beginner",
    "target_os": "Ubuntu 22.04"
}

MAX_RETRIES = 3
CIRCUIT_BREAKER_THRESHOLD = 5
consecutive_failures = 0

# --- Pydantic Schema ---


class ExercisePlan(BaseModel):
    topic: str
    difficulty: str
    exercise_type: str
    target_os: str
    estimated_time: str
    prerequisites: List[str]
    learning_objectives: List[str]
    flag_count: int
    planner_version: str = "1.0"


def load_skill(filename: str) -> str:
    """Load a skill file to inject into the agent's context."""
    skill_path = os.path.join("skills", filename)
    with open(skill_path, "r", encoding="utf-8") as f:
        return f.read()


def extract_json_safe(text: str) -> Dict[str, Any]:
    """
    Safe JSON extractor using balanced brace counting.
    Avoids regex greediness issues with nested objects or multiple JSON blocks.
    """
    text = text.strip()

    # Strip markdown fences
    if "```" in text:
        lines = text.split("\n")
        lines = [l for l in lines if not l.strip().startswith("```")]
        text = "\n".join(lines)

    # Find first { and extract balanced braces
    start = text.find("{")
    if start == -1:
        raise ValueError("No opening brace found in response")

    depth = 0
    for i, char in enumerate(text[start:], start=start):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                candidate = text[start:i+1]
                return json.loads(candidate)

    raise ValueError("Unbalanced braces — could not extract valid JSON object")


def coerce_types(plan: Dict[str, Any]) -> Dict[str, Any]:
    """
    Type coercion layer before Pydantic validation.
    Handles LLM returning "3", 3.0, or "three" for numeric fields.
    """
    # Coerce flag_count to int
    raw_count = plan.get("flag_count", 1)
    try:
        plan["flag_count"] = int(float(str(raw_count)))
    except (ValueError, TypeError):
        logger.warning(
            f"Could not coerce flag_count '{raw_count}' to int — defaulting to 1")
        plan["flag_count"] = 1

    # Normalise difficulty to lowercase
    if isinstance(plan.get("difficulty"), str):
        plan["difficulty"] = plan["difficulty"].lower().strip()

    return plan


def enforce_constraints(plan: Dict[str, Any]) -> Dict[str, Any]:
    """
    Deterministic enforcement layer.
    All calibration rules enforced in code — never trust model self-certification.
    """
    # Topic enforcement
    if plan.get("topic") not in VALID_TOPICS:
        logger.warning(
            f"Invalid topic '{plan.get('topic')}' — defaulting to Web Enumeration")
        plan["topic"] = "Web Enumeration"

    # Difficulty enforcement
    if plan.get("difficulty") not in DIFFICULTY_LEVELS:
        logger.warning(
            f"Invalid difficulty '{plan.get('difficulty')}' — defaulting to beginner")
        plan["difficulty"] = DEFAULTS["difficulty"]

    # Deterministic difficulty upgrade based on topic count
    # Count how many valid topics appear in the exercise_type or topic fields
    combined = f"{plan.get('topic', '')} {plan.get('exercise_type', '')}".lower(
    )
    topic_count = sum(1 for t in VALID_TOPICS if t.lower() in combined)
    topic_count = max(topic_count, 1)  # minimum 1

    current_difficulty = plan["difficulty"]
    while topic_count > DIFFICULTY_TOPIC_LIMITS[current_difficulty]:
        upgraded = DIFFICULTY_UPGRADE_PATH[current_difficulty]
        logger.warning(
            f"Topic count {topic_count} exceeds limit for '{current_difficulty}' "
            f"— upgrading to '{upgraded}'"
        )
        current_difficulty = upgraded
    plan["difficulty"] = current_difficulty

    # Flag count enforcement (deterministic, not model-reported)
    flag_count = plan.get("flag_count", 1)
    if plan["difficulty"] == "beginner":
        plan["flag_count"] = max(1, min(flag_count, 2))
    elif plan["difficulty"] == "intermediate":
        plan["flag_count"] = max(2, min(flag_count, 4))
    else:
        plan["flag_count"] = max(flag_count, 4)

    # Defaults
    plan["target_os"] = plan.get("target_os") or DEFAULTS["target_os"]
    plan["planner_version"] = "1.0"

    return plan


def build_prompt(user_request: str, calibration_skill: str, last_error: Optional[str] = None) -> str:
    """
    Builds the planner prompt.
    On retries, injects the last error to improve convergence.
    """
    prompt = f"""
You are a cybersecurity exercise planner for the CyberRangeCZ platform.

Calibration rules:
{calibration_skill}

Valid topics (map request to exactly one):
{json.dumps(VALID_TOPICS, indent=2)}

Rules:
- beginner: 1 topic, 1-2 flags, 15-30 min
- intermediate: 2 topics max, 2-4 flags, 30-60 min
- advanced: no limit, 4+ flags, 60-180 min
- Default difficulty: beginner
- Default OS: Ubuntu 22.04

User request: "{user_request}"

Return ONLY a valid JSON object with these exact fields:
topic, difficulty, exercise_type, target_os, estimated_time,
prerequisites (list of strings), learning_objectives (list of strings), flag_count (integer)
"""
    if last_error:
        prompt += f"\n\nPREVIOUS ATTEMPT FAILED: {last_error}\nReturn ONLY valid JSON. No explanation. No markdown."

    return prompt


def run_planner(user_request: str) -> dict:
    """
    Main planner entry point.
    Circuit breaker → retry loop with feedback → enforce → coerce → validate.
    """
    global consecutive_failures

    # Circuit breaker
    if consecutive_failures >= CIRCUIT_BREAKER_THRESHOLD:
        raise RuntimeError(
            f"Circuit breaker open: {consecutive_failures} consecutive failures. "
            "Planner agent is suspended."
        )

    calibration_skill = load_skill("difficulty-calibration.md")
    last_error = None

    for attempt in range(1, MAX_RETRIES + 1):
        temperature = max(0.0, 0.3 - (attempt - 1) * 0.1)
        logger.info(
            f"Planner attempt {attempt}/{MAX_RETRIES} (temp={temperature})")

        try:
            prompt = build_prompt(user_request, calibration_skill, last_error)
            response = client.models.generate_content(
                model="gemini-2.0-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(temperature=temperature)
            )

            dev_log(f"Raw LLM output: {response.text[:300]}")

            # Step 1: Safe JSON extraction
            raw = extract_json_safe(response.text)
            dev_log(f"Extracted: {json.dumps(raw, indent=2)}")

            # Step 2: Type coercion
            coerced = coerce_types(raw)

            # Step 3: Deterministic enforcement
            fixed = enforce_constraints(coerced)
            dev_log(f"After enforcement: {json.dumps(fixed, indent=2)}")

            # Step 4: Pydantic schema validation
            plan = ExercisePlan.model_validate(fixed)

            # Success — reset circuit breaker
            consecutive_failures = 0
            logger.info("Planner succeeded.")
            return plan.model_dump()

        except (ValueError, json.JSONDecodeError) as e:
            last_error = f"JSON extraction failed: {e}"
            logger.warning(f"Attempt {attempt}: {last_error}")
        except ValidationError as e:
            last_error = f"Schema validation failed: {e}"
            logger.warning(f"Attempt {attempt}: {last_error}")

    # All retries exhausted
    consecutive_failures += 1
    raise RuntimeError(
        f"Planner failed after {MAX_RETRIES} attempts. Last error: {last_error}")


if __name__ == "__main__":
    result = run_planner("create a beginner SQL injection exercise")
    print(json.dumps(result, indent=2))
