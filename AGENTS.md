# Development instructions

1. Inspect relevant existing files before making changes. Never assume a file, function, API, database column, or dependency exists.
2. Preserve existing working functionality and architecture.
3. Reuse existing code wherever possible. Do not rewrite entire files unnecessarily.
4. Implement only the feature explicitly requested in the current task.
5. Read only relevant files. Avoid repeatedly scanning the entire repository.
6. Do not inspect virtual environments, `node_modules`, model weights, generated files, or binary assets unless required.
7. Do not invent API endpoints, credentials, railway integrations, datasets, or test results.
8. Clearly distinguish real integrations from simulated integrations.
9. Prefer lightweight, open-source, locally executable solutions.
10. Do not download large AI models, train models, or install heavy dependencies without approval.
11. Add dependencies only when necessary.
12. Run relevant targeted tests and existing regression tests when practical.
13. Never claim that an unexecuted test passed.
14. If blocked by missing credentials, dependencies, or external services, report the blocker.
15. Never expose secrets, passwords, tokens, or passenger personal data.
16. Do not perform destructive Git operations, force pushes, or unrelated formatting changes.
17. Keep responses concise. Do not output entire source files in chat.
18. Do not perform unrelated refactoring.
19. Limit repeated debugging attempts. If two reasonable attempts fail, report the blocker.
20. At the end of every implementation task:
    - Inspect `git status` and `git diff`.
    - Verify the changes.
    - Stage only files modified for the current task.
    - Create a descriptive Git commit.
    - Push to the current branch's configured GitHub upstream.
    - Never force push.
    - If tests fail, do not commit broken changes.
    - If pushing fails, report the actual error without claiming success.

Keep `.gitignore` configured to exclude virtual environments, caches, local databases, uploaded passenger media, secrets, model weights, and generated artifacts. Preserve existing necessary exclusions.
