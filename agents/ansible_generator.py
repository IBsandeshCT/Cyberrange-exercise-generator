# agents/ansible_generator.py
# Ansible Generator Agent — production-grade v2
# Architecture: LLM generates → YAML parse → Ansible schema validate →
#               module whitelist → semantic flag validate → idempotency check → repair loop

import os
import re
import json
import logging
from typing import Optional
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

# Required top-level playbook keys
REQUIRED_PLAYBOOK_KEYS = ["name", "hosts", "become", "vars", "tasks"]
REQUIRED_VARS = ["exercise_name", "difficulty", "flag_value"]

# Module whitelist — only safe, idempotent Ansible modules allowed
ALLOWED_MODULES = {
    "apt", "copy", "service", "file", "user", "group",
    "template", "lineinfile", "blockinfile", "stat",
    "debug", "set_fact", "include_tasks", "meta"
}

# Modules that require idempotency guards when used
GUARDED_MODULES = {"shell", "command", "raw"}

# CyberRangeCZ flag placement requirements
FLAG_DEST = "/root/flag.txt"
FLAG_PERMISSIONS = "0400"


def load_skill(filename: str) -> str:
    skill_path = os.path.join("skills", filename)
    with open(skill_path, "r", encoding="utf-8") as f:
        return f.read()


def extract_yaml_block(text: str) -> str:
    """Extract YAML from fenced code block or raw text."""
    match = re.search(r"```(?:yaml)?\s*\n(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text.strip()


def get_task_module(task: dict) -> Optional[str]:
    """
    Identify which Ansible module a task uses.
    Skips meta-keys like 'name', 'when', 'register', 'notify'.
    """
    skip_keys = {"name", "when", "register", "notify", "loop", "with_items",
                 "become", "become_user", "tags", "ignore_errors"}
    for key in task:
        if key not in skip_keys:
            return key
    return None


def validate_task_structure(tasks: list) -> list[str]:
    """
    Validates each task has:
    - a name field
    - a recognisable module
    - module is whitelisted or has idempotency guards
    """
    issues = []
    for i, task in enumerate(tasks):
        if not isinstance(task, dict):
            issues.append(f"Task {i+1} is not a valid dict")
            continue

        # Every task must have a name
        if "name" not in task:
            issues.append(f"Task {i+1} missing 'name' field")

        module = get_task_module(task)

        if module is None:
            issues.append(
                f"Task {i+1} ('{task.get('name', 'unnamed')}') has no recognisable module")
            continue

        # Reject dangerous modules outright
        if module in GUARDED_MODULES:
            task_details = task.get(module, {})
            has_guard = (
                "creates" in str(task_details) or
                "removes" in str(task_details) or
                "changed_when" in task
            )
            if not has_guard:
                issues.append(
                    f"Task {i+1} uses '{module}' without idempotency guard "
                    f"(add 'creates', 'removes', or 'changed_when')"
                )

        # Warn on unknown modules
        elif module not in ALLOWED_MODULES:
            issues.append(
                f"Task {i+1} uses non-whitelisted module: '{module}'")

    return issues


def validate_flag_deployment(tasks: list, expected_flags: list) -> list[str]:
    """
    Semantic flag validator.
    Verifies copy module writes to correct path with correct permissions.
    """
    issues = []
    flag_tasks = [t for t in tasks if get_task_module(t) == "copy"]

    flag_deployed = False
    for task in flag_tasks:
        copy_args = task.get("copy", {})
        if isinstance(copy_args, dict):
            dest = copy_args.get("dest", "")
            mode = copy_args.get("mode", "")
            content = copy_args.get("content", "")

            if FLAG_DEST in dest:
                flag_deployed = True
                if mode and mode != FLAG_PERMISSIONS:
                    issues.append(
                        f"Flag file permissions should be '{FLAG_PERMISSIONS}', got '{mode}'"
                    )
                if content and "flag_value" not in content and "FLAG{" not in content:
                    issues.append(
                        "Flag copy task does not reference flag_value variable or FLAG{}")

    if not flag_deployed:
        issues.append(
            f"No flag deployment found at '{FLAG_DEST}' using copy module")

    return issues


def validate_cleanup(tasks: list) -> list[str]:
    """
    Semantic cleanup validator.
    Checks for file module with state: absent targeting /tmp or setup files.
    """
    issues = []
    cleanup_tasks = [
        t for t in tasks
        if get_task_module(t) == "file" and
        isinstance(t.get("file"), dict) and
        t["file"].get("state") == "absent"
    ]

    if not cleanup_tasks:
        issues.append(
            "No cleanup task found (need 'file' module with 'state: absent')"
        )

    return issues


def validate_idempotency(tasks: list) -> list[str]:
    """
    Static idempotency heuristic checks.
    Flags dangerous patterns that break idempotent runs.
    """
    issues = []
    for i, task in enumerate(tasks):
        module = get_task_module(task)
        task_name = task.get("name", f"Task {i+1}")

        if module in GUARDED_MODULES:
            task_body = str(task.get(module, ""))
            # Detect destructive operations outside /tmp
            if "rm -rf" in task_body and "/tmp" not in task_body:
                issues.append(
                    f"'{task_name}': destructive rm -rf outside /tmp")
            if "DROP TABLE" in task_body or "DROP DATABASE" in task_body:
                issues.append(
                    f"'{task_name}': destructive SQL operation in shell task")

    return issues


def inject_missing_cleanup(playbook: list) -> list:
    """
    Deterministic post-processor: injects cleanup task if missing.
    Avoids full regeneration for a single missing task.
    """
    tasks = playbook[0].get("tasks", [])
    has_cleanup = any(
        get_task_module(t) == "file" and
        isinstance(t.get("file"), dict) and
        t["file"].get("state") == "absent"
        for t in tasks
    )

    if not has_cleanup:
        logger.info("Injecting missing cleanup task deterministically")
        tasks.append({
            "name": "Cleanup temporary setup files",
            "file": {
                "path": "/tmp/lab_setup",
                "state": "absent"
            }
        })
        playbook[0]["tasks"] = tasks

    return playbook


def validate_playbook(playbook_str: str, plan: dict, exercise_content: str) -> tuple[bool, list[str]]:
    """
    Full validation pipeline:
    1. YAML syntax
    2. Required keys
    3. Task structure + module whitelist
    4. Flag deployment semantics
    5. Cleanup presence
    6. Idempotency heuristics
    """
    all_issues = []

    # YAML syntax
    try:
        parsed = yaml.safe_load(playbook_str)
    except yaml.YAMLError as e:
        return False, [f"Invalid YAML syntax: {e}"]

    if not isinstance(parsed, list) or len(parsed) == 0:
        return False, ["Playbook must be a YAML list with at least one play"]

    play = parsed[0]

    # Required top-level keys
    for key in REQUIRED_PLAYBOOK_KEYS:
        if key not in play:
            all_issues.append(f"Missing required top-level key: '{key}'")

    # Required vars
    for var in REQUIRED_VARS:
        if var not in play.get("vars", {}):
            all_issues.append(f"Missing required var: '{var}'")

    tasks = play.get("tasks", [])
    if not tasks:
        all_issues.append("Tasks list is empty")
        return False, all_issues

    # Extract expected flags from exercise content
    expected_flags = re.findall(r"FLAG\{[^}]+\}", exercise_content)

    # Run all validators
    all_issues += validate_task_structure(tasks)
    all_issues += validate_flag_deployment(tasks, expected_flags)
    all_issues += validate_cleanup(tasks)
    all_issues += validate_idempotency(tasks)

    return len(all_issues) == 0, all_issues


def build_prompt(plan: dict, exercise_content: str, ansible_skill: str,
                 last_error: Optional[str] = None) -> str:
    flags = re.findall(r"FLAG\{[^}]+\}", exercise_content)
    primary_flag = flags[0] if flags else "FLAG{exercise_complete}"

    prompt = f"""
You are a DevSecOps engineer generating Ansible playbooks for CyberRangeCZ.

Follow this scaffolding guide:
{ansible_skill}

Generate a complete Ansible playbook for:
- Topic: {plan['topic']}
- Difficulty: {plan['difficulty']}
- Target OS: {plan['target_os']}
- Primary Flag: {primary_flag}
- All Flags: {json.dumps(flags)}

Mandatory requirements:
- hosts: targets
- become: yes
- vars must include: exercise_name, difficulty, flag_value
- Install all packages needed for {plan['topic']}
- Deploy realistic vulnerable environment
- Plant flag using copy module at /root/flag.txt with mode 0400
- Start and enable all required services using service module
- End with cleanup task using file module with state: absent
- Use ONLY these modules: apt, copy, service, file, user, group, template, lineinfile
- Every task MUST have a 'name' field
- Be fully idempotent — no shell/command without creates or changed_when
- Output ONLY valid YAML inside a ```yaml code block
"""

    if last_error:
        prompt += f"""

PREVIOUS ATTEMPT FAILED.
Specific issues to fix: {last_error}
Do NOT regenerate from scratch. Fix only the listed issues.
"""
    return prompt


def run_ansible_generator(plan: dict, exercise_content: str) -> str:
    """
    Main entry point.
    LLM generates → extract → validate → post-process → repair loop
    """
    ansible_skill = load_skill("ansible-scaffold.md")
    last_error = None

    for attempt in range(1, MAX_RETRIES + 1):
        temperature = max(0.0, 0.3 - (attempt - 1) * 0.1)
        logger.info(
            f"Ansible generator attempt {attempt}/{MAX_RETRIES} (temp={temperature})")

        try:
            prompt = build_prompt(plan, exercise_content,
                                  ansible_skill, last_error)
            response = client.models.generate_content(
                model="gemini-2.0-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(temperature=temperature)
            )

            raw = response.text
            dev_log(f"Raw output preview: {raw[:300]}")

            # Step 1: Extract YAML
            playbook_str = extract_yaml_block(raw)

            # Step 2: Parse to apply post-processor
            parsed = yaml.safe_load(playbook_str)

            # Step 3: Deterministic post-processor — inject cleanup if missing
            parsed = inject_missing_cleanup(parsed)
            playbook_str = yaml.dump(
                parsed, default_flow_style=False, allow_unicode=True)

            # Step 4: Full validation pipeline
            is_valid, issues = validate_playbook(
                playbook_str, plan, exercise_content)

            if not is_valid:
                last_error = f"Validation issues: {issues}"
                logger.warning(f"Attempt {attempt}: {last_error}")
                continue

            logger.info("Ansible generator succeeded.")
            return playbook_str

        except Exception as e:
            last_error = f"Generation error: {e}"
            logger.warning(f"Attempt {attempt}: {last_error}")

    raise RuntimeError(
        f"Ansible generator failed after {MAX_RETRIES} attempts. Last error: {last_error}"
    )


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
## Tasks
Task 1: Bypass login
FLAG{login_bypassed}
Task 2: Extract database
FLAG{database_dumped}
"""

    result = run_ansible_generator(sample_plan, sample_exercise)
    print(result)
