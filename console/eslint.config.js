// @ts-check
const eslint = require('@eslint/js');
const {defineConfig} = require('eslint/config');
const tseslint = require('typescript-eslint');
const angular = require('angular-eslint');

// C-FE-01: other people's text is rendered as text. No HTML sinks, no sanitizer bypasses, in code or templates.
const htmlSinks = [
  {selector: "MemberExpression[property.name=/^(innerHTML|outerHTML)$/]", message: 'Render text with interpolation, never innerHTML or outerHTML (C-FE-01).'},
  {selector: "CallExpression[callee.property.name=/^(insertAdjacentHTML|createContextualFragment)$/]", message: 'No HTML string sinks (C-FE-01).'},
  {selector: "CallExpression[callee.object.name='document'][callee.property.name=/^(write|writeln)$/]", message: 'No document.write (C-FE-01).'},
  {selector: "CallExpression[callee.property.name=/^bypassSecurityTrust/]", message: 'Sanitizer bypasses are not allowed (C-FE-01).'},
  {selector: "NewExpression[callee.name='Function']", message: 'No code from strings.'},
  {selector: "CallExpression[callee.name='eval']", message: 'No code from strings.'},
];
const storage = [
  {selector: "MemberExpression[object.name=/^(sessionStorage|indexedDB)$/]", message: 'No token or personal data in browser storage (C-FE-06); the console relies on the cookie.'},
];

module.exports = defineConfig([
  {ignores: ['projects/baton-ui/src/lib/api/schema.ts', 'projects/baton-ui/src/brand/**', 'dist/**', 'out-tsc/**']},
  {
    files: ['**/*.ts'],
    extends: [eslint.configs.recommended, tseslint.configs.recommended, tseslint.configs.stylistic, angular.configs.tsRecommended],
    processor: angular.processInlineTemplates,
    rules: {
      '@angular-eslint/directive-selector': ['error', {type: 'attribute', prefix: 'bt', style: 'camelCase'}],
      // Parts whose host must be a semantic element (an article, a header, a nav) use an attribute selector.
      '@angular-eslint/component-selector': ['error', {type: ['element', 'attribute'], prefix: 'bt', style: 'kebab-case'}],
      '@typescript-eslint/no-explicit-any': 'error',
      'no-restricted-syntax': ['error', ...htmlSinks, ...storage],
    },
  },
  {
    // Code that runs before any page loads takes the light part of the library, so the components only pages use
    // load with those pages instead of with the first screen.
    files: ['**/src/main.ts', '**/src/app/app*.ts', '**/src/app/core/**/*.ts', '**/src/app/shell/**/*.ts'],
    ignores: ['**/*.spec.ts'],
    rules: {
      'no-restricted-imports': ['error', {paths: [{name: 'baton-ui', message: "Import from 'baton-ui/core' in code that loads at start; 'baton-ui' brings every component into the first bundle."}]}],
    },
  },
  {
    files: ['**/*.spec.ts', '**/testing/**/*.ts'],
    rules: {'no-restricted-syntax': 'off'},
  },
  {
    // The end-to-end flows and their fixture server: a route handler keeps the arguments every handler is given,
    // and names the ones it does not read with a leading underscore.
    files: ['e2e/**/*.ts'],
    rules: {
      '@typescript-eslint/no-unused-vars': ['error', {argsIgnorePattern: '^_', varsIgnorePattern: '^_'}],
    },
  },
  {
    files: ['**/*.html'],
    extends: [angular.configs.templateRecommended, angular.configs.templateAccessibility],
    rules: {
      'no-restricted-syntax': [
        'error',
        {selector: "BoundAttribute[name=/^(innerHTML|outerHTML|srcdoc)$/]", message: 'Render text with interpolation, never [innerHTML] (C-FE-01).'},
      ],
      '@angular-eslint/template/prefer-control-flow': 'error',
      '@angular-eslint/template/prefer-self-closing-tags': 'error',
    },
  },
]);
