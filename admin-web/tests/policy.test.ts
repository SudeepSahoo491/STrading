/** Source policies that keep the admin web compatible with its strict CSP and free of XSS sinks. */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
}

const root = join(__dirname, "..");
const sources = files(join(root, "src")).filter((path) => /\.(ts|tsx)$/.test(path));

describe("admin web source policy", () => {
  it("never renders raw HTML, uses inline styles or evaluates code", () => {
    expect(sources.length).toBeGreaterThan(5);
    for (const path of sources) {
      const code = readFileSync(path, "utf8");
      expect(code, path).not.toMatch(/dangerouslySetInnerHTML/);
      expect(code, path).not.toMatch(/\.innerHTML\s*=/);
      expect(code, path).not.toMatch(/\sstyle=\{/);
      expect(code, path).not.toMatch(/\beval\(|new Function\(/);
    }
  });

  it("never keeps tokens in browser storage or readable cookies", () => {
    for (const path of sources) {
      const code = readFileSync(path, "utf8");
      expect(code, path).not.toMatch(/localStorage|sessionStorage|document\.cookie/);
    }
  });

  it("serves no inline script from the page", () => {
    const html = readFileSync(join(root, "index.html"), "utf8");
    const scripts = html.match(/<script[^>]*>[\s\S]*?<\/script>/g) ?? [];
    expect(scripts.length).toBe(1);
    for (const script of scripts) {
      expect(script).toMatch(/src="/);
      expect(script.replace(/<script[^>]*>|<\/script>/g, "").trim()).toBe("");
    }
  });
});
