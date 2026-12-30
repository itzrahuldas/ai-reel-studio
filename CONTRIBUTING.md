# Contributing

1. Read [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) to see how the parts fit together.
2. Start the app with the steps in the [README](README.md).
3. Make the change on a branch and add a test for it.
4. Run the checks that CI runs:

   ```bash
   cd apps/api && ruff check . && pytest
   cd apps/web && npm run lint && npm run typecheck && npm run build
   ```

5. If you add a setting, put it in `.env.example`. If users will notice the change, add a line to
   [`docs/CHANGELOG.md`](docs/CHANGELOG.md).
6. Open a pull request.
