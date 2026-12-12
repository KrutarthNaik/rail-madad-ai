# Development Instructions

## Existing Stack
FastAPI, Python, SQLAlchemy, SQLite/PostgreSQL, HTML, CSS, vanilla JavaScript, CLIP, Faster-Whisper, OpenCV, and Tesseract OCR.

## Development Rules
1. Implement only the feature explicitly requested in the current task.
2. Inspect only relevant files and dependencies before making changes. Never assume a file, function, API, database column, or dependency exists, and do not repeatedly analyze the entire repository.
3. Do not inspect virtual environments, `node_modules`, model weights, generated files, or binary assets unless required.
4. Reuse existing functions, services, APIs, models, and UI components. Preserve existing working functionality and architecture; do not rewrite working code or entire files unnecessarily.
5. Do not change the technology stack.
6. Avoid unnecessary dependencies, paid APIs, and large or unrelated refactoring. Prefer lightweight, open-source, locally executable solutions, and do not download large AI models, train models, or install heavy dependencies without approval.
7. Maintain backward compatibility and existing database records.
8. Preserve authentication, authorization, and data privacy. Never expose secrets, passwords, tokens, or passenger personal data.
9. Use existing UI styling and responsive layouts.
10. Do not invent API endpoints, credentials, railway integrations, datasets, or test results. Clearly distinguish real integrations from simulated integrations.
11. Do not use browser automation unless necessary.
12. Run targeted tests for modified functionality and existing regression tests when practical. Never claim an unexecuted test passed.
13. Limit repeated debugging attempts: if blocked by missing credentials, dependencies, or external services, or if two reasonable attempts fail, report the blocker.
14. Keep explanations and implementation summaries concise; do not output entire source files in chat.
15. Never commit secrets, `.env` files, databases, uploaded passenger media, model weights, or generated caches. Keep `.gitignore` configured to exclude virtual environments, caches, local databases, uploaded passenger media, secrets, model weights, and generated artifacts, preserving existing exclusions.

## Mandatory Git Workflow
After every implementation:
1. Check `git status` and the current branch before editing.
2. Preserve unrelated existing user changes and avoid unrelated formatting changes.
3. Review the final `git diff` and verify the changes.
4. Stage all files created or modified for the requested task (and only those files).
5. Commit with a meaningful feature-specific message. Do not commit broken changes if tests fail.
6. Push to the configured GitHub remote and current branch.
7. Verify the push succeeded.
8. Never force-push, perform destructive Git operations, reset unrelated changes, or bypass failing tests.
9. If push fails, report the exact reason without claiming success.

## Task Response Format
For every task, return only:
- Implemented changes
- Modified files
- Test results
- Commit hash and push status
- Required manual configuration, if any
