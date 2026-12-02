// Shared report dialog for listings and messages.
// Usage: window.MoveOnReport.open({ url, kind: "listing" | "message", title, onReported })
(() => {
  const dialog = document.querySelector("[data-report-dialog]");
  if (!dialog) return;
  const form = dialog.querySelector("[data-report-form]");
  const title = dialog.querySelector("[data-report-title]");
  const options = dialog.querySelector("[data-report-options]");
  const details = form.elements.details;
  const status = dialog.querySelector("[data-report-status]");
  const submit = dialog.querySelector("[data-report-submit]");
  const cancel = dialog.querySelector("[data-report-cancel]");
  const reasons = JSON.parse(document.getElementById("report-reasons")?.textContent || "{}");
  const csrf = () => document.cookie.split("; ").find((part) => part.startsWith("csrftoken="))?.split("=")[1] || "";
  let current = null;

  const setStatus = (text, isError = false) => {
    status.textContent = text;
    status.classList.toggle("is-error", isError);
  };

  function open({ url, kind, title: heading, onReported }) {
    current = { url, onReported };
    title.textContent = heading || (kind === "message" ? "Report message" : "Report listing");
    options.replaceChildren(...(reasons[kind] || []).map((reason) => {
      const label = document.createElement("label");
      label.className = "report-option";
      const input = document.createElement("input");
      input.type = "radio";
      input.name = "reason";
      input.value = reason.value;
      input.required = true;
      label.append(input, document.createTextNode(reason.label));
      return label;
    }));
    details.value = "";
    setStatus("");
    submit.disabled = false;
    submit.hidden = false;
    cancel.textContent = "Cancel";
    dialog.showModal();
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const reason = form.elements.reason?.value;
    if (!reason || !current) {
      setStatus("Choose a reason for the report.", true);
      return;
    }
    submit.disabled = true;
    setStatus("Sending…");
    try {
      const response = await fetch(current.url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
        body: JSON.stringify({ reason, details: details.value }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || "The report couldn't be sent.");
      setStatus(result.alreadyReported ?
        "You've already reported this. Our team will review it." :
        "Thanks. Our team will review your report.");
      submit.hidden = true;
      cancel.textContent = "Close";
      current.onReported?.();
    } catch (error) {
      setStatus(`${error.message} Please try again.`, true);
      submit.disabled = false;
    }
  });
  cancel.addEventListener("click", () => dialog.close());

  window.MoveOnReport = { open };
})();
