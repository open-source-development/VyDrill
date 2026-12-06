import postcss from "postcss";
import type { AtRule, ChildNode, Declaration, Plugin, Rule } from "postcss";

/** A custom-property table used while resolving a declaration. */
type Variables = Map<string, string>;

/** Find the closing parenthesis matching an opening one. */
function matchingParenthesis(value: string, open: number): number {
  let depth = 0;
  for (let index = open; index < value.length; index += 1) {
    if (value[index] === "(") depth += 1;
    if (value[index] === ")") {
      depth -= 1;
      if (depth === 0) return index;
    }
  }
  return -1;
}

/** Split a comma-separated CSS value without splitting nested functions. */
function splitTopLevel(value: string, separator = ","): string[] {
  const parts: string[] = [];
  let start = 0;
  let depth = 0;
  for (let index = 0; index < value.length; index += 1) {
    const character = value[index];
    if (character === "(") depth += 1;
    if (character === ")") depth = Math.max(0, depth - 1);
    if (character === separator && depth === 0) {
      parts.push(value.slice(start, index).trim());
      start = index + 1;
    }
  }
  parts.push(value.slice(start).trim());
  return parts;
}

/** Resolve a custom-property reference, including its fallback. */
function resolveVariables(value: string, variables: Variables): string {
  let result = value;
  let cursor = 0;

  while (cursor < result.length) {
    const start = result.indexOf("var(", cursor);
    if (start < 0) break;
    const end = matchingParenthesis(result, start + 3);
    if (end < 0) break;

    const content = result.slice(start + 4, end);
    const comma = splitTopLevel(content, ",");
    const name = comma[0]?.trim() ?? "";
    const fallback = comma.length > 1 ? comma.slice(1).join(",").trim() : undefined;
    const declared = variables.get(name);
    const replacement =
      declared === undefined || (declared === "initial" && fallback !== undefined)
        ? fallback
        : declared;

    if (replacement === undefined) {
      // An unknown variable would make Chromium 37 discard the whole
      // declaration. `initial` is the least surprising safe value.
      result = `${result.slice(0, start)}initial${result.slice(end + 1)}`;
      cursor = start + "initial".length;
      continue;
    }

    const resolved = resolveVariables(replacement, variables);
    result = `${result.slice(0, start)}${resolved}${result.slice(end + 1)}`;
    cursor = start + resolved.length;
  }

  return result;
}

/** Convert a modern media-range condition to Chromium 37's min/max syntax. */
function normalizeLegacyMediaParams(params: string): string {
  return params
    .replace(
      /\(\s*(width|height)\s*>=\s*([^)]+)\)/gi,
      (_match, feature: string, value: string) =>
        `(min-${feature.toLowerCase()}: ${value.trim()})`,
    )
    .replace(
      /\(\s*(width|height)\s*<=\s*([^)]+)\)/gi,
      (_match, feature: string, value: string) =>
        `(max-${feature.toLowerCase()}: ${value.trim()})`,
    );
}

/** Flatten layer, property and supports wrappers that Chromium 37 ignores. */
function flattenLegacyContainers(container: { nodes?: ChildNode[] }): void {
  const nodes = container.nodes;
  if (!nodes) return;

  for (const node of [...nodes]) {
    if (node.type === "atrule") {
      const rule = node as AtRule;
      if (rule.name === "property") {
        rule.remove();
        continue;
      }
      if (rule.name === "container") {
        // Chromium 37 has no container queries.  A width-based container
        // threshold is close enough to the viewport width for the layouts
        // that use it, so it becomes an ordinary media query.  A style or
        // scroll-state query has no useful old-browser equivalent and is
        // removed instead of leaving an unknown at-rule behind.
        const modern = rule.params.match(
          /\(\s*(width|height)\s*(>=|<=)\s*([^)]+)\)/i,
        );
        if (modern !== null) {
          const feature = modern[1].toLowerCase();
          const comparison = modern[2];
          const value = modern[3].trim();
          rule.name = "media";
          rule.params = `(${comparison === ">=" ? "min" : "max"}-${feature}: ${value})`;
          continue;
        }
        // The build that serves the old WebView writes the condition in the
        // ``min-width`` form.  Dropping those rules would silently remove
        // every wide layout from the old interface.
        const plain = rule.params.match(
          /\(\s*(min|max)-(width|height)\s*:\s*([^)]+)\)/i,
        );
        if (plain !== null) {
          rule.name = "media";
          rule.params = `(${plain[1].toLowerCase()}-${plain[2].toLowerCase()}: ${plain[3].trim()})`;
          continue;
        }
        rule.remove();
        continue;
      }
      if (rule.name === "media") {
        rule.params = normalizeLegacyMediaParams(rule.params);
        // Tailwind nests its colour fallbacks in @supports inside media
        // queries. Keep walking so those wrappers are removed as well.
        if ("nodes" in node) {
          flattenLegacyContainers(rule);
        }
        continue;
      }
      if (rule.name === "layer" || rule.name === "supports") {
        flattenLegacyContainers(rule);
        const children = rule.nodes ?? [];
        rule.replaceWith(...children);
        continue;
      }
    }
    if ("nodes" in node) {
      flattenLegacyContainers(node as { nodes?: ChildNode[] });
    }
  }
}

/** Whether one selector part names the document root. */
function isRootSelector(part: string): boolean {
  const normalized = part.trim();
  return normalized === ":root" || normalized === ":host";
}

/** Whether one selector part names the universal box. */
function isUniversalSelector(part: string): boolean {
  const normalized = part.trim();
  return normalized === "*" || normalized === "*, :before, :after" || normalized === "*,:before,:after";
}

/** Whether one selector part names the dark-theme root. */
function isDarkSelector(part: string): boolean {
  return part.trim() === ".dark";
}

/** Read the custom properties declared by one rule. */
function declaredVariables(rule: Rule): Variables {
  const values: Variables = new Map();
  rule.walkDecls((declaration) => {
    if (declaration.prop.startsWith("--")) {
      values.set(declaration.prop, declaration.value);
    }
  });
  return values;
}

/** Merge two variable tables, with the second table taking precedence. */
function mergeVariables(base: Variables, overrides: Variables): Variables {
  return new Map([...base, ...overrides]);
}

/** Expand :where() and :is(), which Chromium 37 does not understand. */
function expandLegacySelector(selector: string): string {
  let result = selector;

  for (const pseudo of [":where", ":is"]) {
    let changed = true;
    while (changed) {
      changed = false;
      const start = result.indexOf(`${pseudo}(`);
      if (start < 0) break;
      const end = matchingParenthesis(result, start + pseudo.length);
      if (end < 0) break;
      const inner = result.slice(start + pseudo.length + 1, end);
      const alternatives = splitTopLevel(inner);
      const before = result.slice(0, start);
      const after = result.slice(end + 1);
      result = alternatives.map((alternative) => `${before}${alternative}${after}`).join(",");
      changed = true;
    }
  }

  return result;
}

/** Parse the small set of colours used by Tailwind's generated rules. */
function parseColor(value: string): [number, number, number, number] | null {
  const normalized = value.trim().toLowerCase();
  if (normalized === "transparent") return [0, 0, 0, 0];
  if (normalized === "black") return [0, 0, 0, 1];
  if (normalized === "white") return [255, 255, 255, 1];

  const hex = normalized.match(/^#([0-9a-f]{3,8})$/i);
  if (hex) {
    const digits = hex[1];
    if (digits.length === 3 || digits.length === 4) {
      const expanded = digits
        .split("")
        .map((digit) => `${digit}${digit}`)
        .join("");
      return parseHex(expanded);
    }
    if (digits.length === 6 || digits.length === 8) return parseHex(digits);
  }

  const rgb = normalized.match(/^rgba?\((.*)\)$/i);
  if (rgb) {
    const body = rgb[1].replace(/\//g, " ");
    const parts = body
      .split(/[\s,]+/)
      .map((part) => part.trim())
      .filter(Boolean);
    if (parts.length < 3) return null;
    const channels = parts.slice(0, 3).map((part) =>
      part.endsWith("%")
        ? Math.round((Number.parseFloat(part) / 100) * 255)
        : Number.parseFloat(part),
    );
    if (channels.some((channel) => Number.isNaN(channel))) return null;
    let alpha = 1;
    if (parts[3] !== undefined) {
      alpha = parts[3].endsWith("%")
        ? Number.parseFloat(parts[3]) / 100
        : Number.parseFloat(parts[3]);
    }
    return [channels[0], channels[1], channels[2], alpha];
  }

  return null;
}

/** Parse a six- or eight-digit hexadecimal colour. */
function parseHex(digits: string): [number, number, number, number] {
  return [
    Number.parseInt(digits.slice(0, 2), 16),
    Number.parseInt(digits.slice(2, 4), 16),
    Number.parseInt(digits.slice(4, 6), 16),
    digits.length === 8 ? Number.parseInt(digits.slice(6, 8), 16) / 255 : 1,
  ];
}

/** Replace color-mix() with an ordinary rgba() colour. */
function replaceColorMix(value: string): string {
  let result = value;
  let cursor = 0;

  while (cursor < result.length) {
    const start = result.indexOf("color-mix(", cursor);
    if (start < 0) break;
    const end = matchingParenthesis(result, start + 9);
    if (end < 0) break;

    const parts = splitTopLevel(result.slice(start + 10, end));
    if (parts.length >= 3) {
      const first = parts[1].match(/^(.*?)(?:\s+([0-9.]+)%)?$/);
      const second = parts[2].match(/^(.*?)(?:\s+([0-9.]+)%)?$/);
      const firstColor = first ? parseColor(first[1]) : null;
      const secondColor = second ? parseColor(second[1]) : null;
      if (firstColor && secondColor) {
        const firstWeight = first?.[2] === undefined ? 50 : Number.parseFloat(first[2]);
        const secondWeight = second?.[2] === undefined ? 50 : Number.parseFloat(second[2]);
        const total = firstWeight + secondWeight || 1;
        const ratio = firstWeight / total;
        const channels = firstColor
          .slice(0, 3)
          .map((channel, index) => Math.round(channel * ratio + secondColor[index] * (1 - ratio)));
        const alpha = firstColor[3] * ratio + secondColor[3] * (1 - ratio);
        const replacement = `rgba(${channels[0]},${channels[1]},${channels[2]},${Number(alpha.toFixed(4))})`;
        result = `${result.slice(0, start)}${replacement}${result.slice(end + 1)}`;
        cursor = start + replacement.length;
        continue;
      }
    }

    cursor = start + 10;
  }

  return result;
}

/** Convert modern rgb() syntax into the comma form Chromium 37 accepts. */
function replaceModernRgb(value: string): string {
  return value.replace(
    /rgb\(\s*([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s*\/\s*([0-9.]+%?)\s*\)/gi,
    (_match, red: string, green: string, blue: string, alpha: string) => {
      const parsedAlpha = alpha.endsWith("%")
        ? Number.parseFloat(alpha) / 100
        : Number.parseFloat(alpha);
      return `rgba(${red},${green},${blue},${parsedAlpha})`;
    },
  );
}

/** One number with an optional unit, e.g. ``0.25rem`` or ``50%``. */
interface NumericTerm {
  value: number;
  unit: string;
}

const NUMBER_RE = /^[+-]?(?:\d+\.?\d*|\.\d+)([a-z%]*)$/i;

/** Read one number with its unit, or ``null`` when the text is not one. */
function readNumber(text: string): NumericTerm | null {
  const match = NUMBER_RE.exec(text.trim());
  if (match === null) return null;
  const value = Number.parseFloat(match[0]);
  if (!Number.isFinite(value)) return null;
  return { value, unit: (match[1] ?? "").toLowerCase() };
}

/** Write one number back into CSS, without a trailing ``.0``. */
function writeNumber(term: NumericTerm): string {
  const rounded = Math.round(term.value * 1e6) / 1e6;
  return `${rounded}${term.unit}`;
}

/**
 * Evaluate one arithmetic expression made of numbers and units.
 *
 * The expression is the inside of a ``calc()``: a sum or difference of
 * terms that share a unit, or a product or quotient of two terms.  An
 * expression that cannot be evaluated with certainty is returned unchanged,
 * because Chromium 37 understands ``calc()`` with additions, subtractions
 * and percentages on its own.
 */
function evaluateExpression(expression: string): string | null {
  const matched = expression.match(
    /[+-]?(?:\d+\.?\d*|\.\d+)(?:[a-z%]*)|[+\-*/]|[^+*/-]+/gi,
  );
  if (matched === null || matched.length === 0) return null;
  const tokens: string[] = matched
    .map((token) => token.trim())
    .filter((token) => token !== "");

  let index = 0;

  function readTerm(): NumericTerm | null {
    const token = tokens[index];
    if (token === undefined) return null;
    index += 1;
    if (token === "(") {
      const inner = readSum();
      if (inner === null || tokens[index] !== ")") return null;
      index += 1;
      return inner;
    }
    return readNumber(token);
  }

  function readProduct(): NumericTerm | null {
    let left = readTerm();
    if (left === null) return null;
    while (tokens[index] === "*" || tokens[index] === "/") {
      const operator = tokens[index];
      index += 1;
      const right = readTerm();
      if (right === null) return null;
      if (operator === "*") {
        // A product only makes sense when at most one side carries a unit.
        if (left.unit !== "" && right.unit !== "") return null;
        left = { value: left.value * right.value, unit: left.unit || right.unit };
      } else {
        if (right.value === 0 || right.unit !== "") return null;
        left = { value: left.value / right.value, unit: left.unit };
      }
    }
    return left;
  }

  function readSum(): NumericTerm | null {
    let left = readProduct();
    if (left === null) return null;
    while (tokens[index] === "+" || tokens[index] === "-") {
      const operator = tokens[index];
      index += 1;
      const right = readProduct();
      if (right === null) return null;
      // Only terms that share a unit can be added or subtracted.
      if (left.unit !== right.unit) return null;
      left = {
        value: operator === "+" ? left.value + right.value : left.value - right.value,
        unit: left.unit,
      };
    }
    return left;
  }

  const result = readSum();
  if (result === null || index !== tokens.length) return null;
  return writeNumber(result);
}

/**
 * Evaluate the arithmetic inside every ``calc()`` of a value.
 *
 * Tailwind writes its spacing tokens as ``calc(var(--spacing) * 3)``.  The
 * custom property is resolved before this runs, so the expression is a plain
 * multiplication of a length and a number — which Chromium 37 cannot
 * calculate and would discard, leaving the element without its spacing.
 */
function evaluateCalc(value: string): string {
  let result = value;
  let changed = true;
  while (changed) {
    changed = false;
    // The innermost call has no parentheses of its own.
    const match = /calc\(([^()]*)\)/i.exec(result);
    if (match === null) break;
    const evaluated = evaluateExpression(match[1]);
    const replacement = evaluated ?? match[0];
    result = `${result.slice(0, match.index)}${replacement}${result.slice(match.index + match[0].length)}`;
    changed = evaluated !== null;
  }
  return result;
}

/** Replace min(), max() and clamp() with a conservative legacy value. */
function replaceModernRangeFunctions(value: string): string {
  let result = value;
  for (const name of ["min", "max", "clamp"]) {
    let cursor = 0;
    while (cursor < result.length) {
      const start = result.indexOf(`${name}(`, cursor);
      if (start < 0) break;
      // ``minmax()`` contains ``max()``; the grid track must not be cut in
      // half by the range function that follows it.
      const before = result.slice(Math.max(0, start - 3), start).toLowerCase();
      if (before.endsWith("min")) {
        cursor = start + name.length;
        continue;
      }
      const end = matchingParenthesis(result, start + name.length);
      if (end < 0) break;
      const parts = splitTopLevel(result.slice(start + name.length + 1, end));
      const fallback = name === "clamp" ? (parts[1] ?? parts[0]) : name === "min" ? parts[0] : parts[0];
      result = `${result.slice(0, start)}${fallback ?? "none"}${result.slice(end + 1)}`;
      cursor = start + (fallback?.length ?? 4);
    }
  }
  return result;
}

/**
 * One column of a CSS grid, expressed as a flex track.
 *
 * ``grow`` is the fraction the column receives of the free space, ``basis``
 * the size it starts from.  A grid track such as ``minmax(0, 1.65fr)``
 * becomes a column that grows by 1.65 and starts at zero.
 */
interface GridColumn {
  grow: number;
  basis: string;
}

/** Read one grid track, e.g. ``1fr``, ``13rem`` or ``minmax(0, 1.65fr)``. */
function readGridTrack(track: string): GridColumn | null {
  const text = track.trim();
  if (text === "" || text === "none") return null;

  const minmax = /^minmax\((.*)\)$/i.exec(text);
  if (minmax !== null) {
    const parts = splitTopLevel(minmax[1]);
    if (parts.length !== 2) return null;
    const minimum = parts[0].trim();
    const maximum = parts[1].trim();
    const fraction = /^([\d.]+)fr$/i.exec(maximum);
    if (fraction !== null) {
      return { grow: Number.parseFloat(fraction[1]), basis: minimum };
    }
    const maximumLength = readNumber(maximum);
    if (maximumLength === null) return null;
    return { grow: 0, basis: maximum };
  }

  const fraction = /^([\d.]+)fr$/i.exec(text);
  if (fraction !== null) {
    return { grow: Number.parseFloat(fraction[1]), basis: "0" };
  }

  const length = readNumber(text);
  if (length === null) return null;
  return { grow: 0, basis: text };
}

/** Split a list of grid tracks, which are separated by spaces. */
function splitGridTracks(value: string): string[] {
  const parts: string[] = [];
  let current = "";
  let depth = 0;
  for (const character of value) {
    if (character === "(") depth += 1;
    if (character === ")") depth = Math.max(0, depth - 1);
    if (depth === 0 && /\s/.test(character)) {
      if (current !== "") parts.push(current);
      current = "";
      continue;
    }
    current += character;
  }
  if (current !== "") parts.push(current);
  return parts;
}

/** Read a whole ``grid-template-columns`` value into its columns. */
function readGridColumns(value: string): GridColumn[] | null {
  const text = value.trim();
  if (text === "" || text === "none") return null;

  const repeat = /^repeat\((.*)\)$/i.exec(text);
  if (repeat !== null) {
    const parts = splitTopLevel(repeat[1]);
    if (parts.length < 2) return null;
    const count = Number.parseInt(parts[0].trim(), 10);
    if (!Number.isFinite(count) || count < 1) return null;
    const track = readGridTrack(parts.slice(1).join(","));
    if (track === null) return null;
    return Array.from({ length: count }, () => ({ ...track }));
  }

  const columns: GridColumn[] = [];
  for (const part of splitGridTracks(text)) {
    const track = readGridTrack(part);
    if (track === null) return null;
    columns.push(track);
  }
  return columns.length > 0 ? columns : null;
}

/** The properties Chromium 37 needs instead of a grid column. */
function gridColumnDeclarations(column: GridColumn): Array<{ prop: string; value: string }> {
  return [
    { prop: "flex", value: `${column.grow} 1 ${column.basis}` },
    { prop: "max-width", value: column.grow > 0 ? "none" : column.basis },
    { prop: "min-width", value: "0" },
  ];
}

/** Convert declarations whose property or value Chromium 37 cannot parse. */
function normalizeDeclaration(declaration: Declaration): Declaration[] {
  const normalized: Declaration[] = [];

  // These properties either have no useful Chromium 37 equivalent or are
  // supplied by the hand-written compatibility stylesheet instead.
  const unsupportedProperties = new Set([
    "aspect-ratio",
    "backdrop-filter",
    "-webkit-backdrop-filter",
    "container",
    "container-name",
    "container-type",
    "text-wrap",
  ]);
  if (unsupportedProperties.has(declaration.prop)) return normalized;

  let value = declaration.value
    // Dynamic viewport units arrived long after Chromium 37.  The ordinary
    // viewport height is the closest safe value for a phone layout.
    .replace(/(?:dvh|svh|lvh)/gi, "vh")
    // The line-height unit is newer too.  The interface's base line height
    // is 1.55, so one ``lh`` is represented by that value.
    .replace(/(\d*\.?\d+)lh\b/gi, (_match, number: string) =>
      String(Number.parseFloat(number) * 1.55),
    )
    .replace(/\bfit-content\b/gi, "auto");

  if (declaration.prop === "position" && value.trim().toLowerCase() === "sticky") {
    value = "static";
  }

  value = replaceColorMix(
    replaceModernRgb(
      evaluateCalc(replaceModernRangeFunctions(value)),
    ),
  );

  // A colour that cannot be represented in the old colour syntax is
  // dropped. Chrome keeps the preceding rgba() fallback in that case.
  if (value.includes("color-mix(")) return normalized;

  const logicalProperties: Record<string, string[]> = {
    "margin-block": ["margin-top", "margin-bottom"],
    "margin-inline": ["margin-left", "margin-right"],
    "padding-block": ["padding-top", "padding-bottom"],
    "padding-inline": ["padding-left", "padding-right"],
    inset: ["top", "right", "bottom", "left"],
  };

  const alternatives = logicalProperties[declaration.prop];
  if (alternatives) {
    for (const property of alternatives) {
      normalized.push(declaration.clone({ prop: property, value }));
    }
    return normalized;
  }

  if (declaration.prop === "translate") {
    normalized.push(declaration.clone({ prop: "transform", value }));
    return normalized;
  }

  if (declaration.prop === "margin-block-start") {
    normalized.push(declaration.clone({ prop: "margin-top", value }));
    return normalized;
  }
  if (declaration.prop === "margin-block-end") {
    normalized.push(declaration.clone({ prop: "margin-bottom", value }));
    return normalized;
  }
  if (declaration.prop === "margin-inline-start") {
    normalized.push(declaration.clone({ prop: "margin-left", value }));
    return normalized;
  }
  if (declaration.prop === "margin-inline-end") {
    normalized.push(declaration.clone({ prop: "margin-right", value }));
    return normalized;
  }
  if (declaration.prop === "padding-inline-start") {
    normalized.push(declaration.clone({ prop: "padding-left", value }));
    return normalized;
  }
  if (declaration.prop === "padding-inline-end") {
    normalized.push(declaration.clone({ prop: "padding-right", value }));
    return normalized;
  }
  if (declaration.prop === "overflow" && value === "clip") {
    normalized.push(declaration.clone({ value: "hidden" }));
    return normalized;
  }

  normalized.push(declaration.clone({ value }));
  return normalized;
}

/**
 * The layout properties Chromium 37 cannot apply.
 *
 * CSS grid arrived in Chromium 57 and the flexbox ``gap`` in Chromium 84, so
 * both are ignored by the WebView shipped with Android 5.  They are rewritten
 * here into flexbox and margins, which the old renderer does understand.
 */
const LAYOUT_PROPERTIES = new Set([
  "grid-template-columns",
  "grid-template-rows",
  "grid-column",
  "grid-row",
  "grid-auto-flow",
  "grid-auto-columns",
  "grid-auto-rows",
  "gap",
  "column-gap",
  "row-gap",
]);

/** Build a rule that carries only the given declarations. */
function makeRule(
  parent: Rule,
  selector: string,
  declarations: Array<{ prop: string; value: string }>,
): Rule {
  const rule = parent.clone({ selector });
  rule.removeAll();
  for (const declaration of declarations) {
    rule.append(postcss.decl({ prop: declaration.prop, value: declaration.value }));
  }
  return rule;
}

/**
 * Add a class to every part of a selector.
 *
 * The utility classes are single selectors, but a rule may list several.
 * ``.gap-2`` becomes ``.gap-2.flex-col`` for every part, so the extra
 * condition applies wherever the class is used.
 */
function withClass(selector: string, suffix: string): string {
  return splitTopLevel(selector)
    .map((part) => `${part.trim()}${suffix}`)
    .join(",");
}

/** Whether a declaration turns an element into a grid container. */
function isGridDisplay(declaration: Declaration): boolean {
  if (declaration.prop !== "display") return false;
  const value = declaration.value.trim().toLowerCase();
  return value === "grid" || value === "inline-grid";
}

/**
 * Replace a grid container with a wrapping flex row.
 *
 * The children of the grid keep their own rules; the columns themselves are
 * written by the rule that carries the column definition.
 */
function convertGridDisplay(declarations: Declaration[]): Declaration[] {
  const result: Declaration[] = [];
  let wasGrid = false;
  for (const declaration of declarations) {
    if (isGridDisplay(declaration)) {
      wasGrid = true;
      continue;
    }
    result.push(declaration);
  }
  if (wasGrid) {
    result.push(postcss.decl({ prop: "display", value: "flex" }));
    result.push(postcss.decl({ prop: "flex-wrap", value: "wrap" }));
    result.push(postcss.decl({ prop: "align-content", value: "flex-start" }));
  }
  return result;
}

/**
 * PostCSS transformation for Android's Chromium 37 WebView.
 *
 * Tailwind 4 emits modern CSS custom properties, cascade layers, colour
 * mixing and functional selectors. Chromium 37 predates all of them. This
 * transformation keeps the same light and dark designs while expressing them
 * in syntax the old renderer understands.
 */
export function legacyCssPlugin(): Plugin {
  return {
    postcssPlugin: "vydrill-legacy-css",
    OnceExit(root) {
      flattenLegacyContainers(root);

      const light: Variables = new Map();
      const darkOverrides: Variables = new Map();

      root.walkRules((rule) => {
        const parts = splitTopLevel(rule.selector);
        const declared = declaredVariables(rule);
        const isRoot = parts.some(isRootSelector);
        const isUniversal = parts.some(isUniversalSelector);
        const isDark = parts.some(isDarkSelector);

        if (isDark) {
          for (const [name, value] of declared) darkOverrides.set(name, value);
          return;
        }
        if (isRoot || isUniversal) {
          for (const [name, value] of declared) {
            // The first definition is the broadly compatible fallback. Later
            // definitions inside @supports are newer colour spaces.
            if (!light.has(name)) light.set(name, value);
          }
        }
      });

      const dark: Variables = mergeVariables(light, darkOverrides);
      const darkRules: Rule[] = [];

      root.walkRules((rule) => {
        const local = declaredVariables(rule);
        const lightVariables = mergeVariables(light, local);
        const darkVariables = mergeVariables(dark, local);
        const selectorParts = splitTopLevel(rule.selector);
        const ruleIsDark = selectorParts.some(isDarkSelector);

        const declarations = rule.nodes.filter(
          (node): node is Declaration => node.type === "decl",
        );
        const ordinary = declarations.filter((declaration) => !declaration.prop.startsWith("--"));

        const resolveFor = (variables: Variables): Declaration[] =>
          ordinary.flatMap((declaration) => {
            const resolvedValue = resolveVariables(declaration.value, variables);
            return normalizeDeclaration(declaration.clone({ value: resolvedValue }));
          });

        const activeVariables = ruleIsDark ? darkVariables : lightVariables;
        const lightDeclarations = convertGridDisplay(resolveFor(activeVariables));
        const darkDeclarations = convertGridDisplay(resolveFor(darkVariables));

        // The layout declarations are rewritten into rules for the children
        // of the element, so they are kept apart from the rule itself.
        const layoutDeclarations = lightDeclarations.filter((declaration) =>
          LAYOUT_PROPERTIES.has(declaration.prop),
        );
        const keptDeclarations = lightDeclarations.filter(
          (declaration) => !LAYOUT_PROPERTIES.has(declaration.prop),
        );

        for (const declaration of declarations) declaration.remove();
        for (const declaration of keptDeclarations) rule.append(declaration);

        if (ruleIsDark) return;

        const lightValues = keptDeclarations.map((declaration) => declaration.value).join("\n");
        const darkValues = darkDeclarations
          .filter((declaration) => !LAYOUT_PROPERTIES.has(declaration.prop))
          .map((declaration) => declaration.value)
          .join("\n");

        if (lightValues !== darkValues && rule.selector) {
          const expanded = expandLegacySelector(rule.selector);
          const darkSelector = splitTopLevel(expanded)
            .map((part) => `.dark ${part}`)
            .join(",");
          const clone = rule.clone({ selector: darkSelector });
          clone.removeAll();
          for (const declaration of darkDeclarations) {
            if (!LAYOUT_PROPERTIES.has(declaration.prop)) clone.append(declaration);
          }
          darkRules.push(clone);
        }

        rule.selector = expandLegacySelector(rule.selector);

        // -- the layout rewrite ---------------------------------------------
        const extras: Rule[] = [];
        const selector = rule.selector;
        if (!selector) return;

        const isGrid = ordinary.some(isGridDisplay);

        if (isGrid) {
          // A grid becomes a wrapping flex row.  The column widths come
          // from the column rule, which is a separate utility.
          extras.push(
            makeRule(rule, `${selector} > *`, [
              { prop: "flex", value: "0 0 100%" },
              { prop: "max-width", value: "100%" },
              { prop: "min-width", value: "0" },
            ]),
          );
        }

        const columns = layoutDeclarations.find(
          (declaration) => declaration.prop === "grid-template-columns",
        );
        if (columns !== undefined) {
          const tracks = readGridColumns(columns.value);
          if (tracks !== null) {
            if (tracks.length === 1) {
              extras.push(
                makeRule(rule, `${selector} > *`, [
                  { prop: "flex", value: "0 1 100%" },
                  { prop: "max-width", value: "100%" },
                  { prop: "min-width", value: "0" },
                ]),
              );
            } else if (tracks.every((track) => track.grow === 0)) {
              extras.push(
                makeRule(rule, `${selector} > *`, [
                  { prop: "flex", value: "0 1 auto" },
                  { prop: "max-width", value: "none" },
                  { prop: "min-width", value: "0" },
                ]),
              );
            } else if (
              tracks.every(
                (track) => track.grow === tracks[0].grow && track.basis === tracks[0].basis,
              )
            ) {
              // Equal columns: every child takes the same share of the row.
              const share = Math.round((100 / tracks.length) * 1000) / 1000;
              extras.push(
                makeRule(rule, `${selector} > *`, [
                  { prop: "flex", value: `0 1 calc(${share}%)` },
                  { prop: "max-width", value: `calc(${share}%)` },
                  { prop: "min-width", value: "0" },
                ]),
              );
            } else {
              tracks.forEach((track, index) => {
                extras.push(
                  makeRule(
                    rule,
                    `${selector} > *:nth-child(${index + 1})`,
                    gridColumnDeclarations(track),
                  ),
                );
              });
            }
          }
        }

        // The spacing between the children of a flex or grid container.
        const shorthand = layoutDeclarations.find(
          (declaration) => declaration.prop === "gap",
        );
        const gap = layoutDeclarations.find(
          (declaration) => declaration.prop === "gap" || declaration.prop === "column-gap",
        );
        const rowGap = layoutDeclarations.find(
          (declaration) => declaration.prop === "gap" || declaration.prop === "row-gap",
        );
        if (gap !== undefined || rowGap !== undefined) {
          const horizontal = gap?.value.trim();
          const vertical = rowGap?.value.trim();
          const spacing: Array<{ prop: string; value: string }> = [];
          if (horizontal !== undefined) {
            spacing.push({ prop: "margin-left", value: horizontal });
          }
          if (vertical !== undefined) {
            spacing.push({ prop: "margin-top", value: vertical });
          }
          extras.push(makeRule(rule, `${selector} > * + *`, spacing));

          // A column container spaces its children downwards, a row
          // container sideways.  The spacing above cannot know which one
          // it belongs to, so the direction of the container decides.
          if (horizontal !== undefined) {
            extras.push(
              makeRule(rule, withClass(selector, ".flex-col > * + *"), [
                { prop: "margin-left", value: "0" },
              ]),
            );
            extras.push(
              makeRule(
                rule,
                withClass(selector, '.grid:not([class*="grid-cols-"]) > * + *'),
                [{ prop: "margin-left", value: "0" }],
              ),
            );
          }
          // A row gap that was asked for by name is meant in a row container
          // too, so only the shorthand loses it there.
          if (vertical !== undefined && shorthand !== undefined) {
            extras.push(
              makeRule(rule, withClass(selector, ".flex-row > * + *"), [
                { prop: "margin-top", value: "0" },
              ]),
            );
            extras.push(
              makeRule(rule, withClass(selector, ".flex:not(.flex-col) > * + *"), [
                { prop: "margin-top", value: "0" },
              ]),
            );
            extras.push(
              makeRule(rule, withClass(selector, ".inline-flex:not(.flex-col) > * + *"), [
                { prop: "margin-top", value: "0" },
              ]),
            );
          }
        }

        for (const extra of extras) rule.parent?.insertAfter(rule, extra);
      });

      for (const rule of darkRules) rule.parent?.insertAfter(rule, rule);

      // Chromium 37 has no :focus-visible. Keep the visible focus treatment.
      root.walkRules((rule) => {
        if (rule.selector.includes(":focus-visible")) {
          rule.selector = rule.selector.replaceAll(":focus-visible", ":focus");
        }
      });
    },
  };
}

export default legacyCssPlugin;
