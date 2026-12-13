#!/bin/sh
# Ansible ellenőrzés: lint + syntax-check. Linuxon/WSL-ben közvetlenül,
# Windows alatt Dockerrel:
#   docker run --rm -v "$PWD:/work" -w /work python:3.12-slim sh /work/scripts/check-ansible.sh
set -eu
cd "$(dirname "$0")/.."

python -m pip install --quiet "ansible-core>=2.17" "ansible-lint>=24.6"
ansible-galaxy collection install -r ansible/requirements.yml > /dev/null

echo "=== ansible-lint ==="
lint=0
ansible-lint ansible/ || lint=$?

echo "=== syntax-check ==="
syntax=0
ansible-playbook --syntax-check -i ansible/inventory.example.ini ansible/site.yml || syntax=$?

echo "lint_exit=$lint syntax_exit=$syntax"
[ "$lint" -eq 0 ] && [ "$syntax" -eq 0 ]
