(() => {
  function getTheme() {
    const saved = localStorage.getItem("fxui_theme");
    return saved === "dark" ? "dark" : "light";
  }

  function setTheme(theme) {
    const t = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-bs-theme", t);
    localStorage.setItem("fxui_theme", t);
    updateThemeButton();
  }

  function updateThemeButton() {
    const btn = document.getElementById("themeToggle");
    if (!btn) return;
    const theme = getTheme();
    btn.textContent = theme === "dark" ? "Dark ✓" : "Light ✓";
  }

  function toggleTheme() {
    const next = getTheme() === "dark" ? "light" : "dark";
    setTheme(next);
  }

  function fmtTs(value) {
    if (!value) return "n/a";
    try {
      const d = new Date(value);
      if (Number.isNaN(d.getTime())) return String(value);
      return d.toLocaleString();
    } catch {
      return String(value);
    }
  }

  async function fetchJson(url) {
    const resp = await fetch(url, { headers: { "Accept": "application/json" } });
    const text = await resp.text();
    let payload = null;
    try {
      payload = text ? JSON.parse(text) : null;
    } catch {
      payload = null;
    }
    if (!resp.ok) {
      const errMsg = payload && payload.error ? payload.error : `HTTP ${resp.status}`;
      const e = new Error(errMsg);
      e.status = resp.status;
      e.payload = payload;
      throw e;
    }
    return payload;
  }

  window.fxui = {
    fmtTs,
    fetchJson,
    setTheme,
    getTheme,
  };

  document.addEventListener("DOMContentLoaded", () => {
    updateThemeButton();
    const btn = document.getElementById("themeToggle");
    if (btn) btn.addEventListener("click", toggleTheme);
  });
})();

