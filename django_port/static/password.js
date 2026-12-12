document.querySelectorAll("[data-reveal]").forEach(function (button) {
  const field = document.getElementById(button.getAttribute("aria-controls"));
  function reveal(visible) {
    field.type = visible ? "text" : "password";
    button.setAttribute("aria-pressed", String(visible));
  }
  button.hidden = false;
  button.addEventListener("click", function () { reveal(field.type === "password"); });
  field.form.addEventListener("submit", function () { reveal(false); });
  window.addEventListener("pagehide", function () { reveal(false); });
});
