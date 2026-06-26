# CyberRangeCZ Ansible Playbook Skill

## Trigger conditions

Use this skill whenever the user asks to:
- Write, create, or generate an Ansible playbook for a cyber range or lab
- Set up a CyberRangeCZ exercise or sandbox environment
- Provision a target machine for a cybersecurity training scenario
- Add tasks to an existing cyber range playbook

---

## Directory layout

Every exercise lives under its own folder and follows this structure exactly:

```
<exercise-name>/
├── topology.yml          # VM/network declaration
├── training.json         # lesson levels, answers, hints
└── ansible/
    ├── playbook.yml      # top-level orchestrator
    └── roles/
        ├── common/
        │   └── tasks/
        │       └── main.yml   # baseline packages, applied to all hosts
        └── <role-name>/       # one role per host type (server, attacker, client…)
            ├── files/         # static files deployed with copy module
            ├── handlers/
            │   └── main.yml
            ├── tasks/
            │   └── main.yml
            └── vars/
                └── main.yml
```

`playbook.yml` runs the `common` role first (all hosts), then each host-specific role in separate plays.

---

## Allowed modules

Only these modules may be used. No `shell`, `command`, or `raw` unless an idempotency guard (`creates:`, `removes:`, or `changed_when: false`) is present.

| Module | Typical use |
|---|---|
| `apt` | Package installation — always set `state: present`, `update_cache: true` on first install only |
| `copy` | Deploy static files, plant flags, write short inline content |
| `service` | Start/enable/reload services |
| `file` | Set permissions, create dirs, remove files (cleanup) |
| `template` | Jinja2-rendered config files |
| `lineinfile` | Edit single lines in config files |
| `user` | Create OS users with hashed passwords |
| `wait_for_connection` | First task in every play after `gather_facts: false` |

---

## Rules every playbook must follow

### 1. Every task must have a `name`
Names use sentence case and describe what is being done, not how:

```yaml
# correct
- name: Create admin user

# wrong — no name
- apt:
    name: nmap
```

### 2. `gather_facts: false` on every play
Discovery is slow and unreliable in Docker/sandbox environments. Always disable it:

```yaml
- name: Server configuration
  hosts: targets
  gather_facts: false
```

### 3. `wait_for_connection` as the first task of the first play
```yaml
- name: Common baseline on all hosts
  hosts: targets
  gather_facts: false
  tasks:
    - name: Wait for connection
      wait_for_connection:
        timeout: 30
  roles:
    - common
```

### 4. Plant flags with `copy`, mode `0400`, at `/root/flag.txt`
```yaml
- name: Plant flag
  copy:
    dest: /root/flag.txt
    content: "FLAG{your_flag_here}\n"
    mode: "0400"
```

Never use `shell` or `command` to write flags. Never use a different path.

### 5. Every playbook ends with a cleanup task
The final task in the last role must remove any intermediate files created during provisioning (raw lure files, temp archives, staging artefacts):

```yaml
- name: Cleanup - remove staging files
  file:
    path: "/home/{{ admin_user }}/{{ item }}"
    state: absent
  loop: "{{ lure_files }}"
```

If there is nothing to clean up, add a no-op placeholder that removes a known temp path to make the intent explicit.

### 6. `unsafe_writes: true` for any `lineinfile` touching `/etc/hosts`
Docker bind-mounts `/etc/hosts`; the default atomic rename (`RENAME(2)`) fails with `EBUSY`. Always add this:

```yaml
- name: Inject /etc/hosts aliases
  lineinfile:
    path: /etc/hosts
    line: "{{ item.value }} {{ item.key }}"
    state: present
    unsafe_writes: true
  loop: "{{ aliases | dict2items }}"
```

### 7. SSH config edits use `lineinfile` with `notify`
Always notify the SSH reload handler when editing `/etc/ssh/sshd_config`:

```yaml
- name: Enable SSH password authentication
  lineinfile:
    path: /etc/ssh/sshd_config
    regexp: '^#?PasswordAuthentication'
    line: 'PasswordAuthentication yes'
    state: present
  notify: Reload SSH
```

Handler in `handlers/main.yml`:
```yaml
- name: Reload SSH
  service:
    name: ssh
    state: reloaded
  ignore_errors: true
```

`ignore_errors: true` on the handler is required because Docker containers may not run systemd.

### 8. Services that may fail in Docker get `ignore_errors: true`
Kernel-dependent services (NFS, iptables, AppArmor) cannot start in unprivileged containers:

```yaml
- name: Start NFS service
  service:
    name: nfs-kernel-server
    state: started
    enabled: true
  ignore_errors: true
```

### 9. User passwords are always hashed inline
Never store plaintext passwords in task files. Use the `password_hash` filter:

```yaml
- name: Create admin user
  user:
    name: "{{ admin_user }}"
    password: "{{ admin_password | password_hash('sha512') }}"
    shell: /bin/bash
    create_home: true
    state: present
```

The plaintext value lives only in `vars/main.yml`.

### 10. `vars/main.yml` follows this schema
Every role's vars file uses the same three-key contract:

```yaml
aliases:       # dict — injected into /etc/hosts on this host
  server: "10.1.26.9"

routings: []   # list — reserved for future routing rules

lure_files:    # list — files staged in the role's files/ dir
  - invoice.txt
```

---

## Execution procedure — always follow this order

```bash
# 1. Syntax-check first — never skip this
ansible-playbook -i inventory.ini <path>/ansible/playbook.yml --syntax-check

# 2. Run only after syntax-check passes
ansible-playbook -i inventory.ini <path>/ansible/playbook.yml
```

Run from WSL when targeting Docker containers (inventory.ini uses port 2222, ansible_user=root):

```bash
wsl -d Ubuntu -- bash -c "cd /mnt/c/Users/sande/cyberrange-exercise-generator && \
  /home/sandesh/.local/bin/ansible-playbook -i inventory.ini <path>/ansible/playbook.yml --syntax-check && \
  /home/sandesh/.local/bin/ansible-playbook -i inventory.ini <path>/ansible/playbook.yml"
```

---

## topology.yml schema

```yaml
name: <exercise-name>
description: >
  One-paragraph description of the scenario.

hosts:
  - name: server
    base_image: ubuntu:22.04
    management_user: root
    interfaces:
      - network: target-switch
        ip: 10.1.26.9

networks:
  - name: target-switch
    cidr: 10.1.26.0/24
    accessible_by_user: true   # false if students must pivot through attacker VM
```

---

## training.json schema

```json
{
  "title": "...",
  "state": "RELEASED",
  "estimated_duration_minutes": 30,
  "prerequisites": [],
  "learning_outcomes": ["..."],
  "levels": [
    { "type": "INFO_LEVEL",     "title": "...", "content": "..." },
    { "type": "ACCESS_LEVEL",   "title": "...", "content": "..." },
    { "type": "TRAINING_LEVEL", "title": "...", "content": "...",
      "hint": "...", "answer": "...", "estimated_time_minutes": 5 }
  ]
}
```

Level types: `INFO_LEVEL` (no answer), `ACCESS_LEVEL` (credentials), `TRAINING_LEVEL` (has `answer` and `hint`).

---

## Checklist before declaring a playbook complete

- [ ] Syntax-check passed with zero errors
- [ ] Every task has a `name`
- [ ] `gather_facts: false` on every play
- [ ] `wait_for_connection` is the first task
- [ ] Flag planted via `copy` at `/root/flag.txt` mode `0400`
- [ ] Cleanup task is the last task
- [ ] All `/etc/hosts` `lineinfile` tasks have `unsafe_writes: true`
- [ ] SSH handler has `ignore_errors: true`
- [ ] Kernel-dependent services have `ignore_errors: true`
- [ ] No `shell`/`command`/`raw` without an idempotency guard
- [ ] Passwords stored only in `vars/main.yml`, hashed in tasks
- [ ] Playbook ran to completion against Docker target with 0 `failed`
