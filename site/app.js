// SPDX-License-Identifier: GPL-2.0-only
(() => {
  "use strict";

  // 1. Responsive single-tree navigation (inline when row fits, native popover when narrow)
  const header = document.getElementById("site-header");
  const menu = document.getElementById("site-menu");
  const inner = header ? header.querySelector(".header-inner") : null;

  if (header && menu && inner) {
    let lastHeaderWidth = 0;

    const syncNavLayout = () => {
      const curWidth = header.clientWidth;
      const wasWide = header.classList.contains("is-wide");
      if (!wasWide && curWidth <= lastHeaderWidth && lastHeaderWidth !== 0) {
        return;
      }
      lastHeaderWidth = curWidth;

      const wasOpen = !wasWide && menu.matches(":popover-open");
      header.classList.add("is-measuring", "is-wide");
      menu.removeAttribute("popover");
      const fits = inner.scrollWidth <= inner.clientWidth;

      if (!fits) {
        header.classList.remove("is-wide");
        menu.setAttribute("popover", "auto");
        if (wasOpen && typeof menu.showPopover === "function") {
          try {
            menu.showPopover();
          } catch {
            // Ignore if browser rejects re-opening during resize
          }
        }
      }

      requestAnimationFrame(() => header.classList.remove("is-measuring"));
    };

    const ro = new ResizeObserver(syncNavLayout);
    ro.observe(header);
    ro.observe(menu);
    syncNavLayout();

    // Close narrow popover when navigating to an in-page anchor
    menu.addEventListener("click", (ev) => {
      const link = ev.target.closest("a[href^='#']");
      if (link && !header.classList.contains("is-wide") && typeof menu.hidePopover === "function") {
        try {
          menu.hidePopover();
        } catch {
          // Ignore if already closed
        }
      }
    });
  }

  // 2. Accessible evidence tabs (selection follows focus, arrow keys, hidden="until-found" beforematch)
  const tabsRoot = document.getElementById("evidence-tabs");
  if (tabsRoot) {
    const tabs = Array.from(tabsRoot.querySelectorAll('[role="tab"]'));
    const panels = Array.from(tabsRoot.querySelectorAll('[role="tabpanel"]'));

    const selectTab = (targetTab, moveFocus) => {
      tabs.forEach((tab, idx) => {
        const active = tab === targetTab;
        tab.setAttribute("aria-selected", active ? "true" : "false");
        tab.tabIndex = active ? 0 : -1;
        tab.toggleAttribute("focusgroupstart", active);

        const panel = panels[idx];
        if (panel) {
          if (active) {
            panel.removeAttribute("hidden");
            panel.tabIndex = 0;
          } else {
            panel.hidden = "until-found";
            panel.removeAttribute("tabindex");
          }
        }
      });

      if (moveFocus) {
        targetTab.focus();
      }
      if (typeof targetTab.scrollIntoView === "function") {
        targetTab.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    };

    tabs.forEach((tab, idx) => {
      tab.tabIndex = tab.getAttribute("aria-selected") === "true" ? 0 : -1;
      tab.addEventListener("click", () => selectTab(tab, false));
      tab.addEventListener("keydown", (ev) => {
        let nextIdx = null;
        if (ev.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
        else if (ev.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
        else if (ev.key === "Home") nextIdx = 0;
        else if (ev.key === "End") nextIdx = tabs.length - 1;
        if (nextIdx !== null) {
          ev.preventDefault();
          selectTab(tabs[nextIdx], true);
        }
      });
    });

    panels.forEach((panel, idx) => {
      panel.addEventListener("beforematch", () => {
        if (tabs[idx]) {
          selectTab(tabs[idx], false);
        }
      });
    });
  }

  // 3. Device Support Matrix status filter
  const filterBtns = Array.from(document.querySelectorAll(".filter-btn"));
  const deviceRows = Array.from(document.querySelectorAll(".device-table tbody tr"));
  filterBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.dataset.filter || "all";
      filterBtns.forEach((b) => b.setAttribute("aria-pressed", b === btn ? "true" : "false"));
      deviceRows.forEach((row) => {
        const st = row.dataset.status || "";
        row.hidden = mode !== "all" && st !== mode;
      });
    });
  });
})();
