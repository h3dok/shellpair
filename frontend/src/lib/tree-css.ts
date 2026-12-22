/**
 * For the file trees (`unsafeCSS` of `@pierre/trees`). The library shows the "…" of a shortened name
 * when the name is higher than one line, to the pixel: at a browser zoom of 110% rounding makes
 * every name so. A name that wraps has two lines, so half a line of tolerance is safe.
 */
export const TREE_CSS = `
[data-truncate-marker] { opacity: 0; }
@container measure (height > 1.5lh) { [data-truncate-marker] { opacity: 1; } }
`;
