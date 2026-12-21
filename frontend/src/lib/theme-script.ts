export const THEME_KEY = "theme";
export const APP_FONT_KEY = "fontSize.app";
export const TERMINAL_FONT_KEY = "fontSize.terminal";
export const EDITOR_FONT_KEY = "fontSize.editor";

/**
 * Runs before hydration (inlined in `<head>` by the root layout) so the page never flashes the
 * wrong theme or text size. Kept free of React imports so server components can use it; mirrors
 * `getResolvedTheme` in `theme.ts` and `getFontSize` in `font-size.ts` (sizes 11..15).
 */
export const THEME_INIT_SCRIPT = `(function(){try{var t=localStorage.getItem("${THEME_KEY}");var d=t==="dark"||(t!=="light"&&matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.classList.toggle("dark",d);[["${APP_FONT_KEY}","--app-font-size"],["${EDITOR_FONT_KEY}","--editor-font-size"]].forEach(function(k){var f=parseInt(localStorage.getItem(k[0]),10);if(f>=11&&f<=15)document.documentElement.style.setProperty(k[1],String(f))})}catch(e){}})()`;
