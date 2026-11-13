import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import globals from "globals";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "node_modules"] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.strict],
    files: ["**/*.{ts,tsx}"],
    languageOptions: { ecmaVersion: 2022, globals: globals.browser },
    plugins: { "react-hooks": reactHooks },
    rules: {
      ...reactHooks.configs.recommended.rules,
      // XSS (§49): React escapes text; raw HTML injection is never allowed in the admin web.
      "no-restricted-syntax": [
        "error",
        {
          selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message: "Raw HTML is never rendered in the admin web (XSS, §49).",
        },
        {
          selector: "JSXAttribute[name.name='style']",
          message: "Inline styles are blocked by the admin CSP; use a CSS class.",
        },
        {
          selector: "MemberExpression[property.name='innerHTML']",
          message: "innerHTML is never used in the admin web (XSS, §49).",
        },
      ],
      "no-eval": "error",
      "no-implied-eval": "error",
    },
  },
);
