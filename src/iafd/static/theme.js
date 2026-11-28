// Runs before the page is drawn, so it never flashes in the wrong theme.
// The choice saved in this browser wins; otherwise the theme of the system.
// After sign-in, app.js applies the choice saved on the account.
(function applySavedTheme() {
  let theme = null;
  try {
    theme = localStorage.getItem("iafd_theme");
  } catch {
    /* storage unavailable */
  }
  if (theme !== "light" && theme !== "dark") {
    theme = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  document.documentElement.dataset.theme = theme;
})();
