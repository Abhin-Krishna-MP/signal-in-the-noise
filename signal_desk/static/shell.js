"use strict";

const themeToggle = document.querySelector("#theme");
const menuToggle = document.querySelector("#menu");

function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  themeToggle.setAttribute("aria-pressed", String(theme === "dark"));
}

setTheme(localStorage.getItem("theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
themeToggle.addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  setTheme(theme);
  localStorage.setItem("theme", theme);
});
menuToggle.addEventListener("click", () => {
  menuToggle.setAttribute("aria-expanded", String(menuToggle.getAttribute("aria-expanded") !== "true"));
});

function updateNavigation() {
  const hash = location.hash;
  let current = hash.startsWith("#stock") ? "#research" : hash === "#inject-item" ? "#evidence" : hash || "#research";
  for (const link of document.querySelectorAll(".masthead nav a, .mobile-tabs a")) {
    const active = location.pathname === "/scorecard" ? link.pathname === "/scorecard" : link.hash === current;
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  menuToggle.setAttribute("aria-expanded", "false");
}

window.addEventListener("hashchange", updateNavigation);
updateNavigation();
