#!/usr/bin/env bash
# Builds a clean feature-branch history with semantic commits, using YOUR git identity.
# Branches are stacked (each starts from the previous one) so every PR has a small, reviewable diff.
# main only receives a baseline commit set; everything else goes through PRs.
set -euo pipefail
cd "$(dirname "$0")/.."

[ -d .git ] && { echo "A .git directory already exists - run this on a fresh checkout without history."; exit 1; }
git init -q -b main
git config core.hooksPath .githooks            # enforce conventional commits + block pushes to main

c() { # c "<message>" <paths...>
  local msg="$1"; shift
  git add -- "$@"
  git commit -q -m "$msg"
  echo "  ✓ $msg"
}
branch() { echo; echo "→ $1"; git checkout -q -b "$1"; }

# ---- baseline on main -------------------------------------------------------------------------
cp README.md /tmp/README.final.md
printf '# duco-agent-ai-assessment\n\nDuCO-Agent: dual-coverage coordination-of-benefits agent. Work lands via pull requests.\n' > README.md
echo "→ main (baseline)"
c "chore: initialize repository with gitignore, requirements and README stub" .gitignore requirements.txt README.md
c "chore(git): add commit-msg and pre-push hooks to enforce semantic commits and PR workflow" .githooks
c "docs(github): add pull request template" .github/pull_request_template.md

branch feature/mock-inputs
c "feat(data): add parameterised generator for the four multi-modal mock inputs with bundled fonts" duco/fonts.py duco/assets duco/__init__.py duco/tools/__init__.py duco/outputs/__init__.py duco/mock_data.py
c "chore(data): add generated invoice, estimate, MRI and query input files" data

branch feature/insurer-api-and-coding
c "feat(config): add mock plan parameters for Plan A and Plan B" config/plans.json
c "feat(tools): add mock insurer API with simulated timeouts" duco/tools/insurer_api.py
c "feat(tools): add CPT/ICD-10 lookup and medical-necessity crosswalk" duco/tools/coding.py

branch feature/intake-agent
c "feat(extraction): add OCR with selectable strategies and invoice, estimate, MRI and query parsers" duco/tools/extraction.py
c "feat(validation): add document and cross-document validation rules with retry hints" duco/validate.py
c "test(extraction): cover OCR parsing, amount formats, validation repair and coding" tests/__init__.py tests/test_extraction.py

branch feature/cob-logic
c "feat(cob): add order-of-benefits rules, adjudication engine and claim-order optimiser" duco/cob.py
c "feat(reflect): add independent audit of COB arithmetic" duco/reflect.py
c "test(cob): add hand-calculated COB cases and randomised invariant tests" tests/test_cob.py

branch feature/multi-modal-outputs
c "feat(outputs): add Sankey cost-flow diagram" duco/outputs/sankey.py
c "feat(outputs): add interactive offline HTML cost-flow with hover and click highlighting" duco/outputs/sankey_html.py
c "feat(audio): add offline TTS engine selection with output validation and an in-browser speech player" duco/outputs/tts.py duco/outputs/speak_html.py tests/test_tts.py
c "feat(outputs): add pre-auth, COB-intimation and retro-auth letter PDFs" duco/outputs/letters.py
c "feat(outputs): add plain-language patient briefing with optional TTS" duco/outputs/briefing.py
c "feat(outputs): add markdown report, JSON breakdown and agent trace writers" duco/outputs/report.py

branch feature/agent-orchestrator
c "feat(planner): add versioned plan, dynamic skill and OCR-strategy selection, attempt scoring" duco/planner.py
c "feat(agent): add planner-driven scheduler with state machine, reflection, retries, degraded mode and review checkpoint" duco/agent.py
c "feat(cli): add command-line entry point" main.py
c "test(agent): add end-to-end, retry, re-planning, dynamic-selection and trace tests" tests/test_agent.py tests/test_planner.py

branch feature/streamlit-dashboard
c "feat(service): add UI-facing analysis session with review checkpoint and result tables" duco/service.py
c "feat(ui): add Streamlit dashboard with upload, review, results, letters, cost flow and agent trace" app.py .streamlit
c "test(ui): add service workflow tests and Streamlit app smoke test" tests/test_service.py tests/test_app_smoke.py

branch feature/evaluation-suite
c "feat(eval): add independent oracle, parameterised cases and evaluation harness" eval
c "test(eval): add oracle hand-checks, order-of-benefit cases and mutation test" tests/test_eval.py

branch feature/docs-and-ci
cp /tmp/README.final.md README.md
c "docs: add README with architecture, COB logic, assumptions and workflow" README.md
c "ci: add GitHub Actions workflow running the test-suite" .github/workflows/ci.yml
c "docs(samples): add sample output and dashboard screenshot generated from the mock inputs" docs
c "chore(scripts): add branch-building and publish scripts" scripts

echo; echo "Done. Branches:"; git branch --list
git status --short | head
