(function () {
  "use strict";

  const sidebar = document.getElementById("sidebar");
  const menuBtn = document.getElementById("menu-btn");
  if (menuBtn && sidebar) {
    menuBtn.addEventListener("click", function () {
      sidebar.classList.toggle("open");
    });
    document.addEventListener("click", function (event) {
      if (window.innerWidth <= 900 && sidebar.classList.contains("open")) {
        if (!sidebar.contains(event.target) && !menuBtn.contains(event.target)) {
          sidebar.classList.remove("open");
        }
      }
    });
  }

  function getCookie(name) {
    const match = document.cookie.match(new RegExp("(^|;\\s*)" + name + "=([^;]*)"));
    return match ? decodeURIComponent(match[2]) : "";
  }

  document.querySelectorAll("[data-copy], [data-copy-target], [data-copy-url]").forEach(function (button) {
    button.addEventListener("click", async function () {
      let text = button.getAttribute("data-copy") || "";
      const target = button.getAttribute("data-copy-target");
      if (target) {
        const node = document.querySelector(target);
        if (node) text = node.textContent.trim();
      }
      const url = button.getAttribute("data-copy-url");
      if (url) {
        try {
          const response = await fetch(url, {
            method: "POST",
            headers: { "X-CSRFToken": getCookie("csrftoken"), "Accept": "application/json" },
            credentials: "same-origin",
          });
          const data = await response.json();
          text = data.code || "";
        } catch (error) {
          return;
        }
      }
      if (!text) return;
      try {
        await navigator.clipboard.writeText(text);
      } catch (error) {
        const area = document.createElement("textarea");
        area.value = text;
        document.body.appendChild(area);
        area.select();
        document.execCommand("copy");
        area.remove();
      }
      const original = button.textContent;
      button.textContent = button.getAttribute("data-copied-label") || "Copied";
      setTimeout(function () {
        button.textContent = original;
      }, 1600);
    });
  });

  document.querySelectorAll("form[data-autosubmit]").forEach(function (form) {
    form.submit();
  });

  // Make data tables readable on small screens by turning rows into labelled
  // blocks. Desktop keeps the normal table layout.
  document.querySelectorAll("table.data").forEach(function (table) {
    const headers = Array.from(table.querySelectorAll("thead th")).map(function (cell) {
      return cell.textContent.trim();
    });
    table.querySelectorAll("tbody tr").forEach(function (row) {
      Array.from(row.children).forEach(function (cell, index) {
        if (!cell.hasAttribute("data-label")) {
          cell.setAttribute("data-label", headers[index] || "");
        }
      });
    });
  });

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm(form.getAttribute("data-confirm"))) {
        event.preventDefault();
      }
    });
  });

  document.querySelectorAll("[data-print]").forEach(function (button) {
    button.addEventListener("click", function () {
      window.print();
    });
  });

  const audience = document.getElementById("id_audience");
  const audienceField = document.getElementById("audience-ids-field");
  if (audience && audienceField) {
    const update = function () {
      const value = audience.value;
      const needsSelection = ["customers", "partner", "activations", "partner_activations"].includes(value);
      audienceField.classList.toggle("hidden", !needsSelection);
    };
    audience.addEventListener("change", update);
    update();
  }

  window.setTimeout(function () {
    document.querySelectorAll(".messages .alert").forEach(function (node) {
      node.style.transition = "opacity .4s ease";
      node.style.opacity = "0";
      setTimeout(function () { node.remove(); }, 450);
    });
  }, 6500);
})();
