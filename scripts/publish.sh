#!/usr/bin/env bash
# Publishes to GitHub as a PRIVATE repo, grants access, protects main and opens stacked PRs.
# Prereqs: GitHub CLI (`gh auth login`), and the two reviewers' GitHub usernames:
#   SHREYAS_GH=<username of Shreyas Hegde>  VINAY_GH=<username of Vinay Kumar>  ./scripts/publish.sh
set -euo pipefail
cd "$(dirname "$0")/.."
: "${SHREYAS_GH:?set SHREYAS_GH to Shreyas Hegde's GitHub username}"
: "${VINAY_GH:?set VINAY_GH to Vinay Kumar's GitHub username}"
REPO=duco-agent-ai-assessment
command -v gh >/dev/null || { echo "Install the GitHub CLI first: https://cli.github.com"; exit 1; }
OWNER=$(gh api user -q .login)

echo "1) Creating PRIVATE repo $OWNER/$REPO (never public)"
gh repo create "$OWNER/$REPO" --private --source=. --remote=origin
VIS=$(gh repo view "$OWNER/$REPO" --json visibility -q .visibility)
[ "$VIS" = "PRIVATE" ] || { echo "Repository is $VIS - aborting"; exit 1; }

echo "2) Granting write access to $SHREYAS_GH and $VINAY_GH (invitations are sent)"
for u in "$SHREYAS_GH" "$VINAY_GH"; do
  gh api -X PUT "repos/$OWNER/$REPO/collaborators/$u" -f permission=push >/dev/null && echo "   invited $u"
done

echo "3) Pushing the baseline main (hook bypassed once - this is the only direct push)"
git push --no-verify -u origin main

echo "4) Protecting main (PR required, no force-push/deletion, applies to admins too)"
if ! gh api -X PUT "repos/$OWNER/$REPO/branches/main/protection" --input - >/dev/null <<'JSON'
{"required_status_checks":null,"enforce_admins":true,
 "required_pull_request_reviews":{"required_approving_review_count":0},
 "restrictions":null,"allow_force_pushes":false,"allow_deletions":false}
JSON
then
  echo "   ! Branch protection is not available for private repos on the GitHub Free plan."
  echo "     The local pre-push hook + PR-only workflow still prevent direct commits to main."
  echo "     (Upgrade to Pro/Team, or make the repo public ONLY if allowed - the task says never.)"
fi

echo "5) Pushing feature branches and opening stacked PRs"
declare -a BR=(
  "feature/mock-inputs|feat(data): mock multi-modal inputs"
  "feature/insurer-api-and-coding|feat(tools): mock insurer API and CPT/ICD lookup"
  "feature/intake-agent|feat(extraction): multi-modal intake and validation"
  "feature/cob-logic|feat(cob): COB rules, adjudication, optimiser and audit"
  "feature/multi-modal-outputs|feat(outputs): cost-flow diagram, letters, briefing, report"
  "feature/agent-orchestrator|feat(agent): agentic orchestrator with re-planning"
  "feature/streamlit-dashboard|feat(ui): Streamlit dashboard and service layer"
  "feature/evaluation-suite|feat(eval): evaluation set with independent oracle"
  "feature/docs-and-ci|docs: README, CI and sample output"
)
prev=main
for entry in "${BR[@]}"; do
  b="${entry%%|*}"; title="${entry#*|}"
  git push -u origin "$b"
  gh pr create --base "$prev" --head "$b" --title "$title" \
     --body "Part of the DuCO-Agent build (stacked PR, base: \`$prev\`). See README for design notes and assumptions."
  prev="$b"
done

echo; echo "Done. Review and merge the PRs IN ORDER (oldest first), e.g.:"
echo "  gh pr list; gh pr merge <number> --merge --delete-branch"
echo "GitHub retargets the next stacked PR to main when its base branch is deleted."
