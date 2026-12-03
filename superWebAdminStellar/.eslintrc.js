module.exports = {
  root: true,
  env: {
    node: true
  },
  'extends': [
    'plugin:vue/vue3-essential',
    'eslint:recommended',
    '@vue/typescript/recommended'
  ],
  parserOptions: {
    ecmaVersion: 2020
  },
  globals: {
    defineProps: 'readonly',
    defineEmits: 'readonly',
    defineExpose: 'readonly',
    withDefaults: 'readonly'
  },
  rules: {
    'no-console': process.env.NODE_ENV === 'production' ? 'warn' : 'off',
    'no-debugger': process.env.NODE_ENV === 'production' ? 'warn' : 'off'
  },
  overrides: [
    {
      // Task 12.6: application code must not print signatures, keys, tokens or
      // full payloads. The rule lives in `eslint-rules/` and is loaded through
      // `--rulesdir` (see the `lint` script); diagnostics go through
      // `src/services/logger.ts`, which redacts before printing.
      files: ['src/**/*.{js,ts,vue}'],
      rules: {
        'no-sensitive-logging': 'error'
      }
    }
  ]
}
