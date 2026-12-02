---
name: tokenscope-pr
description: Safe push and Pull Request checklist for Cuong102904/tokenscope (customer remote, Cuong102904 GH token, never origin or main).
---

# tokenscope PR Checklist

1. Verify `scripts/harness/verify.sh --full` passed on the final commit.
2. Confirm you are NOT on `main` (`git branch --show-current`).
3. Push ONLY to the `customer` remote (never `origin`, never `main`):
   ```sh
   git push customer "$(git branch --show-current)"
   ```
4. Create the PR explicitly against `Cuong102904/tokenscope` using the `Cuong102904` GitHub token:
   ```sh
   GH_TOKEN=$(gh auth token -u Cuong102904) gh pr create -R Cuong102904/tokenscope --base main --head "$(git branch --show-current)"
   ```
5. Never merge PRs; the repository owner merges. If stacking PRs, note the merge order in the PR description.
