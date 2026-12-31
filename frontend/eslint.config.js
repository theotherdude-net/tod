import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  {
    files: ['src/**/*.tsx'],
    ignores: ['src/components/ui/native-select.tsx', '**/*.test.tsx'],
    rules: { 'no-restricted-syntax': ['error', { selector: 'JSXOpeningElement[name.name="select"]', message: 'Use NativeSelect or Select for consistent keyboard and touch controls.' }] },
  },
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      ecmaVersion: 2020,
      globals: globals.browser,
    },
  },
])
