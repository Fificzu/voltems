// First paint in the remembered theme (site/src/theme.ts uses the same key); no inline script,
// so the CSP needs no hash.
(() => {
    let saved = null;
    try {
        saved = localStorage.getItem("voltems.site.theme");
    } catch {}
    const theme =
        saved === "light" || saved === "dark"
            ? saved
            : matchMedia("(prefers-color-scheme: light)").matches
              ? "light"
              : "dark";
    document.documentElement.dataset.theme = theme;
})();
