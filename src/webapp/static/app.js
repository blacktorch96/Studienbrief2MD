(function () {
  const STATUS_LABELS = {
    queued: "Wartet",
    converting: "Wird konvertiert",
    done: "Fertig",
    error: "Fehler",
  };
  const POLL_INTERVAL_MS = 3000;

  const rows = document.querySelectorAll("tr[data-doc-id]");
  if (rows.length === 0) return;

  const knownStatus = {};
  rows.forEach((row) => {
    knownStatus[row.dataset.docId] = row.dataset.status;
  });

  function hasPending() {
    return Object.values(knownStatus).some((s) => s === "queued" || s === "converting");
  }

  function showBanner(message, isError) {
    const banner = document.getElementById("notification-banner");
    banner.textContent = message;
    banner.hidden = false;
    banner.classList.toggle("error", !!isError);
  }

  function applyUpdate(doc) {
    const row = document.querySelector(`tr[data-doc-id="${doc.id}"]`);
    if (!row) return;

    const previous = knownStatus[doc.id];
    if (previous && previous !== doc.status) {
      row.dataset.status = doc.status;
      const badge = row.querySelector(".status-badge");
      if (badge) {
        badge.textContent = STATUS_LABELS[doc.status] || doc.status;
        badge.className = `status-badge status-${doc.status}`;
      }
      if ((previous === "queued" || previous === "converting") && doc.status === "done") {
        showBanner(`Konvertierung abgeschlossen: ${doc.original_filename}`, false);
      } else if ((previous === "queued" || previous === "converting") && doc.status === "error") {
        showBanner(`Konvertierung fehlgeschlagen: ${doc.original_filename}`, true);
      }
    }
    knownStatus[doc.id] = doc.status;
  }

  function poll() {
    fetch("/api/documents/status")
      .then((res) => res.json())
      .then((documents) => {
        documents.forEach(applyUpdate);
        if (hasPending()) {
          setTimeout(poll, POLL_INTERVAL_MS);
        } else {
          setTimeout(() => window.location.reload(), 1500);
        }
      })
      .catch(() => setTimeout(poll, POLL_INTERVAL_MS));
  }

  if (hasPending()) {
    setTimeout(poll, POLL_INTERVAL_MS);
  }
})();

(function () {
  const btn = document.getElementById("scroll-top-btn");
  if (!btn) return;

  const SHOW_AFTER_PX = 400;

  function toggleVisibility() {
    btn.classList.toggle("visible", window.scrollY > SHOW_AFTER_PX);
  }

  window.addEventListener("scroll", toggleVisibility, { passive: true });
  toggleVisibility();

  btn.addEventListener("click", () => {
    window.scrollTo({ top: 0, behavior: "smooth" });
  });
})();
