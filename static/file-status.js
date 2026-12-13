document.querySelectorAll('input[type="file"][accept=".xlsx"]').forEach(function (input) {
  const status = document.createElement("output");
  status.className = "meta file-status";
  status.htmlFor.add(input.id);
  input.after(status);
  input.classList.add("file-picker");

  function showFile() {
    status.textContent = input.files.length ? input.files[0].name : "Файл не выбран";
  }
  input.addEventListener("change", showFile);
  showFile();
});
