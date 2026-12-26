const themeStorageKey = "adamantium-site-theme";
const site = document.documentElement;

try {
  if (localStorage.getItem(themeStorageKey) === "light") {
    site.dataset.theme = "light";
  }
} catch {
  // The default theme is available when browser storage is blocked.
}

document.addEventListener("DOMContentLoaded", () => {
  const themeToggle = document.getElementById("theme-toggle");
  const themeLabel = themeToggle.querySelector(".theme-label");
  const themeSymbol = themeToggle.querySelector(".theme-symbol");
  const themeColor = document.querySelector('meta[name="theme-color"]');
  const darkThemeColor = themeColor.content;
  const brand = document.getElementById("brand-mark");
  const brandDark = brand.getAttribute("src");
  const brandLight = brand.dataset.lightSrc;

  function setSiteTheme(theme) {
    site.dataset.theme = theme;
    themeColor.content = theme === "light" ? themeColor.dataset.lightColor : darkThemeColor;
    const nextTheme = theme === "dark" ? "light" : "dark";
    themeSymbol.textContent = theme === "dark" ? "☀︎" : "☾";
    themeLabel.textContent = nextTheme === "light" ? "Light mode" : "Dark mode";
    themeToggle.setAttribute("aria-label", `Switch to ${nextTheme} mode`);
    const mark = theme === "light" ? brandLight : brandDark;
    if (brand.getAttribute("src") !== mark) {
      brand.src = mark;
    }
  }

  themeToggle.addEventListener("click", () => {
    const theme = site.dataset.theme === "light" ? "dark" : "light";
    setSiteTheme(theme);
    try {
      localStorage.setItem(themeStorageKey, theme);
    } catch {
      // Keep the selected theme for this visit if it cannot be saved.
    }
  });

  setSiteTheme(site.dataset.theme === "light" ? "light" : "dark");
  themeToggle.hidden = false;
});

document.addEventListener("DOMContentLoaded", () => {
  const preview = document.querySelector(".console-preview");
  const choices = preview.querySelectorAll(".preview-choices a");
  const image = preview.querySelector("img");
  for (const link of choices) {
    link.addEventListener("click", event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      for (const choice of choices) choice.removeAttribute("aria-current");
      link.setAttribute("aria-current", "true");
      image.src = link.href;
      image.alt = link.dataset.alt;
      preview.querySelector("strong").textContent = link.dataset.caption;
      preview.querySelector("figcaption a").href = link.href;
    });
  }
});
