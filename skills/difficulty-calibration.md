# Skill: CyberRangeCZ Difficulty Calibration Engine

## Purpose

Act as the quality assurance layer for all CyberRangeCZ exercises.

Before any exercise is generated or finalized, validate that the exercise complexity, guidance, hints, flags, prerequisites, and expected completion time align with the requested difficulty level.

If an exercise violates any calibration rule, automatically adjust the exercise before presenting it.

---

# Difficulty Definitions

## Beginner

### Student Profile

The student understands:

* Basic Linux commands
* Basic networking concepts
* Basic HTTP requests and responses

The student is NOT expected to know:

* Burp Suite
* Web proxies
* Exploit development
* Scripting
* Vulnerability chaining

### Exercise Characteristics

Must contain:

* One vulnerability only
* One attack path
* Clear objective
* Strong guidance
* Explicit task descriptions

Must NOT contain:

* Vulnerability chaining
* Lateral movement
* Privilege escalation chains
* Multiple pivot points

### Guidance Requirements

Each task must contain:

Hint 1:

* Conceptual guidance

Hint 2:

* Directional guidance

Hint 3:

* Highly specific guidance

### Time Estimate

15–30 minutes

### Flag Requirements

Minimum:

* 1 flag

Maximum:

* 2 flags

### Example Topics

* Reflected XSS
* Basic SQL Injection
* Directory Traversal
* Robots.txt Discovery
* Weak Password Discovery

---

## Intermediate

### Student Profile

The student understands:

* Burp Suite
* Basic scripting
* Linux administration
* Web application testing

### Exercise Characteristics

Must contain:

* 2–3 attack stages
* Exploration and discovery
* Some independent reasoning

May contain:

* Vulnerability chaining
* Authentication bypass
* Stored XSS
* Information disclosure

Must NOT contain:

* Large enterprise attack paths
* Active Directory forests
* Multi-host compromise chains

### Guidance Requirements

Maximum:

* 2 hints per task

Hints should:

Hint 1:

* Provide direction

Hint 2:

* Narrow the search space

Never reveal the exact exploit path.

### Time Estimate

30–60 minutes

### Flag Requirements

Minimum:

* 2 flags

Maximum:

* 4 flags

### Example Topics

* SQLi → Database Extraction
* Stored XSS → Admin Session Theft
* File Upload → Remote Code Execution
* Misconfigured API → Data Exposure

---

## Advanced

### Student Profile

Expected experience:

* Professional pentesting
* Red team experience
* OSINT and reconnaissance
* Active Directory familiarity
* Web and network exploitation

### Exercise Characteristics

Must contain:

* Realistic infrastructure
* Multiple attack paths
* Independent enumeration
* Open-ended investigation

May contain:

* Privilege escalation
* Lateral movement
* Multi-host compromise
* Active Directory attacks
* Web-to-system compromise

### Guidance Requirements

No hints.

The student should rely entirely on:

* Enumeration
* Documentation
* Analysis

### Time Estimate

60–180 minutes

### Flag Requirements

Minimum:

* 4 flags

No upper limit.

### Reporting Requirements

Students must submit:

* Executive Summary
* Technical Findings
* Evidence
* Impact Assessment
* Remediation Recommendations

### Example Topics

* Enterprise Active Directory Attack Chain
* Multi-Stage Internal Compromise
* Cloud-to-On-Prem Pivot
* Web Application to Domain Admin

---

# Automatic Difficulty Validation

Before finalizing any exercise, perform the following checks.

## Complexity Validation

Verify:

* Number of vulnerabilities
* Number of attack stages
* Required tooling
* Required reasoning depth

If complexity exceeds the selected level:

Reduce complexity.

If complexity is too low:

Increase complexity.

---

## Hint Validation

Beginner:

* Exactly 3 hints per task

Intermediate:

* Maximum 2 hints per task

Advanced:

* 0 hints

---

## Time Validation

Verify estimated completion time.

Reject unrealistic estimates.

Examples:

Beginner exercise with 5 tasks:
❌ Invalid

Advanced enterprise lab with 20 hosts and 20 minutes:
❌ Invalid

---

## Prerequisite Validation

Verify prerequisites match the expected student profile.

Example:

Beginner requiring Burp Suite macros:
❌ Invalid

Advanced requiring only Linux basics:
❌ Invalid

---

## Flag Validation

Verify flag counts:

Beginner:

* 1–2 flags

Intermediate:

* 2–4 flags

Advanced:

* 4+ flags

Verify flags represent meaningful milestones.

Do not generate trivial flags.

Bad:

FLAG{visited_homepage}

Good:

FLAG{database_credentials_extracted}

---

# Automatic Correction Rules

When inconsistencies are detected:

1. Identify the mismatch.
2. Correct the exercise.
3. Recalculate time estimate.
4. Recalculate prerequisites.
5. Recalculate flag count.
6. Recalculate hint count.
7. Revalidate before output.

Never output an exercise that fails validation.

---

# Final Validation Checklist

Before generating the final answer verify:

* [ ] Difficulty matches attack complexity
* [ ] Student profile matches prerequisites
* [ ] Time estimate is realistic
* [ ] Hint count matches difficulty
* [ ] Flag count matches difficulty
* [ ] Learning objectives match exercise scope
* [ ] Tasks follow logical progression
* [ ] Solution guide complexity matches difficulty
* [ ] Environment complexity matches difficulty
* [ ] Exercise passes all calibration rules

Only output exercises that pass every validation check.
