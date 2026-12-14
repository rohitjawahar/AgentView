#!/usr/bin/env bash
set -euo pipefail

export PYTHONUTF8=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${REPO_ROOT}/.venv"
VENV_PYTHON="${VENV_DIR}/bin/python"
VENV_PLAYWRIGHT="${VENV_DIR}/bin/playwright"

echo "[agentview] Repository root: ${REPO_ROOT}"

# 1. Create or reuse .venv
if [ ! -x "${VENV_PYTHON}" ]; then
  if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
  elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="python"
  else
    echo "[agentview] Error: Python 3.10+ is required, but neither 'python3' nor 'python' was found on PATH." >&2
    exit 1
  fi
  echo "[agentview] Creating virtual environment at ${VENV_DIR}..."
  "${PYTHON_BIN}" -m venv "${VENV_DIR}"
else
  echo "[agentview] Reusing existing virtual environment at ${VENV_DIR}."
fi

if [ ! -x "${VENV_PYTHON}" ]; then
  echo "[agentview] Error: Expected virtual environment Python at '${VENV_PYTHON}', but it was not found." >&2
  exit 1
fi

# 2. Upgrade pip cleanly (optional / non-fatal)
echo "[agentview] Upgrading pip (optional)..."
if ! "${VENV_PYTHON}" -m pip install --upgrade pip; then
  echo "[agentview] Warning: pip upgrade failed; continuing with existing pip." >&2
fi

# 3. Install AgentView in editable mode
echo "[agentview] Installing AgentView package in editable mode..."
"${VENV_PYTHON}" -m pip install -e "${REPO_ROOT}"

# 4. Check system Chrome / Chromium / Edge and ensure Playwright Chromium is installed
DETECTED_BROWSERS=()

for cmd in google-chrome google-chrome-stable chromium chromium-browser microsoft-edge microsoft-edge-stable; do
  if command -v "${cmd}" >/dev/null 2>&1; then
    DETECTED_BROWSERS+=("$(command -v "${cmd}")")
  fi
done

for app_path in \
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  "/Applications/Chromium.app/Contents/MacOS/Chromium" \
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"; do
  if [ -x "${app_path}" ]; then
    DETECTED_BROWSERS+=("${app_path}")
  fi
done

if [ "${#DETECTED_BROWSERS[@]}" -gt 0 ]; then
  echo "[agentview] Detected system Chromium browser(s):"
  for browser in "${DETECTED_BROWSERS[@]}"; do
    echo "  - ${browser}"
  done
  echo "[agentview] Ensuring Playwright Chromium runtime is also ready..."
else
  echo "[agentview] No system Chrome, Chromium, or Edge detected in standard paths; installing Playwright Chromium runtime..."
fi

if [ -x "${VENV_PLAYWRIGHT}" ]; then
  "${VENV_PLAYWRIGHT}" install chromium
else
  "${VENV_PYTHON}" -m playwright install chromium
fi

# 5. Safely symlink repository into agent skill directories
SKILL_LINKS=(
  "${HOME}/.claude/skills/agentview"
  "${HOME}/.gemini/skills/agentview"
  "${HOME}/.codex/skills/agentview"
  "${HOME}/.cursor/skills/agentview"
)

for link_path in "${SKILL_LINKS[@]}"; do
  parent_dir="$(dirname "${link_path}")"
  mkdir -p "${parent_dir}"

  if [ -e "${link_path}" ] && [ ! -L "${link_path}" ]; then
    echo "[agentview] Warning: skipping '${link_path}' because a non-symlink file or directory already exists. Move or remove it manually to link AgentView." >&2
    continue
  fi

  ln -sfn "${REPO_ROOT}" "${link_path}"
  echo "[agentview] Linked ${link_path} -> ${REPO_ROOT}"
done

echo ""
echo "[agentview] Installation complete."
echo "[agentview] Run an audit with:"
echo "  PYTHONUTF8=1 \"${VENV_PYTHON}\" \"${REPO_ROOT}/scripts/run_audit.py\" audit \"https://example.com\" --viewport desktop --fast --out-dir ./.agentview-out"
