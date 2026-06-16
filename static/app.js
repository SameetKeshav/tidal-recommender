// Poll generation status when running
(function () {
  const statusEl = document.getElementById("gen-status");
  if (!statusEl) return;

  function poll() {
    fetch("/api/status")
      .then((r) => r.json())
      .then((data) => {
        const gen = data.generation;
        if (!gen.running) {
          window.location.reload();
          return;
        }
        setTimeout(poll, 2000);
      })
      .catch(() => setTimeout(poll, 3000));
  }

  setTimeout(poll, 2000);
})();

// Show/hide archive option based on replace checkbox
(function () {
  const replaceCheck = document.getElementById("replaceCheck");
  const archiveRow = document.getElementById("archiveRow");
  if (!replaceCheck || !archiveRow) return;

  function toggle() {
    archiveRow.style.display = replaceCheck.checked ? "flex" : "none";
  }
  replaceCheck.addEventListener("change", toggle);
  toggle();
})();
