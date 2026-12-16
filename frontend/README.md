# React + TypeScript + Vite

This template provides a minimal setup to get React working in Vite with HMR and some ESLint rules.

Currently, two official plugins are available:

- [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react) uses [Oxc](https://oxc.rs)
- [@vitejs/plugin-react-swc](https://github.com/vitejs/vite-plugin-react/blob/main/packages/plugin-react-swc) uses [SWC](https://swc.rs/)

## React Compiler

The React Compiler is not enabled on this template because of its impact on dev & build performances. To add it, see [this documentation](https://react.dev/learn/react-compiler/installation).

## Expanding the ESLint configuration

If you are developing a production application, we recommend updating the configuration to enable type-aware lint rules:

```js
export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      // Other configs...

      // Remove tseslint.configs.recommended and replace with this
      tseslint.configs.recommendedTypeChecked,
      // Alternatively, use this for stricter rules
      tseslint.configs.strictTypeChecked,
      // Optionally, add this for stylistic rules
      tseslint.configs.stylisticTypeChecked,

      // Other configs...
    ],
    languageOptions: {
      parserOptions: {
        project: ['./tsconfig.node.json', './tsconfig.app.json'],
        tsconfigRootDir: import.meta.dirname,
      },
      // other options...
    },
  },
])
```

You can also install [eslint-plugin-react-x](https://github.com/Rel1cx/eslint-react/tree/main/packages/plugins/eslint-plugin-react-x) and [eslint-plugin-react-dom](https://github.com/Rel1cx/eslint-react/tree/main/packages/plugins/eslint-plugin-react-dom) for React-specific lint rules:

```js
// eslint.config.js
import reactX from 'eslint-plugin-react-x'
import reactDom from 'eslint-plugin-react-dom'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      // Other configs...
      // Enable lint rules for React
      reactX.configs['recommended-typescript'],
      // Enable lint rules for React DOM
      reactDom.configs.recommended,
    ],
    languageOptions: {
      parserOptions: {
        project: ['./tsconfig.node.json', './tsconfig.app.json'],
        tsconfigRootDir: import.meta.dirname,
      },
      // other options...
    },
  },
])
```

## Settings

- `VITE_API_BASE_URL` (build time): base URL of the API when it is not on the same origin. There is no dev proxy, so `npm run dev` needs it, and the API must allow the page's origin.
  - Real data in development: load a local database with `make seed-dev` (see "Seeded local backend" in `backend/docs/testing.md`), start the API on it with `CORS_ALLOW_ORIGINS='["http://localhost:4173"]' CORS_ALLOW_CREDENTIALS=true SESSION_COOKIE_SECURE=false RATE_LIMIT_ENABLED=false`, then run `VITE_API_BASE_URL=http://localhost:8010 npm run dev` and open `http://localhost:4173`. Use `localhost` for both, not `127.0.0.1` for one, so login cookies stay same-site. `make seed-dev` prints the page URLs to review.
- `/site-config.json` (run time, optional): an operator-supplied file, not part of the image. It names the example record on the home page:

  ```json
  {"homeExampleRef": "spe_..."}
  ```

  The value is a molecule entry (`spe_...`) or reaction entry (`rxe_...`) ref. The site editors choose it; it is not a recommendation. When the file is missing, is not JSON, does not match this shape, or names a record the archive does not return under the current profile, the home page shows a "Browse molecules" link instead.
  - Development: create `frontend/public/site-config.json` (gitignored; never copied into the image).
  - Deployment: `scripts/ops/tckdb_frontend_deploy.sh` bind-mounts the file read-only at `/usr/share/nginx/html/site-config.json`. The path is `TCKDB_FRONTEND_SITE_CONFIG`, else `.site-config.json` in the repo checkout (gitignored), when that file exists, so a routine redeploy keeps the example. With neither, nothing is mounted and the server answers 404 for that path.
  - The file must be a regular file (no symlink, no `,` or `:` in its path) and readable by others (`chmod o+r`; nginx runs as uid 101). The script validates it on the host and again as served after the health check, and never prints it.
  - After editing the file, redeploy or run `docker restart tckdb-frontend`: a single-file bind mount keeps the old file until the container restarts.
